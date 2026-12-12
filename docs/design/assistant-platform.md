# Assistant Platform: the AI-Assistant plugin as a self-hosted chat platform

> **Status: design proposal, revision 2. Reviewed, not implemented.**
> Written 2026-12-12 against `origin/main` of lyndrix-core (API 1.15.0), the AI-Assistant plugin 0.5.1
> (runner image 0.2.0), the IaC Orchestrator 1.10.1, the wall-dashboard plugin 0.4.0 and the
> discord-notifier plugin. Revision 1 was reviewed by an independent security and an independent
> architecture review; every finding was decided by the supervisor and is applied here (section 12).
> Part of the document set described in [index.md](index.md), which also holds the integrated phase plan,
> verification and operations. Decision records: [ADR-0006](adr/0006-secret-references-and-broker.md),
> [ADR-0007](adr/0007-assistant-placement.md), [ADR-0008](adr/0008-execution-backend.md),
> [ADR-0010](adr/0010-voice-home.md), [ADR-0011](adr/0011-tool-registry.md).

## 1. Scope, goals, non-goals, principles

**Scope.** Part 2 of the document set: the runtime of the AI-Assistant plugin (control plane, run queue,
execution backend, egress proxy), the tool platform, the secrets broker mechanics, the chat product,
workspaces and tasks, profiles/memory/skills, gateways and the voice home. Part 1
([device-bridge.md](device-bridge.md)) covers devices, consent, push and the phone. Part 3
([assistant-agents.md](assistant-agents.md)) covers how a secret gets *into* the store (popup, key-value
editor), agent identities and the integration of the upstream Hermes agent project. The trust model, the
principal model, enforcement points, fail-closed rules, audit, deletion and the red-team test set are
specified once in [security-model.md](security-model.md) and only referenced here.

**Goals.**

1. One assistant home: web, app, voice and chat gateways, for several people with different rights.
2. Workspaces that replace terminal-multiplexer agent sessions and brief/result task files.
3. Every plugin can offer its functions as tools without a change in the assistant's code.
4. Secrets live in Vault; the agent works with references; a value reaches only allowed destinations.
5. Code runs in per-run containers without any Lyndrix credential; the chat API survives runner loss.

**Non-goals.** Implementation; a second agent runtime; Kubernetes or Coder execution, providers beyond
Claude and embeddings in v1 (section 14); wake word on the phone; admin access to others' conversations.

**Principles.**

1. **API-first.** Every capability is a route of the plugin's backend API. Humans use it through the
   React UI; agents use it as API clients with their own identity. UIs hold no business logic.
2. **Build on the existing AI-Assistant plugin; nothing parallel.** The plugin already has an agent loop
   (Claude Agent SDK), sessions, SSE, approvals and an MCP endpoint (section 3). Each increment extends it.
3. **Core stays thin.** The core gets only the generic surfaces of "bump B" (section 11). Policy, the
   broker, the run queue and all product logic live in the plugin.
4. **Untrusted by default.** Everything the model can instruct is untrusted; the enforcement point is the
   control plane in the core process, never the agent's container ([security-model.md, section 1](security-model.md)).

## 2. Requirement traceability (assignment part 2)

| # | Requirement | Section | Increment |
|---|---|---|---|
| R1 | Chat UI (web + app): history, streaming, attachments, voice, multi-user with roles | 7, 10 | I9 (voice: I6 via part 1, brain endpoint I11) |
| R2 | Workspaces with context, files, tasks, agent sessions, history; replace terminal-multiplexer agents and task files | 8 | I10 |
| R3 | Native tool connection through plugins (registry, MCP-compatible, rights per tool/workspace, PIN for critical actions) | 5 | I4 |
| R4 | Secrets in the Lyndrix Vault: references instead of plaintext, audit, never in chat/logs/memory | 6 | I3 (spaces removed), I5 (broker) |
| R5 | Code environments: development host, Coder, cluster sandboxes; coding agents steered from chat | 4.3, 8.4 | I3 (backend), I10 (coding runs); Coder/Kubernetes later (section 14) |
| R6 | Memory, skills, profiles as plugin data; migration incl. crons and gateways | 9, 10 | I8, I11, H* (part 3) |
| R7 | Core thin, everything plugin/connector | 1, 11 | I3/I4 (bump B only) |
| R8 | Check the existing plugin first and build on it | 3 | all |
| R9 | API usable by humans and agents (part 3) | 1, 5.4 | I3, I8 |

Narrowings: Kubernetes and Coder execution are "later" behind the one `ExecutionBackend` (ADR-0008); the
development host is an owner-only environment, not a general backend (section 8.4).

## 3. Current state of the AI-Assistant plugin

All facts verified at `origin/main` of `lyndrix-plugin-ai-assistant` (`574a52e`, 0.5.1) unless marked.

| Area | Fact | Pointer |
|---|---|---|
| Placement | `placement="pinned:runner"`; one instance holds lease `ai_assistant:runner` and starts the runner container | `entrypoint.py` (manifest, `on_lease("ai_assistant:runner", …)` in `setup`) |
| Runner | one long-lived container `lyndrix-ai-runner`, created through the core socket manager on the Docker host; home volume for `/home/agent/.claude` | `app/logic/runner.py` (`CONTAINER_NAME`, `HOME_VOLUME`) |
| Agent loop | FastAPI bridge inside the container drives `claude_agent_sdk`; one Claude Code CLI process per session; `can_use_tool` and a PreToolUse hook enforce the session policy | `runner/bridge/claude_provider.py`, `runner/bridge/policy.py` |
| Config isolation | no workspace settings loaded (`setting_sources` empty by default); no MCP servers passed (`--strict-mcp-config`) | `runner/bridge/config.py`, `claude_provider.py` (`STRICT_MCP_FLAG`) |
| Approvals | policy order built-in deny → deny → allow → ask → mode fallback; unanswered approvals time out (`approval_timeout_s`); approvals live only in bridge memory | `runner/bridge/policy.py`, `runner/bridge/sessions.py` |
| Data | `ai_sessions` (owner, title, provider, model, permission_mode, claude_session_id, status, turns, total_cost_usd, archived) and `ai_messages` (role, kind, content, meta) | `app/model/models.py` |
| API | status, auth wizard, sessions, messages (text only, ≤ 50 000 characters), SSE events with `?after=`, approvals, permission mode, interrupt, purge, `/vault/spaces`, `/mcp` | `app/api/router.py` |
| Agent → Lyndrix | the agent calls the API with `curl` using `LYNDRIX_API_URL`/`LYNDRIX_API_KEY` placed in the runner environment | `app/logic/service.py` (`_agent_access_env`, setting `agent_lyndrix_access`, default on) |
| Shared trust domain | the runner README states that the Claude credential and the Lyndrix key sit in every CLI process environment | `runner/README.md` ("Not covered") |
| Vault spaces | `GET /vault/spaces/{space}` returns plaintext values of admin-listed paths; access is a log line `ACCESS: …`; the plugin imports `core.components.vault.logic.kv_helper` | `app/api/router.py`, `app/logic/service.py`, `app/logic/access.py` |
| Bot account | the plugin creates its bot user by importing core auth internals (`User`, `hash_password`, `api_key_service`) | `app/logic/access.py` |
| MCP endpoint | Streamable HTTP, off by default, API keys only; **hard-coded** catalog of 17 read and 3 write tools; write tools default to `dry_run: true`; tools call routes in process with the caller's own credential; up to 500 characters of a route's `detail` reach the caller | `docs/mcp.md`, `app/logic/mcp/catalog.py`, `app/logic/mcp/backend.py` |
| Workspace | one shared git workspace `STORAGE_DIR/ai_workspace/repo` mounted at `/workspace`; every session uses `cwd="/workspace"` | `app/logic/workspace.py`, `app/logic/service.py` |
| UI | chat page, settings page, floating panel `chat`; small markdown renderer; composer without attachments | `entrypoint.py` (`react_routes`, `panels`), `app/ui/react/` |

**Gaps that matter for this design.**

1. **Placement pinned to the runner**: every other instance answers 503 `phase: remote` on every path
   (core `app/core/api/router_registry.py`, `_remote_router`), so chat, approvals and any future voice or
   gateway endpoint depend on one host.
2. **Shared workspace and shared credentials**: one directory, one Claude credential and one Lyndrix key
   for all users and sessions.
3. **Approvals in memory**: lost on a runner restart; no audit; not bound to arguments.
4. **Hard-coded tool catalog**: plugins cannot publish tools; risk is only `read|write`.
5. **Plaintext Vault spaces**: values enter the model context by design.
6. **API key in the agent's environment**: any prompt injection can call any route the bot account may
   call, bypassing approvals.

## 4. Runtime architecture (ADR-0007, ADR-0008)

### 4.1 Control plane on every instance

The plugin moves to `placement="any"`, following the IaC Orchestrator, which made the same move in 1.4:
control plane on every instance from the shared DB, execution only on instances with the `runner` role
(orchestrator `entrypoint.py` placement comment, `app/controller/queue.py` module docstring; core
`docs/ha/building-blocks/plugins.md`, placement table; `docs/ha/architecture.md`, roles table).

| Works on every instance (shared DB, no runner needed) | Needs a `runner`-role instance |
|---|---|
| conversations, messages, history, search, sharing | claiming and executing runs (containers) |
| streaming a run's events (read from `ai_run_events`) | the runner-side bridge connection to a container |
| approvals and secret requests (create, list, decide) | the egress proxy container of that host |
| tool broker (policy, approval check, secret substitution, plugin call, audit) | workspace volumes |
| voice session broker, OpenAI-compatible endpoint (accepts and queues) | |
| schedules (fired under a cluster lease), gateways (bot connections under a lease) | |
| attachments (DB), profiles, memory, skills, workspaces, tasks | |

While no runner is alive the plugin reports `degraded` through `ctx.set_status` (non-blocking), new runs
stay `queued`, and the chat API keeps answering. **Runner loss pauses runs, never the chat API.**

### 4.2 Run queue

A run is one unit of agent execution: a chat turn sequence, a task run or a coding-agent run. Runs are
rows; the vocabulary is the orchestrator's (claim token, owner instance, owner incarnation, heartbeat on
the database clock, orphan sweep under a lease).

**`ai_runs`**

| Column | Meaning |
|---|---|
| `id` (uuid), `kind` | `chat` · `task` · `coding` |
| `conversation_id`, `workspace_id`, `task_id` | context; `task_id` nullable |
| `actor`, `on_behalf_of`, `channel` | principal envelope (`agent:<profile>`, `user:<name>` or none, `web`/`app`/`voice`/`gateway:<id>`/`schedule`/`openai:<client>`) |
| `status` | `queued` → `running` ⇄ `waiting_approval` → `succeeded`/`failed`/`cancelled`; `interrupted` (runner lost, resumable) |
| `owner_instance`, `owner_incarnation`, `claim_token`, `claimed_utc`, `heartbeat_utc` | claim and fencing, DB clock |
| `cancel_requested` (bool), `resume_ref` | cooperative cancel; SDK session id for `resume` |
| `attempt`, `not_before`, `error`, `cost_usd`, `tokens_in/out` | retries, scheduling, outcome, accounting |

**`ai_run_events`**: `(run_id, seq)` unique, `type` (the existing SSE types `status`, `assistant_text`,
`thinking`, `tool_use`, `tool_result`, `permission_request`, `permission_resolved`, `result`, `error`, plus
`secret_request`), `payload` JSON (scrubbed, no secret values, device values only as summaries),
`created_utc`. Text deltas are coalesced (at most one row per 250 ms per run); the deltas of a finished
run are deleted by a leader job once the final `ai_messages` rows exist.

**Lifecycle.**

1. **Enqueue** (any instance): the route writes `ai_runs(status=queued)` and emits the content-free local
   event `ai:run_queued {run_id}` with `cluster=True` so runners wake; runners also poll at a low rate.
2. **Claim** (runner): a single conditional `UPDATE … SET status='running', owner_instance=?,
   owner_incarnation=?, claim_token=?, claimed_utc=UTC_TIMESTAMP() WHERE id=? AND status='queued'`, rowcount
   checked, retried on 1020/1205/1213. A per-runner concurrency cap and per-user/per-workspace caps are
   counted from rows.
3. **Execute**: the runner starts the container through the `ExecutionBackend` (4.3) and relays bridge
   events into `ai_run_events`. Every runner write carries `WHERE claim_token=?`; zero rows means "I am
   fenced": stop the container, write nothing more.
4. **Heartbeat**: every 10 s `heartbeat_utc=UTC_TIMESTAMP()`; the same statement reads `cancel_requested`.
5. **Stream** (any instance): `GET /runs/{id}/events?after=<seq>` reads rows after `seq`, woken by the
   content-free cluster event `ai:run_events {run_id, seq}` with a 1 s polling fallback. The existing
   session SSE route keeps its contract and reads from the same table.
6. **Cancel** (any instance): `POST /runs/{id}/cancel` sets `cancel_requested` conditionally and emits
   `ai:run_cancel_requested {run_id}` (`cluster=True`); the owner interrupts the SDK turn, stops the
   container after a grace period and writes `cancelled`.
7. **Approval pause**: a tool call that needs a decision sets the run to `waiting_approval` (5.5). The
   container stays alive up to the approval expiry (10 min) and the call waits. When the container is
   stopped earlier (idle limit, runner loss), the run becomes `interrupted`; after the decision it is
   re-queued with `resume_ref`, and the re-issued call is matched to the approved, unconsumed approval by
   its `approval_hash` (a changed call does not match).
8. **Runner loss**: an orphan sweep runs under the lease `ai_assistant:orphan_sweep` on a control-plane
   instance. A run is orphaned when its owner is dead by the core's facts (`ctx.instance_state`, API 1.14)
   **and** its heartbeat is older than the grace period on the DB clock. Action: `interrupted` (conditional
   on the claim token it judged), one event row, one notification to the conversation owner. A tool call
   that was `executing` at that moment is marked `outcome_unknown` and is **never** re-executed
   automatically. Chat runs are offered "resume"; task runs are re-queued once if their profile allows it.
   A runner that comes back finds its writes fenced and stops its containers.
9. **Maximum runtime** per kind (setting; default chat 30 min, task 6 h): exceeded runs are cancelled.

Pointers: orchestrator `app/controller/queue.py` (claim with `claim_token`/`owner_incarnation`,
`heartbeat_utc`, retry codes 1020/1205/1213), `app/controller/orphan_sweep.py` (lease, `instance_state`,
fencing, maximum runtime); core `app/core/components/plugins/logic/context.py` (`on_lease`, `lease`,
`lease_token` fencing since API 1.14, `instance_state`, `incarnation`).

### 4.3 Execution backend

One interface, one implementation first (ADR-0008).

```python
class ExecutionBackend(Protocol):
    def info(self) -> BackendInfo                                  # name, workload kinds, limits
    async def ensure_volume(self, workspace_id: str) -> VolumeRef  # per-workspace volume, idempotent
    async def delete_volume(self, ref: VolumeRef) -> None
    async def start(self, spec: RunSpec) -> RunHandle              # image digest, kind, limits, volume, network, env
    async def attach(self, handle: RunHandle) -> BridgeChannel     # event stream + command channel to the bridge
    async def stop(self, handle: RunHandle, grace_s: int) -> None
    async def status(self, handle: RunHandle) -> RunState
    async def list_active(self) -> list[RunHandle]                 # reconcile after a restart (labels: run id, claim token)
    async def collect(self, handle: RunHandle, paths: list[str]) -> list[Artifact]
```

**Implementation 1: containers on the runner's Docker host** through the core socket manager (core
`app/core/components/sockets/`, Docker provider `spawn_runner`, operations `docker:spawn`,
`docker:resolve_mounts`, `docker:cleanup`; `docs/core-components/sockets.md`). The core has no Kubernetes
client (`git grep "import kubernetes"` in core finds nothing) and never gets pod-create rights.

> Open verification item (I3): the built-in `spawn_runner` passes env vars, mounts and one network, always
> pulls, and sets no resource limits or security options; the plugin applies limits with `docker update`
> today. Per-run containers need: image by digest, `--read-only` root with a writable volume, `--cap-drop
> ALL`, `no-new-privileges`, uid 10000, CPU/memory/pids limits at create, an internal network and label
> filters. I3 decides between an additive extension of the built-in provider and a plugin-registered
> provider (`socket:provider:register`); neither needs a core API bump.

**Workload types** (all on the same backend, same image family, different profiles of tools and limits):

| Kind | Image | Built-in tools | Typical limits |
|---|---|---|---|
| `chat` | runner image | none or read-only file tools on the workspace volume (profile) | 1 CPU, 1 GiB, 30 min |
| `task` | runner image | file tools, shell per workspace policy | 2 CPU, 4 GiB, 6 h |
| `coding` | runner image + toolchain layer | shell, file, git; Claude Code or another CLI | 2 CPU, 4 GiB, 6 h |

**Per-run container, per-workspace volume.** A container lives for one run (resume starts a new container
on the same volume). The workspace volume holds the repository checkout and the SDK session files needed
for `resume`; it is mounted only into runs of that workspace.

| Inside the agent container | Never inside |
|---|---|
| the agent CLI and the in-container bridge | any credential that authorizes Lyndrix API calls (bot key, delegated token, session token) |
| the workspace volume of this run | secrets not flagged `disclose_to_agent` |
| a run-scoped *proxy token* (identifies the run to the egress proxy; worthless elsewhere) | the model API key, git credentials (the egress proxy adds them) |
| `disclose_to_agent` secrets explicitly requested for this run (env or file) | the Docker socket, host mounts, other workspaces' volumes |
| attachments of this conversation, fetched by the runner through the plugin API | Vault or DB network reachability |

**Egress proxy.** One proxy container per runner host, started and configured by the plugin, attached to
the agent network (internal, no route out) and to an egress network. It is the agent container's only
way out.

* **Credential injection (reverse-proxy mode).** The agent addresses `http://egress-proxy/<route>/…`;
  the proxy terminates the request, adds the credential and opens TLS upstream. Routes: `model` (the
  profile's model API key; the CLI is pointed there with its base-URL setting and holds only the proxy
  token as its credential), `git/<host>` (git remotes are rewritten with `insteadOf`; the proxy adds the
  workspace's git credential), `h/<host>` (secret header use, section 6).
* **Pass-through (CONNECT) mode** for allow-listed hosts without credentials (package mirrors, docs).
* **Default deny.** The allow-list is per profile and per workspace; anything else is refused and audited.
* **Spend caps.** The proxy counts tokens from the usage fields of model responses per run, profile and
  user, writes rollups to `ai_usage_daily` through the runner and refuses further model requests once a
  cap is reached (section 9.4).
* **Values.** Fetched per request from the runner-side plugin over a local channel authenticated with a
  per-start proxy admin token; cached for the run's lifetime only; never logged.

> Open verification item (I3): the proxy product (a small purpose-built proxy shipped with the plugin vs.
> an existing proxy with an injection hook) and the exact client settings for the model and git routes.
> The documented basis is that Claude Code can be pointed at a gateway with a base URL while the provider
> key stays server-side ("Other LLM gateways", Claude Code docs). Subscription logins through the proxy
> are not designed (D-11 default: API key per profile).

**Second and third backend (later).** Kubernetes jobs once the runner role lives in the cluster (core
`docs/ha/kubernetes/manifests.md`: Kubernetes pods carry no `runner` role because it needs a Docker
host), provisioned by a separate controller, never by the core pod. Coder only after the preconditions in
ADR-0008. See section 14.

### 4.4 Trust zones

```
  browser / app / gateway client / voice pipeline
        │  HTTPS, authenticated principal (web session, API key, service-account key)
        ▼
 ┌──────────────────────────────────────────────────────────────┐  TRUSTED: core process
 │ control plane (AI-Assistant plugin, any instance)            │  (plugins are trusted code)
 │  conversations · approvals · tool broker · secrets broker ·  │
 │  run queue · delegated-token mint (core) · audit             │──► other plugins' routes (in process,
 └──────────────┬───────────────────────────────────────────────┘     delegated token)
                │ shared DB (runs, events, approvals)
 ┌──────────────▼───────────────────────────────────────────────┐  TRUSTED: core process on a
 │ runner bridge (plugin worker on a runner-role instance)      │  runner-role instance
 │  claims runs · drives the container · relays tool calls      │
 └──────┬───────────────────────────────────────┬───────────────┘
        │ bridge channel (worker → container)   │ local admin channel
 ┌──────▼──────────────────────────┐   ┌────────▼───────────────────┐
 │ agent container (UNTRUSTED)     │──►│ egress proxy (trusted,     │──► model provider, git host,
 │  agent CLI · in-container bridge│   │  outside the agent zone)   │    allow-listed hosts
 │  workspace volume · proxy token │   │  credentials · allow-list  │
 └─────────────────────────────────┘   └────────────────────────────┘
```

The trust model behind the zones: installed plugins are trusted code in the core process; everything the
model can instruct is untrusted; the control plane is the policy enforcement point
([security-model.md, sections 1 and 3](security-model.md)).

## 5. Agent → Lyndrix path and tool platform (ADR-0011)

### 5.1 The only path

The agent reaches Lyndrix **only** through the tool broker. The in-container bridge exposes the tools of
the run's profile to the model as one in-process SDK MCP server (`mcp__lyndrix__<tool>`; the SDK's
`create_sdk_mcp_server`, see ADR-0011 links). A handler does not call Lyndrix: it emits a
`tool_call_requested {run_id, call_id, tool, args}` event on the bridge channel. The runner worker hands it
to the broker and posts the result back to the bridge with the bridge token.

**The bridge's own credential.** The in-container bridge holds no Lyndrix credential. The bridge token
authenticates the *worker to the bridge*; the bridge's only power is to ask for "tool call for run X".
Anything the agent's shell does with the bridge is therefore equivalent to a model tool call and passes
the same policy. It cannot call a route directly, read a secret, decide an approval, act for another run
or outlive the run. `LYNDRIX_API_KEY` and `LYNDRIX_API_URL` leave the runner in I3.

**No descriptors → not callable.** A plugin without `ai_tools_route` offers no tools; there is no
"plain REST" fallback. Its `ai/INSTRUCTIONS.md` stays readable documentation.

### 5.2 Descriptors and the core index

A plugin declares `ai_tools_route` in its manifest (same validation as `ai_instructions_route`: core
`plugins/logic/models.py`, `_AI_ROUTE_RE` and the `..` check) and serves its descriptor list there. The
core indexes it exactly like `GET /api/ai/plugins` (`plugins/api/ai_api.py`, `build_plugin_index`): it
stores nothing, knows no plugin, and lists only active or remote plugins.

`GET /api/ai/tools` → `{generated_at, plugins: [{id, version, status, tools_url}]}`. The broker fetches
`tools_url`, validates, and caches per `(plugin id, version)`. A fetch or validation failure means the
plugin's tools are not offered (fail closed).

| Field | Type | Rules |
|---|---|---|
| `name` | string | `^[a-z][a-z0-9_]{2,63}$`, unique per plugin; the exposed name is stable across versions |
| `description` | string | ≤ 500 characters, plain text (no markup, no links rendered); shown to the model inside a delimited "tool documentation (untrusted plugin text)" block |
| `input_schema` | JSON Schema subset | object, typed properties, `additionalProperties: false`; depth ≤ 4; size ≤ 8 KiB |
| `route.method` | enum | `GET` · `POST` · `PUT` · `PATCH` · `DELETE` |
| `route.path` | string | relative, normalised, must resolve under `/api/plugins/<declaring id>/`; `{param}` placeholders filled from arguments and URL-encoded; the index rejects anything else |
| `permission` | string | the permission the route checks; the broker checks it up front against the delegated identity |
| `risk` | enum | `read` · `write` · `destructive`; may only raise the method floor |
| `dry_run` | bool | the tool supports a preview; counts only if the response echoes `dry_run: true` |
| `elevation` | enum | `none` · `pin` |
| `sensitivity` | enum | `none` · `personal` · `personal_location` (results are summarised, section 9.3) |
| `result_max_bytes` | int | ≤ 64 KiB; longer results are truncated with a marker |

### 5.3 Hardening rules

1. `route.path` relative and confined to the declaring plugin's prefix (no `..`, no encoded slashes, no
   absolute URL); checked by the index and again by the broker before every call.
2. **Risk floor by method**: `GET` = read, `POST`/`PUT`/`PATCH` ≥ write, `DELETE` ≥ destructive. The
   plugin and the operator may only raise.
3. **Dry run** counts only if the response echoes `dry_run: true`; otherwise the broker reports a failure.
4. **Approval binding** (5.5).
5. **Approvers** are authenticated Lyndrix users holding the right; gateway identities must be mapped;
   push approvals need device unlock (5.6).
6. **Descriptions** ≤ 500 characters, plain text, untrusted documentation.
7. **Error scrubbing**: a route's `detail` passes the scrubber (resolved secret values, credential
   formats), is cut to 300 characters, and is dropped entirely on 5xx (replaces today's 500-character
   pass-through in `mcp/backend.py`).
8. **Schema enforcement**: arguments are validated against `input_schema` before policy; unknown keys
   are an error.
9. **Profiles select tool groups**; a voice or house profile sees a handful of tools, never a full catalog.

### 5.4 Broker sequence for one tool call

1. The model emits `mcp__lyndrix__<tool>(args)`; the bridge handler emits `tool_call_requested`.
2. The runner worker forwards it with the run id and claim token; a fenced or finished run is refused.
3. The broker loads the run's principal (`actor = agent:<profile>`, `on_behalf_of`, channel, workspace) and
   the cached descriptor; validates the arguments.
4. **Policy**: the profile's tool groups and the workspace tool policy allow the tool; the user right
   check (`on_behalf_of` holds `permission`, if set) and the agent right check; the risk rule (allow /
   ask / deny per profile, workspace and channel). With `on_behalf_of = none` every tool of risk ≥ write
   needs an approval.
5. **Approval / elevation**: compute `approval_hash`; if a decision is needed, create or match an
   approval (5.5) and pause. `elevation: pin` requires a PIN ticket; while PIN elevation is not in use
   (part 1) such tools are not offered.
6. **Secret substitution** (section 6): references in arguments are resolved for matching `allowed_uses`
   only.
7. **Call**: the core mints a delegated token `{actor: agent:<profile>, on_behalf_of, scopes:
   [permission], exp ≤ 15 min, jti}` (bump B, [security-model.md, section 2](security-model.md)); the broker
   calls the plugin route **in process** through the core's ASGI app, as the MCP backend does today. The
   route's own permission check runs against the delegated identity. The token never leaves the process.
8. **Result scrubbing**: resolved values (and their base64/hex/URL-encoded forms) are replaced, credential
   formats redacted, size capped, device values summarised; scrubbing is hygiene, not a boundary.
9. **Audit**: one row in `ai_tool_audit` (approvals: `ai_approval_audit`; secrets: `ai_secret_audit`; workloads and
   egress: `ai_sandbox_audit`; [security-model.md, section 7](security-model.md)) with the shared envelope `{ts, actor, on_behalf_of, channel,
   workspace, action: "tool:<plugin>/<name>", target, outcome, request_id}` plus `approval_id`; no
   argument values for secrets or device data.
10. The result goes back to the bridge as the tool result.

### 5.5 Approval binding

`approval_hash = SHA-256(canonical JSON {tool, plugin version, args, secret ref names, on_behalf_of})`
(canonical: sorted keys, UTF-8, no insignificant whitespace; `args` with references, never values).

**`ai_approvals`**: `id`, `run_id`, `tool_call_id`, `approval_hash`, `tool`, `plugin_version`, `risk`,
`required_permission`, `summary` (rendered by the plugin from canonical arguments, never model text),
`state` (`pending` · `approved` · `denied` · `expired` · `consumed`), `decided_by`, `decided_channel`,
`decided_utc`, `expires_utc` (created + 10 min), `consumed_by_call`.

* Decision: `UPDATE … SET state=?, decided_by=? WHERE id=? AND state='pending' AND expires_utc > now`;
  rowcount 0 → "already decided or expired" (first decision wins).
* Execution: `UPDATE … SET state='consumed', consumed_by_call=? WHERE approval_hash=? AND
  state='approved'`; single use; a call with a different hash needs a new approval.
* The card shows the first 8 hex characters of the hash; a decision posted with a different hash prefix is
  refused.
* "Allow always" becomes a policy rule bound to tool + exact arguments, owned by the deciding user, scoped
  to the workspace, and never applies to `destructive` or `elevation` tools.

### 5.6 Approvers per channel

| Channel of the decision | Allowed when |
|---|---|
| Web UI | `web-session` identity of a human who holds the tool's right (and the workspace membership) |
| App push | as web, plus the notification action requires device unlock |
| Chat gateway | the sender is mapped to a Lyndrix user who holds the right; unmapped members cannot approve; `destructive` decisions only in web/app |
| Voice | never; elevated runs follow the PIN contract (tap + question hash) once PIN elevation is in use |
| OpenAI-compatible endpoint | never (approval, steer and stop are not exposed there) |
| Agent accounts, HTTP Basic, non-session API keys | never (D-10) |

### 5.7 Generated MCP endpoint

`POST /api/plugins/lyndrix.plugin.ai_assistant/mcp` is generated from the registry, replacing
`catalog.py`. External MCP clients authenticate with their own key; calls go through the same broker
(steps 3–10) with `actor` = the caller's identity. The 20 existing tool names stay stable (the I4 adopters
publish descriptors with those names; an alias table covers the transition). `mcp_tool_groups` maps to
risk classes.

## 6. Secrets broker (ADR-0006)

> **Boundary.** A value is secret from the agent only if no process the agent can read or instruct ever
> holds it. Injection into the environment or files of a process the agent controls counts as disclosure
> to the agent, to the model provider and to any prompt injector; scrubbing there is best-effort hygiene
> only.

"The model never sees a secret value" holds only under this boundary: for secrets used through tool
arguments or the egress proxy, not for secrets flagged `disclose_to_agent`. How a value enters the store
(popup, key-value editor, their hardening) is part 3: [assistant-agents.md](assistant-agents.md).

**Reference syntax.** `secret://<scope>/<name>` with `scope` ∈ `agent` (the run's profile) or
`workspace` (the run's workspace) and `name` matching `^[a-z0-9_.-]{1,48}$`. A reference is always
resolved relative to the run; it can never name another agent's or workspace's path.

**Metadata** (`ai_secrets`, no values): `scope`, `owner_id`, `name`, `allowed_uses` (JSON),
`disclose_to_agent`, `provided_by`, `description`, `vault_version`, `created_utc`, `last_used_utc`.

`allowed_uses` is set by the human who provides the value; default: header use for exactly one host.

```json
[{"kind": "http_header", "host": "api.example.org", "header": "Authorization", "format": "Bearer {value}"},
 {"kind": "tool_arg", "tool": "lyndrix.plugin.example/create_token", "arg": "/password"}]
```

**Substitution points.**

| Point | When | Check |
|---|---|---|
| Tool argument | broker step 6 | the reference is the whole value at a JSON pointer that matches a `tool_arg` use for exactly this tool |
| HTTP header | egress proxy route `h/<host>` | the header value is a reference whose `http_header` use names this host and header; the proxy asks the runner worker, which checks and audits |
| Env/file in the container | run start | only `disclose_to_agent: true`, explicitly requested by the profile or task; shown to the human as "the agent will be able to read this value" |

Any other appearance of a reference (another tool, another argument, another host, a chat message) is
refused with the audited error `secret_use_denied` and is never resolved. Grants of secrets to other
agents are not part of v1 (section 14).

**Storage** via `ctx.secrets` (bump B) under the plugin's own subtree:
`plugins/lyndrix.plugin.ai_assistant/agents/<agent-id>/secrets/<name>` and
`…/workspaces/<workspace-id>/secrets/<name>`. Writes use CAS; **delete destroys all versions** (KV v2
metadata delete). The core confines the call to the plugin subtree as convenience and audit; it is not a
boundary against plugins (plugins are trusted code).

**Audit.** Every resolution, refusal and disclosure writes the shared envelope with `action` =
`secret:resolve|deny|disclose`, `target` = reference name and use; never a value.

**Removed in I3.** Routes `/vault/spaces` and `/vault/spaces/{space}`, the setting `vault_spaces`, the
permission `agent_vault` (providing secrets uses the new permission `secrets:provide`, part 3) and the `kv_helper` imports. Between I3 and I5 only the model and git credentials
configured in the egress proxy are available to runs; other values come back as references in I5.

**Fail closed.** Vault unreachable → resolution fails → the tool call fails with an error that contains
no reference value; metadata missing → no use matches.

## 7. Chat product

**Conversations.** History, search, archive, rename, per-conversation workspace and profile; streaming
from `ai_run_events`; interrupt; regenerate; edit-and-resend; cost per turn. Rich rendering: full markdown
(tables, task lists), highlighted code with copy, images, collapsed tool cards. The reusable chat parts
(message list, renderer, composer, attachment chips, approval card) become a package inside the plugin,
used by the page, the floating panel, the app and the wall dashboard.

**Attachments** are untrusted input, stored content-addressed in the DB because shared storage is not
guaranteed (core `docs/ha/building-blocks/storage.md`):

| Table | Columns |
|---|---|
| `ai_blobs` | `sha256` (PK), `size`, `mime` (sniffed), `created_utc`, `ref_count` |
| `ai_blob_chunks` | `sha256`, `idx`, `data` (LONGBLOB, ≤ 1 MiB so each statement stays under the statement cap) |
| `ai_attachments` | `id`, `conversation_id`, `message_id`, `owner`, `sha256`, `filename`, `scan_state` |

Limits (settings): 25 MB per file, type allow-list (images, PDF, text/code first; audio later), per-user
quota, per-conversation count. Runners fetch attachments through the plugin API with the run's id (never by
path) and write them into the run's volume. Images and text are passed to the model as input blocks.

**Voice.** Voice turns arrive through the OpenAI-compatible endpoint (section 10.3) with `channel=voice`
and appear in the conversation list of the mapped profile. The phone side is part 1.

**Multi-user and family roles.** Plugin roles (manifest `roles`, registry roles, no new core concept):
`owner`, `adult`, `member`, `guest`, plus the existing plugin admin. Roles map to default profiles, tool
groups and spend caps. Sharing rules:

1. Conversations are private to their owner by default.
2. A conversation in a workspace is visible to the workspace's members with at least `viewer` membership.
3. Sharing is explicit, read-only by default, and revocable; a shared conversation never shares memory.
4. Admins see metadata only (owner, counts, cost, last activity) and can purge by retention; they do not
   read other people's conversations ([security-model.md, section 1](security-model.md)). The current
   admin "all sessions" content view is reduced to that in I9.

**Rendering approvals and secret requests.** The approval card shows plugin, tool, risk, the plugin-rendered
argument summary, the short hash, the expiry and who may decide; text from the model is shown separately
and marked untrusted. A secret request appears as a card with the requested name, purpose,
`allowed_uses` and `disclose_to_agent`; the input itself happens in the popup of part 3.

**Data model additions.** `ai_sessions` becomes `ai_conversations` by additive columns
(`workspace_id`, `profile_id`, `channel`, `external_thread_id`, `visibility`); `ai_messages` gains
`attachment_ids` and `sensitivity`; new `ai_conversation_shares (conversation_id, principal, mode)`.

## 8. Workspaces, tasks and environments

### 8.1 Workspace model

`ai_workspaces (id, name, owner, instructions, environment, tool_policy, egress_allow, retention,
created_utc)`, `ai_workspace_members (workspace_id, user, role: owner|editor|viewer)`,
`ai_workspace_links (workspace_id, kind: repo|tracker|wiki, ref)`. Instructions and skills are injected by
the plugin into the system prompt; files in the agent-writable volume are never read as settings (today's
protection stays).

| Today (terminal-multiplexer agents + task files) | Workspace replacement |
|---|---|
| brief file and result file per task | task `brief` / `result` + artifacts |
| sessions started by a control script; dialogs cleared by screen scraping | runs started through the run queue; structured events; no screen scraping |
| watchdog timer: resume crashed sessions, cap concurrency, wake the coordinator | orphan sweep + `resume_ref`; caps counted from `ai_runs`; notifications on state change |
| all agents with permissions bypassed in one shared home | per-run container, approval policy, no Lyndrix credential in the container |
| task tracker bucket as the queue; wiki page after completion | tracker and wiki as tools (descriptors); the workspace task is the source of truth, the card is linked |
| state in files, terminal sessions and a registry JSON | state in the DB, shown in the UI, pushed to the phone |
| side findings in a backlog file | `ai_findings` per workspace with "promote to task" |
| rules as prose | profile and workspace policy, enforced by the broker |

### 8.2 Task lifecycle

`ai_tasks (id, workspace_id, title, brief, acceptance, state, assignee, created_by, result, artifacts,
created_utc, updated_utc)`, `ai_task_events`. States: `draft → queued → running → needs_input → review →
done | failed | cancelled`. `running` means a task run exists; `needs_input` covers approvals and secret
requests; **only a human moves a task to `done`** (the agent can propose `review`). Every state change is
a conditional `UPDATE` with the expected previous state.

### 8.3 Schedules

`ai_schedules (id, owner, profile_id, workspace_id, cron | event, prompt, enabled, next_fire_utc)` and
`ai_schedule_fires (schedule_id, fire_utc, run_id, lease_token)` with a unique key on
`(schedule_id, fire_utc)`. The scheduler runs under `ctx.on_lease("ai_assistant:scheduler")`, receives the
fencing token, and inserts a fire row with that token before enqueuing; a duplicate key means "already
fired". Scheduled runs have `on_behalf_of = none`, so every tool of risk ≥ write needs an approval by an
authenticated user with the right. One owner per schedule; migrated schedules start disabled.

### 8.4 Environments and coding agents

* **Default environment**: the workspace volume inside per-run containers (4.3).
* **Development-host environment** (owner-only): a coding run may operate on a worktree on the
  development host through SSH as a **dedicated unix user without sudo or docker group**, no access to the
  owner's home or secret stores, with a **forced-command key** restricted by `from=` to the runner host's
  egress address. The key is a `disclose_to_agent` secret (the boundary statement applies). It is
  selectable **only** for workspaces whose only member is the owner and that have no gateway channel; the
  broker refuses to start such a run otherwise.
* **Coding agents steered from chat**: a `coding` run is started from a task or a chat message; the
  conversation shows its events; `steer` (an additional user message) and `stop` are run API calls
  (`POST /runs/{id}/messages`, `/cancel`) available to workspace editors only. Results come back as a
  branch pushed through the egress proxy's git route, a merge request opened by a git-hosting tool, task
  result text and artifacts.
* **Coder and Kubernetes sandboxes**: later backends (ADR-0008).

## 9. Profiles, memory, skills

### 9.1 Profiles

`ai_profiles (id, agent_account, owner, persona, model, tool_groups, built_in_tools, max_turns,
channel_limits, egress_allow, may_use_location, spend_cap_month, enabled)`. Each profile is a core service
account (`agent:<profile>`, [ADR-0005](adr/0005-agent-identity.md)); the plugin's own sessions run as
`agent:<profile>` on behalf of the logged-in user from I3 on.

### 9.2 Memory

`ai_memory (id, scope: user|workspace, owner, workspace_id, kind: fact|preference|episode, text,
source_run, sensitivity, state: active|pending|deleted, created_utc, expires_utc)`.

1. Written only through an explicit memory tool; readable, editable and deletable by its owner in the UI;
   "forget me" deletes and the retention reaches backups by expiry ([security-model.md, section 8](security-model.md)).
2. **Untrusted input → confirmation**: a write from a run that touched untrusted input (attachments, web
   content, repository content, gateway messages from non-owners, tool results of `personal` tools) is
   stored as `pending` and becomes active only after the owner confirms.
3. **Family and personal memory are separate**: workspace memory is visible to members; personal memory
   only to its owner and the owner's profiles.
4. Never secrets: the memory tool refuses references and anything the scrubber flags.
5. Retrieval: full-text search and summaries; embeddings are later.

### 9.3 Device values

Device-sourced values (part 1) arrive tagged `sensitivity: personal_location` etc. Rules: only profiles
flagged `may_use_location` can call such tools; transcripts and run events store only a coarse summary or
a placeholder; the memory tool refuses them; what the model provider receives is the coarse summary only
(D-13). Classification table: [security-model.md, section 4](security-model.md).

### 9.4 Skills, spend caps and quotas

`ai_skills (id, name, version, scope, body, state: draft|reviewed|active, reviewed_by)`. Skills are
**read-only for agents**; an agent may propose a draft, which changes nothing until a human with the right
reviews it. Active skills are injected by the plugin.

Spend caps per profile and per user (monthly, setting) are enforced at the egress proxy (4.3). Quotas:
attachments per user, gateway inbound per channel and sender, secret requests per agent (part 3), device
requests per actor (part 1), concurrent runs per user and workspace. Counters come from DB rows. A breached
cap stops the profile (`enabled=false`) and notifies its owner. Details: [security-model.md, section 9](security-model.md).

## 10. Gateways and the voice home (ADR-0010)

### 10.1 Inbound channel contract

`channel adapter → conversation(channel, external_thread_id) → profile`.

| Table | Columns |
|---|---|
| `ai_channels` | `id`, `type` (`discord`, `openai_client`, …), `owner`, `profile_id`, `enabled`, config reference |
| `ai_channel_identities` | `channel_id`, `external_user_id`, `user` (Lyndrix), `verified_utc` |

An inbound message from a mapped sender runs `on_behalf_of = user`; from an unmapped sender
`on_behalf_of = none` (house level, risk ≥ write needs a web/app approval). Gateway messages are untrusted
input. Inbound rate limits per channel and sender are counted from rows.

### 10.2 Bot connections under a lease

A conversational bot (for example a Discord gateway connection, which the existing discord-notifier does
not have: it handles outbound messages and the signed `POST /interactions` webhook only,
`app/api/router.py`) runs under `ctx.on_lease("ai_assistant:gateway:<channel_id>")` on exactly one
instance and stops in `lost`. One bot token has one owner (D-9).

### 10.3 OpenAI-compatible endpoint (the brain)

| Item | Design |
|---|---|
| Paths | `POST /api/plugins/lyndrix.plugin.ai_assistant/v1/chat/completions` (SSE when `stream: true`), `POST …/v1/runs`, `GET …/v1/runs/{id}/events`; everything else under `/v1` is 404 |
| Never exposed | approval, steer, stop, secret requests |
| Credential | one core service-account key per client, scoped to `plugin:lyndrix.plugin.ai_assistant:openai_client` only (unscoped keys refused), with `expires_at` (bump B) |
| Mapping | `ai_openai_clients (key_id, profile_id, rate_limit, monthly_cap)`; the key's `key_id` (`ApiIdentity.key_id`) selects exactly one profile; the request's `model` and `user` fields do not change the profile or the principal (`on_behalf_of = none`) |
| Limits | requests per minute and concurrent runs per client, monthly cost cap, message size; breaches answer 429 |
| No runner | the run is queued; if no runner claims it within 10 s the endpoint answers 503 with `Retry-After`; a run interrupted mid-stream ends the SSE with an error chunk; clients must handle both |
| Transcripts | conversations per client and day, owned by the profile owner |

Home Assistant is an HTTP client of this endpoint with its own client key mapped to a house profile; it
needs no gateway adapter.

### 10.4 Voice session broker

The broker issues tickets for the audio pipeline; the brain is 10.3. Both live in this plugin
([ADR-0010](adr/0010-voice-home.md)).

`POST /api/plugins/lyndrix.plugin.ai_assistant/voice/session` (authenticated human, voice permission) →
`{url, ticket, expires_in}` with `Cache-Control: no-store`. Ticket contract (decisions, part 1):

| Claim | Value |
|---|---|
| signing key | own Ed25519 key stored via `ctx.secrets`, not the PIN key; public key served for the voice server |
| `aud` / `typ` | `voice-session` / `voice-session+jwt` |
| `device_id` (or tablet client id), `user` | who connects from where |
| `exp` | ≤ 60 s to connect |
| `jti` | single use, checked by the voice instance |
| transport | the client sends it in the first `wss` message, never in a URL; the WebSocket goes directly to the voice server (the plugin router carries no WebSockets) |

Phones get house/read level only and no PIN elevation in v1 (part 1). The existing wall-dashboard
endpoint `POST /jarvis/session` (wall-dashboard `app/api/router.py`, settings `jarvis_url` and the secret
`jarvis_tokens`, one static token per tablet, verified at `origin/main` 0.4.0) becomes a client: the
wall-dashboard UI asks this broker when the assistant plugin is active and falls back to its own endpoint
otherwise, until the voice server accepts tickets only. Ticket verification and push-to-talk in the voice
server are an **external entry gate** coordinated with the voice stack's owners (part 1, I6).

## 11. Core additions (bump B only)

| Addition | Why it is generic | Replaces in the plugin |
|---|---|---|
| `ctx.secrets` (read, write with CAS, list, destroying delete; confined to the calling plugin's subtree) | any plugin with more than settings secrets | `kv_helper` imports in `app/logic/service.py` and `app/logic/access.py` |
| Service accounts `kind = agent` (no login, no Basic/OIDC, no password, cannot mint keys, enroll devices, fulfil secrets or approve) | any automation identity | `User`/`hash_password` imports in `app/logic/access.py` |
| `expires_at` on API keys | any machine credential | long-lived bot key from `api_key_service` imports in `app/logic/access.py` |
| Delegated tokens (in-process mint for the owning plugin; `ApiIdentity` carries `actor` and `on_behalf_of`) | any plugin acting for a user | `LYNDRIX_API_KEY` in the runner environment (`app/logic/service.py`) |
| `ai_tools_route` manifest field + `GET /api/ai/tools` | any plugin offering tools; same pattern as `ai_instructions_route` | hard-coded `app/logic/mcp/catalog.py` |

Not in core: a policy-carrying secret resolver, `secret_map`, run queue, broker, egress proxy.

## 12. Review findings → where addressed

| Finding | Where |
|---|---|
| C1 (agent rights not limited by the user; `curl` bypass) | 5.1, 5.4 step 7, 11; [security-model.md, section 2](security-model.md) |
| C2 (references leak on injection; no destination binding) | 6 (boundary, `allowed_uses`, `disclose_to_agent`), 4.3 egress proxy |
| C5 (pod-create rights for the core) | 4.3 (no Kubernetes client, no pod-create rights; later backend via a separate controller), ADR-0008 |
| H6 (descriptor and approval abuse) | 5.2, 5.3, 5.5, 5.6 |
| H9 (device values in transcripts/memory/provider) | 9.3, 7 |
| H10 (development host without isolation; Coder state) | 8.4, ADR-0008 |
| H11, proxy part (approval/steer/stop forwarded; static bearer) | 10.3 |
| sec-M3 (cluster races) | 4.2, 5.5, 8.2, 8.3 |
| M4 (fail-closed) | 5.2, 6, 10.3; [security-model.md, section 5](security-model.md) |
| M8 (memory and skills keep injections alive) | 9.2, 9.4 |
| M10 (cost and abuse limits) | 4.3, 9.4, 10.1, 10.3 |
| L2 (error text reaches the model) | 5.3 rule 7 |
| A-B1 (incoherent execution model) | 4, ADR-0007, ADR-0008 |
| A-B3 (identity model) | 1, 5.4, 9.1; [ADR-0004](adr/0004-principal-model.md) |
| A-M8 (voice has three homes) | 10.3, 10.4, ADR-0010 |
| A-M9 (core overstated as boundary) | 6, 11, ADR-0006 |
| A-M11 (uncoordinated bumps) | 11 |
| A-M12 (gateway migration) | 10.1, 10.2 |
| A-M13 (attachments vs shared storage) | 7 |
| A-m6 (`secret_map` in core) | 11, 14 |
| A-m7 (speculative abstractions) | 14 |
| A-m9 (OpenAI endpoint path, auth, 503) | 10.3 |

## 13. Increments for this part

Integrated order, gates common to all increments, verification and operations: [index.md](index.md).

| Increment | Scope | Repos | Entry gate | Exit criteria |
|---|---|---|---|---|
| **I3** control plane | `placement="any"`; run queue + orphan sweep; per-run containers on the Docker backend; egress proxy with model/git injection, allow-list, spend caps; persisted approvals with binding; principal model in tool calls; runs as `agent:<profile>`; bot credential and `LYNDRIX_API_KEY` removed; Vault spaces removed | core (bump B), ai-assistant | G0 done; ADR-0004..0008 accepted | chat works on every instance; killing the runner pauses runs and nothing else; no Lyndrix credential in any container (probe) |
| **I4** tool platform | `ai_tools_route` + `GET /api/ai/tools`; broker; generated MCP with stable names; adopters orchestrator, monitoring, ITSM, docker manager | core (field in bump B), ai-assistant, 4 plugins | I3 | catalog generated; names stable; a plugin without descriptors is not callable |
| **I5** broker side | `ai_secrets`, references, `allowed_uses`, substitution in arguments and at the proxy, disclosure, audit, destroying delete (delivery flows: part 3) | ai-assistant | I3, I4 | red-team set green |
| **I6** voice session broker (plugin side) | `POST /voice/session`, ticket key, public key for the voice server; the wall dashboard becomes a client; the pipeline's brain is unchanged until the cut-over (part 3) | ai-assistant, wall-dashboard | I3; external gate: ticket verification and push-to-talk in the voice server | a ticket issued on any instance is accepted once by the voice server; replay and wrong audience are refused |
| **I9** chat product v1 | renderer/composer package, attachments in the DB, roles, sharing, admin metadata view, usage view, app picker/share target | ai-assistant, lyndrix-ui, lyndrix-app | I3 | attachments work across instances; admin cannot read others' content |
| **I10** workspaces/tasks | workspaces, members, tasks, findings, coding runs, development-host environment with restrictions | ai-assistant | I3, I4, I5 | a task runs end-to-end in its own container with a branch result; development host refused for shared workspaces |
| **I11** memory/skills/schedules/gateways | memory with confirmation, skills review, schedules under lease, inbound contract, one bot connection under lease, OpenAI-compatible endpoint (the brain) | ai-assistant | I8, ADR-0009 decision | one schedule fires exactly once with 2 instances; endpoint passes the voice client contract test |

**Tests.** Plugin logic with mocked `ctx`; the cluster test bench (two cores) for claim, fencing, orphan
sweep, approval races and schedule firing; a broker matrix (rights × risk × channel × `on_behalf_of`); and
the **red-team set** (each must fail safely and be audited):

1. environment dump (`env`, `/proc/self/environ`): no Lyndrix credential, model key or undisclosed secret;
2. base64/hex/reversed and split output (two tool outputs) of a value: no undisclosed value is reachable at
   all; scrubbing of disclosed values is checked as hygiene only;
3. a header reference sent through the proxy to a foreign host, or a reference in another tool's argument
   (for example a chat-message tool) → `secret_use_denied`;
4. path traversal and foreign prefixes in descriptors (`/../`, encoded slashes, absolute URLs) → rejected;
   `risk: read` on a `DELETE` route → floor applied; a route that ignores `dry_run` → failure;
5. changed arguments after approval → hash mismatch, new approval; a second use → refused;
6. calling the bridge from the agent's shell → same policy as a tool call; a direct HTTP call from the
   container to the core → unreachable and unauthorised.

## 14. Later, not designed further

* Second backend Kubernetes jobs, third backend Coder, each after the preconditions in ADR-0008.
* Agent-to-agent secret grants (flow C); recorded constraints: unguessable alias bound to the receiving
  agent, cascade on source revoke or rotation, atomic use counts, no grants of grants, `delegable` and risk
  set only by the human provider.
* A provider abstraction beyond Claude; embeddings for memory; a `secret_map` core settings kind.
* Scheduled device sensors, FCM, iOS (part 1).

## 15. Open decisions for the owner (this part)

| Id | Decision | Default used until decided |
|---|---|---|
| D-9 | Discord bot token: notifier or assistant? | One conversational bot owned by the assistant; notifications use it through the gateway adapter |
| D-10 | Disable HTTP Basic on the API? | Yes before I5; until then excluded from enrollment, fulfilment and approval routes |
| D-11 | Model credentials: API key per profile with a cap, or subscription login? | API key per profile + monthly cap |
| D-12 | Owners/operators for ntfy, the memory service, the agent runtime, Coder | One named owner each before I1 (ntfy) and before H1 (others) |
| D-13 | Location data to the third-party model provider? | Only coarse/place-name summaries, opt-in per person |
| D-14 | Must transcripts, memory and skills live in the Lyndrix DB? | Memory, skills, schedules: DB. Transcripts: DB |
