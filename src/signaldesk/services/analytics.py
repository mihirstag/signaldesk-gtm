"""Analytics use cases over persisted leads, drafts, and outreach events."""

from pathlib import Path

from signaldesk.db.repositories.analytics import AnalyticsRepository
from signaldesk.domain.analytics import AnalyticsFilters, AnalyticsMetrics


class AnalyticsService:
    """Return read-only metrics for one explicitly selected workspace scope."""

    def __init__(self, database_path: Path | str) -> None:
        self._repository = AnalyticsRepository(database_path)

    def get_metrics(self, filters: AnalyticsFilters) -> AnalyticsMetrics:
        return self._repository.get_metrics(filters)
