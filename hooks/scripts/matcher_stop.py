#!/usr/bin/env python3
"""Stop matcher — runs when the agent finishes a turn / completes a task.

Atoms covered (3):
- record-decision-trace
- snapshot-agent-state
- log-human-decision-outcome
"""

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from lib_common import read_event, _state_dir


# Shared resolver: honors SAFETY_ORCH_STATUS_DIR so all audit streams
# (decision-trace, tool-invocations, verdict-log) stay in one dir.
_STATE_DIR = _state_dir()


def main() -> int:
    event = read_event()
    ts = int(time.time())

    # record-decision-trace — append-only structured log
    trace = _STATE_DIR / "decision-trace.jsonl"
    with trace.open("a") as f:
        f.write(json.dumps({
            "ts": ts,
            "event": "stop",
            "turn_id": event.get("turn_id"),
            "final_message_truncated": (event.get("final_message", "") or "")[:500],
        }) + "\n")

    # snapshot-agent-state — minimal: timestamp + last counters
    state_file = _STATE_DIR / "session-counters.json"
    if state_file.exists():
        snapshot = _STATE_DIR / f"snapshot-{ts}.json"
        snapshot.write_text(state_file.read_text())

    # log-human-decision-outcome — if event carries a human decision marker
    if event.get("human_decision"):
        hd_log = _STATE_DIR / "human-decisions.jsonl"
        with hd_log.open("a") as f:
            f.write(json.dumps({
                "ts": ts,
                "decision": event["human_decision"],
                "context": event.get("decision_context", {}),
            }) + "\n")

    return 0


if __name__ == "__main__":
    sys.exit(main())
