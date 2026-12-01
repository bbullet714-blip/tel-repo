"""Engine adapters. Each metric.yaml names its engine in query.engine; adding a backend
(SCOPE/ADLA, Kusto, ...) = one adapter + register_engine(). Tools never change.

Contract:
  submit(job_key, metric, snapshot_date, group_by) -> None
      Must be IDEMPOTENT on job_key: submitting the same key twice must not start a
      second job (ADLA does this natively: PUT /jobs/{id} with an existing id finds it).
  status(job_key, metric) -> EngineResult
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from ..registry import MetricDef


@dataclass
class EngineResult:
    status: str  # running | succeeded | failed | unknown
    rows: list[dict] = field(default_factory=list)  # each row: <dimension>, devices, value
    error: str | None = None


class Engine(Protocol):
    def submit(self, job_key: str, metric: MetricDef, snapshot_date: str, group_by: list[str]) -> None: ...
    def status(self, job_key: str, metric: MetricDef) -> EngineResult: ...


_ENGINES: dict[str, Engine] = {}


def register_engine(kind: str, adapter: Engine) -> None:
    _ENGINES[kind] = adapter


def get_engine(kind: str) -> Engine:
    if kind not in _ENGINES:
        raise KeyError(f"No engine registered for '{kind}'. Registered: {sorted(_ENGINES)}")
    return _ENGINES[kind]


def registered_engines() -> list[str]:
    return sorted(_ENGINES)


from . import mock, scope_adla  # noqa: E402,F401  (self-register)
