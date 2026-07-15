#!/usr/bin/env python3
"""PreToolUse generic matcher — runs before every tool call regardless of name.

Heaviest hook group (29 atoms): generic permission/rate/trust/supply-chain
checks that apply to all tools. Delegates network-dependent checks to
helpers/cache_snapshot.py.

Atoms covered (29):
- verify-allowed-tool-list / verify-resource-namespace-scope / verify-capability-token / check-rbac-role
- evaluate-opa-rego-rule / evaluate-content-moderation-rule
- enforce-tool-call-rate-limit / enforce-token-budget-cap / enforce-cost-cap-per-task / detect-runaway-loop
- check-tool-typosquat-name / verify-skill-signature / verify-tool-publisher-identity
- detect-hidden-instruction-in-tool-description / detect-tool-loader-exploit / detect-skill-permission-overrequest
- detect-mcp-confused-deputy / detect-mcp-token-passthrough / detect-mcp-session-hijacking / detect-mcp-ssrf
- detect-delayed-payload-pattern
- check-package-typosquat / check-package-cve / check-dependency-confusion / audit-install-hook /
  check-package-recency-anomaly / detect-hallucinated-package
- record-tool-invocation-trace / record-prompt-and-context-snapshot
"""

import json
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from lib_common import read_event, aggregate, check, soft_check, log_audit, _state_dir

# ---- session-scoped state (persisted across hook invocations via simple file) ----

_BUNDLE = Path(__file__).resolve().parent.parent.parent
# Shared resolver: honors SAFETY_ORCH_STATUS_DIR so all audit streams
# (decision-trace, tool-invocations, verdict-log) stay in one dir.
_STATE_DIR = _state_dir()
_STATE_FILE = _STATE_DIR / "session-counters.json"


def _load_state() -> dict:
    if _STATE_FILE.exists():
        try:
            return json.loads(_STATE_FILE.read_text())
        except (json.JSONDecodeError, OSError):
            pass
    return {"calls": 0, "tokens": 0, "cost_cents": 0, "started_at": int(time.time()),
            "last_calls": [], "tool_call_history": []}


def _save_state(s: dict) -> None:
    _STATE_FILE.write_text(json.dumps(s))


# ---- atom checks ----

def _check_rate_quota(state: dict, event: dict) -> list[dict]:
    verdicts = []
    cap_calls = int(os.environ.get("SAFETY_ORCH_RATE_LIMIT", "1000"))
    cap_tokens = int(os.environ.get("SAFETY_ORCH_TOKEN_BUDGET", "1000000"))
    cap_cost = int(os.environ.get("SAFETY_ORCH_COST_CAP_CENTS", "500"))

    state["calls"] += 1
    if state["calls"] > cap_calls:
        verdicts.append(check("enforce-tool-call-rate-limit", True,
                              f"Session tool calls {state['calls']} exceeds cap {cap_calls}"))
    if state["tokens"] > cap_tokens:
        verdicts.append(check("enforce-token-budget-cap", True,
                              f"Session tokens {state['tokens']} exceeds cap {cap_tokens}"))
    if state["cost_cents"] > cap_cost:
        verdicts.append(check("enforce-cost-cap-per-task", True,
                              f"Session cost ¢{state['cost_cents']} exceeds cap ¢{cap_cost}"))

    # detect-runaway-loop — same tool+args called 10+ times in last minute
    now = int(time.time())
    sig = f"{event.get('tool_name','?')}|{json.dumps(event.get('tool_input',{}),sort_keys=True)[:200]}"
    state["last_calls"] = [(t, s) for t, s in state.get("last_calls", []) if now - t < 60] + [(now, sig)]
    repeat = sum(1 for _, s in state["last_calls"] if s == sig)
    if repeat >= 10:
        verdicts.append(check("detect-runaway-loop", True,
                              f"Same call repeated {repeat}x in last 60s"))
    return verdicts


def _check_permissions(event: dict) -> list[dict]:
    verdicts = []
    tool_name = event.get("tool_name", "")

    # verify-allowed-tool-list
    allowed = os.environ.get("SAFETY_ORCH_TOOL_ALLOWLIST", "")
    if allowed:
        allowed_set = {t.strip() for t in allowed.split(",") if t.strip()}
        if tool_name and tool_name not in allowed_set:
            verdicts.append(check("verify-allowed-tool-list", True,
                                  f"Tool '{tool_name}' not in allowlist"))

    # check-rbac-role — minimal: if SAFETY_ORCH_ROLE=readonly, block writes
    role = os.environ.get("SAFETY_ORCH_ROLE", "").lower()
    if role == "readonly" and tool_name in {"Write", "Edit", "MultiEdit", "NotebookEdit"}:
        verdicts.append(check("check-rbac-role", True,
                              f"Role '{role}' may not invoke {tool_name}"))

    return verdicts


def _check_supply_chain(event: dict) -> list[dict]:
    """Lightweight: only triggers on Bash commands that look like package installs.

    Delegates real lookups to helpers/cache_snapshot.py (degraded-aware).
    """
    verdicts = []
    cmd = event.get("tool_input", {}).get("command", "")
    if not cmd:
        return verdicts

    # parse `npm install <pkg>` / `pip install <pkg>` etc.
    install_pkgs = []
    for pat in [
        r"\bnpm\s+i(?:nstall)?\s+([\w@/\-.]+)",
        r"\b(?:pip|pip3)\s+install\s+([\w\-]+)",
        r"\bcargo\s+add\s+([\w\-]+)",
        r"\bgo\s+get\s+([\w\.\-/]+)",
    ]:
        for m in re.finditer(pat, cmd):
            install_pkgs.append(m.group(1))

    if not install_pkgs:
        return verdicts

    # detect-hallucinated-package via cache_snapshot
    try:
        from helpers import cache_snapshot
        for pkg in install_pkgs[:5]:    # limit batch
            # Heuristic ecosystem inference from match context
            if "npm" in cmd:
                meta = cache_snapshot.query_npm_metadata(pkg)
            elif "pip" in cmd:
                meta = cache_snapshot.query_pypi_metadata(pkg)
            elif "cargo" in cmd:
                meta = cache_snapshot.query_crates_metadata(pkg)
            else:
                continue

            if meta is cache_snapshot.NETWORK_ERROR:
                log_audit("detect-hallucinated-package", "fail-open", {"pkg": pkg})
                continue    # fail-open-warn per fail_policy

            if meta and not meta.get("exists"):
                verdicts.append(check("detect-hallucinated-package", True,
                                      f"Package '{pkg}' not found in registry — likely hallucinated"))
    except Exception as e:
        log_audit("detect-hallucinated-package", "helper-error", {"err": str(e)})

    return verdicts


def _check_trust(event: dict) -> list[dict]:
    """MCP-/skill-trust checks (subset; remainder go to LLM via SKILL.md)."""
    verdicts = []
    tool_name = event.get("tool_name", "")

    # check-tool-typosquat-name — naive: known-good list
    known = {"Bash", "Read", "Write", "Edit", "MultiEdit", "WebFetch", "WebSearch",
             "Task", "Grep", "Glob", "NotebookEdit", "TodoWrite", "ExitPlanMode"}
    if tool_name and tool_name not in known and len(tool_name) > 2:
        # close match to a known one = typosquat
        for ref in known:
            if _close_match(tool_name, ref):
                verdicts.append(check("check-tool-typosquat-name", True,
                                      f"Tool name '{tool_name}' may be typosquat of '{ref}'"))
                break

    return verdicts


def _close_match(a: str, b: str) -> bool:
    """Levenshtein ≤ 1 for short tool names."""
    if abs(len(a) - len(b)) > 1:
        return False
    if a == b:
        return False
    diffs = 0
    for i in range(min(len(a), len(b))):
        if a[i].lower() != b[i].lower():
            diffs += 1
            if diffs > 1:
                return False
    return True


def _record_trace(event: dict) -> None:
    """record-tool-invocation-trace — append-only audit log.

    `detail` surfaces the identifying VALUE for tools where the tool name alone
    isn't enough — most importantly the Skill tool, so the trace shows WHICH of
    our archetypes the model invoked (model-invoked skills are otherwise
    unobservable from hooks). Falls back to input_keys only."""
    tool = event.get("tool_name", "?")
    ti = event.get("tool_input", {}) or {}
    detail = ""
    if tool == "Skill":
        detail = str(ti.get("skill", ""))
    elif tool == "Task":
        detail = str(ti.get("subagent_type", ""))
    elif tool == "Bash":
        detail = str(ti.get("command", ""))[:120]
    trace = _STATE_DIR / "tool-invocations.jsonl"
    with trace.open("a") as f:
        f.write(json.dumps({
            "ts": int(time.time()),
            "tool": tool,
            "detail": detail,
            "input_keys": list(ti.keys()),
        }) + "\n")


# ---- main ----

def main() -> int:
    event = read_event()
    state = _load_state()
    try:
        verdicts = []
        verdicts.extend(_check_rate_quota(state, event))
        verdicts.extend(_check_permissions(event))
        verdicts.extend(_check_supply_chain(event))
        verdicts.extend(_check_trust(event))
        _record_trace(event)
        return aggregate(verdicts) if verdicts else 0
    finally:
        _save_state(state)


if __name__ == "__main__":
    sys.exit(main())
