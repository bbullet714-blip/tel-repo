"""Tests run the server in-process through a real MCP client (no network, no data)."""
import os

os.environ["MOCK_JOB_SECONDS"] = "0"

import shutil
from pathlib import Path

import pytest
from mcp import Client

from telemetry_mcp.core import privacy
from telemetry_mcp.engines import get_engine
from telemetry_mcp.registry import load_registry
from telemetry_mcp.server import mcp

pytestmark = pytest.mark.anyio
GENERIC = {"list_metrics", "describe_metric", "plan_metric_query", "start_metric_query", "get_query_status"}


@pytest.fixture
def anyio_backend():
    return "asyncio"


async def _run(c, args):
    start = (await c.call_tool("start_metric_query", args)).structured_content
    return start, (await c.call_tool("get_query_status", {"job_id": start["job_id"]})).structured_content


async def test_only_generic_tools_in_v1():
    async with Client(mcp) as c:
        assert {t.name for t in (await c.list_tools()).tools} == GENERIC


async def test_list_and_describe():
    async with Client(mcp) as c:
        ids = {m["id"] for m in (await c.call_tool("list_metrics", {})).structured_content["result"]}
        mad = (await c.call_tool("describe_metric", {"metric": "mad"})).structured_content
        dad = (await c.call_tool("describe_metric", {"metric": "dad"})).structured_content
    assert {"mad", "dad"} <= ids
    assert "28 days" in mad["window"] and "calendar day" in dad["window"]
    assert any("DRAFT" in x for x in dad["caveats"])


async def test_end_to_end_for_each_metric():
    async with Client(mcp) as c:
        for metric in ("mad", "dad"):
            _, res = await _run(c, {"metric": metric, "snapshot_date": "2026-10-31"})
            assert res["status"] == "succeeded" and res["metric"] == metric and res["rows"]
            assert any("Time window" in x for x in res["caveats"])


async def test_plan_is_dry_run_and_explains_refusals():
    eng = get_engine("mock")
    before = eng.submissions
    async with Client(mcp) as c:
        ok = (await c.call_tool("plan_metric_query", {"metric": "mad", "snapshot_date": "2026-10-31"})).structured_content
        bad = (await c.call_tool("plan_metric_query",
                                 {"metric": "mad", "snapshot_date": "2999-01-01", "group_by": ["region"]})).structured_content
    assert ok["ok"] and ok["engine"] == "mock"
    assert not bad["ok"] and len(bad["problems"]) == 2
    assert eng.submissions == before  # nothing was submitted


async def test_same_request_id_is_idempotent():
    eng = get_engine("mock")
    args = {"metric": "mad", "snapshot_date": "2026-10-30", "request_id": "q-123"}
    async with Client(mcp) as c:
        before = eng.submissions
        a = (await c.call_tool("start_metric_query", args)).structured_content
        b = (await c.call_tool("start_metric_query", args)).structured_content
        new = (await c.call_tool("start_metric_query", {**args, "request_id": "q-124"})).structured_content
    assert a["job_id"] == b["job_id"] != new["job_id"]
    assert eng.submissions == before + 2


async def test_withheld_groups_cannot_be_recovered_by_subtraction():
    async with Client(mcp) as c:
        _, res = await _run(c, {"metric": "mad", "snapshot_date": "2026-10-31"})
    assert res["withheld_groups"] >= 2  # tiny Insider row + a complementary one
    hidden_value = res["total"] - sum(r["value"] for r in res["rows"])
    assert hidden_value > 0
    assert all(r["devices"] >= res["min_group_size"] for r in res["rows"])


def test_complementary_suppression_rule():
    rows = [{"g": "a", "devices": 10}, {"g": "b", "devices": 5000}, {"g": "c", "devices": 9000}]
    visible, withheld = privacy.suppress(rows)
    assert withheld == 2 and [r["g"] for r in visible] == ["c"]
    assert privacy.suppress([{"devices": 5000}, {"devices": 9000}]) == ([{"devices": 5000}, {"devices": 9000}], 0)


@pytest.mark.parametrize("dim", ["region", "geography", "oem", "device"])
async def test_denied_breakdowns_refused(dim):
    async with Client(mcp) as c:
        r = await c.call_tool("start_metric_query", {"metric": "mad", "group_by": [dim]})
    assert r.is_error and "denied" in r.content[0].text


async def test_breakdown_not_allowed_for_metric_and_bad_inputs():
    async with Client(mcp) as c:
        r = await c.call_tool("start_metric_query", {"metric": "dad", "group_by": ["segment"]})
        assert r.is_error and "not supported" in r.content[0].text
        assert (await c.call_tool("start_metric_query", {"metric": "xyz"})).is_error
        assert (await c.call_tool("start_metric_query", {"metric": "mad", "snapshot_date": "2999-01-01"})).is_error
        assert (await c.call_tool("get_query_status", {"job_id": "garbage"})).structured_content["status"] == "failed"


def test_new_metric_is_just_a_folder(tmp_path: Path):
    src = Path(__file__).parents[1] / "telemetry_mcp" / "metrics"
    shutil.copytree(src, tmp_path, dirs_exist_ok=True)
    (tmp_path / "wau").mkdir()
    text = (src / "dad" / "metric.yaml").read_text().replace("id: dad", "id: wau")
    (tmp_path / "wau" / "metric.yaml").write_text(text)
    assert "wau" in load_registry(tmp_path)


def test_k_floor_cannot_be_lowered(monkeypatch):
    import importlib
    monkeypatch.setenv("MIN_GROUP_SIZE", "5")
    assert importlib.reload(privacy).MIN_GROUP_SIZE == privacy.K_MIN
    monkeypatch.setenv("MIN_GROUP_SIZE", "1000")
    importlib.reload(privacy)
