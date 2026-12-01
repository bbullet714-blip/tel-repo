# telemetry-mcp — a generic MCP server for Windows telemetry metrics

Five generic tools, **no metric logic in code**. A metric is a folder of configuration
(`metric.yaml` + its query script) that the generic tools read. Same pattern as the
existing `acx` engine. Runs on **mock data** today.

```
telemetry_mcp/
  server.py                     # the 5 generic tools (what the LLM sees)
  registry.py                   # loads metrics/*/metric.yaml (semantic layer; later: graph.json)
  metrics/
    mad/metric.yaml             # definition, synonyms, window, allowed group_by, lag, caveats, query refs
    mad/queries/onemad_snapshot.script
    dad/metric.yaml             # draft; added with no code change
  engines/
    __init__.py                 # register_engine(kind, adapter) / get_engine(kind)
    mock.py                     # fake data (today)
    scope_adla.py               # SCOPE via ADLA (stub — reuse existing scope_adla.py)
  core/privacy.py               # rules shared by all metrics
```

## 1. Tools

| Tool | Purpose |
|---|---|
| `list_metrics` | What metrics exist, with synonyms ("monthly users" → `mad`) |
| `describe_metric(metric)` | Definition, **time window** (MAD = rolling 28 days, DAD = single day), allowed breakdowns, lag, caveats |
| `plan_metric_query(metric, snapshot_date?, group_by?)` | **Dry run**: would this run, and if not, why? Nothing is submitted |
| `start_metric_query(metric, snapshot_date?, group_by?, request_id?)` | Start an async job. Same `request_id` on retry → same job (idempotent) |
| `get_query_status(job_id)` | Poll; returns visible rows, total, withheld-group count, caveats |

Flow for *"What was MAD on Oct 31 by segment?"*: `list_metrics` → `mad` → (`plan_metric_query`) →
`start_metric_query` → poll `get_query_status`.

**Add a metric:** create `metrics/<id>/metric.yaml` (copy `dad/`) and its query script. No code change.
**Add a backend** (e.g. Kusto): one file in `engines/` that calls `register_engine("kusto", ...)`,
then set `query.engine: kusto` in the metric's yaml.
**Optional aliases:** `expose_as_tool: true` in a metric.yaml generates `get_<id>`. Off for v1.

### Design rules baked in
- **Privacy is shared, not per metric.** Geography/OEM/device/user breakdowns are always refused.
  Minimum group size defaults to 1000; config can raise it but never below 50.
- **Complementary suppression.** If any group is withheld, more are withheld until the withheld
  groups together hold ≥ K devices (and ≥ 2 groups). `total` covers all groups, so
  *total − visible rows* never exposes a single small group, even across queries.
- **Stateless job ids** (`metric~date~group_by~key`): any replica can answer `get_query_status`.
- **Idempotent starts**: the engine key is derived from `request_id`, so a host retrying a
  tool call does not start a second job (ADLA finds the existing job by id).
- Refusals raise `ToolError` (shown to the LLM); other exceptions are hidden from the client by the SDK.

Concepts: a **tool** is a function whose name, docstring and types become the schema the LLM sees;
a **resource** (`metrics://catalog`) is read-only context; the **transport** (stdio or
Streamable HTTP) is chosen by `MCP_TRANSPORT`.

## 2. Run locally

```bash
uv sync
uv run pytest -q                              # 14 tests, in-process MCP client
uv run telemetry-mcp                                # stdio
MCP_TRANSPORT=http uv run telemetry-mcp             # http://localhost:8000/mcp
uv run mcp dev telemetry_mcp/server.py              # MCP Inspector UI (optional, needs Node)
```

## 3. Use it from VS Code

`.vscode/mcp.json` is already set up. Open this folder in VS Code → Copilot Chat → **Agent mode** →
tools icon → enable `telemetry-local`. Ask: *"What was MAD on 2026-10-31 by segment?"*.
`telemetry-remote` is the same server once hosted (step 4).

## 4. Host it in Azure (Container Apps)

> MCP servers are **hosted** on compute (Container Apps / Functions / App Service).
> **Foundry consumes them** as tools — you register the URL there (step 5).

```bash
az login
RG=rg-telemetry-mcp; LOC=eastus; APP=telemetry-mcp
az group create -n $RG -l $LOC
# Builds the Dockerfile in the cloud (no local Docker needed) and deploys:
az containerapp up -n $APP -g $RG -l $LOC --source . \
  --ingress external --target-port 8000 \
  --env-vars MCP_TRANSPORT=http
# Mock backend keeps jobs in memory → pin to one replica until the real backend is in:
az containerapp update -n $APP -g $RG --min-replicas 1 --max-replicas 1
FQDN=$(az containerapp show -n $APP -g $RG --query properties.configuration.ingress.fqdn -o tsv)
curl https://$FQDN/healthz          # → ok ; MCP endpoint is https://$FQDN/mcp
```

The server runs **stateless HTTP + JSON responses**, so with the real backend
(job_id = ADLA job id) it scales to many replicas without sticky sessions.

### Lock it down (do before any real data)
- **Simplest:** Container Apps built-in auth (Easy Auth) with Entra ID — only your tenant can call it.
- **Recommended:** put **Azure API Management** in front (it can expose an MCP server directly),
  validate Entra tokens there, add rate limits, and restrict the Container App to APIM only.
- Real data: the existing agent submits jobs with *the user's own* `az` token. A hosted server
  has no `az login`, so you'll need **On-Behalf-Of** token exchange (user token → datalake token)
  or a service identity approved by the data owner. This is the identity TBD — and
  `prototype-self` scope rules apply, so keep real-data hosting until that's signed off.

## 5. Register in Foundry

Portal: your Foundry project → **Agents** → pick/create agent → **Tools → Add → Model Context Protocol** →
Server URL `https://<FQDN>/mcp`, label `telemetry`, optionally restrict the allowed tools and set auth headers.

SDK (Python, `azure-ai-agents`):
```python
from azure.ai.agents.models import McpTool
mad = McpTool(server_label="telemetry", server_url="https://<FQDN>/mcp",
              allowed_tools=["list_metrics", "describe_metric", "plan_metric_query",
                             "start_metric_query", "get_query_status"])
agent = client.create_agent(model="<deployment>", name="telemetry-agent",
                            instructions="Answer Windows telemetry questions using the telemetry tools.",
                            tools=mad.definitions)
```
Foundry must be able to reach the URL (public ingress, or APIM with a key/token header).

## 6. Swap mock → real (next step)

Fill in `engines/scope_adla.py` (two methods), reusing the existing agent code:
- `submit(job_key, metric, date, group_by)` → `fill()` `metric.script_text()`, PUT the ADLA job with
  id = `job_key` (a GUID, so resubmits are idempotent).
- `status(job_key, metric)` → GET job state; on success read the TSV, delete it *after* parsing,
  map columns to `{<dim>, devices, value}` via `query.size_column` / `measure_column`.

Import `fill()`, `parse_tsv()` and the privacy checks from `mcp/acx/core` instead of copying,
then set `query.engine: scope-adla` in `metrics/mad/metric.yaml`.

Later: `compare_metric` (this month vs last) — needs the same differencing protection across
the two snapshots, and must pick restated FY27 streams when crossing 2026-07-01.
