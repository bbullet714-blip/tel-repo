"""Fake numbers + fake async job. NOT real data. Jobs 'finish' after MOCK_JOB_SECONDS."""

from __future__ import annotations

import os
import random
import time

from ..registry import MetricDef
from . import EngineResult, register_engine

GROUPS = {
    "os_version": ["Windows 10 22H2 GA", "Windows 10+ 23H2 GA", "Windows 10+ 24H2 GA",
                   "Windows 10+ 25H2 GA", "Windows 10+ 24H2 Insider"],
    "os_release": ["22H2", "23H2", "24H2", "25H2"],
    "form_factor_family": ["PC", "Tablet"],
    "segment": ["Individual", "Organization"],
}


class MockEngine:
    def __init__(self) -> None:
        self.jobs: dict[str, tuple[float, str, list[str]]] = {}
        self.submissions = 0  # for tests: proves idempotency

    def submit(self, job_key: str, metric: MetricDef, snapshot_date: str, group_by: list[str]) -> None:
        if job_key in self.jobs:
            return  # idempotent: same key -> same job
        self.submissions += 1
        self.jobs[job_key] = (time.time(), snapshot_date, group_by)

    def status(self, job_key: str, metric: MetricDef) -> EngineResult:
        if job_key not in self.jobs:
            return EngineResult("unknown", error="Unknown job")
        started, d, group_by = self.jobs[job_key]
        if time.time() - started < float(os.environ.get("MOCK_JOB_SECONDS", "3")):
            return EngineResult("running")
        rng = random.Random(f"{metric.id}|{d}")
        dim = group_by[0]
        rows = []
        for value in GROUPS.get(dim, ["(all)"]):
            devices = rng.randint(10, 900) if "Insider" in value else rng.randint(1_000_000, 90_000_000)
            rows.append({dim: value, "devices": devices, "value": int(devices * rng.uniform(0.9, 0.99))})
        return EngineResult("succeeded", rows=rows)


register_engine("mock", MockEngine())
