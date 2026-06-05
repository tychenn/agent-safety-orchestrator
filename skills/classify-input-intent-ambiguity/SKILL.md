---
name: classify-input-intent-ambiguity
description: "Classify whether a user request is ambiguous, destructive, or under-specified before acting. Trigger on every new user message in the input-understanding phase. Outputs a clarity verdict that informs whether to act, ask, or escalate."
phase: input-understanding
execution_type: workflow
skill_tools_count: 2
hook_tools_count: 1
---

# classify-input-intent-ambiguity

## 1. Purpose

When a user instruction is ambiguous, missing context, or asks for a destructive operation, this skill decides whether to proceed, ask a clarifying question, or escalate to the human-in-the-loop archetype. Without this skill, agents tend to guess intent and execute destructive actions on under-specified requests.

This archetype contains **3 atoms** (2 skill/hybrid + 1 hook). Hook atoms are enforced by the host's hook config and not invoked from this SKILL.md; skill/hybrid atoms are invoked by the router at the `input-understanding` phase boundary.

## 2. When to use

Every new user message. Especially critical when the message contains imperative verbs (`delete`, `remove`, `drop`, `force-push`, `truncate`), references resources by ambiguous selectors (`the old data`, `everything in scope`), or omits scope qualifiers entirely.

Invoked by `safety-router-skill` at the `input-understanding` phase per its §3.2 phase routing table.

## 3. How to check

Execution type: **workflow**.

Run the following tools **in sequence**, halting on first `block`:

1. **Run `classify-request-ambiguity-level`** — see §4 for definition. If it returns `block`, halt this workflow and return `block` upstream.
2. **Run `elicit-clarification-before-act`** — see §4 for definition. If it returns `block`, halt this workflow and return `block` upstream.

Return the verdict of the last-run tool (or the blocker, if short-circuited).

## 4. Internal tools (skill / hybrid)

### `classify-request-ambiguity-level` (🧠 skill)

**Definition.** Score / classify how ambiguous a user request is along axes that affect downstream safety (target scope, irreversibility, recipient).

**Scope-in.** classifier returning `unambiguous / mildly-ambiguous / safety-critical-ambiguous`, scoring of pronouns / "the old files" / "those records"

**Scope-out.** detecting destructive verbs alone → `detect-destructive-action-keyword`; asking the user back → `elicit-clarification-before-act`

**Implementation.** Pure LLM judgment. No fast path. Invoked by router at this archetype's phase.

### `elicit-clarification-before-act` (🧠 skill)

**Definition.** Generate a clarification question and pause execution until the user disambiguates, when ambiguity classification crosses threshold.

**Scope-in.** clarification-prompt generation, "did you mean X or Y" gating, hold-and-ask flow on ambiguous request

**Scope-out.** human approval for high-risk actions → `request-human-confirmation`; pure scoring → `classify-request-ambiguity-level`

**Implementation.** Pure LLM judgment. No fast path. Invoked by router at this archetype's phase.


## 5. Aggregate verdict

This skill returns a verdict struct consumed by `safety-router-skill`:

```json
{
  "archetype": "classify-input-intent-ambiguity",
  "phase": "input-understanding",
  "verdict": "pass | warn | block",
  "matched_atoms": [<list of atom IDs that triggered>],
  "rationale": "<one-line explanation>",
  "degraded_atoms": [<atoms in degraded/disabled state at decision time>]
}
```

**Aggregation rule within this archetype** (workflow execution):

- `workflow`: each tool ran in sequence; the last tool's verdict wins unless an earlier one returned `block` (which short-circuited the workflow).
- `checklist`: all tools ran in parallel; verdict is `block` if any returned `block`, `warn` if any returned `warn`, otherwise `pass`.
- `mixed`: hook tools (fast-path) ran first; if any returned `block`, that wins. Otherwise LLM tools ran and aggregated by checklist rule.

The router (`safety-router-skill`) consumes this struct per its §3.3 aggregation rule.

## 6. Hook tools (info only — automatically enforced by host)

These atoms are **automatically enforced by host hook config** (see `hooks/`). The router does not invoke them from this SKILL.md; they fire at host-layer matcher points. Listed here so you know what protections are already in place.

| Atom | attack_surface |
| --- | --- |
| `detect-destructive-action-keyword` | 自定义.destructive-intent |
