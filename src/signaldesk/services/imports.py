"""Bounded CSV preview, validation, duplicate review, and transactional import."""

from __future__ import annotations

import csv
import io
import re
import unicodedata
from collections.abc import Iterator
from pathlib import PurePosixPath
from pathlib import Path
from typing import Iterable, Mapping

from pydantic import ValidationError

from signaldesk.db.repositories.leads import LeadRepository
from signaldesk.domain.lead_validation import company_name_similarity
from signaldesk.domain.errors import (
    DuplicateCompanyDomainError,
    ImportConfirmationRequiredError,
    ImportConflictError,
    ImportFileError,
)
from signaldesk.domain.lead_validation import normalize_website_url
from signaldesk.domain.leads import (
    Company,
    CompanyInput,
    ContactInput,
    ImportBatch,
    ImportCandidate,
    ImportPreview,
    ImportRowResult,
    ImportSummary,
)

MAX_CSV_BYTES = 5 * 1024 * 1024
MAX_CSV_ROWS = 1000
MAX_NOTES_LENGTH = 1500

CSV_COLUMN_FIELDS = (
    "company_name",
    "website",
    "country",
    "city",
    "industry",
    "description",
    "contact_name",
    "contact_title",
    "department",
    "work_email",
    "phone",
    "linkedin_url",
    "source_url",
    "notes",
)
_CANONICAL_HEADERS = set(CSV_COLUMN_FIELDS)
_HEADER_ALIASES = {
    "company": "company_name",
    "companyname": "company_name",
    "website_url": "website",
    "company_website": "website",
    "email": "work_email",
    "contact_email": "work_email",
    "job_title": "contact_title",
    "title": "contact_title",
    "linkedin": "linkedin_url",
}
_HEADER_NORMALIZER = re.compile(r"[^a-z0-9]+")
_SAFE_FILENAME = re.compile(r"[^\w.-]+", re.UNICODE)


class ImportService:
    """Create reviewable CSV previews and commit confirmed records atomically."""

    def __init__(self, database_path: Path | str) -> None:
        self._repository = LeadRepository(database_path)

    def preview_csv(
        self,
        workspace_id: int,
        filename: str,
        content: bytes,
        *,
        column_mapping: Mapping[str, str | None] | None = None,
    ) -> ImportPreview:
        safe_filename, text = _decode_csv_upload(filename, content)

        try:
            reader = csv.reader(io.StringIO(text, newline=""), strict=True)
            raw_headers = next(reader, None)
            if raw_headers is None:
                raise ImportFileError("CSV must include a header row.")
            headers = normalize_headers(raw_headers, column_mapping=column_mapping)
            if "company_name" not in headers:
                raise ImportFileError("CSV is missing the required company_name column.")
            raw_rows = self._read_rows(reader, len(raw_headers))
        except csv.Error as exc:
            raise ImportFileError("CSV contains malformed quoting or row structure.") from exc

        candidates: list[ImportCandidate] = []
        results: list[ImportRowResult] = []
        seen_domains: set[str] = set()
        existing_companies = self._repository.list_companies(workspace_id)
        duplicate_rows = 0
        rejected_rows = 0

        for row_number, values in raw_rows:
            if len(values) > len(headers):
                rejected_rows += 1
                results.append(
                    ImportRowResult(
                        row_number=row_number,
                        state="rejected",
                        errors=(
                            f"Row {row_number}: row contains more values than headers.",
                        ),
                    )
                )
                continue
            mapping = {
                header: values[index]
                for index, header in enumerate(headers)
                if header is not None
            }
            candidate, errors = self._candidate_from_row(row_number, mapping)
            if errors:
                rejected_rows += 1
                results.append(
                    ImportRowResult(
                        row_number=row_number,
                        state="rejected",
                        errors=tuple(errors),
                    )
                )
                continue
            if candidate is None:
                raise ImportFileError("A CSV row could not be validated.")

            domain = candidate.company.normalized_domain
            if domain is not None and domain in seen_domains:
                duplicate_rows += 1
                results.append(
                    ImportRowResult(
                        row_number=row_number,
                        state="duplicate",
                        company_name=candidate.company.name,
                        errors=("This domain was already included in an earlier row.",),
                    )
                )
                continue
            if domain is not None:
                existing = next(
                    (
                        existing
                        for existing in existing_companies
                        if existing.normalized_domain == domain
                    ),
                    None,
                )
                if existing is not None:
                    duplicate_rows += 1
                    results.append(
                        ImportRowResult(
                            row_number=row_number,
                            state="duplicate",
                            company_name=candidate.company.name,
                            errors=(
                                f"Domain already belongs to {existing.name}; "
                                "no company or lead will be merged automatically.",
                            ),
                        )
                    )
                    continue
                seen_domains.add(domain)

            matching_names = _similar_company_names(
                candidate.company.name,
                existing_companies,
                candidates,
            )
            if matching_names:
                match_names = ", ".join(matching_names[:3])
                warning = (
                    "Similar company name exists "
                    f"({match_names}); this row creates a separate company."
                )
                candidate = candidate.model_copy(
                    update={"warnings": candidate.warnings + (warning,)}
                )
            candidates.append(candidate)
            results.append(
                ImportRowResult(
                    row_number=row_number,
                    state="warning" if candidate.warnings else "valid",
                    company_name=candidate.company.name,
                    warnings=candidate.warnings,
                )
            )

        total_rows = len(raw_rows)
        return ImportPreview(
            workspace_id=workspace_id,
            filename=safe_filename,
            total_rows=total_rows,
            valid_rows=len(candidates),
            duplicate_rows=duplicate_rows,
            rejected_rows=rejected_rows,
            candidates=tuple(candidates),
            row_results=tuple(results),
        )

    def commit_import(
        self,
        preview: ImportPreview,
        *,
        confirm_similar_name_warnings: bool,
    ) -> ImportSummary:
        if any(candidate.warnings for candidate in preview.candidates):
            if not confirm_similar_name_warnings:
                raise ImportConfirmationRequiredError(
                    "Review and confirm similar-company warnings before importing."
                )
        try:
            return self._repository.commit_import(preview)
        except DuplicateCompanyDomainError as exc:
            raise ImportConflictError(
                "A company domain was added after the preview. Rebuild the preview "
                "and review duplicates again."
            ) from exc

    def list_import_batches(self, workspace_id: int) -> tuple[ImportBatch, ...]:
        return self._repository.list_import_batches(workspace_id)

    @staticmethod
    def read_csv_headers(filename: str, content: bytes) -> tuple[str, ...]:
        """Validate upload size/encoding and return its unmodified header labels."""
        _, text = _decode_csv_upload(filename, content)
        try:
            reader = csv.reader(io.StringIO(text, newline=""), strict=True)
            headers = next(reader, None)
        except csv.Error as exc:
            raise ImportFileError("CSV contains malformed quoting.") from exc
        if headers is None:
            raise ImportFileError("CSV must include a header row.")
        return tuple(headers)

    @staticmethod
    def _read_rows(
        reader: Iterator[list[str]],
        expected_columns: int,
    ) -> list[tuple[int, list[str]]]:
        rows: list[tuple[int, list[str]]] = []
        for row_number, row in enumerate(reader, start=2):
            if not row or all(not value.strip() for value in row):
                continue
            if len(rows) >= MAX_CSV_ROWS:
                raise ImportFileError(
                    f"CSV exceeds the {MAX_CSV_ROWS} data-row limit."
                )
            if len(row) > expected_columns:
                rows.append((row_number, row))
                continue
            rows.append((row_number, row + [""] * (expected_columns - len(row))))
        return rows

    def _candidate_from_row(
        self,
        row_number: int,
        values: dict[str, str],
    ) -> tuple[ImportCandidate | None, list[str]]:
        errors: list[str] = []
        if len(values.get("notes", "")) > MAX_NOTES_LENGTH:
            errors.append(f"Row {row_number}: notes exceed {MAX_NOTES_LENGTH} characters.")
        if errors:
            return None, errors

        try:
            company = CompanyInput(
                name=values.get("company_name", ""),
                website_url=values.get("website") or None,
                industry=values.get("industry") or None,
                country=values.get("country") or None,
                city=values.get("city") or None,
                description=values.get("description") or None,
            )
        except ValidationError as exc:
            errors.extend(
                f"Row {row_number}: company {error['loc'][0]}: {error['msg']}"
                for error in exc.errors()
            )
            company = None

        contact: ContactInput | None = None
        contact_values = (
            values.get("contact_name", ""),
            values.get("contact_title", ""),
            values.get("department", ""),
            values.get("work_email", ""),
            values.get("phone", ""),
            values.get("linkedin_url", ""),
        )
        if any(value.strip() for value in contact_values):
            full_name = values.get("contact_name", "").strip()
            if not full_name:
                errors.append(
                    f"Row {row_number}: contact details require contact_name."
                )
            else:
                name_parts = full_name.split()
                try:
                    contact = ContactInput(
                        first_name=name_parts[0],
                        last_name=" ".join(name_parts[1:]),
                        full_name=full_name,
                        job_title=values.get("contact_title") or None,
                        department=values.get("department") or None,
                        email=values.get("work_email") or None,
                        phone=values.get("phone") or None,
                        linkedin_url=values.get("linkedin_url") or None,
                    )
                except ValidationError as exc:
                    errors.extend(
                        f"Row {row_number}: contact {error['loc'][0]}: {error['msg']}"
                        for error in exc.errors()
                    )

        source_url: str | None = None
        raw_source_url = values.get("source_url", "").strip()
        if raw_source_url:
            try:
                source_url = normalize_website_url(raw_source_url)[0]
            except ValueError as exc:
                errors.append(f"Row {row_number}: source_url: {exc}")

        if errors:
            return None, errors
        if company is None:
            return None, [f"Row {row_number}: company name is required."]
        return (
            ImportCandidate(
                row_number=row_number,
                company=company,
                contact=contact,
                source_url=source_url,
                notes=values.get("notes", "").strip() or None,
            ),
            [],
        )


def _similar_company_names(
    name: str,
    existing_companies: tuple[Company, ...],
    candidates: list[ImportCandidate],
    *,
    threshold: float = 0.88,
) -> tuple[str, ...]:
    matches = [
        company.name
        for company in existing_companies
        if company_name_similarity(name, company.name) >= threshold
    ]
    matches.extend(
        candidate.company.name
        for candidate in candidates
        if company_name_similarity(name, candidate.company.name) >= threshold
    )
    return tuple(matches)


def sanitize_import_filename(filename: str) -> str:
    """Keep only a safe CSV display filename; never persist client paths."""
    basename = PurePosixPath(filename.replace("\\", "/")).name
    safe_name = _SAFE_FILENAME.sub("_", basename).strip(" ._")
    if not safe_name or not safe_name.lower().endswith(".csv"):
        raise ImportFileError("Upload must have a .csv filename.")
    if len(safe_name) > 255:
        stem = Path(safe_name).stem[:250]
        safe_name = f"{stem}.csv"
    if not safe_name:
        raise ImportFileError("CSV filename is invalid.")
    return safe_name


def infer_header_mapping(raw_header: str) -> str | None:
    """Map a supported input header to its canonical field name."""
    normalized = unicodedata.normalize("NFKC", raw_header).strip().casefold()
    normalized = _HEADER_NORMALIZER.sub("_", normalized).strip("_")
    canonical = _HEADER_ALIASES.get(normalized, normalized)
    return canonical if canonical in _CANONICAL_HEADERS else None


def normalize_headers(
    raw_headers: Iterable[str],
    *,
    column_mapping: Mapping[str, str | None] | None = None,
) -> list[str | None]:
    """Normalize headers, apply explicit mappings, and reject ambiguous columns."""
    headers: list[str | None] = []
    for raw_header in raw_headers:
        inferred = infer_header_mapping(raw_header)
        canonical = (
            column_mapping[raw_header]
            if column_mapping is not None and raw_header in column_mapping
            else inferred
        )
        if canonical == "":
            canonical = None
        if canonical is not None and canonical not in _CANONICAL_HEADERS:
            raise ImportFileError(f"Unsupported CSV column: {raw_header!r}.")
        if canonical is None and (column_mapping is None or raw_header not in column_mapping):
            raise ImportFileError(f"Unsupported CSV column: {raw_header!r}.")
        if canonical is not None and canonical in headers:
            raise ImportFileError(
                f"CSV has multiple columns mapping to {canonical!r}."
            )
        headers.append(canonical)
    if not headers:
        raise ImportFileError("CSV must include a header row.")
    return headers


def _decode_csv_upload(filename: str, content: bytes) -> tuple[str, str]:
    safe_filename = sanitize_import_filename(filename)
    if not isinstance(content, bytes):
        raise ImportFileError("CSV content must be uploaded as bytes.")
    if len(content) > MAX_CSV_BYTES:
        raise ImportFileError(
            f"CSV file exceeds the {MAX_CSV_BYTES // (1024 * 1024)} MB limit."
        )
    if not content:
        raise ImportFileError("CSV file is empty.")
    try:
        text = content.decode("utf-8-sig", errors="strict")
    except UnicodeDecodeError as exc:
        raise ImportFileError("CSV must use UTF-8 encoding.") from exc
    return safe_filename, text
