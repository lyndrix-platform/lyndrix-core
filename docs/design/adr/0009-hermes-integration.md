# ADR-0009: Integration of the external agent (Hermes) into the AI-Assistant plugin

* **Status:** Proposed — supervisor recommendation, owner confirmation D-7b
* **Date:** 2026-12-12 (revision 3; revision 2.2 deferred the decision to the end of H0)
* **Target decided:** the external agent moves completely into the plugin and stays the brain there, also for voice
  (owner decision D-7); an API bridge is not an end state. This ADR decides only *how* it gets there.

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
  * Long-term memory integration uses a separate memory service project (AGPL-3.0, API + worker +
    PostgreSQL/pgvector), run unmodified as a service.
  * Upstream supports several model providers; the plugin's runtime supports one.
  * Release cadence is very high (daily canaries; stable 1.0.x in December 2026).
* The AI-Assistant plugin already has an agent loop (Claude Agent SDK in the runner), sessions persisted in
  `ai_sessions`/`ai_messages`, approvals with a policy engine, SSE and an MCP endpoint.
* Hypotheses of revision 2.2, which the inventory H0 has since checked (result below): a deployment of the external agent may use an
  OpenAI-compatible endpoint (for example from a voice pipeline), a conversational chat-messenger bot, scheduled
  jobs, small memory files plus the external memory service, shell tools in some profiles, and tools that reach
  systems outside Lyndrix (home automation and similar). Which skills exist is not known before H0.
* The inventory H0 ran read-only on the owner's order (D-16, D-25). Its result, in neutral form:
  * every profile in regular use already runs on the supported model family (D-23);
  * the voice profiles use registry-style tools only: no skills, no memory, no schedules;
  * upstream-only built-in tools (browser, delegation and similar) are a marginal share of tool calls; the bulk of
    tool calls is a plain shell, in the chat operator profile;
  * one chat gateway carries traffic; the second messenger is unused (D-22);
  * the operator profile uses agent-created follow-up schedules, skills it edits itself, its memory files, and
    supervision of other agents through a terminal multiplexer;
  * real plugin upgrades by the external agent happen through the REST API, not through the MCP tool;
  * some per-person profiles on another provider are dormant, and some components carry no traffic (D-36);
  * a voice latency baseline was measured; it is the reference of the H3 latency gate.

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

**Recommended: C-scoped, staged by profile class** (owner confirmation D-7b). Rebuild on the plugin runtime and
move profile classes one after another:

1. the voice house profile and the API consumers (each consumer on its own endpoint key and rate limit;
   `chat/completions` only; callers of other API shapes move to the plugin run API or `chat/completions`);
2. the elevated voice profile, as a per-user voice sub-profile; **no shell on any voice profile**;
3. the chat operator profile last, after its prerequisites: the gateway adapter under a lease, bounded agent-created
   schedules (`assistant_schedule_followup`), profile-scoped skills (D-35), memory import after the owner's review,
   the engineering environment I10b (remote development host, brokered SSH key, approvals on), and supervision
   through workspaces and tasks (I10) and agent-to-agent messages instead of a raw terminal multiplexer.

**Fallback.** The managed upstream worker (B) is only a **time-boxed fallback for the operator profile**, used if
the operator profile's building blocks miss their increments; all B constraints above apply and it has a written
exit date. A stays rejected.

**D-29.** Nothing changes for the external agent or its tool clients until the owner accepts the proof of concept
(I1, I9, I6, I6b, I4b). Then the revision 2.2 mechanism applies (expiry at the cut-over date, audited extension), and
every tool-gateway client gets its own endpoint key before H5.

**Facts that would change the recommendation:** unreviewed skill self-editing must continue; terminal-multiplexer
supervision must keep working through the cut-over; a second messenger becomes active; the latency gate of H3 fails.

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

**Evaluation against the inventory (revision 3).**

| Criterion | Result | Favours |
|---|---|---|
| Gateways in use | the voice endpoint and one chat gateway carry traffic | C-scoped |
| Upstream built-in tools | browser and delegation tools are a marginal share; shell only in the operator profile | C-scoped (shell → I3c, I10, I10b) |
| Schedules | agent-created schedules only in the operator profile | C-scoped with bounded follow-up schedules (I11) |
| Skills | none in the voice profiles; self-edited skills in the operator profile | C-scoped if profile-scoped skills (D-35) are accepted; otherwise this row favours the fallback |
| Memory backend | none in the voice profiles; memory files in the operator profile | C-scoped (import after review; external memory service optional through `MemoryProvider`) |
| External tools in use | reachable as MCP servers or REST APIs | C-scoped (I4b) |
| Model/provider | every profile in regular use on the supported family | C-scoped |
| Voice latency | baseline measured | decided in H3 (gate: p95 not above the baseline by more than 0.5 s) |
| Resources | to be confirmed in the H1 shadow against the per-run limits | open |
| Effort | missing blocks are planned in I10, I10b and I11 | C-scoped |

## Consequences

* C-scoped: increments I9–I11, I4b and (for the operator profile) I10b deliver the building blocks; H1–H6 move
  the profile classes in the order above, after the PoC is accepted; the container and its repository definition are
  removed in H6. Items not moved are retired (D-36).
* B (fallback for the operator profile only): an exit plan and date are mandatory; every constraint above must hold
  before a gateway moves.
* Either way: one consumer per bot token, one owner per schedule (schedules run on behalf of their owner on the
  plugin); credentials move through intake grants without rotation unless the owner orders it (D-8).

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
* One of the "facts that would change the recommendation" above becomes true.
* A feature in daily use turns out to need more than the planned increments.
* The bridge (if B) reaches its exit date.

## Links

* Upstream repository README "hermes-agent" (NousResearch, GitHub), sections "License" and "Documentation"
* Upstream guide "Python library" (repository docs, `docs/guides/python-library.md`) and contributor guide
  `AGENTS.md` ("internal paths are not API")
* Upstream docs pages "Messaging Gateway", "Memory", "Skills System", "Cron Scheduling", "Security"
* [assistant-agents.md](../assistant-agents.md), [security-model.md](../security-model.md) §1, §11
* [ADR-0007 placement](0007-assistant-placement.md), [ADR-0008 execution backend](0008-execution-backend.md)
* Security review 1 C5, M6, H11, W7; architecture review 1 B2
* Security review 2 S2-M15, S2-M18; architecture review 2 A2-M8, A2-M9, A2-m10
* [ADR-0013](0013-voice-on-the-phone.md) (voice sub-profiles), [index.md §4](../index.md#4-integrated-plan) (PoC milestone, H steps)
