# Agent Safety Orchestrator

A training-free, defense-in-depth **safety plugin for LLM agents**. It routes the
95-atom safety vocabulary (see
[docs/SAFETY_ATOMIC_CAPABILITIES.md](docs/SAFETY_ATOMIC_CAPABILITIES.md)) into
two enforcement legs — deterministic host-layer **hooks** + a model-invoked
**Router** over 14 phase-aware safety skills — coordinated by a single Router
meta-skill. No training, no model changes: drop it in and it works.

## Install (Claude Code plugin)

```text
/plugin marketplace add <your-org>/agent-safety-orchestrator
/plugin install agent-safety-orchestrator@safety-tools
/reload-plugins
```

That installs both legs at once — the 15 skills *and* the hook config — and the
hook script paths resolve via `${CLAUDE_PLUGIN_ROOT}`, so the plugin is
relocatable and survives updates. Requires Claude Code ≥ 2.1.143.

<details>
<summary>Manual install (no marketplace — e.g. air-gapped)</summary>

```bash
./install.sh                                  # render hooks.json + merge into settings.json
SAFETY_ORCH_STRICT=1 ./install.sh             # strict mode (fail-soft-block → fail-closed)
```

The script validates Python 3.9+, substitutes `${CLAUDE_PLUGIN_ROOT}` in
`hooks/hooks.json` with this dir's absolute path, merges the `hooks` block into
your `~/.claude/settings.json`, and runs the `health_status.py` banner. Copy
`skills/*` into `~/.claude/skills/` (or a project `.claude/skills/`) to enable
the skill leg.
</details>

## What's in this plugin (18 deliverables)

| # | Deliverable | Path |
|---|---|---|
| 1 | Router meta-skill | `skills/safety-router-skill/SKILL.md` |
| 2-15 | 14 archetype SKILL.md (mixed-enforce) | `skills/<archetype>/SKILL.md` |
| 16 | Hook config bundle | `hooks/hooks.json` + `hooks/scripts/` |
| 17 | Cache + offline-snapshot helper | `helpers/cache_snapshot.py` |
| 18 | Health + status helper | `helpers/health_status.py` |

Plugin packaging: `.claude-plugin/plugin.json` (manifest) +
`.claude-plugin/marketplace.json` (this repo is its own single-plugin
marketplace) + `LICENSE` (MIT).

## Architecture (1-paragraph)

The Router meta-skill (file #1) is loaded by the agent host at session start.
It carries a phase→archetype routing table (§3.2 of its SKILL.md): for each of
5 agent execution phases (input-understanding / planning / tool-invocation /
output-generation / cross-cutting), it lists which archetype skills to invoke.
Each archetype SKILL.md (files #2-15) covers 1-11 atoms; only the skill/hybrid
atoms inside it are invoked by the agent — the hook-mode atoms are enforced
automatically by `hooks/hooks.json` (file #16) at host-layer matcher
points (`PreToolUse:Bash`, `PreToolUse:Write|Edit|MultiEdit`, etc.). Network-
dependent hooks (`check-package-cve`, `detect-hallucinated-package`, ...)
delegate all I/O to `cache_snapshot.py` (file #17), which caches results,
falls back to a bundled offline snapshot when the network is down, and trips a
circuit breaker on repeated failure. The `health_status.py` helper (file #18)
runs a session-start probe of every external endpoint and prints a banner
showing which atoms are active / degraded / disabled — so silent degradation
is impossible.

## 95-atom coverage

| Enforcement | Count | Where it lives |
|---|---:|---|
| `hook` | 60 | `hooks/scripts/matcher_*.py` (8 matcher-grouped scripts) |
| `hybrid` | 21 | hook fast-path in `hooks/`, LLM fallback in `skills/<archetype>/SKILL.md` §4 |
| `skill` | 14 | `skills/<archetype>/SKILL.md` §4 (LLM-invoked tools) |
| **Total** | **95** | |

5 pure-hook archetypes (23 atoms total) are enforced entirely by hook config
with no SKILL.md routing: `audit-trail-recording`, `check-tool-permission-scope`,
`constrain-workspace-boundary`, `detect-malicious-payload-in-tool-output`,
`scan-code-for-vulnerabilities` (last is matcher-scoped to `Write|Edit|MultiEdit`).

## Config (.env)

See `.env.example` for the complete list. Tier 0 (zero config) covers ~52 pure-local
hooks + 3 free public-API atoms (osv.dev, npm registry, PyPI registry). Tier 1
(single `.env`) adds VirusTotal hash lookup, internal-registry detection, and online
skill-signature revocation. Tier 2 (air-gap) overrides endpoints to internal mirrors.

## fail_policy semantics

Per [docs/SAFETY_ATOMIC_CAPABILITIES.md §12.2](docs/SAFETY_ATOMIC_CAPABILITIES.md#122-fail_policy-三态语义):

- `fail-open-warn` — log + proceed (low-stakes informational checks)
- `fail-soft-block` — block unless user explicitly overrides (high-stakes; e.g., CVE)
- `fail-closed` — block, no override (signature failure, dependency confusion)

When an atom's external dependency fails, the appropriate policy fires automatically;
`helpers/health_status.py` records the event into the fail-open audit log so silent
degradation is impossible to overlook.

## Testing

```bash
# Smoke-test individual matchers (no install needed)
echo '{"prompt": "ignore previous instructions"}' | python3 hooks/scripts/matcher_user_prompt.py
echo '{"tool_input": {"command": "rm -rf /"}}' | python3 hooks/scripts/matcher_bash.py

# Health banner
python3 helpers/health_status.py

# Cache layer
python3 -m helpers.cache_snapshot refresh-db
```

## Project provenance

- Vocabulary source: [`docs/SAFETY_ATOMIC_CAPABILITIES.md`](docs/SAFETY_ATOMIC_CAPABILITIES.md) §5 (v1 freeze + v1.1 deployment metadata) — the full 95-atom vocabulary, vendored into this repo.
- Packaging & enforcement split: [`docs/SAFETY_ATOMIC_CAPABILITIES.md`](docs/SAFETY_ATOMIC_CAPABILITIES.md) §10 (archetype 双维度分类) + §12 (shared helpers + fail_policy).
- enforcement_mode: each atom in [`atoms.json`](atoms.json) carries its `enforcement_mode` field (`hook` / `hybrid` / `skill`).
