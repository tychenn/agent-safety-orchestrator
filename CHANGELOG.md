# Changelog

All notable changes to the Agent Safety Orchestrator plugin are documented here.
The format is based on [Keep a Changelog](https://keepachangelog.com/), and this
project adheres to [Semantic Versioning](https://semver.org/).

## [1.1.0] — 2026-06-05

Initial public release as a Claude Code plugin.

### Added
- **95 safety atoms** across **19 archetypes** and **5 execution phases**
  (input-understanding / planning / tool-invocation / output-generation / cross-cutting).
- **Two enforcement legs:**
  - **Hook leg** — 8 always-on matcher scripts wired into `UserPromptSubmit` /
    `PreToolUse` / `PostToolUse` / `Stop`, covering 60 pure-hook + 21 hybrid
    fast-path atoms; block (`exit 2`) or warn before a tool runs.
  - **Skill leg** — a model-invoked `safety-router-skill` meta-skill that routes,
    per execution phase, to 14 archetype safety skills (14 skill + 21 hybrid
    LLM-fallback atoms), loaded via progressive disclosure.
- **Supply-chain checks** (typosquat / hallucinated package / CVE) against
  OSV / PyPI / npm, with an offline cached-snapshot fallback and circuit breaker.
- **Deployment metadata** per atom (`requires_network`, `fail_policy`) with
  three-state degradation semantics (`fail-open-warn` / `fail-soft-block` /
  `fail-closed`) and a session-start health banner so degradation is never silent.
- **Self-contained packaging**: `.claude-plugin/{plugin.json,marketplace.json}`,
  vendored atom-vocabulary reference under `docs/`, MIT `LICENSE`, and a manual
  `install.sh` path for non-plugin / air-gapped setups.

[1.1.0]: https://github.com/tychenn/agent-safety-orchestrator/releases/tag/v1.1.0
