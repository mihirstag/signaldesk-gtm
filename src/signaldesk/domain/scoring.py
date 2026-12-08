"""Typed ICP configuration, score snapshots, and evidence assessments."""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timezone
from math import floor
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Criterion = Literal[
    "business_segment",
    "geography_fit",
    "business_activity",
    "project_activity",
    "decision_maker_relevance",
]
MatchOperator = Literal["contains_any", "contains_all", "equals"]
EvaluationStatus = Literal["match", "non_match", "unknown"]
QualificationStatus = Literal["qualified", "not_qualified", "not_scored"]
AssessmentComponent = Literal[
    "research_coverage",
    "source_attribution",
    "freshness",
]


class _ScoringModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ICPRuleInput(_ScoringModel):
    criterion: Criterion
    label: str = Field(min_length=1, max_length=160)
    operator: MatchOperator
    match_value: str = Field(min_length=1, max_length=1000)
    weight: int = Field(ge=0, le=1000)
    is_enabled: bool = True
    sort_order: int = Field(ge=0, le=10000)

    @field_validator("label", "match_value")
    @classmethod
    def normalize_text(cls, value: str) -> str:
        normalized = " ".join(value.split())
        if not normalized:
            raise ValueError("This value must not be blank.")
        return normalized

    @model_validator(mode="after")
    def validate_match_terms(self) -> ICPRuleInput:
        terms = tuple(term.strip() for term in self.match_value.split("|"))
        if any(not term for term in terms):
            raise ValueError("Separate non-empty match terms with '|'.")
        if self.operator == "equals" and len(terms) != 1:
            raise ValueError("The equals operator accepts exactly one match term.")
        return self


class ICPConfigurationInput(_ScoringModel):
    name: str = Field(min_length=1, max_length=160)
    qualification_threshold: int = Field(ge=0, le=100)
    rules: tuple[ICPRuleInput, ...] = Field(max_length=50)

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        normalized = " ".join(value.split())
        if not normalized:
            raise ValueError("Configuration name must not be blank.")
        return normalized

    @model_validator(mode="after")
    def validate_rule_labels(self) -> ICPConfigurationInput:
        labels = [rule.label.casefold() for rule in self.rules]
        if len(labels) != len(set(labels)):
            raise ValueError("Rule labels must be unique within a configuration.")
        return self


class ICPRule(_ScoringModel):
    id: int
    rule_set_id: int
    criterion: Criterion
    label: str
    operator: MatchOperator
    match_value: str
    weight: int
    is_enabled: bool
    sort_order: int


class ICPRuleSet(_ScoringModel):
    id: int
    workspace_id: int
    name: str
    version: int
    is_active: bool
    qualification_threshold: int
    created_at: datetime
    updated_at: datetime


class ICPConfiguration(_ScoringModel):
    rule_set: ICPRuleSet
    rules: tuple[ICPRule, ...]


class ResearchEvidence(_ScoringModel):
    id: int
    research_run_id: int
    claim: str
    category: str
    supporting_excerpt: str
    source_url: str
    retrieved_at: datetime


class LeadScoringContext(_ScoringModel):
    lead_id: int
    workspace_id: int
    company_id: int
    contact_id: int | None
    company_name: str
    company_website_url: str | None
    company_industry: str | None
    company_country: str | None
    company_city: str | None
    company_description: str | None
    company_updated_at: datetime
    lead_updated_at: datetime
    contact_job_title: str | None
    contact_department: str | None
    contact_updated_at: datetime | None
    latest_research_status: str | None
    latest_research_at: datetime | None
    latest_research_error: str | None
    successful_research_status: str | None
    successful_research_at: datetime | None
    successful_research_pages: int
    findings: tuple[ResearchEvidence, ...]


class LeadScoreDetail(_ScoringModel):
    id: int | None = None
    criterion: Criterion
    rule_label: str
    evaluation_status: EvaluationStatus
    weight: int
    fit_points_awarded: float | None
    observed_value: str
    rationale: str
    research_finding_id: int | None = None
    source_url: str | None = None
    supporting_excerpt: str | None = None
    retrieved_at: datetime | None = None


class LeadScoreSnapshot(_ScoringModel):
    id: int
    lead_id: int
    rule_set_id: int
    rule_set_version: int
    qualification_threshold: int
    input_fingerprint: str
    fit_score: int | None
    evaluated_weight: int
    total_weight: int
    coverage_percent: float
    qualification_status: QualificationStatus
    scored_at: datetime
    details: tuple[LeadScoreDetail, ...]


class EvidenceAssessmentDetail(_ScoringModel):
    id: int | None = None
    component: AssessmentComponent
    points_awarded: int
    points_possible: int
    rationale: str
    research_finding_id: int | None = None
    source_url: str | None = None
    supporting_excerpt: str | None = None
    retrieved_at: datetime | None = None


class EvidenceConfidenceAssessment(_ScoringModel):
    id: int
    lead_id: int
    confidence_score: int = Field(ge=0, le=100)
    method_version: str
    assessed_at: datetime
    summary: str
    input_fingerprint: str
    details: tuple[EvidenceAssessmentDetail, ...]


class ScoringReport(_ScoringModel):
    fit: LeadScoreSnapshot
    evidence: EvidenceConfidenceAssessment


class FitCalculation(_ScoringModel):
    fit_score: int | None
    evaluated_weight: int
    total_weight: int
    coverage_percent: float
    qualification_status: QualificationStatus
    details: tuple[LeadScoreDetail, ...]


_RESEARCH_CATEGORIES: dict[Criterion, frozenset[str]] = {
    "business_segment": frozenset(
        {
            "business_activity",
            "company_description",
            "page_title",
            "product_service",
        }
    ),
    "geography_fit": frozenset({"geographic_information"}),
    "business_activity": frozenset(
        {"business_activity", "company_description", "product_service"}
    ),
    "project_activity": frozenset(
        {
            "business_activity",
            "company_description",
            "project_property",
            "product_service",
        }
    ),
    "decision_maker_relevance": frozenset(),
}
_FIT_EVIDENCE_MAX_AGE_DAYS = 180


def calculate_fit(
    rules: tuple[ICPRule, ...],
    context: LeadScoringContext,
    qualification_threshold: int,
    *,
    now: datetime | None = None,
) -> FitCalculation:
    """Calculate a normalized fit score from explicit, current prospect signals."""
    assessed_at = _as_utc(now or datetime.now(timezone.utc))
    enabled_rules = tuple(
        sorted(
            (rule for rule in rules if rule.is_enabled),
            key=lambda rule: (rule.sort_order, rule.id),
        )
    )
    evaluated_details: list[LeadScoreDetail] = []
    evaluated_weight = 0
    matched_weight = 0
    total_weight = sum(rule.weight for rule in enabled_rules)

    for rule in enabled_rules:
        signals, stale_findings = _signals_for_rule(rule.criterion, context, assessed_at)
        matching = tuple(
            signal
            for signal in signals
            if _matches(rule.operator, rule.match_value, signal[0])
        )
        if matching:
            signal_text, source_label, finding = _prefer_research_signal(matching)
            status: EvaluationStatus = "match"
            observed = signal_text
            rationale = (
                f"Explicit {source_label.lower()} contains a configured match signal."
            )
            finding_id = finding.id if finding is not None else None
            source_url = finding.source_url if finding is not None else None
            excerpt = finding.supporting_excerpt if finding is not None else None
            retrieved_at = finding.retrieved_at if finding is not None else None
        else:
            authoritative = tuple(signal for signal in signals if signal[1])
            if authoritative:
                signal_text, _, source_label, finding = authoritative[0]
                status = "non_match"
                observed = signal_text
                rationale = (
                    f"The explicit {source_label.lower()} does not match the "
                    "configured signal; no supporting match was observed."
                )
                finding_id = finding.id if finding is not None else None
                source_url = finding.source_url if finding is not None else None
                excerpt = finding.supporting_excerpt if finding is not None else None
                retrieved_at = finding.retrieved_at if finding is not None else None
            else:
                status = "unknown"
                observed_values = tuple(signal[0] for signal in signals)
                observed = "; ".join(dict.fromkeys(observed_values))[:2000]
                if stale_findings and not signals:
                    rationale = (
                        "Only research evidence older than 180 days was available; "
                        "it is excluded from ICP fit as outdated."
                    )
                    observed = "Unknown — available research evidence is outdated."
                    stale = max(
                        stale_findings,
                        key=lambda finding: finding.retrieved_at,
                    )
                    finding_id = stale.id
                    source_url = stale.source_url
                    excerpt = stale.supporting_excerpt
                    retrieved_at = stale.retrieved_at
                elif signals:
                    rationale = (
                        "Available descriptive text did not establish either a "
                        "supported match or an explicit non-match."
                    )
                    finding_id = None
                    source_url = None
                    excerpt = None
                    retrieved_at = None
                else:
                    rationale = (
                        "No explicit information was available to evaluate this rule."
                    )
                    finding_id = None
                    source_url = None
                    excerpt = None
                    retrieved_at = None
                if not observed:
                    observed = "Unknown — no observed data."

        if status != "unknown":
            evaluated_weight += rule.weight
            if status == "match":
                matched_weight += rule.weight
        evaluated_details.append(
            LeadScoreDetail(
                criterion=rule.criterion,
                rule_label=rule.label,
                evaluation_status=status,
                weight=rule.weight,
                fit_points_awarded=(
                    rule.weight * 100 / evaluated_weight
                    if status == "match" and evaluated_weight > 0
                    else 0.0
                    if status in {"match", "non_match"}
                    else None
                ),
                observed_value=observed,
                rationale=rationale,
                research_finding_id=finding_id,
                source_url=source_url,
                supporting_excerpt=excerpt,
                retrieved_at=retrieved_at,
            )
        )

    if evaluated_weight == 0:
        fit_score = None
        qualification_status: QualificationStatus = "not_scored"
    else:
        fit_score = floor(matched_weight * 100 / evaluated_weight + 0.5)
        qualification_status = (
            "qualified"
            if fit_score >= qualification_threshold
            else "not_qualified"
        )

    details = _normalize_fit_points(tuple(evaluated_details), evaluated_weight)
    return FitCalculation(
        fit_score=fit_score,
        evaluated_weight=evaluated_weight,
        total_weight=total_weight,
        coverage_percent=(
            round(evaluated_weight * 100 / total_weight, 1)
            if total_weight > 0
            else 0.0
        ),
        qualification_status=qualification_status,
        details=details,
    )


def calculate_evidence_confidence(
    context: LeadScoringContext,
    *,
    now: datetime | None = None,
) -> tuple[int, str, tuple[EvidenceAssessmentDetail, ...]]:
    """Score only research coverage, source attribution, and evidence freshness."""
    assessed_at = _as_utc(now or datetime.now(timezone.utc))
    findings = context.findings
    source_urls = {
        finding.source_url.strip()
        for finding in findings
        if finding.source_url.strip()
    }
    coverage_points = min(40, len(source_urls) * 10)
    if source_urls:
        coverage_rationale = (
            f"{len(source_urls)} page(s) contain source-backed findings; "
            "four pages yield the maximum 40 coverage points."
        )
    else:
        coverage_rationale = (
            "No source-backed page findings are available; research coverage is 0/40."
        )

    valid_attributions = tuple(
        finding
        for finding in findings
        if finding.source_url.strip() and finding.supporting_excerpt.strip()
    )
    attribution_points = (
        floor(len(valid_attributions) * 30 / len(findings) + 0.5)
        if findings
        else 0
    )
    attribution_anchor = (
        max(valid_attributions, key=lambda finding: finding.retrieved_at)
        if valid_attributions
        else None
    )
    attribution_rationale = (
        f"{len(valid_attributions)} of {len(findings)} extracted finding(s) have "
        "both a source URL and supporting excerpt."
        if findings
        else "There are no extracted findings to attribute; source attribution is 0/30."
    )

    latest = max(findings, key=lambda finding: finding.retrieved_at) if findings else None
    if latest is None:
        freshness_points = 0
        freshness_rationale = "No source-backed findings are available to assess for freshness."
    else:
        age_days = max(0, (assessed_at - _as_utc(latest.retrieved_at)).days)
        if age_days <= 30:
            freshness_points = 30
        elif age_days <= 90:
            freshness_points = 20
        elif age_days <= 180:
            freshness_points = 10
        else:
            freshness_points = 0
        freshness_rationale = (
            f"The newest source-backed finding is {age_days} day(s) old; freshness "
            "tiers are 30 points through 30 days, 20 through 90, 10 through 180, "
            "and 0 after 180 days."
        )

    score = coverage_points + attribution_points + freshness_points
    summary_parts: list[str] = []
    if not findings:
        summary_parts.append(
            "No source-backed research is available; evidence confidence is 0. "
            "This measure does not affect ICP fit."
        )
    else:
        if len(findings) < 2 or len(source_urls) < 2:
            summary_parts.append(
                f"Evidence coverage is limited to {len(findings)} finding(s) across "
                f"{len(source_urls)} source page(s)."
            )
        if latest is not None:
            age_days = max(0, (assessed_at - _as_utc(latest.retrieved_at)).days)
            if age_days > 90:
                summary_parts.append(
                    f"Evidence is outdated: the newest source-backed finding is "
                    f"{age_days} days old."
                )
        if (
            context.latest_research_status == "failed"
            and context.successful_research_at is not None
        ):
            summary_parts.append(
                "The latest research run failed; evidence reflects the most recent "
                "successful research run."
            )
        if not summary_parts:
            summary_parts.append(
                "Source-backed research is available; this confidence score is a "
                "coverage, attribution, and freshness indicator, not a probability."
            )

    latest_id = latest.id if latest is not None else None
    details = (
        EvidenceAssessmentDetail(
            component="research_coverage",
            points_awarded=coverage_points,
            points_possible=40,
            rationale=coverage_rationale,
            research_finding_id=latest_id,
            source_url=latest.source_url if latest is not None else None,
            supporting_excerpt=latest.supporting_excerpt if latest is not None else None,
            retrieved_at=latest.retrieved_at if latest is not None else None,
        ),
        EvidenceAssessmentDetail(
            component="source_attribution",
            points_awarded=attribution_points,
            points_possible=30,
            rationale=attribution_rationale,
            research_finding_id=(
                attribution_anchor.id if attribution_anchor is not None else None
            ),
            source_url=(
                attribution_anchor.source_url if attribution_anchor is not None else None
            ),
            supporting_excerpt=(
                attribution_anchor.supporting_excerpt
                if attribution_anchor is not None
                else None
            ),
            retrieved_at=(
                attribution_anchor.retrieved_at
                if attribution_anchor is not None
                else None
            ),
        ),
        EvidenceAssessmentDetail(
            component="freshness",
            points_awarded=freshness_points,
            points_possible=30,
            rationale=freshness_rationale,
            research_finding_id=latest_id,
            source_url=latest.source_url if latest is not None else None,
            supporting_excerpt=latest.supporting_excerpt if latest is not None else None,
            retrieved_at=latest.retrieved_at if latest is not None else None,
        ),
    )
    return score, " ".join(summary_parts), details


def _signals_for_rule(
    criterion: Criterion,
    context: LeadScoringContext,
    now: datetime,
) -> tuple[
    tuple[tuple[str, bool, str, ResearchEvidence | None], ...],
    tuple[ResearchEvidence, ...],
]:
    signals: list[tuple[str, bool, str, ResearchEvidence | None]] = []
    if criterion == "business_segment" and context.company_industry:
        signals.append(
            (context.company_industry.strip(), True, "Company industry", None)
        )
    if criterion == "geography_fit" and context.company_country:
        signals.append(
            (context.company_country.strip(), True, "Company country", None)
        )
    if criterion == "geography_fit" and context.company_city:
        signals.append(
            (context.company_city.strip(), False, "Company city", None)
        )
    if criterion in {"business_segment", "business_activity", "project_activity"}:
        if context.company_description:
            signals.append(
                (
                    context.company_description.strip(),
                    False,
                    "Company description",
                    None,
                )
            )
    if criterion == "decision_maker_relevance":
        if context.contact_job_title:
            signals.append(
                (
                    context.contact_job_title.strip(),
                    False,
                    "Contact job title",
                    None,
                )
            )
        if context.contact_department:
            signals.append(
                (
                    context.contact_department.strip(),
                    False,
                    "Contact department",
                    None,
                )
            )

    eligible_categories = _RESEARCH_CATEGORIES[criterion]
    stale_findings: list[ResearchEvidence] = []
    for finding in context.findings:
        if finding.category not in eligible_categories:
            continue
        age_days = max(0, (now - _as_utc(finding.retrieved_at)).days)
        if age_days > _FIT_EVIDENCE_MAX_AGE_DAYS:
            stale_findings.append(finding)
            continue
        signals.append(
            (
                finding.supporting_excerpt,
                False,
                "Source-backed research finding",
                finding,
            )
        )
    return tuple(signals), tuple(stale_findings)


def _matches(operator: MatchOperator, match_value: str, observed: str) -> bool:
    terms = tuple(_normalize_match_term(term) for term in match_value.split("|"))
    normalized_observed = _normalize_match_term(observed)
    if not normalized_observed:
        return False
    if operator == "equals":
        return normalized_observed == terms[0]
    padded_observed = f" {normalized_observed} "
    found = tuple(f" {term} " in padded_observed for term in terms)
    return any(found) if operator == "contains_any" else all(found)


def _normalize_match_term(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", normalized).split())


def _prefer_research_signal(
    signals: tuple[tuple[str, bool, str, ResearchEvidence | None], ...],
) -> tuple[str, str, ResearchEvidence | None]:
    selected = min(
        signals,
        key=lambda signal: (
            signal[3] is None,
            -signal[3].retrieved_at.timestamp() if signal[3] is not None else 0,
        ),
    )
    return selected[0], selected[2], selected[3]


def _normalize_fit_points(
    details: tuple[LeadScoreDetail, ...],
    evaluated_weight: int,
) -> tuple[LeadScoreDetail, ...]:
    if evaluated_weight <= 0:
        return details
    return tuple(
        detail.model_copy(
            update={
                "fit_points_awarded": (
                    detail.weight * 100 / evaluated_weight
                    if detail.evaluation_status == "match"
                    else 0.0
                    if detail.evaluation_status == "non_match"
                    else None
                )
            }
        )
        for detail in details
    )


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)
