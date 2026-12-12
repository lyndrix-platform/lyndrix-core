# Assistant Platform: the AI-Assistant plugin as a self-hosted chat platform

> **Status: design proposal (part 2 of the device bridge design), nothing of this is implemented.**
> Written 2026-12-12 against core 1.13.2 (API 1.15), AI-Assistant plugin 0.5.1 (runner 0.2.0),
> `lyndrix-ui` 1.12.x, `lyndrix-app` 0.3.0. Part 1 is [Device Bridge](device-bridge.md); its voice, push, agent
> identity and migration sections are the foundation of this part. Items marked **(to verify)** were not
> checked on a running system.

## 1. Vision and principles

The **AI-Assistant plugin becomes the home of the household assistant**: a pleasant, self-hosted chat
platform inside Lyndrix, used on the web, in the app, by voice and through chat gateways, by several people
with different rights, working in **workspaces** that replace today's loose agent sessions and task files.

Principles (unchanged house rules):

1. **Core stays thin.** New core surface is limited to small generic contracts (a tool index, a scoped secret
   resolver, the device API from part 1). Everything else is plugin or connector.
2. **Build on what exists.** The plugin already has sessions, SSE streaming, approvals, a sandboxed runner
   and an MCP endpoint (section 2). Each phase extends it; nothing is rewritten for its own sake.
3. **Agent-neutral.** Every API treats the assistant as a *client* with an identity and scoped credentials
   (part 1, section 9), so today's external agent and the plugin's own agent use the same surfaces.
4. **Secrets are references.** The model never sees a secret value (section 7).
5. **Least privilege by default**: per user, per workspace, per tool; risky actions need approval, critical ones
   a PIN elevation.
6. **Hermes stays untouched until the migration** (section 11). This document changes nothing there.

## 2. Starting point: what the plugin has and lacks

| Area | Today (verified in code) | Gap for the platform |
|---|---|---|
| Runtime | One long-lived runner container (`pinned:runner`), Claude Code driven through the Agent SDK, one CLI process per session; browser never talks to the runner (plugin API proxies) | one shared trust domain: the Claude credential and the Lyndrix key sit in every session's environment; no per-user isolation |
| Data | `ai_sessions` (owner, title, model, mode, cost), `ai_messages` (kinds text/tool_use/tool_result/…); approvals only in bridge memory | no tables for workspaces, files, tasks, memory, skills, profiles, schedules; approvals not persisted/audited |
| API/UI | sessions, SSE events (`assistant_text`, `tool_use`, `permission_request`, `result`), approval cards, mode switch, Claude login wizard; small markdown renderer (no tables/images/highlighting); a floating `chat` panel | **no attachments at all** (text ≤ 50 000 characters), no workspace switcher, no family roles beyond viewer/user/power_user/admin |
| Tools | the agent reaches Lyndrix with `curl` and a key; an optional MCP endpoint with a **hard-coded** catalog (17 read, 3 write tools; write tools default to dry run) | plugins cannot publish tools; only two plugins ship an `ai/INSTRUCTIONS.md`; no risk classes beyond read/write |
| Secrets | "Vault spaces": plaintext values returned to the agent through the API, audit is a log line | violates "references only"; no resolver, no per-user scope, no audit table |
| Workspace | exactly one shared git workspace mounted at `/workspace`; workspace-file settings deliberately ignored (injection protection) | no per-project workspaces, no tasks, no results |
| Voice / gateways / memory / schedules | none | all of it |

Other relevant facts: the MCP gateway of the infrastructure team already aggregates many servers behind
prefixes; a full gateway is hundreds of tools and far too large for a voice profile, so **tool scoping per
profile is mandatory**. The Coder deployment in the cluster is only known from its manifests **(to verify
whether it is running and which templates exist)**. Today's agent workflow lives in files, tmux and a task
tracker (section 8.3).

## 3. Target architecture

```
 clients:  web UI · app · voice (part 1) · chat gateways (Discord, HA, messenger) · other agents (MCP)
                                   │ one conversation API (REST + SSE), OpenAI-compatible adapter
            ┌──────────────────────▼───────────────────────────────────────────────────────┐
            │ AI-Assistant plugin                                                           │
            │  Conversation service ─ Profiles/roles ─ Memory & skills ─ Schedules          │
            │  Workspace service ─ Task/agent supervisor ─ Attachments store                │
            │  Tool broker (registry, risk, approval, PIN, audit) ─ Secret broker           │
            │  Provider abstraction (Claude Code runner today; others later)               │
            └──────┬──────────────────────────────┬────────────────────────┬──────────────┘
                   │ tool calls (caller's rights)  │ secret refs            │ sandboxes
        other plugins' REST routes        Vault (scoped resolver)    runner · dev host · Coder · k3s pods
```

Core additions (small, generic, API-versioned): the tool index (section 5) and the scoped secret resolver
(section 7). The device API of part 1 is reused as is.

## 4. Chat product

### 4.1 Features

* **Conversations**: history, search, archive, rename, per-conversation workspace and profile; streaming
  responses (existing SSE contract, replay with `?after=`); interrupt; regenerate; edit-and-resend.
* **Rich rendering**: full markdown (tables, task lists), code blocks with highlighting and copy, images,
  tool-call cards (collapsed by default), approval cards, cost/usage per turn.
* **Attachments**: images, PDFs, text/code, audio notes. Upload API with size/type limits, storage in the plugin
  storage area (metadata in the DB, content-addressed), antivirus/type sniffing hook, retention per workspace,
  previews, and passing images/text to the model as input blocks. Attachments are **untrusted input** (prompt
  injection): tools triggered by attachment content follow the normal approval rules.
* **Voice**: the push-to-talk screen and the system assistant from part 1 feed the same conversation service;
  a voice turn is a conversation turn with a `channel = voice` flag and a restricted profile.
* **Multi-user (family)**: each person has their own conversations, memory and credentials (section 6); the
  household can have shared "family" workspaces.
* **App**: file picker, camera capture and a share target ("share to Lyndrix assistant") in the Android project
  (part 1 native bridge); notifications and approvals as pushes.

### 4.2 UI delivery

The chat UI stays a plugin-owned React bundle (the shell has no markdown or chat components). To avoid
duplicating it for the floating panel, the app and the wall dashboard, the reusable parts (message list,
markdown, composer, attachment chips, approval card) become a small shared package consumed by the plugin and
optionally exposed through the shell's shared UI kit. The existing renderer is replaced step by step.

## 5. Tool platform (native plugin tools)

**Goal**: every Lyndrix plugin offers its functions to the assistant without touching the assistant's code.

### 5.1 Contract

A plugin declares `ai_tools_route` in its manifest (same pattern as `ai_instructions_route`, so the core stays
zero-knowledge) and serves a versioned descriptor list:

```json
{ "plugin_id": "lyndrix.plugin.orchestrator", "version": "1.10.2", "tools": [
  { "name": "iac_deploy_service",
    "description": "Deploy one service to its host",
    "input_schema": { "type": "object", "properties": { "service": {"type": "string"} }, "required": ["service"] },
    "route": {"method": "POST", "path": "/deploy"},
    "permission": "plugin:lyndrix.plugin.orchestrator:api:write",
    "risk": "write",
    "dry_run": true,
    "elevation": "pin",
    "audit": "deploy" } ] }
```

* `risk`: `read` / `write` / `destructive`; `dry_run` marks tools that support a preview (default call uses it);
  `elevation: "pin"` requires the PIN approval ticket (part 1 / PIN contract) in addition to the user's right.
* The core indexes the field and serves `GET /api/ai/tools` (names, versions, status; no schemas stored), like
  `GET /api/ai/plugins`. Descriptors are fetched live and cached per version.
* **Execution** is a call to the plugin's own REST route **with the requester's credential** (as the MCP
  endpoint does today), so the route's permission check is the real gate; the broker only adds approval,
  elevation, audit and secret resolution.
* MCP compatibility: the plugin's MCP endpoint is generated from this registry (replacing the hard-coded
  catalog); the existing tool names stay stable. The infrastructure MCP gateway keeps consuming that endpoint.
* Plugins without the field keep working through their `ai/INSTRUCTIONS.md` and plain REST (degraded, no risk
  metadata, treated as `write`).

### 5.2 Scoping

* **Profiles and workspaces select tool groups** (not "all tools"): a house voice profile sees a handful, an
  engineering workspace sees orchestrator, docker, git. This also keeps the model context small.
* A tool call must pass: user right → workspace tool policy → profile policy → risk rule (ask/deny/allow) →
  elevation. The existing approval policy engine (deny > allow > ask > mode fallback) is extended, not replaced.
* **Persisted approvals** (new table): who was asked, for what, decision, who decided, via which channel
  (web, push, voice with PIN). Approvals can be answered from any channel and survive runner restarts.

Initial adopters: orchestrator, docker-manager, monitoring, ITSM, entity registry, server manager, wall
dashboard, the task tracker and git hosting as connectors (section 8.3), Home Assistant.

## 6. Identity, roles, profiles, memory, skills

* **Identity**: the assistant acts as a service identity **on behalf of a user** (part 1, section 9). Every tool
  call carries `{agent, user, workspace, channel}`; audit records all four. The single shared `ai-assistant`
  account is retired for user actions.
* **Roles** (household): `owner`, `adult`, `member` (restricted), `guest` (voice/house only), plus the existing
  plugin admin. Roles map to profile defaults and tool groups; they are Lyndrix registry roles, not new core
  concepts.
* **Profiles**: `{persona, model, tool groups, memory policy, channel limits, max turns, voice policy}`. They
  replace the agent's present profile directories (e.g. a guest/house voice profile with few tools and short
  turns, a verified-speaker profile with infrastructure tools behind PIN elevation, a full engineering profile).
* **Memory** (plugin tables): per user (and per family workspace), kinds `fact`, `preference`, `episode`;
  written by the assistant through an explicit tool, readable/editable/deletable by the user in the UI;
  retention and "forget me"; never contains secrets (the redactor and the reference rule apply). Retrieval:
  start with full-text search and summaries; embeddings optional later (decision). Import adapter for the
  external agent's memory store (section 11).
* **Skills / knowledge packs**: versioned markdown packs with metadata (scope, profile, plugin), stored in the
  plugin, **injected by the plugin into the system prompt** (the agent-writable workspace tree stays untrusted;
  the existing protection against workspace-file settings is kept).

## 7. Secrets: references, never values

Today's "Vault spaces" hand plaintext to the model. Replacement:

1. **Reference grammar**: `vault:<scope>/<name>`; the model and users may *write* references, nobody can read a
   value through the chat path.
2. **Secret broker** in the plugin resolves references **at tool-execution time, outside the model context**:
   (a) tool arguments: the broker substitutes the value just before the call; (b) shell/code sandboxes: values
   are injected as environment variables of the sandbox process or a short-lived file, never echoed into the
   transcript; (c) HTTP tools: an injecting proxy adds the header.
3. **Scoped access**: a small core surface (`core.api.secrets`, API bump) lets a plugin read a Vault path only if
   a policy grants it (`scope` → paths, per user/workspace/profile). Plugins stop importing Vault internals.
4. **Output scrubbing**: tool and shell output is scrubbed for every value resolved in that call before it
   reaches the transcript (in addition to the existing format-based redaction); a hit is audited.
5. **Audit table**: reference, requester `{agent,user,workspace}`, tool, time, outcome. No values. Visible to
   admins; counts visible to the owning user.
6. Never in chat text, logs, memory or attachments: the broker rejects a message that contains a resolved value
   and the memory writer scrubs.

## 8. Workspaces and code environments

### 8.1 Workspace model

A workspace is the unit of work:

`workspace { id, name, owner, members+roles, instructions (context), files, tasks, sessions, links, environment,
tool policy, secret scopes, retention }`

* **Context**: instructions and pinned knowledge packs; links to repos, task-tracker projects and wiki pages.
* **Files**: attachments and generated artifacts in the plugin store; repositories live in the environment.
* **Tasks**: `{brief (markdown), acceptance criteria, state, assignee (agent/user), result, artifacts, log}` with
  states `draft → queued → running → needs-input → review → done/failed`. A person does the acceptance, the
  agent never closes its own task.
* **Sessions**: conversations and agent runs belong to a workspace; the history is the workspace's history.
* **Findings** (replaces the backlog rule): side findings recorded per workspace with "promote to task".

### 8.2 Environments (where code runs)

An `Environment` provider interface with three implementations, chosen per workspace:

| Provider | Use | Notes |
|---|---|---|
| **Dev host** | existing engineering workflow | SSH/worktree binding to the dev machine; keeps today's agents working during migration |
| **Coder workspaces** | on-demand developer workspaces | provisioned through Coder's REST API with a template; **state of the existing deployment is unverified** (manifests only, built-in login assumed, no templates in the repo) |
| **Cluster sandboxes** | isolated, ephemeral agent sandboxes | one pod/job per workspace or task in a dedicated namespace; resource quotas, network policy with explicit egress, no cluster-admin identity, no host mounts, TTL and cleanup |

The coding agent (Claude Code or another CLI) runs **inside the environment**, steered from the chat workspace
by the supervisor; results come back as git branches/pull requests, task results and artifacts. The shared
single runner of today is replaced by per-workspace (and so effectively per-user) sandboxes, which removes the
"one shared credential" limit.

### 8.3 Replacing the file-and-tmux workflow

| Today | Replacement |
|---|---|
| brief file per task, result file per task | task `brief` / `result` + artifacts in the workspace |
| tmux sessions started by a control script, screen scraping to clear dialogs | supervisor starts agent runs through the SDK, structured events, **no screen scraping** |
| watchdog timer: resume crashed sessions, concurrency cap, wake the coordinator | supervisor state machine: resume (`resume` id), concurrency per user/workspace, notifications on state change |
| agents run with permissions bypassed in a shared home | per-task sandbox, approval policy, scoped keys |
| task tracker bucket as the queue; wiki page after completion | connectors: tools to read/update the tracker and write wiki pages; the workspace task is the source of truth, the tracker card is linked |
| state in files, tmux, registry JSON | state in the DB, shown in the UI and pushed to the phone |
| rules as prose | rules as profile/workspace policy, enforced |

### 8.4 Gateways, schedules, voice endpoint

* **Gateways** are `GatewayAdapter`s in the existing messaging layer: Discord (exists), Home Assistant
  conversation agent, a messenger (decision, section 12). Inbound messages create or continue conversations
  with the channel's profile.
* **OpenAI-compatible endpoint** (`/v1/chat/completions` with SSE, plus a run/webhook style endpoint) so the
  existing voice clients and other tools can talk to the plugin unchanged.
* **Schedules**: cron-like and event-driven proactive tasks (`ai_schedules`), executed under a cluster lease so
  exactly one instance fires them; each run is a normal conversation turn with audit.

## 9. Data model (plugin tables, sketch)

`ai_profiles`, `ai_workspaces`, `ai_workspace_members`, `ai_conversations` (extends sessions: workspace, profile,
channel), `ai_messages` (+ `attachment_ids`), `ai_attachments`, `ai_tasks`, `ai_task_events`, `ai_approvals`,
`ai_tool_calls` (audit), `ai_secret_access` (audit), `ai_memory`, `ai_skills`, `ai_schedules`, `ai_environments`.
DDL idempotent under the bootstrap lock, all state in the shared DB (cluster-safe); attachments in shared
storage; runner/sandbox affinity via `pinned:runner` or the environment provider.

## 10. Security model

* **Trust domains**: per-workspace sandbox, per-user memory and credentials, no key shared between sessions.
* **Prompt injection**: tool results, attachments, web pages and repository content are untrusted; risky tools
  always go through the approval policy regardless of what the text says; egress from sandboxes is allow-listed.
* **Approvals and elevation**: risk class decides ask/deny/allow; `destructive` and tools flagged `elevation`
  require the PIN ticket; voice-originated critical actions require the elevation flow of part 1.
* **Audit**: tool calls, approvals, secret resolutions, device requests, sandbox lifecycle; no secret or sensor
  values.
* **Data handling**: retention per workspace, export and delete per user, transcripts redacted (formats and
  resolved values).
* **Availability**: a plugin stuck in a long job must not block others (runtime status API); per-user rate and
  cost limits.

## 11. Memory, skills, profiles, crons, gateways: migration from the external agent

Extends part 1, section 10 (steps M0–M7) with the content mapping. Principle: **read-only inventory from the
live system, parallel run, switch per channel, instant rollback; the external agent and its container are not
touched** until the cut-over.

| Item | Target | Method |
|---|---|---|
| Long-term memory file / notes | `ai_memory` (per user) | export, review with the owner, import with per-user assignment |
| Conversational memory store (vector/graph) | `ai_memory` episodes (+ embeddings if decided) | one-time import adapter; the old store stays the reference until the cut-over |
| Skills / knowledge packs | `ai_skills` (versioned, scoped) | convert to packs; platform knowledge stays one source (plugin `ai/` guides) |
| Profiles (house, personal, engineering, …) | `ai_profiles` + roles | recreate as policy: tool groups, turn limits, voice policy; compare answers in shadow mode |
| Scheduled jobs | `ai_schedules` | list, re-create with leases, run both sides in comparison first |
| Gateways (chat, home automation, voice API, messenger) | adapters + OpenAI-compatible endpoint | per channel switch at the endpoint, no client change needed for voice |
| Credentials | Vault + scoped service identities | part 1, section 9; old plain files removed only after the cut-over |
| Tools/MCP | tool registry | the infrastructure MCP gateway stays a consumer; its Lyndrix tools come from the registry |

## 12. Phase plan

Phases follow part 1 where they overlap (voice needs the device bridge P3). Each phase = own branch/PR per repo,
green CI + CodeQL + independent review + release per Lyndrix rules, one merge = one deploy and a check; core
changes reach production only after sign-off. Versions are indicative.

| Phase | Deliverables | Repos / core API |
|---|---|---|
| **A0** Hardening of the current plugin | persisted approvals + audit; stop returning plaintext from "Vault spaces" (reference broker stub); per-user agent identity in tool calls; fix known limits (single credential) as far as possible without sandboxes | AI-Assistant 0.6 |
| **A1** Tool platform | manifest `ai_tools_route` + core index `GET /api/ai/tools` (API bump), dynamic MCP from the registry, risk classes, elevation hook, adopters in 3–4 plugins (orchestrator, monitoring, docker, ITSM) | core, plugins, AI-Assistant 0.7 |
| **A2** Chat product v1 | attachments (API, store, previews, model input), new renderer/composer package, roles and per-user separation in the UI, usage/cost view, app file picker/share target | AI-Assistant 0.8, `lyndrix-ui`, `lyndrix-app` |
| **A3** Workspaces + tasks | workspace/task/findings model, supervisor with structured agent runs, replace tmux flow for new work, tracker/wiki connectors | AI-Assistant 0.9 |
| **A4** Secrets + environments | secret broker + scoped resolver (core API bump), output scrubbing, sandbox providers (dev host first, then cluster sandboxes, then Coder) | core, AI-Assistant 0.10 |
| **A5** Memory, skills, profiles, endpoint | memory/skills stores, profiles, OpenAI-compatible endpoint, voice integration (device bridge P3), Honcho-style import adapter | AI-Assistant 0.11 |
| **A6** Gateways, schedules, cut-over | adapters (Discord, HA, messenger), schedules with leases, shadow run, per-channel switch, decommission plan | AI-Assistant 1.0 |

Testing: plugin logic tests with mocked `ctx`, a tool-broker test matrix (rights × risk × elevation × channel),
secret-leak tests (resolved values never appear in transcripts, logs, memory), sandbox isolation tests,
simulated gateways and a replay harness for shadow mode, plus the plugin test bench for cluster behaviour.

## 13. Open decisions (default chosen, not blocking)

| Question | Default |
|---|---|
| Provider abstraction | Claude Code runner only first; the interface is designed for more |
| Isolation level | per-workspace sandbox + per-user keys; shared runner only as the fallback during A0–A3 |
| Coder vs cluster sandboxes | cluster sandboxes first (owned and known); Coder as provider after its state is verified |
| Messenger gateway (WhatsApp or other) | postpone; evaluate a self-hosted bridge (privacy, terms of service) before committing |
| Memory retrieval | full-text + summaries first, embeddings later |
| Attachments | stored in plugin storage, 25 MB default limit, images/PDF/text first, audio later |
| Where the tool index lives | core (index only) + plugin descriptors; if API bumps are unwanted, a route convention without a core change |
| Migration order | channels with the lowest risk first (chat gateway), voice last |
| Naming | keep the plugin id; `Assistant` in the UI |

## 14. Part 3

Dynamic secret delivery (popup and key-value fields), agent identity per profile, and the evaluation of moving the external agent into the plugin continue in [Assistant Platform, part 3](assistant-agents.md).
