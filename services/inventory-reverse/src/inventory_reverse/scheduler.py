from __future__ import annotations

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger

from inventory_reverse.collector import AlreadyRunningError, InventoryCollector
from inventory_reverse.repository import DatabaseRepository


class CollectorScheduler:
    def __init__(self, repository: DatabaseRepository, collector: InventoryCollector) -> None:
        self.repository = repository
        self.collector = collector
        self.scheduler = BackgroundScheduler(timezone="Asia/Shanghai")
        self.job_id = "inventory-collect"

    def start(self) -> None:
        if not self.scheduler.running:
            self.scheduler.start()
        self.reload()

    def reload(self) -> None:
        if self.scheduler.get_job(self.job_id):
            self.scheduler.remove_job(self.job_id)
        if not self.repository.is_configured():
            return

        settings = self.repository.get_settings()
        interval_minutes = int(settings.get("interval_minutes") or 60)
        self.scheduler.add_job(
            self._collect_safely,
            trigger=IntervalTrigger(minutes=interval_minutes),
            id=self.job_id,
            max_instances=1,
            coalesce=True,
            replace_existing=True,
        )

    def shutdown(self) -> None:
        if self.scheduler.running:
            self.scheduler.shutdown(wait=False)

    def is_running(self) -> bool:
        return self.scheduler.running and self.scheduler.get_job(self.job_id) is not None

    def next_run_at(self) -> str | None:
        job = self.scheduler.get_job(self.job_id)
        if not job or not job.next_run_time:
            return None
        return job.next_run_time.isoformat()

    def _collect_safely(self) -> None:
        try:
            self.collector.collect_from_settings(trigger_source="schedule")
        except AlreadyRunningError:
            return
