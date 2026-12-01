"""Generic telemetry MCP server.

Five generic tools; no metric logic in code. A metric is a folder metrics/<id>/ with
metric.yaml (+ its query script). Adding a metric = adding a folder.
  list_metrics -> describe_metric -> plan_metric_query -> start_metric_query -> get_query_status
Optional per-metric aliases (get_<id>) are generated from metric.yaml if expose_as_tool: true.

Run:
  stdio : uv run telemetry-mcp
  http  : MCP_TRANSPORT=http uv run telemetry-mcp     (serves http://0.0.0.0:8000/mcp)
"""

from __future__ import annotations

import os
import re
import uuid
from datetime import date, timedelta

from pydantic import BaseModel, Field

from mcp.server.mcpserver import MCPServer

from .core.privacy import MIN_GROUP_SIZE, PolicyError, breakdown_problems, suppress
from .engines import get_engine, registered_engines
from .registry import MetricDef, load_registry

REGISTRY = load_registry()
_JOB_NS = uuid.UUID("6f1c1d2e-5b7a-4c1e-9a51-3f7e0c2b9d10")

mcp = MCPServer(
    "telemetry-mcp",
    title="Windows telemetry metrics",
    instructions=(
        "Tools for Windows device telemetry metrics (MAD, DAD, ...). "
        "1) list_metrics and match the user's wording to a metric id via names/synonyms. "
        "2) describe_metric before answering definition or time-window questions. "
        "3) plan_metric_query to check a request is allowed (nothing runs). "
        "4) start_metric_query with a NEW request_id per question; reuse the same request_id "
        "if you retry. 5) Poll get_query_status every ~20s until 'succeeded' or 'failed'. "
        "Geography/OEM/device/user breakdowns are never allowed. "
        "Always report the data date, the metric's time window, and every caveat returned."
    ),
    version="0.3.0",
)


# ---------- output schemas ----------

class MetricSummary(BaseModel):
    id: str
    display_name: str
    status: str
    synonyms: list[str]


class MetricDetail(BaseModel):
    id: str
    display_name: str
    status: str
    definition: str
    window: str = Field(description="What the value for a single date covers")
    allowed_breakdowns: list[str]
    default_group_by: str
    data_lag_days: int
    latest_available_date: str
    min_group_size: int
    caveats: list[str]


class PlanResult(BaseModel):
    ok: bool
    problems: list[str] = Field(default_factory=list, description="Why it would be refused; empty if ok")
    metric: str | None = None
    snapshot_date: str | None = None
    group_by: list[str] = Field(default_factory=list)
    window: str | None = None
    engine: str | None = None
    warnings: list[str] = Field(default_factory=list)


class StartResult(BaseModel):
    job_id: str
    request_id: str
    metric: str
    status: str
    snapshot_date: str
    group_by: list[str]
    poll_hint: str = "Call get_query_status(job_id) every ~20s until succeeded or failed."


class StatusResult(BaseModel):
    job_id: str
    status: str
    metric: str | None = None
    snapshot_date: str | None = None
    rows: list[dict] = Field(default_factory=list, description="Visible groups: <dimension>, devices, value")
    total: int | None = Field(None, description="Total over ALL groups, including withheld ones")
    withheld_groups: int = 0
    min_group_size: int = MIN_GROUP_SIZE
    caveats: list[str] = Field(default_factory=list)
    error: str | None = None


# ---------- shared logic ----------

def _metric(metric: str) -> MetricDef | None:
    return REGISTRY.get(metric.strip().lower())


def _plan(metric: str, snapshot_date: str | None, group_by: list[str] | None) -> PlanResult:
    m = _metric(metric)
    if m is None:
        return PlanResult(ok=False, problems=[f"Unknown metric '{metric}'. Available: {sorted(REGISTRY)}."])
    problems, warnings = [], []
    latest = date.today() - timedelta(days=m.data_lag_days)
    d = snapshot_date or latest.isoformat()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", d):
        problems.append("snapshot_date must be YYYY-MM-DD.")
    elif date.fromisoformat(d) > latest:
        problems.append(f"No {m.id} data after {latest.isoformat()} (data lags {m.data_lag_days} days).")
    elif date.fromisoformat(d) > date.today() - timedelta(days=m.reprocess_window_days):
        warnings.append(f"{d} is within the last {m.reprocess_window_days} days; the value may still change.")
    dims = group_by or [m.default_group_by]
    if len(dims) != 1:
        problems.append("Exactly one group_by dimension is supported for now.")
    problems += breakdown_problems(dims, m.allowed_breakdowns)
    if m.query.engine not in registered_engines():
        problems.append(f"Engine '{m.query.engine}' is not available.")
    if m.status == "draft":
        warnings.append("DRAFT metric definition - exploration only.")
    return PlanResult(ok=not problems, problems=problems, metric=m.id, snapshot_date=d, group_by=dims,
                      window=" ".join(m.window.explain.split()), engine=m.query.engine, warnings=warnings)


def _job_id(metric: str, d: str, dims: list[str], key: str) -> str:
    # Self-describing and stateless: any replica can serve get_query_status.
    return f"{metric}~{d}~{','.join(dims)}~{key}"


def _parse_job_id(job_id: str) -> tuple[str, str, list[str], str] | None:
    parts = job_id.split("~")
    if len(parts) != 4:
        return None
    return parts[0], parts[1], parts[2].split(","), parts[3]


# ---------- generic tools (the only tools in v1) ----------

@mcp.tool(title="List metrics")
def list_metrics() -> list[MetricSummary]:
    """List every telemetry metric this server can compute, with synonyms to match user wording."""
    return [MetricSummary(id=m.id, display_name=m.display_name, status=m.status, synonyms=m.synonyms)
            for m in REGISTRY.values()]


@mcp.tool(title="Describe metric")
def describe_metric(metric: str) -> MetricDetail:
    """Exact definition, time window, allowed breakdowns, data lag and caveats for one metric. No data access.

    Args:
        metric: Metric id from list_metrics, e.g. "mad".
    """
    m = _metric(metric)
    if m is None:
        raise PolicyError(f"Unknown metric '{metric}'. Available: {sorted(REGISTRY)}.")
    caveats = (["DRAFT definition - not confirmed by the data owner."] if m.status == "draft" else []) + m.caveats
    return MetricDetail(id=m.id, display_name=m.display_name, status=m.status, definition=" ".join(m.definition.split()),
                        window=" ".join(m.window.explain.split()), allowed_breakdowns=m.allowed_breakdowns,
                        default_group_by=m.default_group_by, data_lag_days=m.data_lag_days,
                        latest_available_date=(date.today() - timedelta(days=m.data_lag_days)).isoformat(),
                        min_group_size=MIN_GROUP_SIZE, caveats=caveats)


@mcp.tool(title="Plan metric query (dry run)")
def plan_metric_query(metric: str, snapshot_date: str | None = None, group_by: list[str] | None = None) -> PlanResult:
    """Check whether a query would run, and why not, WITHOUT running anything.

    Args:
        metric: Metric id from list_metrics.
        snapshot_date: YYYY-MM-DD. Defaults to the latest available date.
        group_by: One dimension from the metric's allowed_breakdowns. Defaults to its default_group_by.
    """
    return _plan(metric, snapshot_date, group_by)


@mcp.tool(title="Start metric query")
def start_metric_query(metric: str, snapshot_date: str | None = None, group_by: list[str] | None = None,
                       request_id: str | None = None) -> StartResult:
    """Start an async job computing a metric for one date. Returns a job_id to poll with get_query_status.

    Args:
        metric: Metric id from list_metrics, e.g. "mad".
        snapshot_date: YYYY-MM-DD. For a "monthly" figure use the month-end date.
            Defaults to the latest available date.
        group_by: One dimension from the metric's allowed_breakdowns. Defaults to its default_group_by.
        request_id: Any unique string for this question. Reuse the SAME value when retrying,
            so a repeated call returns the existing job instead of starting a new one.
    """
    plan = _plan(metric, snapshot_date, group_by)
    if not plan.ok:
        raise PolicyError(" ".join(plan.problems))
    m = REGISTRY[plan.metric]
    rid = request_id or str(uuid.uuid4())
    key = str(uuid.uuid5(_JOB_NS, f"{rid}|{m.id}|{plan.snapshot_date}|{','.join(plan.group_by)}"))
    get_engine(m.query.engine).submit(key, m, plan.snapshot_date, plan.group_by)
    return StartResult(job_id=_job_id(m.id, plan.snapshot_date, plan.group_by, key), request_id=rid,
                       metric=m.id, status="running", snapshot_date=plan.snapshot_date, group_by=plan.group_by)


@mcp.tool(title="Query status")
def get_query_status(job_id: str) -> StatusResult:
    """Check a job started by start_metric_query. Returns rows, total and caveats when succeeded."""
    parsed = _parse_job_id(job_id)
    m = _metric(parsed[0]) if parsed else None
    if parsed is None or m is None:
        return StatusResult(job_id=job_id, status="failed", error="Unknown or malformed job_id")
    _, d, _, key = parsed
    res = get_engine(m.query.engine).status(key, m)
    if res.status != "succeeded":
        return StatusResult(job_id=job_id, status="failed" if res.status == "unknown" else res.status,
                            metric=m.id, snapshot_date=d, error=res.error)

    visible, withheld = suppress(res.rows)
    all_devices = sum(r["devices"] for r in res.rows)
    total = sum(r["value"] for r in res.rows) if all_devices >= MIN_GROUP_SIZE else None
    caveats = []
    if m.query.engine == "mock":
        caveats.append("MOCK DATA - not real telemetry.")
    if m.status == "draft":
        caveats.append("DRAFT metric definition - exploration only.")
    caveats.append(f"Time window: {' '.join(m.window.explain.split())}")
    caveats += m.caveats
    if date.fromisoformat(d) > date.today() - timedelta(days=m.reprocess_window_days):
        caveats.append(f"{d} is within the last {m.reprocess_window_days} days and may still change.")
    if withheld:
        caveats.append(f"{withheld} group(s) withheld for privacy (min group size {MIN_GROUP_SIZE}); "
                       "they are included in total but not listed.")
    return StatusResult(job_id=job_id, status="succeeded", metric=m.id, snapshot_date=d, rows=visible,
                        total=total, withheld_groups=withheld, caveats=caveats)


# ---------- optional per-metric aliases (expose_as_tool: true in metric.yaml) ----------

def _make_alias(m: MetricDef):
    def tool(snapshot_date: str | None = None, group_by: list[str] | None = None,
             request_id: str | None = None) -> StartResult:
        return start_metric_query(m.id, snapshot_date, group_by, request_id)

    mcp.add_tool(tool, name=f"get_{m.id}", title=f"Get {m.display_name}",
                 description=f"Alias for start_metric_query(metric='{m.id}'). {' '.join(m.definition.split())}")


for _m in REGISTRY.values():
    if _m.expose_as_tool:
        _make_alias(_m)


# ---------- resources + health ----------

@mcp.resource("metrics://catalog", mime_type="text/plain")
def catalog() -> str:
    """All metric ids, names and definitions."""
    return "\n\n".join(f"{m.id} — {m.display_name} [{m.status}]\n{m.definition.strip()}" for m in REGISTRY.values())


@mcp.custom_route("/healthz", methods=["GET"])
async def healthz(request):  # noqa: ARG001
    from starlette.responses import PlainTextResponse
    return PlainTextResponse("ok")


def main() -> None:
    if os.environ.get("MCP_TRANSPORT", "stdio") == "http":
        mcp.run("streamable-http", host="0.0.0.0", port=int(os.environ.get("PORT", "8000")),
                stateless_http=True, json_response=True)
    else:
        mcp.run("stdio")


if __name__ == "__main__":
    main()
