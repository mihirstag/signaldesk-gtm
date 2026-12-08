"""Use cases for editable ICP configurations and explainable lead scoring."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Mapping, Sequence

from signaldesk.db.repositories.scoring import ScoringRepository
from signaldesk.domain.models import Workspace
from signaldesk.domain.scoring import (
    EvidenceConfidenceAssessment,
    ICPConfiguration,
    ICPConfigurationInput,
    ICPRuleInput,
    LeadScoreSnapshot,
    LeadScoringContext,
    ScoringReport,
    calculate_evidence_confidence,
    calculate_fit,
)

DEFAULT_ICP_CONFIGURATIONS: Mapping[str, ICPConfigurationInput] = {
    "general-machines": ICPConfigurationInput(
        name="General Machines — StoreScore ICP",
        qualification_threshold=70,
        rules=(
            ICPRuleInput(
                criterion="business_segment",
                label="Business segment",
                operator="contains_any",
                match_value=(
                    "online store|online stores|e-commerce business|"
                    "ecommerce business|e-commerce|ecommerce|"
                    "shopping agent|shopping agents|"
                    "commerce AI|commerce AI team"
                ),
                weight=45,
                is_enabled=True,
                sort_order=0,
            ),
            ICPRuleInput(
                criterion="business_activity",
                label="Business activity",
                operator="contains_any",
                match_value=(
                    "online purchasing|e-commerce|ecommerce|shopping agent|"
                    "commerce AI"
                ),
                weight=35,
                is_enabled=True,
                sort_order=1,
            ),
            ICPRuleInput(
                criterion="decision_maker_relevance",
                label="Decision-maker relevance",
                operator="contains_any",
                match_value=(
                    "store owner|shopping agent|commerce AI|"
                    "commerce decision-maker"
                ),
                weight=20,
                is_enabled=True,
                sort_order=2,
            ),
        ),
    ),
    "silicon-bricks": ICPConfigurationInput(
        name="Silicon Bricks ICP",
        qualification_threshold=70,
        rules=(
            ICPRuleInput(
                criterion="business_segment",
                label="Business segment",
                operator="contains_any",
                match_value=(
                    "property developer|property developers|mall operator|"
                    "mall operators|contractor|contractors"
                ),
                weight=40,
                is_enabled=True,
                sort_order=0,
            ),
            ICPRuleInput(
                criterion="geography_fit",
                label="Geography fit",
                operator="contains_any",
                match_value="India|Thailand",
                weight=25,
                is_enabled=True,
                sort_order=1,
            ),
            ICPRuleInput(
                criterion="project_activity",
                label="Project/activity signal",
                operator="contains_any",
                match_value=(
                    "property project|mall|construction project|construction|"
                    "building drawings|3D model|3D render"
                ),
                weight=25,
                is_enabled=True,
                sort_order=2,
            ),
            ICPRuleInput(
                criterion="decision_maker_relevance",
                label="Decision-maker relevance",
                operator="contains_any",
                match_value=(
                    "property development|mall operations|contracting|"
                    "project decision"
                ),
                weight=10,
                is_enabled=True,
                sort_order=3,
            ),
        ),
    ),
}


class ScoringService:
    """Create immutable fit and evidence snapshots from workspace-owned inputs."""

    def __init__(self, database_path: Path | str) -> None:
        self._repository = ScoringRepository(database_path)

    def ensure_initial_configurations(
        self,
        workspaces: Sequence[Workspace],
    ) -> tuple[ICPConfiguration, ...]:
        """Seed editable defaults once without replacing existing workspace rules."""
        configurations: list[ICPConfiguration] = []
        for workspace in workspaces:
            defaults = DEFAULT_ICP_CONFIGURATIONS.get(workspace.slug)
            if defaults is not None:
                configurations.append(
                    self._repository.ensure_initial_configuration(
                        workspace.id,
                        defaults,
                    )
                )
        return tuple(configurations)

    def get_configuration(self, workspace_id: int) -> ICPConfiguration:
        return self._repository.get_active_configuration(workspace_id)

    def save_configuration(
        self,
        workspace_id: int,
        configuration: ICPConfigurationInput,
    ) -> ICPConfiguration:
        return self._repository.save_configuration(workspace_id, configuration)

    def get_scoring_report(
        self,
        workspace_id: int,
        lead_id: int,
        *,
        now: datetime | None = None,
    ) -> ScoringReport:
        assessed_at = _as_utc(now or datetime.now(timezone.utc))
        configuration = self._repository.get_active_configuration(workspace_id)
        context = self._repository.get_scoring_context(workspace_id, lead_id)

        fit_fingerprint = _fit_fingerprint(configuration, context, assessed_at)
        fit_snapshot = self._repository.get_latest_score(workspace_id, lead_id)
        if (
            fit_snapshot is None
            or fit_snapshot.rule_set_id != configuration.rule_set.id
            or fit_snapshot.input_fingerprint != fit_fingerprint
        ):
            calculation = calculate_fit(
                configuration.rules,
                context,
                configuration.rule_set.qualification_threshold,
                now=assessed_at,
            )
            fit_snapshot = self._repository.create_score_snapshot(
                workspace_id,
                lead_id,
                configuration,
                fit_score=calculation.fit_score,
                evaluated_weight=calculation.evaluated_weight,
                input_fingerprint=fit_fingerprint,
                details=calculation.details,
            )

        evidence_fingerprint = _evidence_fingerprint(context, assessed_at)
        evidence_snapshot = self._repository.get_latest_evidence_assessment(
            workspace_id,
            lead_id,
        )
        if (
            evidence_snapshot is None
            or evidence_snapshot.input_fingerprint != evidence_fingerprint
        ):
            confidence, summary, details = calculate_evidence_confidence(
                context,
                now=assessed_at,
            )
            evidence_snapshot = self._repository.create_evidence_assessment(
                workspace_id,
                lead_id,
                confidence_score=confidence,
                summary=summary,
                input_fingerprint=evidence_fingerprint,
                details=details,
            )

        return ScoringReport(fit=fit_snapshot, evidence=evidence_snapshot)

    def get_latest_score(
        self,
        workspace_id: int,
        lead_id: int,
    ) -> LeadScoreSnapshot | None:
        return self._repository.get_latest_score(workspace_id, lead_id)

    def get_latest_evidence_assessment(
        self,
        workspace_id: int,
        lead_id: int,
    ) -> EvidenceConfidenceAssessment | None:
        return self._repository.get_latest_evidence_assessment(
            workspace_id,
            lead_id,
        )


def _fit_fingerprint(
    configuration: ICPConfiguration,
    context: LeadScoringContext,
    now: datetime,
) -> str:
    stale_finding_ids = [
        finding.id
        for finding in context.findings
        if (now - _as_utc(finding.retrieved_at)).days > 180
    ]
    return _fingerprint(
        {
            "configuration": configuration.model_dump(mode="json"),
            "context": context.model_dump(mode="json"),
            "stale_research_finding_ids": stale_finding_ids,
        }
    )


def _evidence_fingerprint(context: LeadScoringContext, now: datetime) -> str:
    newest = max(
        (finding.retrieved_at for finding in context.findings),
        default=None,
    )
    freshness_points: int | None = None
    outdated_summary = False
    if newest is not None:
        age_days = max(0, (now - _as_utc(newest)).days)
        freshness_points = (
            30 if age_days <= 30 else 20 if age_days <= 90 else 10 if age_days <= 180 else 0
        )
        outdated_summary = age_days > 90
    return _fingerprint(
        {
            "context": context.model_dump(mode="json"),
            "method_version": "1",
            "freshness_points": freshness_points,
            "outdated_summary": outdated_summary,
        }
    )


def _fingerprint(value: object) -> str:
    serialized = json.dumps(
        value,
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
        default=_json_default,
    )
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _json_default(value: object) -> str:
    if isinstance(value, datetime):
        return _as_utc(value).isoformat()
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable.")


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)
