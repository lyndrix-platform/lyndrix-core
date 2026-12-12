# ADR-0009: Integration of the external agent (Hermes) into the AI-Assistant plugin

* **Status:** proposed – owner decision after H0 (owner decision D-7)
* **Date:** 2026-12-12 (revision 2.2)

## Context

* Requirement (assignment part 3): integrate the external agent **natively into the plugin, not through an
  API**, replace its container **completely**, build on the existing AI-Assistant plugin and **invent nothing
  parallel**. Until the cut-over the container stays live and unchanged.
* Upstream facts (public repository and documentation, see Links):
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
  * Upstream supports several model providers; the plugin's runtime supports one.
  * Release cadence is very high (daily canaries; stable 1.0.x in December 2026).
* The AI-Assistant plugin already has an agent loop (Claude Agent SDK in the runner), sessions persisted in
  `ai_sessions`/`ai_messages`, approvals with a policy engine, SSE and an MCP endpoint.
* Hypotheses that the inventory H0 establishes or refutes: a deployment of the external agent may use an
  OpenAI-compatible endpoint (for example from a voice pipeline), a conversational chat-messenger bot, scheduled
  jobs, small memory files plus the external memory service, shell tools in some profiles, and tools that reach
  systems outside Lyndrix (home automation and similar). Which skills exist is not known before H0.
* The inventory H0 runs at the start of the program, in parallel with G0 (D-25), so this decision can shape I11
  and H1 and, if needed, the workload kinds of [ADR-0008](0008-execution-backend.md).

## Options considered

1. **A – embed upstream as a library in the plugin process.** Rejected: no supported packaging, internal paths
   not API, dependency and Python version collision with core, process-global registry, synchronous loop, and
   agents with shell tools inside the process that holds the core's DB and Vault access (trust model statement 2).
2. **C-scoped – extend the plugin's existing runtime** with the building blocks actually in use: memory,
   skills and schedules tables, a conversational gateway adapter, the OpenAI-compatible endpoint, profile
   prompts, tools through the registry, external tools through the external tool connector (I4b, D-21); keep the
   external memory service as a tool-backed service.
   * \+ The only option that satisfies "native, not through an API", "container replaced" and "nothing
     parallel" together; one runtime, one session store, one policy point, one audit.
   * \+ Data in the Lyndrix DB and Vault (D-14).
   * − We own every feature; upstream-only features not rebuilt are lost (self-editing skills, many adapters,
     delegation, other model providers). A second messenger gateway is dropped unless H0 shows use (D-22);
     profiles on another provider's models move to supported models or are retired (D-23). Cost depends on what
     H0 shows in use, not on upstream's full feature set.
3. **B – managed upstream worker** (upstream image run as a workload on the one execution backend, configured by
   the plugin). Only as a **time-boxed bridge**.
   * \+ Keeps upstream-only features during the bridge.
   * − Second permanent runtime and session store; policy enforced twice; upstream built-in tools (terminal,
     file, browser, delegation, cron) execute inside the worker and bypass the Lyndrix broker; supply-chain
     exposure to a fast-moving project.
   * − Messenger gateway tokens are **disclosed to the worker**: a bot gateway authenticates inside its own
     protocol, not through an HTTP header the egress proxy could add. Hence: no gateway on shell-capable profiles.
   * − On the Docker backend the core **does** hold workload-create rights on the runner host (it holds the
     container-engine socket, [security-model.md §1](../security-model.md#1-trust-model)). A separate minimal
     provisioning controller applies only to a later Kubernetes backend.
   * Constraints if chosen: image built from a pinned **digest** with pinned plugins; no runtime plugin or
     skill installs; toolset allow-lists per profile; shell tools only in sandboxed engineering workloads without
     gateway channels; per-domain memory isolation (one memory workspace and key per security domain, or none for
     personal profiles); model and HTTP-header credentials only through the egress proxy; a written exit date.

## Decision

**Deferred to the end of H0.** Lean: **C-scoped**. B only as a time-boxed bridge if the H0 inventory crosses the
thresholds below. A is rejected now.

**Decision criteria.** This is the one criteria table; [assistant-agents.md §5.3](../assistant-agents.md#53-decision-criteria)
references it. Evidence comes from the H0 inventory ([assistant-agents.md §5.4](../assistant-agents.md#54-h0-inventory)).
"Window" = the H0 observation window (14 days, or the period of the owner's export).

| Criterion | Evidence (H0) | Favours C-scoped if | Favours B (bridge) if |
|---|---|---|---|
| Gateways in use | connected channels, messages per channel in the window | the voice endpoint and at most one chat bot carry traffic | two or more messenger gateways each carry ≥ 1 message per week and must move at cut-over |
| Upstream built-in tools actually called | tool-call counts per profile | browser and delegation tools are ≤ 5 % of tool calls; shell/file only in the engineering profile | > 5 % of tool calls are browser or delegation tools, in two or more profiles |
| Schedules | count, creator, delivery target | ≤ 3 agent-created schedules | > 3 agent-created schedules |
| Skills | count; skills loaded in the window; self-edits | ≤ 10 skills loaded, none self-edited in the window | > 10 skills loaded, or a self-edited skill loaded weekly |
| Memory backend | profiles with the external service on; upstream-only memory features called | files plus the external service through a tool cover every call | upstream-only memory features called in two or more profiles |
| External tools in use | external tools called (names, counts) | every external tool used weekly is an MCP server or REST API the external tool connector (I4b) can reach | one or more external tools used weekly that the connector cannot reach |
| Model/provider | model and auth mode per profile | every profile runs on, or can move to, a supported model (D-23) | a profile used weekly needs another provider's feature with no supported equivalent |
| Voice latency | p50/p95 per turn on the current path | the plugin endpoint's p95 in shadow (H3) is within the current p95 + 0.5 s | only the upstream path meets that budget |
| Resources | CPU and memory per profile under load (H0); worker figures under option B measured in H0 | the per-run limits of [assistant-platform.md §4.3](../assistant-platform.md#43-execution-backend) (chat 1 CPU / 1 GiB, task and coding 2 CPU / 4 GiB) cover the observed load | a profile used weekly needs more than those limits and cannot be split |
| Effort | building blocks still missing after I11 | ≤ 2 increments | > 2 increments |

The owner weighs the rows. A row that favours B is a reason to consider B as a time-boxed bridge, not an
automatic choice.

## Consequences

* C-scoped: increments I9–I11 and I4b deliver the building blocks; H1–H6 move profiles; the container and its
  repository definition are removed in H6.
* B: an exit plan and date are mandatory; every constraint above must hold before a gateway moves.
* Either way: one consumer per bot token, one owner per schedule (schedules run on behalf of their owner on the
  plugin), credential rotation per D-8.

## Security notes

* No Lyndrix credential or undisclosed secret in any agent process (both options); under B the gateway tokens of
  a profile are the stated exception, which is why such a profile has no shell tools.
* Under B, approvals for upstream built-in tools are not Lyndrix approvals; that is why shell is restricted to
  sandboxed engineering workloads and gateways never reach such a profile.
* The external memory service needs per-domain isolation before personal profiles use it.
* External tools reached through the connector are untrusted input; their credentials stay in the connector or go
  through `allowed_uses`, never into a container.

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
* Security review 1 C5, M6, H11, W7; architecture review 1 B2
* Security review 2 S2-M15, S2-M18; architecture review 2 A2-M8, A2-M9, A2-m10
