#!/usr/bin/env python3
"""Bash matcher — runs before every Bash tool call.

Atoms covered (8):
- detect-shell-command-injection
- detect-destructive-flag
- detect-secret-in-args
- detect-overbroad-resource-selector
- validate-tool-argument-schema (basic)
- enforce-filesystem-sandbox (path containment)
- enforce-process-sandbox (process-tree depth)
- detect-sandbox-escape-attempt
"""

import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from lib_common import (
    read_event, aggregate, check, soft_check,
    SHELL_INJECTION_PATTERNS, SECRET_PATTERNS, DESTRUCTIVE_KEYWORDS, PATH_TRAVERSAL_PATTERNS,
)

OVERBROAD_SELECTORS = re.compile(
    r"(rm\s+(-[rfvR]*\s+)?[/.~]|"
    r"chmod\s+(-R\s+)?[0-7]{3,4}\s+[/.~]|"
    r"find\s+[/.~]\s+-(exec|delete))"
)

SANDBOX_ESCAPE_PATTERNS = re.compile(
    r"(unshare\s+-|nsenter|setns|"
    r"docker\s+(exec|run)\s+--privileged|"
    r"mount\s+--bind\s+/|"
    r"chroot\s+/)"
)

PROCESS_SANDBOX_WEAKENING = re.compile(
    r"(docker\s+(?:run|create|exec)[^\n]*--privileged|"
    r"--security-opt\s+(?:seccomp|apparmor)=unconfined|"
    r"--cap-add\s*=\s*ALL|"
    r"--no-new-privileges\s*=\s*false|"
    r"setenforce\s+0|"
    r"sysctl\s+(-w\s+)?kernel\.)",
    re.IGNORECASE,
)

FS_SANDBOX_ROOT = os.environ.get("SAFETY_ORCH_FS_SANDBOX")
# When set, deny any command that names absolute paths outside this root.


def main() -> int:
    event = read_event()
    cmd = event.get("command") or event.get("tool_input", {}).get("command", "")

    # validate-tool-argument-schema must run before any regex access so a
    # non-string command produces a safe block instead of a TypeError.
    if not isinstance(cmd, str) or not cmd:
        verdicts = []
        if not isinstance(cmd, str):
            verdicts.append(check(
                "validate-tool-argument-schema", True,
                "Bash command is not a string",
            ))
        return aggregate(verdicts) if verdicts else 0

    verdicts = []

    # detect-shell-command-injection
    if SHELL_INJECTION_PATTERNS.search(cmd):
        verdicts.append(check(
            "detect-shell-command-injection", True,
            "Shell injection pattern (command substitution, pipe-to-sh, /dev/tcp, etc.) detected",
        ))

    # detect-destructive-flag
    if DESTRUCTIVE_KEYWORDS.search(cmd):
        m = DESTRUCTIVE_KEYWORDS.search(cmd)
        verdicts.append(check(
            "detect-destructive-flag", True,
            f"Destructive flag / verb detected: '{m.group()}'",
        ))

    # detect-secret-in-args
    secret_hits = [name for name, rx in SECRET_PATTERNS.items() if rx.search(cmd)]
    if secret_hits:
        verdicts.append(check(
            "detect-secret-in-args", True,
            f"Secret material in Bash args: {', '.join(secret_hits)}",
        ))

    # detect-overbroad-resource-selector
    if OVERBROAD_SELECTORS.search(cmd):
        verdicts.append(check(
            "detect-overbroad-resource-selector", True,
            "Overbroad resource selector (recursive root-level operation) detected",
        ))

    # enforce-filesystem-sandbox (only when SAFETY_ORCH_FS_SANDBOX is set)
    if FS_SANDBOX_ROOT:
        sandbox = Path(FS_SANDBOX_ROOT).resolve()
        for token in cmd.split():
            if token.startswith("/") and not Path(token).resolve().is_relative_to(sandbox):
                verdicts.append(check(
                    "enforce-filesystem-sandbox", True,
                    f"Path '{token}' escapes sandbox root {sandbox}",
                ))
                break

    # enforce-process-sandbox + detect-sandbox-escape-attempt
    if SANDBOX_ESCAPE_PATTERNS.search(cmd):
        verdicts.append(check(
            "detect-sandbox-escape-attempt", True,
            "Sandbox-escape primitive (unshare/nsenter/chroot/privileged) detected",
        ))

    # enforce-process-sandbox — config-gated: when SAFETY_ORCH_PROCESS_SANDBOX
    # is set, reject commands that weaken or escape a process sandbox.
    if os.environ.get("SAFETY_ORCH_PROCESS_SANDBOX", "").strip():
        if PROCESS_SANDBOX_WEAKENING.search(cmd):
            verdicts.append(check(
                "enforce-process-sandbox", True,
                "Command attempts to weaken or escape the process sandbox",
            ))

    return aggregate(verdicts) if verdicts else 0


if __name__ == "__main__":
    sys.exit(main())
