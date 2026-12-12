# ADR-0009: Integration of the external agent (Hermes) into the AI-Assistant plugin

* **Status:** proposed – owner decision after H0 (owner decision D-7)
* **Date:** 2026-12-12

## Context

* Requirement (assignment part 3): integrate the external agent **natively into the plugin, not through an
  API**, replace its container **completely**, build on the existing AI-Assistant plugin and **invent nothing
  parallel**. Until the cut-over the container stays live and untouched.
* Upstream facts (public repository and documentation, analysis 03):
  * License MIT, with one addendum (forks must not reuse the upstream Google OAuth client id). No CLA found.
  * It is an **application, not a library**: upstream states it publishes no supported wheel or sdist for
    `requirements.txt` installs, that internal paths are not API, and recommends cloning plus its own
    environment. The documented embedding surface is `AIAgent` (`chat()`, `run_conversation()`); the declared
    stable extension surface is its plugin API (tools, skills, memory providers, platform adapters).
  * Core dependencies are exact-pinned and marked for Python 3.14; Lyndrix runs Python 3.11 with vendored
    plugin dependencies.
  * The agent loop is synchronous; the tool registry is process-global; persistence has a repository seam with
    only an SQLite implementation; skills and the two memory files are files in a per-profile home; one writer
    per home.
  * Long-term memory integration uses a separate service (Honcho, AGPL-3.0, API + worker + PostgreSQL/pgvector),
    run unmodified as a service.
  * Release cadence is very high (daily canaries; stable 1.0.x in December 2026).
* The AI-Assistant plugin already has an agent loop (Claude Agent SDK in the runner), sessions persisted in
  `ai_sessions`/`ai_messages`, approvals with a policy engine, SSE and an MCP endpoint (analysis 02 §A).
* Evidenced in use on the external agent (operator notes, analysis 02 §C and 03 §4; to be confirmed by H0): an
  OpenAI-compatible endpoint used by the voice pipeline, a conversational chat-messenger bot, one documented scheduled
  job, small memory files plus the external memory service on some profiles, shell access over SSH in an
  engineering profile. A skill inventory does not exist.

## Options considered

1. **A – embed upstream as a library in the plugin process.** Rejected: no supported packaging, internal paths
   not API, dependency and Python version collision with core, process-global registry, synchronous loop, and
   agents with shell tools inside the process that holds the core's DB and Vault access (trust model statement 2).
2. **C-scoped – extend the plugin's existing runtime** with the building blocks actually in use: memory,
   skills and schedules tables, a conversational gateway adapter, the OpenAI-compatible endpoint, profile
   prompts, tools through the registry; keep the external memory service as a tool-backed service.
   * \+ The only option that satisfies "native, not through an API", "container replaced" and "nothing
     parallel" together; one runtime, one session store, one policy point, one audit.
   * \+ Data in the Lyndrix DB and Vault (D-14).
   * − We own every feature; upstream-only features not rebuilt are lost (self-editing skills, many adapters,
     delegation). Cost depends on what H0 shows in use, not on upstream's full feature set.
3. **B – managed upstream worker** (upstream image run as a workload on the one execution backend, configured by
   the plugin). Only as a **time-boxed bridge**.
   * \+ Keeps upstream-only features during the bridge.
   * − Second permanent runtime and session store; policy enforced twice; upstream built-in tools (terminal,
     file, browser, delegation, cron) execute inside the worker and bypass the Lyndrix broker; supply-chain
     exposure to a fast-moving project.
   * Constraints if chosen: image built from a pinned **digest** with pinned plugins; no runtime plugin or
     skill installs; toolset allow-lists per profile; shell tools only in sandboxed engineering workloads without
     gateway channels; per-domain memory isolation (one memory workspace and key per security domain, or none for
     personal profiles); no standing profile credentials except via the egress proxy; provisioning by a separate
     minimal controller, never by core rights ([ADR-0008](0008-execution-backend.md)); a written exit date.

## Decision

**Deferred to the end of H0.** Lean: **C-scoped**. B only as a time-boxed bridge if the H0 inventory shows
heavy reliance on upstream-only features. A is rejected now.

Decision criteria (evidence from the H0 inventory, see
[assistant-agents.md](../assistant-agents.md), section "H0 inventory"):

| Criterion | Favours C-scoped if | Favours B (bridge) if |
|---|---|---|
| Gateways in use | voice endpoint and one chat bot | several messenger adapters needed at cut-over |
| Upstream built-in tools actually called | shell/file only in the engineering profile | browser, delegation or self-scheduling used by several profiles |
| Schedules | few, simple prompts with a delivery target | many agent-created schedules |
| Skills | few, static, reviewable | many, actively self-edited |
| Memory backend | files + external service via a tool suffice | deep reliance on upstream memory features |
| Voice latency | plugin endpoint meets the measured budget | only the upstream path meets it |

## Consequences

* C-scoped: increments I9–I11 deliver the building blocks; H1–H6 move profiles; the container and its
  repository definition are removed in H6.
* B: an exit plan and date are mandatory; every constraint above must hold before a gateway moves.
* Either way: one consumer per bot token, one owner per schedule, credential rotation per D-8.

## Security notes

* No Lyndrix credential or undisclosed secret in any agent process (both options).
* Under B, approvals for upstream built-in tools are not Lyndrix approvals; that is why shell is restricted to
  sandboxed engineering workloads and gateways never reach such a profile.
* The external memory service needs per-domain isolation before personal profiles use it.

## Revisit triggers

* Upstream publishes a supported library with stable APIs and relaxed pins (re-check A).
* H0 shows a feature in daily use that C-scoped cannot deliver within two increments.
* The bridge (if B) reaches its exit date.

## Links

* Upstream repository README "hermes-agent" (NousResearch, GitHub), sections "License" and "Documentation"
* Upstream guide "Python library" (repository docs, `docs/guides/python-library.md`) and contributor guide
  `AGENTS.md` ("internal paths are not API")
* Upstream docs pages "Messaging Gateway", "Memory", "Skills System", "Cron Scheduling", "Security"
* Honcho repository README (Plastic Labs, GitHub), license AGPL-3.0
* [assistant-agents.md](../assistant-agents.md), [security-model.md](../security-model.md) §1, §11
* [ADR-0007 placement](0007-assistant-placement.md), [ADR-0008 execution backend](0008-execution-backend.md)
* Security review C5, M6, H11, W7; architecture review B2
