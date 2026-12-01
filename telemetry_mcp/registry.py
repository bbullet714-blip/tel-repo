"""Metric registry: loads metrics/<id>/metric.yaml. This is the semantic layer — the generic
tools read it to learn what metrics exist, what they mean, and how to query them.
Later it can also be backed by the attribute graph (graph.json)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel


class Window(BaseModel):
    kind: Literal["rolling", "single_day"]
    days: int
    explain: str


class QuerySpec(BaseModel):
    engine: str
    script: str | None = None
    measure_column: str
    size_column: str


class MetricDef(BaseModel):
    id: str
    display_name: str
    status: Literal["confirmed", "draft"]
    definition: str
    synonyms: list[str] = []
    window: Window
    data_lag_days: int
    reprocess_window_days: int
    allowed_breakdowns: list[str]
    default_group_by: str
    caveats: list[str] = []
    query: QuerySpec
    expose_as_tool: bool = False
    folder: Path | None = None

    def script_text(self) -> str | None:
        return (self.folder / self.query.script).read_text() if self.query.script and self.folder else None


def load_registry(path: str | Path | None = None) -> dict[str, MetricDef]:
    root = Path(path or os.environ.get("METRICS_DIR", Path(__file__).parent / "metrics"))
    metrics: dict[str, MetricDef] = {}
    for f in sorted(root.glob("*/metric.yaml")):
        m = MetricDef.model_validate({**yaml.safe_load(f.read_text()), "folder": f.parent})
        if m.id in metrics:
            raise ValueError(f"Duplicate metric id '{m.id}' in {f}")
        if m.query.script and not (f.parent / m.query.script).exists():
            raise ValueError(f"{f}: query.script '{m.query.script}' not found")
        metrics[m.id] = m
    return metrics
