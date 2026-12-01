"""SCOPE via Azure Data Lake Analytics — NOT WIRED YET.

To implement, reuse the existing agent code (don't copy it):
  submit : fill() the metric's query.script (metric.script_text()) with its @@params@@,
           PUT https://<account>.azuredatalakeanalytics.net/jobs/{job_key} (job_key is a GUID,
           so resubmitting finds the existing job = idempotent), type "Scope".
  status : GET the job; on success read the TSV via WebHDFS, parse, DELETE the output file
           only AFTER parsing succeeded; map columns -> {<dim>, devices, value} using
           metric.query.size_column / measure_column.
Identity: locally the user's az CLI token; hosted needs OBO or a service identity (TBD).
"""

from __future__ import annotations

from ..registry import MetricDef
from . import EngineResult, register_engine


class ScopeAdlaEngine:
    def submit(self, job_key: str, metric: MetricDef, snapshot_date: str, group_by: list[str]) -> None:
        raise NotImplementedError("scope-adla engine not wired yet")

    def status(self, job_key: str, metric: MetricDef) -> EngineResult:
        raise NotImplementedError("scope-adla engine not wired yet")


register_engine("scope-adla", ScopeAdlaEngine())
