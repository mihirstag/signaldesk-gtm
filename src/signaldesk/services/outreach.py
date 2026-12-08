"""Validated CSV import/export and manual outreach outcome tracking."""

from __future__ import annotations

import csv
import hashlib
import io
from pathlib import Path

from pydantic import ValidationError

from signaldesk.db.repositories.campaigns import (
    CampaignRepository,
    _event_fingerprint,
)
from signaldesk.domain.errors import (
    CampaignConflictError,
    CampaignProspectNotFoundError,
    EmailSuppressedError,
    OutreachImportConflictError,
    OutreachImportError,
)
from signaldesk.domain.outreach import (
    OutreachEventInput,
    OutreachImportCandidate,
    OutreachImportPreview,
    OutreachImportRow,
    OutreachImportRowResult,
    OutreachImportSummary,
)

_REQUIRED_HEADERS = ("campaign_id", "lead_id", "event_type", "occurred_at")
_OPTIONAL_HEADERS = ("email_draft_id", "note")
_OUTCOME_TYPES = {
    "email_sent",
    "reply_received",
    "positive_reply",
    "negative_reply",
    "bounce",
    "unsubscribe",
    "meeting_booked",
}
_MAX_FILE_BYTES = 5 * 1024 * 1024
_MAX_ROWS = 1000


class OutreachService:
    """Keep outreach manual while validating imports and limiting exported data."""

    def __init__(self, database_path: Path | str) -> None:
        self._repository = CampaignRepository(database_path)

    def export_approved_outreach(
        self,
        workspace_id: int,
        campaign_id: int,
    ) -> tuple[str, int]:
        campaign = self._repository.get_campaign(workspace_id, campaign_id)
        rows = self._repository.get_approved_outreach(workspace_id, campaign.id)
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow(
            (
                "campaign_name",
                "company_name",
                "campaign_id",
                "campaign_prospect_id",
                "lead_id",
                "email_draft_id",
                "subject_a",
                "subject_b",
                "body",
                "approved_at",
            )
        )
        for row in rows:
            writer.writerow(
                tuple(
                    _spreadsheet_safe_cell(value)
                    for value in (
                        row.campaign_name,
                        row.company_name,
                        row.campaign_id,
                        row.campaign_prospect_id,
                        row.lead_id,
                        row.email_draft_id,
                        row.subject_a,
                        row.subject_b,
                        row.body,
                        row.approved_at.isoformat(),
                    )
                )
            )
        self._repository.record_exports(workspace_id, campaign_id, rows)
        return output.getvalue(), len(rows)

    def preview_outcome_csv(
        self,
        workspace_id: int,
        filename: str,
        contents: bytes,
    ) -> OutreachImportPreview:
        safe_filename = Path(filename).name
        if not safe_filename or len(safe_filename) > 255 or safe_filename.startswith("."):
            raise OutreachImportError("Choose a CSV file with a valid filename.")
        if len(contents) > _MAX_FILE_BYTES:
            raise OutreachImportError("CSV files must be 5 MB or smaller.")
        try:
            text = contents.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise OutreachImportError("CSV files must use UTF-8 encoding.") from exc

        reader = csv.DictReader(io.StringIO(text, newline=""))
        headers = reader.fieldnames or []
        if len(headers) != len(set(headers)):
            raise OutreachImportError("CSV column names must be unique.")
        missing = set(_REQUIRED_HEADERS) - set(headers)
        extra = set(headers) - set((*_REQUIRED_HEADERS, *_OPTIONAL_HEADERS))
        if missing or extra:
            details = []
            if missing:
                details.append(f"missing columns: {', '.join(sorted(missing))}")
            if extra:
                details.append(f"unsupported columns: {', '.join(sorted(extra))}")
            raise OutreachImportError(
                "CSV headers are invalid (" + "; ".join(details) + ")."
            )

        results: list[OutreachImportRowResult] = []
        candidates: list[OutreachImportCandidate] = []
        seen_event_keys: set[tuple[object, ...]] = set()
        duplicate_count = 0
        rejected_count = 0
        data_rows = 0
        for row_number, raw in enumerate(reader, start=2):
            data_rows += 1
            if data_rows > _MAX_ROWS:
                raise OutreachImportError("CSV files may contain at most 1,000 data rows.")
            if None in raw:
                rejected_count += 1
                results.append(
                    OutreachImportRowResult(
                        row_number=row_number,
                        state="rejected",
                        campaign_id=None,
                        lead_id=None,
                        event_type=None,
                        errors=("The row has more values than the header.",),
                    )
                )
                continue
            try:
                parsed = OutreachImportRow(
                    row_number=row_number,
                    campaign_id=int(raw["campaign_id"]),
                    lead_id=int(raw["lead_id"]),
                    event_type=raw["event_type"],
                    occurred_at=raw["occurred_at"],
                    email_draft_id=(
                        int(raw["email_draft_id"])
                        if raw.get("email_draft_id", "").strip()
                        else None
                    ),
                    note=raw.get("note") or None,
                )
                if parsed.event_type not in _OUTCOME_TYPES:
                    raise ValueError(
                        "Only outcome events can be imported; preparation, approval, and export are recorded in the app."
                    )
                event = OutreachEventInput(
                    event_type=parsed.event_type,
                    occurred_at=parsed.occurred_at,
                    note=parsed.note,
                    email_draft_id=parsed.email_draft_id,
                )
            except (TypeError, ValueError, ValidationError) as exc:
                rejected_count += 1
                results.append(
                    OutreachImportRowResult(
                        row_number=row_number,
                        state="rejected",
                        campaign_id=_optional_int(raw.get("campaign_id")),
                        lead_id=_optional_int(raw.get("lead_id")),
                        event_type=raw.get("event_type") or None,
                        errors=_validation_errors(exc),
                    )
                )
                continue

            duplicate_key = (
                workspace_id,
                parsed.campaign_id,
                parsed.lead_id,
                parsed.event_type,
                parsed.email_draft_id,
                event.occurred_at.isoformat(timespec="seconds"),
                event.note.casefold() if event.note else None,
            )
            if duplicate_key in seen_event_keys:
                duplicate_count += 1
                results.append(
                    OutreachImportRowResult(
                        row_number=row_number,
                        state="duplicate",
                        campaign_id=parsed.campaign_id,
                        lead_id=parsed.lead_id,
                        event_type=parsed.event_type,
                    )
                )
                continue
            seen_event_keys.add(duplicate_key)
            try:
                prospect_id, is_duplicate = self._repository.validate_import_candidate(
                    workspace_id,
                    parsed.campaign_id,
                    parsed.lead_id,
                    event,
                )
            except (
                CampaignProspectNotFoundError,
                CampaignConflictError,
                EmailSuppressedError,
            ) as exc:
                rejected_count += 1
                results.append(
                    OutreachImportRowResult(
                        row_number=row_number,
                        state="rejected",
                        campaign_id=parsed.campaign_id,
                        lead_id=parsed.lead_id,
                        event_type=parsed.event_type,
                        errors=(str(exc),),
                    )
                )
                continue
            if is_duplicate:
                duplicate_count += 1
                results.append(
                    OutreachImportRowResult(
                        row_number=row_number,
                        state="duplicate",
                        campaign_id=parsed.campaign_id,
                        lead_id=parsed.lead_id,
                        event_type=parsed.event_type,
                    )
                )
                continue
            fingerprint = _event_fingerprint(
                workspace_id,
                parsed.campaign_id,
                prospect_id,
                parsed.event_type,
                event.occurred_at.isoformat(timespec="seconds"),
                parsed.email_draft_id,
                event.note,
            )
            candidates.append(
                OutreachImportCandidate(
                    campaign_prospect_id=prospect_id,
                    row=parsed,
                    event_fingerprint=fingerprint,
                )
            )
            results.append(
                OutreachImportRowResult(
                    row_number=row_number,
                    state="ready",
                    campaign_id=parsed.campaign_id,
                    lead_id=parsed.lead_id,
                    event_type=parsed.event_type,
                )
            )

        total_rows = data_rows
        if total_rows != len(results):
            raise OutreachImportError("The CSV could not be fully previewed.")
        return OutreachImportPreview(
            workspace_id=workspace_id,
            filename=safe_filename,
            fingerprint=hashlib.sha256(contents).hexdigest(),
            total_rows=total_rows,
            valid_rows=len(candidates) + duplicate_count,
            duplicate_rows=duplicate_count,
            rejected_rows=rejected_count,
            candidates=tuple(candidates),
            row_results=tuple(results),
        )

    def commit_outcome_csv(
        self,
        workspace_id: int,
        preview: OutreachImportPreview,
    ) -> OutreachImportSummary:
        if preview.workspace_id != workspace_id:
            raise OutreachImportConflictError(
                "This preview belongs to another workspace; validate the CSV again."
            )
        return self._repository.commit_import(preview)


def _validation_errors(exc: Exception) -> tuple[str, ...]:
    if isinstance(exc, ValidationError):
        return tuple(
            f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}"
            for error in exc.errors()
        )
    return (str(exc),)


def _optional_int(value: str | None) -> int | None:
    try:
        return int(value) if value else None
    except ValueError:
        return None


def _spreadsheet_safe_cell(value: object) -> object:
    if not isinstance(value, str):
        return value
    if value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value
