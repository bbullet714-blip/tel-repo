"""Shared privacy rules, applied to EVERY metric regardless of its metric.yaml.
In the real server, import these from the existing mcp/acx/core runner code
(runner._check_params, effective_k, complementary suppression) — one source of truth."""

import os

from mcp.server.mcpserver.exceptions import ToolError

# Never allowed, even if a metric file lists them.
DENIED_BREAKDOWNS = {"geography", "region", "country", "oem", "make", "model", "org", "tenant", "device", "user"}

K_MIN = 50  # floor enforced in code; config may only raise it
MIN_GROUP_SIZE = max(K_MIN, int(os.environ.get("MIN_GROUP_SIZE", "1000")))


class PolicyError(ToolError):
    """A deliberate refusal. ToolError messages are shown to the LLM; other exceptions are hidden."""


def breakdown_problems(breakdowns: list[str], allowed: list[str]) -> list[str]:
    problems = []
    for b in breakdowns:
        key = b.strip().lower()
        if key in DENIED_BREAKDOWNS:
            problems.append(f"Breakdown '{b}' is a denied category (privacy policy).")
        elif key not in allowed:
            problems.append(f"Breakdown '{b}' is not supported for this metric. Allowed: {sorted(allowed)}")
    return problems


def suppress(rows: list[dict], size_field: str = "devices") -> tuple[list[dict], int]:
    """Primary + complementary suppression.

    Primary: withhold every group below K. Complementary: if anything was withheld, keep
    withholding the next-smallest groups until the withheld groups TOGETHER hold >= K devices
    and there are at least 2 of them. Then (published total - visible rows) can never
    reveal a single small group, even across different queries.
    """
    ordered = sorted(rows, key=lambda r: r[size_field])
    hidden = [r for r in ordered if r[size_field] < MIN_GROUP_SIZE]
    if hidden:
        rest = [r for r in ordered if r[size_field] >= MIN_GROUP_SIZE]
        while rest and (len(hidden) < 2 or sum(r[size_field] for r in hidden) < MIN_GROUP_SIZE):
            hidden.append(rest.pop(0))
    hidden_ids = {id(r) for r in hidden}
    visible = [r for r in rows if id(r) not in hidden_ids]
    return visible, len(hidden)
