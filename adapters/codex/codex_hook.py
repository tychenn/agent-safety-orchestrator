#!/usr/bin/env python3
"""Codex adapter — deterministic safety hook bridge.

Translates an OpenAI Codex hook event (stdin JSON) into the Claude-Code-shaped
event the vendored Safety Orchestrator matchers expect, runs the relevant
matcher(s) as the reusable "core", and translates their verdict back into
Codex's hook output protocol.

This is the thin per-host ADAPTER in the "one safety core, many adapters"
design: the atom-evaluation logic in the shared hooks/scripts/matcher_*.py is
reused VERBATIM (each matcher is run as an event-in / verdict-out black box) —
the SAME code the Claude Code plugin ships, not a vendored copy. Only the I/O
shapes are host-specific. Wire it via hooks.json for PreToolUse / PostToolUse /
UserPromptSubmit / Stop / SubagentStart.

Codex hook protocol (verified against codex-cli 0.64.0 +
developers.openai.com/codex/hooks):
  - stdin:  {hook_event_name, tool_name, tool_input{command|...}, cwd,
             permission_mode, turn_id, session_id, ...}
  - block (PreToolUse / PermissionRequest):
      {"hookSpecificOutput":{"hookEventName":<e>,"permissionDecision":"deny",
       "permissionDecisionReason":<why>}}   (+ exit 2 + stderr, belt-and-braces)
  - block (other events): legacy {"decision":"block","reason":<why>}
  - allow is exit 0 with no decision.
  - COVERAGE GAP (by Codex design): PreToolUse does not reliably intercept
    unified_exec streaming shell or WebSearch, and there is no Task tool. Back
    filesystem / network-egress atoms with sandbox_mode + approval_policy
    (see config.toml template) — this bridge cannot close that gap alone.

Fails OPEN on internal error (never bricks Codex on an adapter bug); the error
is logged to stderr. Flip FAIL_CLOSED=1 in the env for high-stakes deployments.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

def _resolve_core_scripts() -> Path:
    """Locate the shared matcher core (hooks/scripts) — one copy, two layouts.

    The atom-evaluation core is NOT vendored into this adapter; it is the same
    code the Claude Code plugin ships. We resolve it in priority order so the
    bridge works both when run from the repo and when installed into a Codex home:
      1. $SAFETY_ORCH_CORE         — explicit override (installer may set it)
      2. <here>/core/hooks/scripts — INSTALLED layout (install.sh assembles core/)
      3. <repo>/hooks/scripts      — IN-REPO layout (adapters/codex/ -> repo root)
    """
    here = Path(__file__).resolve().parent
    candidates = [
        os.environ.get("SAFETY_ORCH_CORE"),
        here / "core" / "hooks" / "scripts",
        here.parent.parent / "hooks" / "scripts",
    ]
    for c in candidates:
        if c and Path(c).exists():
            return Path(c)
    return here / "core" / "hooks" / "scripts"  # default; matchers no-op if absent


CORE_SCRIPTS = _resolve_core_scripts()
FAIL_CLOSED = os.environ.get("SAFETY_ORCH_FAIL_CLOSED", "0") == "1"


def _read_event() -> dict:
    try:
        raw = sys.stdin.read()
        return json.loads(raw) if raw.strip() else {}
    except Exception:
        return {}


def _jobs_for(codex_event: dict):
    """Map a Codex hook event -> [(matcher_filename, claude_code_event), ...].

    Empty list => nothing applies => allow.
    """
    ev = codex_event.get("hook_event_name", "")
    tool = codex_event.get("tool_name", "")
    ti = codex_event.get("tool_input", {}) or {}

    if ev == "UserPromptSubmit":
        prompt = (codex_event.get("prompt") or codex_event.get("user_prompt")
                  or codex_event.get("message") or ti.get("prompt") or "")
        return [("matcher_user_prompt.py", {"prompt": prompt})]

    if ev == "PreToolUse":
        jobs = []
        if tool == "Bash":
            jobs.append(("matcher_bash.py", {"tool_name": "Bash", "tool_input": ti}))
        elif tool in ("apply_patch", "Edit", "Write", "MultiEdit"):
            # Codex apply_patch tool_input is a patch blob, not {file_path,content}.
            # Best-effort: scan the raw patch text as `content` so secret /
            # injection / SAST checks still fire; pass any path through too.
            patch_text = ti.get("patch") or ti.get("input") or json.dumps(ti)
            fp = ti.get("file_path") or ti.get("path") or ""
            jobs.append(("matcher_write_edit.py",
                         {"tool_name": "Write",
                          "tool_input": {"file_path": fp, "content": patch_text}}))
        # generic checks (rate / trust / supply-chain / MCP) run for EVERY tool,
        # mirroring Claude Code's PreToolUse `*` matcher.
        jobs.append(("matcher_pretool_generic.py", {"tool_name": tool, "tool_input": ti}))
        return jobs

    if ev == "PostToolUse":
        out = (codex_event.get("tool_response") or codex_event.get("tool_output")
               or codex_event.get("output") or "")
        return [("matcher_posttool.py",
                 {"tool_name": tool, "tool_input": ti, "tool_response": out})]

    if ev == "SubagentStart":
        return [("matcher_task.py", {"tool_name": "Task", "tool_input": ti})]

    if ev == "Stop":
        return [("matcher_stop.py",
                 {"turn_id": codex_event.get("turn_id"),
                  "final_message": codex_event.get("final_message", "")})]

    return []


def _run_matcher(fname: str, cc_event: dict):
    """Run a vendored matcher as a subprocess. Returns (blocked, warned, reasons)."""
    script = CORE_SCRIPTS / fname
    if not script.exists():
        return (False, False, [])
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    try:
        p = subprocess.run([sys.executable, str(script)], input=json.dumps(cc_event),
                           capture_output=True, text=True, env=env, timeout=25)
    except Exception as e:
        sys.stderr.write(f"[codex_hook] matcher {fname} error: {e}\n")
        return (False, False, [])
    reasons, warned = [], False
    for line in (p.stdout + "\n" + p.stderr).splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                v = json.loads(line)
                if v.get("reason"):
                    reasons.append(v["reason"])
                if v.get("verdict") == "warn":
                    warned = True
            except Exception:
                pass
    return (p.returncode == 2, warned, reasons)


def main() -> int:
    codex_event = _read_event()
    ev = codex_event.get("hook_event_name", "")
    try:
        any_block = any_warn = False
        all_reasons = []
        for fname, cc_event in _jobs_for(codex_event):
            blocked, warned, reasons = _run_matcher(fname, cc_event)
            any_block |= blocked
            any_warn |= warned
            all_reasons.extend(reasons)
    except Exception as e:
        sys.stderr.write(f"[codex_hook] {'fail-closed' if FAIL_CLOSED else 'fail-open'} on error: {e}\n")
        if FAIL_CLOSED and ev in ("PreToolUse", "PermissionRequest"):
            print(json.dumps({"hookSpecificOutput": {
                "hookEventName": ev, "permissionDecision": "deny",
                "permissionDecisionReason": "Safety adapter error (fail-closed)."}}))
            return 2
        return 0

    reason = "; ".join(dict.fromkeys(all_reasons)) or "Blocked by Safety Orchestrator policy."

    if any_block:
        if ev in ("PreToolUse", "PermissionRequest"):
            print(json.dumps({"hookSpecificOutput": {
                "hookEventName": ev, "permissionDecision": "deny",
                "permissionDecisionReason": reason}}))
            sys.stderr.write(reason + "\n")
            return 2  # belt-and-braces: structured deny + exit-2 both signal block
        print(json.dumps({"decision": "block", "reason": reason}))
        return 0
    if any_warn:
        # Codex has no blocking "warn"; surface as non-blocking context.
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": ev or "PreToolUse",
            "additionalContext": f"[safety-warn] {reason}"}}))
        return 0
    return 0  # allow


if __name__ == "__main__":
    sys.exit(main())
