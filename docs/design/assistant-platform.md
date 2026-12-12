# Assistant Platform: the AI-Assistant plugin as a self-hosted chat platform

> **Status: design proposal, revision 2.2 — three review rounds applied; no open critical finding or blocker;
> implementation starts after the owner's approval. Not implemented.**
> Written 2026-12-12 against `origin/main` of lyndrix-core (API 1.15.0), the AI-Assistant plugin 0.5.1
> (runner image 0.2.0), the IaC Orchestrator 1.10.1, the wall-dashboard plugin 0.4.0 and the
> discord-notifier plugin. Revision 1 was reviewed by an independent security and an independent
> architecture review (section 12). Revisions 2.1 and 2.2 apply the second and third rounds of both reviews as
> decided by the supervisor; the map from review-2 findings to sections is in
> [security-model.md, Appendix B](security-model.md#appendix-b-review-2-finding-map), the map for review 3 in
> [Appendix C](security-model.md#appendix-c-review-3-finding-map).
> Part of the document set described in [index.md](index.md), which also holds the integrated phase plan,
> verification and operations. Decision records: [ADR-0006](adr/0006-secret-references-and-broker.md),
> [ADR-0007](adr/0007-assistant-placement.md), [ADR-0008](adr/0008-execution-backend.md),
> [ADR-0010](adr/0010-voice-home.md), [ADR-0011](adr/0011-tool-registry.md).

## 1. Scope, goals, non-goals, principles

**Scope.** Part 2 of the document set: the runtime of the AI-Assistant plugin (control plane, run queue,
execution backend, egress proxy, transcript store), the tool platform, the secrets broker mechanics, the
chat product, workspaces and tasks, profiles/memory/skills, gateways and the voice home. Part 1
([device-bridge.md](device-bridge.md)) covers devices, consent, push and the phone. Part 3
([assistant-agents.md](assistant-agents.md)) covers how a secret gets *into* the store (popup, key-value
editor), agent identities and the integration of the upstream Hermes agent project. The trust model, the
principal model, enforcement points, fail-closed rules, audit, deletion and the red-team test set are
specified once in [security-model.md](security-model.md) and only referenced here.

**Goals.**

1. One assistant home: web, app, voice and chat gateways, for several people with different rights.
2. Workspaces that replace terminal-multiplexer agent sessions and brief/result task files.
3. Every plugin can offer its functions as tools without a change in the assistant's code; systems outside
   Lyndrix are reached through one connector plugin (section 5.9).
4. Secrets live in Vault; the agent works with references; a value reaches only allowed destinations.
5. Code runs in per-run containers without any Lyndrix, model or git credential; the chat API survives
   runner loss.

**Non-goals.** Implementation; a second agent runtime; Kubernetes, Coder or development-host execution,
providers beyond Claude and embeddings in v1 (section 14); wake word on the phone; voice over the lock
screen in v1 (D-19); admin access to others' conversations.

**Principles.**

1. **API-first.** Every capability is a route of the plugin's backend API. Humans use it through the
   React UI; agents use it as API clients with their own identity. UIs hold no business logic.
2. **Build on the existing AI-Assistant plugin; nothing parallel.** The plugin already has an agent loop
   (Claude Agent SDK), sessions, SSE, approvals and an MCP endpoint (section 3). Each increment extends it.
3. **Core stays thin.** The core gets only the generic surfaces of core release B (section 11). Policy,
   the broker, the run queue and all product logic live in the plugin.
4. **Untrusted by default.** Everything the model can instruct is untrusted, and everything inside a run
   container is one trust zone, the in-container bridge included. The enforcement point is the control
   plane in the core process, never the agent's container ([security-model.md, section 1](security-model.md)).

## 2. Requirement traceability (assignment part 2)

| # | Requirement | Section | Increment |
|---|---|---|---|
| R1 | Chat UI (web + app): history, streaming, attachments, voice, multi-user with roles | 7, 10 | I9 (voice: I6 via part 1, brain endpoint I11) |
| R2 | Workspaces with context, files, tasks, agent sessions, history; replace terminal-multiplexer agents and task files | 8 | I10 |
| R3 | Native tool connection through plugins (registry, MCP-compatible, rights per tool/workspace, PIN for critical actions); external systems such as home automation, task tracker, code hosting | 5 | I4 (plugins), I4b (external tool connector) |
| R4 | Secrets in the Lyndrix Vault: references instead of plaintext, audit, never in chat/logs/memory | 6 | I3a (spaces removed), I5 (broker) |
| R5 | Code environments: development host, Coder, cluster sandboxes; coding agents steered from chat | 4.3, 8.4 | I3c (container backend), I10 (coding runs); development host, Coder, Kubernetes later (section 14, D-20) |
| R6 | Memory, skills, profiles as plugin data; migration incl. crons and gateways | 9, 10 | I8, I11, H* (part 3) |
| R7 | Core thin, everything plugin/connector | 1, 11 | I3a/I4 (core release B only) |
| R8 | Check the existing plugin first and build on it | 3 | all |
| R9 | API usable by humans and agents (part 3) | 1, 5.4 | I3a, I8 |

Narrowings, each an owner decision: the v1 code environment is the per-run container with a workspace
volume; the development host, Coder and Kubernetes sandboxes are "later" with stated preconditions
(section 8.4, D-20). External tools go through the connector of section 5.9 (D-21).

## 3. Current state of the AI-Assistant plugin

All facts verified at `origin/main` of `lyndrix-plugin-ai-assistant` (`574a52e`, 0.5.1) unless marked.

| Area | Fact | Pointer |
|---|---|---|
| Placement | `placement="pinned:runner"`; one instance holds lease `ai_assistant:runner` and starts the runner container | `entrypoint.py` (manifest, `on_lease("ai_assistant:runner", …)` in `setup`) |
| Runner | one long-lived container `lyndrix-ai-runner`, created through the core socket manager on the Docker host; home volume for `/home/agent/.claude` (SDK transcripts live there, not in the workspace) | `app/logic/runner.py` (`CONTAINER_NAME`, `HOME_VOLUME`) |
| Agent loop | FastAPI bridge inside the container drives `claude_agent_sdk`; one Claude Code CLI process per session; `can_use_tool` and a PreToolUse hook enforce the session policy | `runner/bridge/claude_provider.py`, `runner/bridge/policy.py` |
| Bridge credential | one `LYNDRIX_AI_BRIDGE_TOKEN` per runner container, sent by the worker on every request; the bridge and every agent process share one uid; the bridge scrubs its environment, is non-dumpable and refuses local peers | `app/logic/runner.py`, `runner/Dockerfile`, `runner/bridge/hardening.py` |
| Model credential | setting `claude_auth_mode`, default `oauth_token` (subscription), alternative `api_key` | `entrypoint.py` (settings) |
| Config isolation | no workspace settings loaded (`setting_sources` empty by default); no MCP servers passed (`--strict-mcp-config`) | `runner/bridge/config.py`, `claude_provider.py` (`STRICT_MCP_FLAG`) |
| Approvals | policy order built-in deny → deny → allow → ask → mode fallback; unanswered approvals time out (`approval_timeout_s`); approvals live only in bridge memory | `runner/bridge/policy.py`, `runner/bridge/sessions.py` |
| Data | `ai_sessions` (owner, title, provider, model, permission_mode, claude_session_id, status, turns, total_cost_usd, archived) and `ai_messages` (role, kind, content, meta) | `app/model/models.py` |
| API | status, auth wizard, sessions, messages (text only, ≤ 50 000 characters), SSE events with `?after=`, approvals, permission mode, interrupt, purge, `/vault/spaces`, `/mcp` | `app/api/router.py` |
| Agent → Lyndrix | the agent calls the API with `curl` using `LYNDRIX_API_URL`/`LYNDRIX_API_KEY` placed in the runner environment | `app/logic/service.py` (`_agent_access_env`, setting `agent_lyndrix_access`, default on) |
| Shared trust domain | the runner README states that the Claude credential and the Lyndrix key sit in every CLI process environment | `runner/README.md` ("Not covered") |
| Vault spaces | `GET /vault/spaces/{space}` returns plaintext values of admin-listed paths; access is a log line `ACCESS: …`; the plugin imports `core.components.vault.logic.kv_helper` | `app/api/router.py`, `app/logic/service.py`, `app/logic/access.py` |
| Bot account | the plugin creates its bot user by importing core auth internals (`User`, `hash_password`, `api_key_service`) | `app/logic/access.py` |
| MCP endpoint | Streamable HTTP, off by default, API keys only; **hard-coded** catalog of 17 read and 3 write tools; write tools default to `dry_run: true`; tools call routes in process with the caller's own credential; up to 500 characters of a route's `detail` reach the caller. 8 tools call core routes, 3 the entity registry; `lyndrix_plugin_upgrade` with `dry_run` computes its plan without a request; `lyndrix_plugins` and `iac_job_logs` reshape results | `docs/mcp.md`, `app/logic/mcp/catalog.py`, `app/logic/mcp/backend.py` |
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
| streaming a run's events (read from `ai_run_events`) | the bridge channel to a container and the transcript adapter (4.5) |
| approvals and secret requests (create, list, decide) | the egress proxy container of that host |
| tool broker for MCP callers (policy, approval check, secret substitution, plugin call, audit) | the tool broker for the runs it owns (5.4) |
| voice session broker, OpenAI-compatible endpoint (accepts and queues) | workspace volumes (host-bound, 4.3) |
| schedules (fired under a cluster lease), gateways (bot connections under a lease) | |
| attachments (DB), profiles, memory, skills, workspaces, tasks | |

While no runner is alive the plugin reports `degraded` through `ctx.set_status` (non-blocking), new runs
stay `queued`, and the chat API keeps answering. **Runner loss pauses runs, never the chat API.**

The broker always runs in the same process as the route it calls (in-process ASGI, 5.4). A target plugin
that is pinned elsewhere answers 503 `remote` on this instance; the broker reports "tool unavailable on
this instance" and fails closed. It never forwards the call to another instance.

### 4.2 Run queue

A run is one unit of agent execution: a **chat run** is one conversation segment (it ends after an idle
timeout, default 5 min, or at the profile's turn cap `max_turns`; the next message starts a new run in a new
container from the transcript store, 4.5), a **task run** works one task, a **coding run** drives a coding
agent. Runs are rows; the vocabulary is the orchestrator's (claim token, owner instance, owner incarnation,
heartbeat on the database clock, orphan sweep under a lease).

**`ai_runs`**

| Column | Meaning |
|---|---|
| `id` (uuid), `kind` | `chat` · `task` · `coding` |
| `conversation_id`, `workspace_id`, `task_id` | context; `workspace_id` nullable for chats without a workspace, `task_id` nullable |
| `actor`, `on_behalf_of`, `channel` | principal envelope (actor `agent:<profile>`; `on_behalf_of` = a bare username or none; channel `web`/`app`/`voice`/`gateway:<id>`/`schedule`/`openai:<client>`) |
| `status` | `queued` → `running` ⇄ `waiting_approval` → `succeeded`/`failed`/`cancelled`; `interrupted` (runner lost, resumable) |
| `owner_instance`, `owner_incarnation`, `claim_token`, `claimed_utc`, `heartbeat_utc` | claim and fencing, DB clock |
| `cancel_requested` (bool), `resume_ref` | cooperative cancel; SDK session id for `resume` from the transcript store |
| `attempt`, `not_before`, `error`, `cost_usd`, `tokens_in/out` | retries, scheduling, outcome, accounting |

**`ai_run_events`**: `(run_id, seq)` unique, `type` (the existing SSE types `status`, `assistant_text`,
`thinking`, `tool_use`, `tool_result`, `permission_request`, `permission_resolved`, `result`, `error`, plus
`secret_request`), `payload` JSON (scrubbed, no secret values, device values only as summaries),
`created_utc`. Text deltas are coalesced (at most one row per 250 ms per run); the deltas of a finished
run are deleted by a leader job once the final `ai_messages` rows exist. Every event that originates in the
container is untrusted data (4.6).

**Lifecycle.**

1. **Enqueue** (any instance): the route writes `ai_runs(status=queued)` and emits the content-free
   cluster event `ai:run_queued {run_id}` (`ctx.emit(…, cluster=True)`) so runners wake; runners also poll
   at a low rate.
2. **Claim** (runner): a single conditional `UPDATE … SET status='running', owner_instance=?,
   owner_incarnation=?, claim_token=?, claimed_utc=UTC_TIMESTAMP() WHERE id=? AND status='queued'` plus the
   workspace host filter (a run whose workspace has `runner_host` set is claimable only by that host, 4.3),
   rowcount checked, retried on 1020/1205/1213. A per-runner concurrency cap and per-user/per-workspace caps
   are counted from rows.
3. **Execute**: the runner starts the container through the `ExecutionBackend` (4.3) and relays bridge
   events into `ai_run_events`. Every runner `UPDATE` carries `WHERE claim_token=?`; every runner insert
   (events, transcript entries) is `INSERT … SELECT … WHERE EXISTS (SELECT 1 FROM ai_runs WHERE id=? AND
   claim_token=?)`. Zero rows means "I am fenced": stop the container, write nothing more.
4. **Heartbeat**: every 10 s `heartbeat_utc=UTC_TIMESTAMP()`; the same statement reads `cancel_requested`.
5. **Stream** (any instance): `GET /runs/{id}/events?after=<seq>` reads rows after `seq`. The serving
   instance polls `ai_run_events` every 250–500 ms **only while a client is connected**; there is no
   per-event bus message. The existing session SSE route keeps its contract and reads from the same table.
   A client whose instance dies reconnects to any instance with its last `seq`.
6. **Cancel** (any instance): `POST /runs/{id}/cancel` sets `cancel_requested` conditionally and emits
   `ai:run_cancel_requested {run_id}` (`cluster=True`); the owner interrupts the SDK turn, stops the
   container after a grace period and writes `cancelled`.
7. **Approval pause**: a tool call that needs a decision sets the run to `waiting_approval` (5.5). The
   idle timeout does not run while a decision is pending; the container stays alive up to the approval
   expiry (10 min) and the call waits. When the container is stopped earlier (runner loss), the run becomes
   `interrupted`; after the decision it is re-queued with `resume_ref`, and the re-issued call consumes the
   approval only through the consumption predicate of 5.5 (same run, same hash).
8. **Runner loss**: an orphan sweep runs under the lease `ai_assistant:orphan_sweep` on a control-plane
   instance. A run is orphaned when its owner is dead by the core's facts (`ctx.instance_state`, API 1.14)
   **and** its heartbeat is older than the grace period on the DB clock. Action: `interrupted` (conditional
   on the claim token it judged), one event row, one notification to the conversation owner. A tool call
   that was `executing` at that moment is marked `outcome_unknown` and is **never** re-executed
   automatically. Chat runs are offered "resume"; task runs are re-queued once if their profile allows it.
   A runner that comes back finds its writes fenced and stops its containers.
9. **Maximum runtime** per kind (setting; default task and coding 6 h): exceeded runs are cancelled. Chat
   runs end by the idle timeout or the turn cap instead.

**Bus traffic.** Cluster events are sent only for status changes (`ai:run_queued`,
`ai:run_cancel_requested`, run status transitions); they carry ids only. The `ai:` and `device:` wake
topics go on the core bus noise list (logged at DEBUG), in addition to the sensitive-topic list, so that
they do not produce an INFO log line per instance.

Pointers: orchestrator `app/controller/queue.py` (claim with `claim_token`/`owner_incarnation`,
`heartbeat_utc`, retry codes 1020/1205/1213; job logs are streamed by polling the job table, cluster
events only for state changes), `app/controller/orphan_sweep.py` (lease, `instance_state`, fencing,
maximum runtime); core `app/core/components/plugins/logic/context.py` (`on_lease`, `lease`,
`lease_token` fencing since API 1.14, `instance_state`, `incarnation`), `app/core/bus.py` (noise and
sensitive lists).

### 4.3 Execution backend

One interface, one implementation first (ADR-0008).

```python
class ExecutionBackend(Protocol):
    def info(self) -> BackendInfo                                  # name, workload kinds, limits
    async def ensure_volume(self, scope: VolumeScope) -> VolumeRef # per-workspace or ephemeral per-run volume, idempotent
    async def delete_volume(self, ref: VolumeRef) -> None
    async def start(self, spec: RunSpec) -> RunHandle              # image digest, kind, limits, volume, per-run network, env file
    async def attach(self, handle: RunHandle) -> BridgeChannel     # engine attach/exec stream or per-run Unix socket (4.6); never a network connection
    async def stop(self, handle: RunHandle, grace_s: int) -> None
    async def status(self, handle: RunHandle) -> RunState
    async def list_active(self) -> list[RunHandle]                 # reconcile after a restart (labels: run id, claim token)
    async def collect(self, handle: RunHandle, paths: list[str]) -> list[Artifact]
```

**Implementation 1: containers on the runner's Docker host** through the core socket manager (core
`app/core/components/sockets/`, Docker provider `spawn_runner`, operations `docker:spawn`,
`docker:resolve_mounts`, `docker:cleanup`; `docs/core-components/sockets.md`). The core has no Kubernetes
client (`git grep "import kubernetes"` in core finds nothing) and never gets pod-create rights. On runner
hosts the core does hold the container-engine socket, which is root-equivalent on that host; any installed
plugin can ask the core to start containers ([security-model.md, section 1](security-model.md)).

> Open verification item (I3c): the built-in `spawn_runner` passes env vars on the command line, mounts and
> one network, and sets no resource limits or security options; the plugin applies limits with
> `docker update` today. Per-run containers need: image by digest, `--read-only` root with a writable
> volume, `--cap-drop ALL`, `no-new-privileges`, uid 10000, CPU/memory/pids limits at create, a per-run
> internal network (or inter-container traffic disabled), label filters, and env values passed through an
> env file on tmpfs or the Docker API, never on a command line. I3c decides between an additive extension of
> the built-in provider and a plugin-registered provider (`socket:provider:register`); neither needs a core
> API bump.

**Workload types** (all on the same backend, same image family, different profiles of tools and limits):

| Kind | Image | Built-in tools | Typical limits |
|---|---|---|---|
| `chat` | runner image | none or read-only file tools on the volume (profile) | 1 CPU, 1 GiB; idle timeout 5 min, turn cap |
| `task` | runner image | file tools, shell per workspace policy | 2 CPU, 4 GiB, 6 h |
| `coding` | runner image + toolchain layer | shell, file, git; Claude Code or another CLI | 2 CPU, 4 GiB, 6 h |

**Per-run container, host-bound workspace volume.** A container lives for one run; a resume starts a new
container. Volumes:

* **Workspace volume** (one per workspace): a cache of git checkouts plus scratch files. Workspaces are
  **host-bound in v1**: `ai_workspaces.runner_host` is set by the first runner that claims a run of the
  workspace (`UPDATE … WHERE runner_host IS NULL`), and claims filter on it (4.2). Losing the host loses
  uncommitted files of its workspaces; conversations, tasks and transcripts survive in the DB. An admin can
  re-home a workspace (clear `runner_host`; the next run starts from a fresh checkout).
* **Ephemeral volume** for a chat without a workspace: created at run start, deleted at run end. Such
  chats run on any runner.
* SDK transcripts are **not** on either volume (4.5).

A second runner host therefore adds capacity for new workspaces and for chats without a workspace; it does
not take over the workspaces of another host.

**Images and latency.** Images are pre-pulled by digest on every runner host (no pull per run). Target:
**warm start ≤ 3 s plus model latency; cold start ≤ N s, N measured in I3c**.

| Inside the agent container (one trust zone) | Never inside |
|---|---|
| the agent CLI and the in-container bridge | any credential that authorizes Lyndrix API calls (bot key, act-as handle, session token) |
| the volume of this run | secrets not flagged `disclose_to_agent` |
| the run's proxy token and bridge token (identify this run only; worthless elsewhere, 4.6) | the model credential and git credentials (placeholders only; the egress proxy adds the real values) |
| `disclose_to_agent` secrets explicitly requested for this run (env file or file) | the Docker socket, host mounts, other workspaces' volumes |
| attachments of this conversation, fetched by the runner through the plugin API | Vault, DB, core API or other containers' network reachability |

**Egress proxy.** One proxy container per runner host, started and configured by the plugin. It is the
agent container's only way out: it is attached to each run's internal network (or to one internal network
with inter-container traffic disabled, only the proxy port reachable) and to an egress network. It is the only
peer on an agent network, and agent containers reach it only on its proxy port. The core container never joins
an agent network, and the bridge listens on no network interface (4.6), so the proxy cannot reach a bridge.

* **Credential injection (reverse-proxy mode).** The agent addresses `http://egress-proxy/<route>/…`;
  the proxy terminates the request, adds the credential and opens TLS upstream. Routes: `model` (the
  profile's model credential; the CLI is pointed there with its base-URL setting and holds a placeholder,
  ADR-0008 proxy contract), `git/<host>` (git remotes are rewritten with `insteadOf`; HTTPS only; the proxy
  adds the workspace's git credential), `h/<host>` (secret header use, section 6).
* **Pass-through (CONNECT) mode** for allow-listed hosts without credentials (package mirrors, docs).
  CONNECT never carries a credential.
* **Default deny.** The allow-list is per profile and per workspace; anything else is refused and audited
  in `ai_sandbox_audit`.
* **Host rules** (all routes, CONNECT included): hosts are matched as exact normalised names (lower case,
  no trailing dot, IDNA, port 443 only, no userinfo). Redirects are never followed on credentialed routes;
  a 30x goes back to the agent with the credential not replayed. Name resolution is done once per request
  and pinned; the request is refused when the address is loopback, link-local, private, unique-local, in the
  cluster ranges, or on the operator deny-list. The deny-list always contains the addresses of the platform's
  own API, the secret store, the database, the push server and the container hosts.
* **Model route.** Only the messages and token-count endpoints are forwarded; the `model` field must be on
  the profile's allowed-model list. Spend is **reserved** before forwarding from `max_tokens` plus an input
  estimate (request size ÷ 3 bytes per token, or the token-count endpoint) and the model's price (a conditional
  counter in the shared DB that refuses when spent + reserved would exceed the
  cap), and settled from the response usage afterwards; a broken or aborted stream is charged the full
  reservation. Rollups go to `ai_usage_daily` through the runner (section 9.4).
* **Model credential kinds (D-11 does not gate I3).** The proxy substitutes a header for either kind (API
  key or subscription token); the container holds a placeholder. I3c verifies placeholder pass-through for
  both kinds. If the subscription kind fails the check, API keys are required. The recommendation for D-11
  stays "API key per profile".
* **Values.** Fetched per request from the runner worker over an admin channel that is a Unix socket (or a
  network not attached to any agent network), kept no longer than the request, never logged, never cached
  for the run's lifetime.
* **Hardening.** HTTP parsing is done by an existing, maintained proxy core with a small injection filter;
  no hand-written HTTP parser. Read-only root file system, non-root, seccomp profile. Runbook "egress proxy
  compromised" (rotate every value fetched since its start): [security-model.md, section 10](security-model.md).

> Open verification items (I3c), each listed in the proxy contract table of
> [ADR-0008](adr/0008-execution-backend.md): the proxy core product; placeholder pass-through for both
> credential kinds ("Connect Claude Code to an LLM gateway" requires a credential variable of the CLI's own
> even with a base URL; a placeholder that the gateway replaces is not documented; subscription traffic
> through a gateway needs `Authorization` and the OAuth capability in the beta header forwarded, and a
> long-lived subscription token through a gateway is not documented); the client switches for
> non-essential traffic; git transports.

**Second and third backend (later).** Kubernetes jobs once the runner role lives in the cluster (core
`docs/ha/kubernetes/manifests.md`: Kubernetes pods carry no `runner` role because it needs a Docker
host), provisioned by a separate controller, never by the core pod. Coder and the development host only
after the preconditions in section 8.4 and ADR-0008. See section 14.

### 4.4 Trust zones

```
  browser / app / gateway client / voice pipeline
        │  HTTPS, authenticated principal (web session, API key, service-account key)
        ▼
 ┌──────────────────────────────────────────────────────────────┐  TRUSTED: core process
 │ control plane (AI-Assistant plugin, any instance)            │  (plugins are trusted code)
 │  conversations · approvals · secrets broker · run queue ·    │
 │  MCP broker · audit                                          │
 └──────────────┬───────────────────────────────────────────────┘
                │ shared DB (runs, events, approvals, transcripts)
 ┌──────────────▼───────────────────────────────────────────────┐  TRUSTED: core process on a
 │ runner worker (plugin on a runner-role instance)             │  runner-role instance
 │  claims runs · drives containers · tool broker for its runs ·│──► other plugins' routes (in process,
 │  act-as handle (core) · transcript writer · reply keys       │     act-as handle)
 └──────┬───────────────────────────────────────┬───────────────┘
        │ bridge channel (opened by the worker, │ admin channel (Unix socket)
        │ run id taken from the channel)        │
 ┌──────▼──────────────────────────┐   ┌────────▼───────────────────┐
 │ agent container (UNTRUSTED,     │──►│ egress proxy (trusted,     │──► model provider, git host,
 │ one zone incl. the bridge)      │   │  outside the agent zone)   │    allow-listed hosts
 │  agent CLI · bridge · volume ·  │   │  per-request values ·      │
 │  proxy token · bridge token     │   │  allow-list · spend        │
 └─────────────────────────────────┘   └────────────────────────────┘
   no container-to-container traffic
```

The trust model behind the zones: installed plugins are trusted code in the core process; everything the
model can instruct is untrusted; the control plane is the policy enforcement point
([security-model.md, sections 1 and 3](security-model.md)).

### 4.5 Transcript store

SDK transcripts are local files under the CLI's config directory (`projects/<encoded cwd>/`), moved only by
the config-directory variable; a resume needs the file on the same machine ("Work with sessions", Agent SDK
documentation). The plugin therefore stores them through the SDK's **session-store adapter** ("Persist
sessions to external storage": `session_store` in the Python options, required methods `append` and
`load`):

* The in-container bridge implements the adapter by forwarding `append` and `load` over the bridge channel.
  The runner worker writes **`ai_run_transcripts`** in the plugin DB: `(conversation_id, sdk_session_id,
  seq)` unique, `run_id`, `entry` (JSON), `created_utc`. The table is append-only; the worker stamps
  `run_id`, `seq`, `conversation_id` and the `sdk_session_id` scope from the channel's run (the bridge cannot
  choose them) and inserts with the fencing predicate of 4.2. Appends are capped per run (count and bytes).
  The worker never writes a human-role message (`ai_messages.role = user`) from a bridge event; human turns
  come only from the API.
* A resume on any runner loads the entries from the table into a fresh container. The agent cannot rewrite
  history: the config directory is on tmpfs inside the container and is discarded with it.
  Residual, stated: the bridge is inside the run's trust zone (4.6), so a compromised run can **append** forged
  entries to its own conversation. It cannot change earlier entries or touch another conversation. Entries are
  therefore model context, never evidence: approvals, audit and tool results are read from their own tables.
* The working directory path is identical in every run container (`/workspace`), because the docs allow a
  resume on another host only "running from a matching working directory".
* **Caveats** (from the same page): mirror writes are best-effort, a failed batch is logged and dropped, so
  the store can lag the local file; the stability level of the adapter is not stated. The worker records the
  last stored `seq` per session and marks a conversation "transcript incomplete" when the bridge reports a
  dropped batch; such a conversation resumes from the stored part only.
* **Verification item (I3c):** adapter availability and semantics in the SDK version in use, and whether a
  dropped batch is observable. **Fallback** if it fails: host affinity for runs as well (a run resumes only
  on the host that holds its transcript), recorded in ADR-0007.

### 4.6 Bridge channel and the run trust zone

Everything inside a run container is one trust zone, the in-container bridge included: the agent shares its
uid and can kill or replace the bridge process. The **runner worker** is the boundary.

* **Channel transport.** The bridge channel runs over the container engine's attach/exec stream or over a
  Unix socket on a per-run tmpfs mount shared only with the worker. The bridge listens on no network
  interface. The core container never joins an agent network. The egress proxy is the only peer on an agent
  network, and agent containers can reach it only on its proxy port (4.3). (Today the runner joins
  the core's container network so the plugin reaches the bridge by container name; per-run containers drop
  that.)
* **Run identity from the channel.** The worker starts the container (labels: run id, claim token) and
  opens the bridge channel to it. It takes `run_id` from that channel and ignores any run id in a bridge
  message.
* **Per-run bridge token, proven by challenge.** The worker generates one bridge token per run at start
  and places it into that container only (env file on tmpfs or the Docker API). On every channel open the
  worker sends a fresh nonce and the bridge answers `HMAC-SHA-256(token, nonce ‖ run_id)`. The worker never
  sends the token itself. From I3c the bridge runs as PID 1, is non-dumpable and removes the token file after
  start. A replacement bridge therefore acts at most as its own run and learns nothing usable for another run.
* **Pulled into I3a, on the shared runner.** The HMAC challenge (the worker stops sending the bridge token)
  and "a tool call is accepted only for a session whose turn the worker is currently driving" ship in I3a.
  **Residual until I3c (stated):** all sessions share one runner container, so an agent that replaces the
  shared bridge can act for another session that is active at the same moment. Per-run containers (I3c)
  close it ([security-model.md §2](security-model.md#2-principal-model)).
* **No container-to-container traffic.** Per-run network, or inter-container traffic disabled with only the
  proxy port reachable (4.3). A run cannot reach another run's bridge, and the worker never connects to a
  container it did not start for that run.
* **Bridge events are untrusted data.** `assistant_text`, `permission_request`, `result` and every other
  event can be forged by the agent. The UI renders broker approvals **only from `ai_approvals` rows**
  (5.5), never from bridge events, and renders built-in-tool permission cards visibly different from broker
  approvals.
* The bridge's only power is "tool call for this run" and "transcript append/load for this run"; both are
  checked by the worker against the channel's run.

## 5. Agent → Lyndrix path and tool platform (ADR-0011)

### 5.1 The only path

The agent reaches Lyndrix **only** through the tool broker. The in-container bridge exposes the tools of
the run's profile to the model as one in-process SDK MCP server (`mcp__lyndrix__<tool>`; the SDK's
`create_sdk_mcp_server`, see ADR-0011 links). A handler does not call Lyndrix: it emits
`tool_call_requested {call_id, tool, args}` on the bridge channel. The runner worker attaches the run id of
the channel (4.6) and hands the call to the broker in its own process.

**No credential in the zone.** The container holds no Lyndrix credential. Anything the agent's shell does
with the bridge is equivalent to a model tool call of **its own run** and passes the same policy; the
worker's run binding (4.6), not the bridge, is what prevents acting for another run. `LYNDRIX_API_KEY` and
`LYNDRIX_API_URL` leave the runner in I3a.

**Tool source per increment.** In I3a and I3b the catalog's `Tool` classes (`app/logic/mcp/catalog.py`) run
**as code inside the broker**, under their existing names. Descriptor rules (one route, path allow-list,
mandatory `permission`) apply from I4. In I3a and I3b:

* Each wrapped tool carries its permissions from a **mapping table reviewed in I3a**: the tool's
  `permissions` tuple checked against what the routes it calls enforce. The act-as scopes are that list. A
  tool without a mapping is not offered.
* A tool that makes several requests mints one act-as handle per request (5.4 step 7).
* The one public-route tool (readiness, `lyndrix_ready`) is called without a handle.
* **Until `ai_approvals` exists (I3b), write tools run only with `dry_run: true`, forced by the broker.** The
  in-memory bridge approval is not a broker approval: it lives in the agent-controlled zone. Consequence:
  between the I3a and I3b plugin releases the assistant can preview but not execute deploys, rollouts and
  plugin upgrades; the UI and the existing MCP path are unaffected.

From I4 on the descriptors come from the registry (5.2).

**No descriptors → not callable.** A plugin without `ai_tools_route` offers no tools; there is no
"plain REST" fallback. Its `ai/INSTRUCTIONS.md` stays readable documentation. Systems outside Lyndrix are
reached through the external tool connector (5.9).

### 5.2 Descriptors and the core index

A plugin declares `ai_tools_route` and `tool_prefix` in its manifest (same validation as
`ai_instructions_route`: core `plugins/logic/models.py`, `_AI_ROUTE_RE` and the `..` check) and serves its
descriptor list there. **The core publishes its own descriptor list** through the same index. The core
indexes exactly like `GET /api/ai/plugins` (`plugins/api/ai_api.py`, `build_plugin_index`): it stores
nothing, knows no plugin, and lists only active or remote plugins. The index validates only the manifest
fields; **descriptor validation is done by the broker**.

`GET /api/ai/tools` → `{generated_at, publishers: [{id, version, status, tool_prefix, tools_url}]}`, with
one entry `core` (`tool_prefix: "lyndrix"`). The broker fetches `tools_url`, validates, and caches per
`(publisher id, version)`. A fetch or validation failure means the publisher's tools are not offered (fail
closed). The prefixes `lyndrix` (core) and `assistant` (this plugin) are reserved. On a `tool_prefix` conflict
between two plugins, both are refused and an admin notification is raised (the result does not depend on load
order).

**Global tool name** = `<tool_prefix>_<name>` (for example `lyndrix_health`, `iac_deploy_service`). The 20
existing names already follow this pattern (prefixes `lyndrix`, `iac`, `monitoring`, `registry`, `itsm`).
The AI-Assistant plugin publishes its own tools under the prefix `assistant`: `assistant_secret_request`,
`assistant_secret_status`, `assistant_approval_status` and the memory tools.

**Core tools at the start** (allow-listed in core code): readiness, health, cluster, plugin list, AI plugin
index and guide, plugin operations, plugin upgrade, `device_request`, `device_request_status` (5.8). The core
descriptor for plugin upgrade, and any write route of plugin operations, is `destructive` (they change the trust base); they are
never offered to `none`, voice or gateway profiles. The read-only operations-status tool keeps risk `read` but is never offered to `none`, voice or gateway profiles. The per-tool decision for the four core-owned tools
(`lyndrix_plugins`, `lyndrix_plugin_operations`, `lyndrix_plugin_guide`, `lyndrix_plugin_upgrade`) is made in I3a,
before release B is cut. Any core route they need (a route that serves the guide of plugin X, the preview for the
plugin upgrade in the owning route) ships in B; a tool that would need a later core change is dropped from the core
list in I4. Release B ships this tool surface (manifest fields, index route, core descriptor list, those routes)
unused until I4; I4 needs no further core release because the core-owned tools are decided before B and the
other three tools are owned by plugins. The device tools are
published by the first core release that contains both A2 and the tool surface.

| Field | Type | Rules |
|---|---|---|
| `name` | string | `^[a-z][a-z0-9_]{2,63}$`, unique per publisher; the global name is stable across versions |
| `description` | string | ≤ 500 characters, plain text (no markup, no links rendered); shown to the model inside a delimited "tool documentation (untrusted plugin text)" block |
| `input_schema` | JSON Schema subset | object, typed properties, `additionalProperties: false`; depth ≤ 4; size ≤ 8 KiB |
| `route.method` | enum | `GET` · `POST` · `PUT` · `PATCH` · `DELETE` |
| `route.path` | string | relative, normalised; under the publisher's own prefix (`/api/plugins/<declaring id>/`); for the core only paths on the core's allow-list in code; `{param}` placeholders filled from arguments and URL-encoded; the broker refuses anything else |
| `permission` | non-empty list of strings | **mandatory**; the permissions the route checks, in full; the act-as scopes equal this list; the broker refuses descriptors without it (or with an empty list) and checks it up front against the delegated identity |
| `subject` | enum | `agent` (default) · `on_behalf_of`: the route reads `identity.subject` for ownership or authorship (5.4) |
| `risk` | enum | `read` · `write` · `destructive`; may only raise the method floor |
| `dry_run` | bool | the route supports `?dry_run=true` and echoes `dry_run: true` |
| `gateway_approvable` | bool | default false; only `write` tools may set it; allows a decision from a mapped gateway user (5.6) |
| `secret_sink` (per argument, in `input_schema`) | bool | marks an argument that may receive a `tool_arg` secret (section 6); review-checked |
| `elevation` | enum | `none` · `pin` |
| `sensitivity` | enum | `none` · `personal` · `personal_location` (results are summarised, section 9.3) |
| `result_max_bytes` | int | ≤ 64 KiB; longer results are truncated with a marker |

### 5.3 Hardening rules

1. `route.path` relative and confined to the publisher's own prefix, for the core to its allow-list (no
   `..`, no encoded slashes, no absolute URL); checked by the broker at validation and again before every
   call.
2. **Risk floor by method**: `GET` = read, `POST`/`PUT`/`PATCH` ≥ write, `DELETE` ≥ destructive. The
   plugin and the operator may only raise.
3. **A tool is one route.** Preview logic and result shaping live in the owning route: a dry run is
   `?dry_run=true` on that route and counts only if the response echoes `dry_run: true`, otherwise the
   broker reports a failure; where the normal response is too large, the owner adds an agent-facing route.
   The broker has no local dry-run or shaping mode. **Seven** of today's 20 catalog tools are not one route;
   the four core-owned ones are decided in I3a (before release B), the three plugin-owned ones per tool in I4. Shaped results: `lyndrix_plugins`, `iac_jobs`, `iac_job_logs`,
   `monitoring_status`. Branching between two paths: `lyndrix_plugin_operations`. Two calls, the second to a
   URL taken from a plugin manifest: `lyndrix_plugin_guide`. A local preview plus two calls:
   `lyndrix_plugin_upgrade`. `iac_job_logs` and `lyndrix_plugin_upgrade` need two permissions each, which the
   `permission` list covers.
4. **Approval binding** (5.5).
5. **Approvers** are authenticated Lyndrix users holding the right; gateway identities must be mapped and
   may decide only `gateway_approvable` tools; app-push approvals open the web view (5.6).
6. **Descriptions** ≤ 500 characters, plain text, untrusted documentation.
7. **Error scrubbing**: a route's `detail` passes the scrubber (resolved secret values, credential
   formats), is cut to 300 characters, and is dropped entirely on 5xx (replaces today's 500-character
   pass-through in `mcp/backend.py`).
8. **Schema enforcement**: arguments are validated against `input_schema` before policy; unknown keys
   are an error; the validated bytes are what the route receives.
9. **Profiles select tool groups**; a voice or house profile sees a handful of tools, never a full catalog.
10. **Adopter review** (each I4 adopter): every descriptor names its `permission` list; a delegated identity
    without that permission gets 403 **from the route itself**; descriptors with `subject: on_behalf_of`
    read `identity.subject`; arguments marked `secret_sink` are neither stored readably nor echoed.

### 5.4 Broker sequence for one tool call

The broker runs in the process that calls the route: for a run, the runner worker that owns it; for an
MCP caller, the instance that received the request (for an approved MCP write call: the instance that records
the decision, 5.7).

1. The model emits `mcp__lyndrix__<tool>(args)`; the bridge handler emits `tool_call_requested`.
2. The runner worker attaches the channel's run id (4.6) and its claim token; a fenced or finished run is
   refused.
3. The broker loads the run's principal (`actor = agent:<profile>`, `on_behalf_of`, channel, workspace) and
   the cached descriptor; validates the arguments.
4. **Policy**: the profile's tool groups and the workspace tool policy allow the tool; the user right
   check (`on_behalf_of` holds `permission`) and the agent right check; the risk rule (allow / ask / deny per
   profile, workspace and channel). With `on_behalf_of = none` every tool of risk ≥ write needs an approval;
   voice-session runs (from the switch to the plugin endpoint, 10.4) are capped at `read`, and a write call
   from them creates no approval.
5. **Approval / elevation**: compute `approval_hash`; if a decision is needed, create or match an
   approval (5.5) and pause. `elevation: pin` requires a PIN ticket; while PIN elevation is not in use
   (part 1) such tools are not offered. Critical assistant actions use approvals bound to the arguments in
   v1; PIN elevation for the assistant comes later, when the PIN path is in use end to end (owner decision
   D-31).
6. **Secret substitution** (section 6): references in arguments are resolved for matching `allowed_uses`
   only.
7. **Call**: the plugin obtains an **in-process act-as handle** from the core:
   `ctx.service_accounts.act_as(agent, on_behalf_of, scopes=permission)` (the descriptor's permission list
   from I4; the mapping table's list in I3a and I3b; core release B,
   [security-model.md, section 2](security-model.md#2-principal-model)). The handle is an opaque random value
   in a process-local map, TTL ≤ the call timeout, resolved by `authenticate_request`; it never leaves the
   process and no row is written. **Single use means one HTTP request**: the core resolves it once, marks it
   used and caches the identity on `request.state`, so a route that authenticates twice in one request works;
   `ApiIdentity.method = "act_as"`. A tool that makes several requests mints one handle per request, and each
   counts against the quota. The handle is accepted only from the in-process ASGI client (a scope marker a
   network request cannot set) and is never logged. Only the plugin that owns the agent account can mint it.
   The broker calls the route **in process** through the core's ASGI app, as the MCP backend does today. The
   route sees `identity.username` = the agent account, `identity.on_behalf_of` (a bare username),
   `identity.via_agent = true`, `is_scoped` true and `is_superadmin` false; `identity.subject` (= `on_behalf_of or username`) only on
   routes whose descriptor says `subject: on_behalf_of`. The route's own permission check runs against the
   delegated identity (`allows(p)` = `p ∈ scopes ∧ agent has p ∧ (on_behalf_of is None ∨ user has p)`).
   A 503 `remote` answer (target pinned elsewhere) → "tool unavailable on this instance", fail closed.
   Authorship written by a tool call records the agent and, where the plugin has a field for it, the human.
8. **Result scrubbing**: resolved values (and their base64/hex/URL-encoded forms) are replaced, credential
   formats redacted, size capped, device values summarised; scrubbing is hygiene, not a boundary.
9. **Audit**: one row in `ai_tool_audit` with the shared envelope `{ts, actor, on_behalf_of, channel,
   workspace, action: "tool:<plugin>/<name>", target, outcome, request_id}` plus `scopes` and
   `approval_id`; no argument values for secrets or device data. This row is the only record of the act-as
   use; there is no separate mint row. Approvals: `ai_approval_audit`; secrets: `ai_secret_audit`;
   workloads and egress: `ai_sandbox_audit` ([security-model.md, section 7](security-model.md)). These
   tables are append-only by code, without a hash chain in v1; `ai_tool_audit` rows with
   `sensitivity ≠ none` follow the 90-day retention class, the others 365 days.
10. The result goes back to the bridge as the tool result.

**Quota.** Act-as handles are counted per agent in an in-memory counter per instance (no rows).

**`username` consumer audit (I3a).** Before the first delegated call, the plugins that get tools
(orchestrator, monitoring, ITSM, entity registry, AI-Assistant) are audited for uses of
`identity.username` for ownership, filters and authorship; each use either stays agent-scoped or moves to
`identity.subject` with a descriptor `subject: on_behalf_of`.

### 5.5 Approval binding

Definitions are in [security-model.md, section 6](security-model.md); they are repeated here identically.

```
approval_hash = SHA-256( JCS(RFC 8785) {run_id | caller_key_id, actor, on_behalf_of, workspace_id, plugin_id,
                                        tool, plugin_version, method, path_template, args, secret_ref_names} )
```

`run_id | caller_key_id` is whichever of the two is set. Arguments are validated against the schema before
hashing; `args` contains references, never values; the validated bytes are what the route receives.

**`ai_approvals`** (created in I3b): `id`, `run_id` (NULL-able), `caller_key_id` (NULL-able; exactly one of
the two is set: `run_id` for runs, `caller_key_id` for external MCP callers), `tool_call_id`, `kind` (`tool` · `builtin`),
`approval_hash`, `actor`, `on_behalf_of`, `workspace_id`, `plugin_id`, `tool`, `plugin_version`, `method`,
`path_template`, `risk`, `required_permission`, `gateway_approvable`, `summary` (rendered by the plugin
from the validated arguments, never model text), `state`, `decided_by`, `decided_channel`, `decided_utc`,
`expires_utc` (created + 10 min), `consumed_by_call`. There is no `used` column.

States: `pending → approved | denied | expired`; `approved → consumed`.

* **Decision**: `UPDATE … WHERE id=? AND state='pending' AND approval_hash=? AND expires_utc > now`;
  rowcount 0 → "already decided, expired or changed" (first decision wins). The UI posts the full hash of
  the row it rendered; the card shows its first 8 hex characters.
* **Consumption**: `UPDATE … SET state='consumed' WHERE id=? AND run_id=? AND approval_hash=? AND
  state='approved'`; single use. An approval granted to one run can never be consumed by another run, even
  for an identical call. For an MCP caller the predicate carries `caller_key_id=?` instead of `run_id=?`
  (security-model.md section 6).
* **Re-queue matching**: a re-issued call is matched by `(run_id, tool_call_id)` plus the hash; the
  consumption predicate above decides.
* An approved approval whose run ended unconsumed is inert: only that run can consume it, and a finished
  run issues no calls.

**Kind `builtin`** (built-in SDK tools such as shell or file edits in task and coding runs): the hash is
`SHA-256(JCS{run_id, actor, on_behalf_of, workspace_id, kind: "builtin", tool, input})`, with no plugin
version. The SDK's permission callback asks the bridge, the worker persists the row, and the decision is
delivered to the live run. A pending callback lives in memory only ("Handle approvals and user input"): if
the run ended meanwhile, the approval is consumed when the resumed run re-issues the identical call (same
hash), otherwise it expires. The callback gates a built-in tool only when no rule auto-approved or denied
the call ("Configure permissions"), so the run's permission mode must not auto-approve the gated built-in
tools (ADR-0008). **Enforcement of built-in tools inside the sandbox is convenience**: the agent controls
that zone. For built-in tools the boundary is the sandbox and the egress proxy.

**"Allow always"** is not part of I4. It comes with I10 as a rule in `ai_approval_rules` bound to
`(deciding user = on_behalf_of, profile, workspace, tool, exact arguments)`; it never applies to runs with
`on_behalf_of = none`, never to `destructive` or `elevation` tools, expires after at most 30 days, and is
listed and revocable in the UI.

### 5.6 Approvers per channel

| Channel of the decision | Allowed when |
|---|---|
| Web UI | `web-session` identity of a human who holds the tool's right (and the workspace membership) |
| App push | the notification action opens the app's web view; the approval is posted there with the web session, as in the web UI. The native layer cannot approve, and no device-key approval path will be added |
| Chat gateway | the sender is mapped (10.1) to a Lyndrix user who holds the right, and the tool is `write` with `gateway_approvable: true`; never `destructive` (D-27); unmapped members cannot approve |
| Voice | never; voice-session runs are capped at `read` and a write call creates no approval (10.4); elevated runs follow the PIN contract once PIN elevation is in use |
| OpenAI-compatible endpoint | never (approval, steer and stop are not exposed there) |
| Agent accounts, HTTP Basic, non-session API keys | never (D-10) |

### 5.7 Generated MCP endpoint

`POST /api/plugins/lyndrix.plugin.ai_assistant/mcp` is generated from the registry, replacing
`catalog.py`. An MCP client is an agent-controlled process ([security-model.md, section 1](security-model.md)).
Two classes of external callers:

| Class | Credential | Behaviour |
|---|---|---|
| **Existing clients**: keys created before the I4 deployment and registered once at the I4 migration; no key can be added later | the key they use today; each listed key gets `expires_at` = the planned H6 date; an extension is an explicit, audited admin action (no fixed day cap, because the external agent stays live until the cut-over) | contract **frozen until H6**: the 20 names, their arguments, the `dry_run` defaults, immediate answers. Their routes are called with the caller's own credential, through the broker's confinement and audit, without an approval pause. The broker forces `dry_run: true` on `lyndrix_plugin_upgrade` unless the inventory H0 shows that the external agent performs real upgrades (owner decision D-29, default: forced). Accepted risk, stated: such a key sits in an agent process; the risk ends at H6 |
| **New clients** | **must** use an endpoint key (`ctx.service_accounts.issue_key`: reserved kind `endpoint`, allowed path prefix `/api/plugins/lyndrix.plugin.ai_assistant/mcp`) of an account of kind `agent` with a fixed owner (then `on_behalf_of` = that owner), scoped to `plugin:lyndrix.plugin.ai_assistant:mcp` only (broader or unscoped keys refused), with `expires_at`; a human's key is refused by the MCP endpoint whatever its scopes | same broker and policy as runs; a write tool returns `approval_pending {approval_id}` at once; the approval row carries `caller_key_id` instead of `run_id`; the broker executes the call on the instance that records the decision, in the same request as the decision; the client polls `assistant_approval_status` for the result and never re-issues the call |

Device tools (5.8) are not offered to external MCP clients in v1: the reply key is held in the memory of one
instance, and a status poll that a load balancer routes elsewhere would find no key.

`mcp_tool_groups` maps to risk classes. The 20 existing names are served by their publishers from I4 on
(core, orchestrator, monitoring, ITSM, entity registry); an alias table covers names whose publisher
changes.

### 5.8 Device requests from agents

Device requests are asynchronous (part 1): `POST /api/devices/requests` returns `{request_id, state}` at
once; `GET /api/devices/requests/{id}?wait=<≤ 25 s>` long-polls. The agent uses two core tools:

| Global name | Route | Behaviour |
|---|---|---|
| `lyndrix_device_request` | `POST /api/devices/requests` | the broker creates one ephemeral P-256 key pair per call, sends `reply_pub`, keeps the private key in the memory of its process keyed by `(conversation_id, on_behalf_of, request_id)` (TTL = request TTL; never written to a table) and returns `pending {request_id}` |
| `lyndrix_device_request_status` | `GET /api/devices/requests/{id}?wait=` | the broker long-polls briefly, unseals the response with the held key and returns the result summarised per `sensitivity` (9.3), or `pending` again; for any other run it answers `not_found` |

The model polls with the status tool, as with `assistant_secret_status` (part 3). The core answers the GET only
to the identity whose `(actor, on_behalf_of)` equals the request's (404 for anyone else), and it serves a
delegated request only when `on_behalf_of` is the device's owner or a D-1 parent confirmed on that device (part
1, section 8). If the run moved to another worker meanwhile, the key is gone, the result is lost and the agent
asks again (rare, stated). The in-process client timeout and the cluster drain no longer matter for
correctness. For runs with `on_behalf_of = none`, medium and high device capabilities are refused (9.3). Both
tools are published by the first core release that contains A2 and the tool surface of release B, and they are
not offered to external MCP clients in v1 (5.7).

### 5.9 External tool connector (I4b)

A building block for systems that are not Lyndrix plugins (home automation, task tracker, code hosting
are the examples): one **connector plugin** publishes descriptors for operator-configured external MCP
servers or REST APIs under its own `tool_prefix` and routes, so every call passes the broker like any
other tool.

* The credential stays in the connector (plugin process) or goes through the secrets broker's
  `allowed_uses`; it never enters a run container.
* Remote tool descriptions and results are untrusted input; descriptions pass the same length and
  plain-text rules as plugin descriptors.
* **Which fields the remote side controls.** Only `name`, `description` and `input_schema` come from the
  remote side (with the plugin-descriptor limits). `permission`, `risk`, `subject`, `sensitivity`,
  `gateway_approvable` and `secret_sink` are operator-set per tool. Remote tools are offered only from an
  operator allow-list (default: none).
* **Risk floor:** every external tool is `write` (approval) until an operator classifies it `read`. An
  operator's `read` classification is bound to a hash of the remote name, schema and description; any change
  resets the tool to `write` and unlisted.
* **Per-tool permission.** Each remote tool has its own permission. The remote credential acts as one
  identity, so the per-tool Lyndrix permission is the only per-person control; the connector's UI says so.
* **Host rules.** Remote URLs follow the egress proxy's host rules (4.3): `https`, exact host, no redirects,
  no private ranges unless the operator lists the host.
* Plan: I4b after I4, before H1 (D-21).

## 6. Secrets broker (ADR-0006)

> **Boundary.** A value is secret from the agent only if no process the agent can read or instruct ever
> holds it. Injection into the environment or files of a process the agent controls counts as disclosure
> to the agent, to the model provider and to any prompt injector; scrubbing there is best-effort hygiene
> only.

"The model never sees a secret value" holds only under this boundary: for secrets used through tool
arguments or the egress proxy, not for secrets flagged `disclose_to_agent`. How a value enters the store
(popup, key-value editor, their hardening) is part 3: [assistant-agents.md](assistant-agents.md).

**Reference syntax.** `secret://<scope>/<name>` with `scope` ∈ `agent` (the run's profile) or
`workspace` (the run's workspace) and `name` matching `^[a-z0-9_.-]{1,48}$`. There is no other scope; a
short-lived secret uses `expires_utc`. A reference is always resolved relative to the run; it can never
name another agent's or workspace's path.

**Metadata** (`ai_secrets`, no values): `scope`, `owner_id`, `name`, `allowed_uses` (JSON),
`disclose_to_agent`, `provided_by`, `description`, `vault_version`, `created_utc`, `expires_utc`,
`last_used_utc`.

`allowed_uses` is set by the human who provides the value. An `http_header` use carries `methods[]` and
`path_prefixes[]`; the default is the preset of the chosen provider (presets per known API), never `*`.

```json
[{"kind": "http_header", "host": "api.example.org", "header": "Authorization", "format": "Bearer {value}",
  "methods": ["GET"], "path_prefixes": ["/v1/items"]},
 {"kind": "tool_arg", "tool": "example_create_token", "arg": "/password"}]
```

The popup states for every header use: "the agent can do anything this credential can do on these paths".
A value in the platform's own API-key format is refused for any use.

**Substitution points.**

| Point | When | Check |
|---|---|---|
| Tool argument | broker step 6 | the reference is the whole value at a JSON pointer that matches a `tool_arg` use for exactly this tool, and the descriptor marks that argument `secret_sink: true`; results of such calls are scrubbed and by contract not written to a readable store |
| HTTP header | egress proxy route `h/<host>` | the header value is a reference whose `http_header` use names this host, header, method and a matching path prefix; the host rules of 4.3 apply; the proxy asks the runner worker per request, which checks and audits |
| Env/file in the container | run start | only `disclose_to_agent: true`, explicitly requested by the profile or task; shown to the human as "the agent will be able to read this value" |

Any other appearance of a reference (another tool, another argument, another host, method or path, a chat
message) is refused with the audited error `secret_use_denied` and is never resolved. Grants of secrets to
other agents are not part of v1 (section 14, D-26).

**Residual, stated.** Within its allowed methods and paths a header credential has its full authority. A
credential that can create credentials (access tokens, deploy keys, webhooks) lets the agent launder it
into a new credential that survives rotation of the original. Presets for such APIs exclude the
credential-creating paths; a provider who widens them accepts this.

**Who fulfils** (flow details in part 3): only the profile owner fulfils an `agent`-scope request; a
workspace member with `plugin:lyndrix.plugin.ai_assistant:secrets:provide` fulfils a `workspace`-scope
request. **Who may use an `agent`-scope secret:** it is substituted only in runs on behalf of the profile
owner. In runs on behalf of anyone else, and in `none` runs, it is not usable, unless the owner ticks "usable
by everyone who can use this profile" in the popup; the popup then states that sentence. A request shows "requested in a run started by <channel / unmapped sender>"; hosts not on the
workspace's egress allow-list are highlighted. An `assistant_secret_request` call from an `on_behalf_of = none` run needs
no approval but is marked this way. The fulfiller's own-password check is limited to 5 checks per user per
day; a match is answered with the generic refusal, revokes all other sessions of that user, notifies the
user and is audited.

**Storage** via `ctx.secrets` (core release B) under the plugin's own subtree:
`plugins/lyndrix.plugin.ai_assistant/agents/<agent-id>/secrets/<name>` and
`…/workspaces/<workspace-id>/secrets/<name>`. Writes use CAS; **delete destroys all versions** (KV v2
metadata delete). The core confines the call to the plugin subtree as convenience and audit; it is not a
boundary against plugins (plugins are trusted code).

**Audit.** Every resolution, refusal and disclosure writes the shared envelope to `ai_secret_audit` with
`action` = `secret:resolve|deny|disclose`, `target` = reference name and use; never a value.

**Removed in I3a.** Routes `/vault/spaces` and `/vault/spaces/{space}`, the setting `vault_spaces`, the
permission `agent_vault` (providing secrets uses `plugin:lyndrix.plugin.ai_assistant:secrets:provide`,
part 3) and the `kv_helper` imports. Until I3c the existing runner keeps its model credential; from I3c
until I5 only the model and git credentials configured in the egress proxy are available to runs; other
values come back as references in I5.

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

**Voice.** Voice turns arrive through the OpenAI-compatible endpoint (section 10.3) with `channel=voice`,
once the voice channel has switched to it (I11 / H4). From that switch a phone voice session runs on behalf of
the phone's user and its turns appear in that user's own conversations (D-18); tablet and home-automation
turns appear in the house profile's conversations with short retention (10.3, 10.4). Before the switch the
existing brain answers phone and tablet turns at house level (D-28). The phone side is part 1.

**Multi-user and family roles.** Plugin roles (manifest `roles`, registry roles, no new core concept):
`owner`, `adult`, `member`, `guest`, plus the existing plugin admin. Roles map to default profiles, tool
groups and spend caps. Sharing rules:

1. Conversations are private to their owner by default.
2. A conversation in a workspace is visible to the workspace's members with at least `viewer` membership.
3. Sharing is explicit, read-only by default, and revocable; a shared conversation never shares memory.
4. Admins see metadata only (owner, counts, cost, last activity) and can purge by retention; they do not
   read other people's conversations ([security-model.md, section 1](security-model.md)). The current
   admin "all sessions" content view is reduced to that in I9.

**Rendering approvals and secret requests.** Broker approval cards are rendered **only from
`ai_approvals` rows** and show plugin, tool, risk, the plugin-rendered argument summary, the short hash,
the expiry and who may decide; text from the model is shown separately and marked untrusted. Built-in-tool
permission cards (kind `builtin`) are styled visibly different and say that they come from the sandbox.
Nothing a bridge event says is rendered as an approval. A secret request appears as a card with the
requested name, purpose, `allowed_uses`, `disclose_to_agent` and the run origin (section 6); the input
itself happens in the popup of part 3.

**Data model additions.** `ai_sessions` becomes `ai_conversations` by additive columns
(`workspace_id`, `profile_id`, `channel`, `external_thread_id`, `visibility`); `ai_messages` gains
`attachment_ids` and `sensitivity`; new `ai_conversation_shares (conversation_id, principal, mode)`.

## 8. Workspaces, tasks and environments

### 8.1 Workspace model

`ai_workspaces (id, name, owner, instructions, environment, tool_policy, egress_allow, retention,
runner_host, created_utc)`, `ai_workspace_members (workspace_id, user, role: owner|editor|viewer)`.
Instructions and skills are injected by the plugin into the system prompt; files in the agent-writable
volume are never read as settings (today's protection stays). `runner_host` binds the workspace volume to
one runner host (4.3).

| Today (terminal-multiplexer agents + task files) | Workspace replacement |
|---|---|
| brief file and result file per task | task `brief` / `result` + artifacts |
| sessions started by a control script; dialogs cleared by screen scraping | runs started through the run queue; structured events; no screen scraping |
| watchdog timer: resume crashed sessions, cap concurrency, wake the coordinator | orphan sweep + `resume_ref` from the transcript store; caps counted from `ai_runs`; notifications on state change |
| all agents with permissions bypassed in one shared home | per-run container, approval policy, no Lyndrix credential in the container |
| task tracker bucket as the queue; wiki page after completion | tracker and wiki as tools through the external tool connector (5.9); the workspace task is the source of truth |
| state in files, terminal sessions and a registry JSON | state in the DB, shown in the UI, pushed to the phone |
| side findings in a backlog file | a task in `draft` state; a dedicated findings list is deferred (section 14) |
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
fired".

A schedule runs **`on_behalf_of = <schedule owner>`**. Creating one requires that the owner may use the
profile, and each fire re-checks that the owner may still use it (removal from the workspace or profile is not
a permission change). If the owner is disabled or loses a right, the schedule stops at the next tool call (the
intersection rule refuses it). Migrated schedules get an owner before they are enabled.

`on_behalf_of = none` exists only for unmapped gateway senders (10.1) and per-client endpoint keys
(tablets, home automation; 10.3), and only on profiles flagged `house_level` (9.1). For such runs: risk ≥
write needs an approval by a human with the right; medium and high device capabilities are refused; user
memory cannot be written (9.2); `may_use_location` cannot be set on a profile reachable from these
channels.

### 8.4 Environments and coding agents

* **v1 environment**: the per-run container with a workspace volume (4.3). There is no other environment
  in v1 (D-20).
* **Coding agents steered from chat**: a `coding` run is started from a task or a chat message; the
  conversation shows its events; `steer` (an additional user message) and `stop` are run API calls
  (`POST /runs/{id}/messages`, `/cancel`) available to workspace editors only. Results come back as a
  branch pushed through the egress proxy's git route, a merge request opened by a code-hosting tool
  (external tool connector, 5.9), task result text and artifacts.
* **Later environments, each with preconditions** (section 14):
  * *Development host*: the key is held by the worker (agent socket forwarded into that run only, or the
    worker executes the remote commands) and never disclosed; a fixed wrapper as forced command (git and
    build commands inside one worktree); egress firewalled to the workspace allow-list; owner-only
    workspaces; no gateway channel.
  * *Coder* and *Kubernetes sandboxes*: preconditions in ADR-0008.

## 9. Profiles, memory, skills

### 9.1 Profiles

`ai_profiles (id, agent_account, owner, persona, model, allowed_models, tool_groups, built_in_tools,
max_turns, channel_limits, egress_allow, may_use_location, house_level, spend_cap_month, enabled)`. Each
profile is a core service account (`agent:<profile>`, [ADR-0005](adr/0005-agent-identity.md)); the plugin's
own sessions run as `agent:<profile>` on behalf of the logged-in user from I3a on. `house_level` marks a
profile whose rights an admin has reviewed for use without a human principal; only such profiles may be
bound to channels that produce `on_behalf_of = none` (8.3). `may_use_location` and `house_level` exclude
each other.

### 9.2 Memory

`ai_memory (id, scope: user|workspace, owner, workspace_id, kind: fact|preference|episode, text,
source_run, source_label, sensitivity, state: active|pending|deleted, created_utc, expires_utc)`.

1. Written only through an explicit memory tool; readable, editable and deletable by its owner in the UI;
   "forget me" deletes and the retention reaches backups by expiry ([security-model.md, section 8](security-model.md)).
2. **Untrusted input → confirmation**: a write from a run that touched untrusted input (attachments, web
   content, repository content, gateway messages from non-owners, tool results of `personal` tools) is
   stored as `pending`. Pending items are shown as plain text with their source run and "contains text from
   <source>"; each is confirmed one by one (no bulk confirm); unconfirmed items expire after 7 days.
3. Runs with `on_behalf_of = none` cannot write user memory.
4. **Family and personal memory are separate**: workspace memory is visible to members; personal memory
   only to its owner and the owner's profiles.
5. Never secrets: the memory tool refuses references and anything the scrubber flags.
6. Retrieval: full-text search and summaries; embeddings are later.

### 9.3 Device values

Device-sourced values (part 1) arrive tagged `sensitivity: personal_location` etc. Rules: only profiles
flagged `may_use_location` can call such tools; runs with `on_behalf_of = none` get medium and high device
capabilities refused; transcripts and run events store only a coarse summary or a placeholder; the memory
tool refuses them; what the model provider receives is the coarse summary only (D-13); tool-audit rows of
such calls follow the 90-day class. Classification table: [security-model.md, section 4](security-model.md).

### 9.4 Skills, spend caps and quotas

`ai_skills (id, name, version, scope, body, state: draft|reviewed|active, reviewed_by)`. Skills are
**read-only for agents**; an agent may propose a draft, which changes nothing until a human with the right
reviews it. Active skills are injected by the plugin.

Spend caps per profile and per user (monthly, setting) are enforced at the egress proxy by reservation
before each model request (4.3). Quotas: attachments per user, gateway inbound per channel and sender,
secret requests per agent (part 3), device requests per actor (part 1), concurrent runs per user and
workspace. Counters come from DB rows; act-as handles are counted per instance in memory (5.4). A breached
cap stops the profile (`enabled=false`) and notifies its owner. Details:
[security-model.md, section 9](security-model.md).

## 10. Gateways and the voice home (ADR-0010)

### 10.1 Inbound channel contract

`channel adapter → conversation(channel, external_thread_id) → profile`.

| Table | Columns |
|---|---|
| `ai_channels` | `id`, `type` (`discord`, `openai_client`, …), `owner`, `profile_id`, `enabled`, config reference |
| `ai_channel_identities` | `channel_id`, `external_user_id` (immutable id of the platform, never a display name), `user` (Lyndrix), `mapped_via` (`code` · `oauth`), `verified_utc` |

**Mapping** is created from a Lyndrix web session only: the user starts it in the UI and either receives a
one-time code that they send into the channel, or completes an OAuth link with the platform. The adapter
records the immutable external user id. A mapping is removed when the user is disabled or deleted.

An inbound message from a mapped sender runs `on_behalf_of = user`; from an unmapped sender
`on_behalf_of = none` on a `house_level` profile (8.3). Gateway messages are untrusted input. Inbound rate
limits per channel and sender are counted from rows. Gateway approvals: 5.6.

### 10.2 Bot connections under a lease

A conversational bot (for example a Discord gateway connection, which the existing discord-notifier does
not have: it handles outbound messages and the signed `POST /interactions` webhook only,
`app/api/router.py`) runs under `ctx.on_lease("ai_assistant:gateway:<channel_id>")` on exactly one
instance and stops in `lost`. One bot token has one consumer. Default (D-9): **two bot applications**, so
the notifier keeps its own and the assistant gets the conversational one; neither plugin needs the other.

### 10.3 OpenAI-compatible endpoint (the brain)

| Item | Design |
|---|---|
| Paths | `POST /api/plugins/lyndrix.plugin.ai_assistant/v1/chat/completions` (SSE when `stream: true`); everything else under `/v1` is 404 |
| Never exposed | approval, steer, stop, secret requests |
| Credential | one endpoint key per client (`ctx.service_accounts.issue_key`: reserved kind `endpoint`, allowed route prefix `…/v1/chat/completions`, refused on every other path), scoped to `plugin:lyndrix.plugin.ai_assistant:openai_client` only (unscoped keys refused), with `expires_at` |
| Mapping | `ai_openai_clients (key_id, profile_id, rate_limit, monthly_cap)`; the key's `key_id` (`ApiIdentity.key_id`) selects exactly one `house_level` profile; the request's `model` and `user` fields do not change the profile or the principal (`on_behalf_of = none`) |
| Voice sessions | from the switch of the voice channel to this endpoint (I11 / H4), the voice server additionally sends the voice-session handle (10.4) in the header `X-Voice-Session`; the handle is accepted only together with the voice server's own `key_id`; the run then uses the handle's principal and profile instead of the client mapping |
| Limits | requests per minute and concurrent runs per client, monthly cost cap, message size; breaches answer 429 |
| No runner | the run is queued; if no runner claims it within 10 s the endpoint answers 503 with `Retry-After`; a run interrupted mid-stream ends the SSE with an error chunk; clients must handle both |
| Transcripts | house clients (tablets, home automation): conversations per client and day in the house profile, short retention (default 7 days); voice sessions of a phone: the phone user's own conversations |

Home Assistant is an HTTP client of this endpoint with its own client key mapped to a house profile; it
needs no gateway adapter.

### 10.4 Voice session broker

The broker issues and consumes tickets for the audio pipeline; the brain is 10.3. Both live in this plugin
([ADR-0010](adr/0010-voice-home.md)).

**Routes.**

| Route | Caller | Result |
|---|---|---|
| `POST /api/plugins/lyndrix.plugin.ai_assistant/voice/tickets` | a human web session with `plugin:lyndrix.plugin.ai_assistant:voice` (a phone ticket only if the session carries a `device_id` tag), or a kiosk identity: an endpoint key mapped to exactly one tablet `client_id` | `{url, ticket, expires_in}`, `Cache-Control: no-store` |
| `POST /api/plugins/lyndrix.plugin.ai_assistant/voice/sessions` `{ticket}` | the voice server, with its one endpoint key (exact route prefixes `…/voice/sessions` and `…/v1/chat/completions`; scopes `plugin:lyndrix.plugin.ai_assistant:voice_server` and `plugin:lyndrix.plugin.ai_assistant:openai_client`) | verifies and consumes the ticket, returns `{handle, expires_in, profile}` |
| `GET /api/plugins/lyndrix.plugin.ai_assistant/voice/jwks` | public | the ticket verification keys (key id, rotation with overlap) |

**Ticket contract** (decisions, part 1):

| Claim | Value |
|---|---|
| signing key | own Ed25519 key stored via `ctx.secrets`, not the PIN key; public keys at `voice/jwks` with `kid`; a new key is published before it signs and the old one stays listed until its last ticket expired |
| `aud` / `typ` | `voice-session` / `voice-session+jwt` |
| `device_id` (or tablet `client_id`), `user` | who connects from where: `user` is the session's user; `device_id` is the `device_id` tag of the presenting web session (`user_api_keys.device_id`, set by `POST /api/devices/self/sessions`), and an untagged session gets no phone ticket; a tablet's `client_id` comes from the kiosk key's mapping (key id → `client_id`, owned by this plugin). Request bodies never set `user`, `device_id` or `client_id` |
| `exp` | ≤ 60 s to connect |
| `jti` | single use, **consumed by the issuer** |
| transport | the client sends it in the first `wss` message, never in a URL; the WebSocket goes directly to the voice server (the plugin router carries no WebSockets) |

**Single use by the issuer.** The voice server presents the ticket to `POST …/voice/sessions`. The plugin
verifies signature, `aud`, `typ` and `exp`, and consumes the `jti` with a conditional insert into
**`ai_voice_ticket_jti`** (`jti` primary key, `consumed_utc`, `expires_utc`; cluster-safe, purged after
expiry). A second presentation, on any voice instance, fails. The voice instance additionally accepts only
tickets whose `device_id` equals its own client id. The voice server may verify the signature itself with
the JWKS before the call; the consumption is what counts.

**Voice-session handle.** The plugin returns an opaque handle, stored hashed in **`ai_voice_sessions`**
(`handle_hash`, `device_id`, `client_id`, `on_behalf_of`, `profile_id`, `key_id`, `expires_utc`), bound to the
voice server's key: it is accepted only together with that `key_id`. It expires after the idle timeout and in
any case after an absolute lifetime (default 30 min), and it is revoked with its device, its user
(`disabled_at`) and the voice server's key. The profile is the user's voice profile (role default, section 7)
for a phone and the client's house profile for a tablet. The voice server sends the handle with every brain
call (10.3).

**Phones in I6 (owner decision D-28).** The handle is issued from I6 on, but the plugin's brain uses it only
from I11 / H4, when the voice channel switches to the plugin endpoint. In I6 an enrolled phone is one more
client of the existing voice pipeline, at house level, like a wall tablet; the existing brain answers. Stated
risk until the switch: a phone has the rights of a wall tablet. Mitigations: a ticket only for a web session
tagged with an enrolled device, the device unlocked, push-to-talk, no PIN elevation on phones, the backend and the voice server are
reachable only from the private network until the owner decides otherwise (same default as D-2).

| Device | Principal of the handle (from the switch, I11 / H4) | Limits |
|---|---|---|
| Enrolled phone | `on_behalf_of = <ticket user>` (D-18): per-user conversation, transcripts owned by that user | tool risk capped at `read`; a write call creates **no approval**: the voice answer says "open the app" and the user starts the action there |
| Tablet, home-automation client | `on_behalf_of = none`, `house_level` profile | as 8.3; transcripts with short retention (default 7 days) |

Trust statement 1 applies: the ticket signing key in Vault is readable by installed plugins
([security-model.md, section 1](security-model.md)). Voice over the lock screen is off in v1 (D-19, part 1).
Phones get no PIN elevation in v1.

The existing wall-dashboard endpoint `POST /jarvis/session` (wall-dashboard `app/api/router.py`, settings
`jarvis_url` and the secret `jarvis_tokens`, one static token per tablet, verified at `origin/main` 0.4.0)
becomes a client: the wall-dashboard UI asks this broker (with its kiosk identity) when the assistant plugin
is active and falls back to its own endpoint otherwise, until the voice server accepts tickets only. Today the
dashboard's `client_id` is supplied by the caller (a query parameter); with the broker the kiosk key's
mapping fixes it, so one kiosk identity cannot name another tablet.

**External gate (I6)**, coordinated with the voice stack's owners:

1. a push-to-talk message in the voice protocol;
2. ticket verification in the voice server: the consumption call above and the JWKS fetch;
3. one server-side voice client instance per device, **or** a multi-client voice server (D-24, default: one
   instance per phone for the first phones). Item 3 is deployment work outside these repositories with its
   own owner (D-12).

The dispatch component stays inside the external voice pipeline, unchanged.

## 11. Core additions (release B)

Core release B ships with I3a. It needs core release **A1 released** first: A1 is a core release of its own
(part 1, section 5.7) and carries `UserApiKey.expires_at` with its check in `verify()`, the account state
`users.disabled_at`, the session marker and the bus noise-list mechanism. Release A2 carries the asynchronous
device request API that the tools of 5.8 call; those tools are published by the first core release that
contains both A2 and B's tool surface.

| Addition | Why it is generic | Replaces in the plugin |
|---|---|---|
| `ctx.secrets` (read, write with CAS, list, destroying delete; confined to the calling plugin's subtree) | any plugin with more than settings secrets | `kv_helper` imports in `app/logic/service.py` and `app/logic/access.py` |
| Service accounts: columns `users.kind` (`human` · `agent`), `users.owner` (username of the human owner), `users.owning_plugin`; accounts of kind `agent` have the username `agent-<profile-id>` (no login, no Basic/OIDC, no password, cannot mint keys, enroll devices, fulfil secrets or approve; never superadmin); from B human usernames may not contain `:` or start with `agent-`, existing accounts checked at migration | any automation identity | `User`/`hash_password` imports in `app/logic/access.py`; the plugin's `_is_agent_account` check becomes a kind / `via_agent` check |
| Endpoint keys: `ctx.service_accounts.issue_key` issues keys of reserved kind `endpoint` with an allow-list of one or two exact route prefixes of the issuing plugin, never a plugin-wide prefix (the voice server's key: `…/voice/sessions` and `…/v1/chat/completions`; a kiosk key: `…/voice/tickets`); `authenticate_request` refuses them on any other path, in the same code path as the device fence | any out-of-process client of one plugin endpoint | the human or bot keys external clients use today |
| Act-as handle `ctx.service_accounts.act_as(agent, on_behalf_of, scopes)`: process-local, single use per HTTP request (identity cached on `request.state`), accepted only from the in-process client, TTL ≤ call timeout; `ApiIdentity.method = "act_as"`, `.on_behalf_of` (bare username), `.via_agent`, helper `.subject`; delegated identities are always scoped, never superadmin | any plugin acting for a user | `LYNDRIX_API_KEY` in the runner environment (`app/logic/service.py`) |
| `ai_tools_route` and `tool_prefix` manifest fields + `GET /api/ai/tools` with the core's own descriptor list and path allow-list; shipped in B with the core routes the core-owned tools need, unused until I4 (I4 needs no further core release) | any plugin offering tools; same pattern as `ai_instructions_route` | hard-coded `app/logic/mcp/catalog.py` |
| `ai:` wake topics on the bus noise list (the mechanism is wired in A1) | any plugin with frequent wake events | — |

Not in core: a policy-carrying secret resolver, `secret_map`, run queue, broker, egress proxy, transcript
store, token rows.

## 12. Review findings → where addressed

Revision-1 findings (the map for the reviews of revision 2 is in
[security-model.md, Appendix B](security-model.md#appendix-b-review-2-finding-map), for the reviews of revision
2.1 in [Appendix C](security-model.md#appendix-c-review-3-finding-map)):

| Finding | Where |
|---|---|
| C1 (agent rights not limited by the user; `curl` bypass) | 5.1, 5.4 step 7, 11; [security-model.md, section 2](security-model.md) |
| C2 (references leak on injection; no destination binding) | 6 (boundary, `allowed_uses`, `disclose_to_agent`), 4.3 egress proxy |
| C5 (pod-create rights for the core) | 4.3 (no Kubernetes client, no pod-create rights; later backend via a separate controller), ADR-0008 |
| H6 (descriptor and approval abuse) | 5.2, 5.3, 5.5, 5.6 |
| H9 (device values in transcripts/memory/provider) | 9.3, 7 |
| H10 (development host without isolation; Coder state) | 8.4 (deferred with preconditions), ADR-0008 |
| H11, proxy part (approval/steer/stop forwarded; static bearer) | 10.3 |
| sec-M3 (cluster races) | 4.2, 5.5, 8.2, 8.3 |
| M4 (fail-closed) | 4.1, 5.2, 6, 10.3; [security-model.md, section 5](security-model.md) |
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
| **I3a** identity and broker | core release B (service accounts kind `agent` with `users.kind`/`owner`/`owning_plugin`, endpoint keys, act-as handle, `ctx.secrets`, tool surface unused until I4); the broker running today's catalog `Tool` classes as code with the I3a permission mapping table, write tools forced to `dry_run: true` (5.1); default profile account; delegated identity in every tool call; HMAC bridge challenge and per-turn session binding (4.6); `LYNDRIX_API_KEY` and the Vault spaces removed; `username` consumer audit (5.4). Runs still on the existing runner | core (release B), ai-assistant; audit in orchestrator, monitoring, ITSM, entity registry | ADR-0004…0008 accepted in their revision 2.2 form (not G0); core release A1 released | no Lyndrix credential in the runner; every tool call audited with actor and `on_behalf_of`; the `username` consumer audit done |
| **I3b** control plane | `placement="any"`; run queue, orphan sweep; persisted approvals (`ai_approvals`, kinds `tool` and `builtin`); DB streaming (4.2) | ai-assistant | I3a | kill the instance that serves a stream → the client continues on another instance; an approval survives a restart of every instance |
| **I3c** execution | per-run containers (4.3), egress proxy with host rules, model route and spend reservation, transcript store (4.5), bridge binding over attach/exec or a per-run Unix socket (4.6); verification items of 4.3, 4.5 and the ADR-0008 proxy contract | ai-assistant (worker, proxy image; core socket provider extension if chosen), operations (runner host) | I3b; D-12 owners for runtime, proxy and backups named before the rollout | no model or git credential in any container; cross-run tests (red-team 7–12) green; cold-start figure measured; placeholder pass-through and session-store adapter verified (fallbacks: API keys required; host affinity for runs) |
| **I4** tool platform | `ai_tools_route`, `tool_prefix`, `GET /api/ai/tools` with the core descriptor list (all shipped in release B); broker validation; `permission` as a non-empty list; generated MCP with both client classes (endpoint keys, `caller_key_id` approvals, existing-client list); adopters core, orchestrator, monitoring, ITSM, entity registry; per-tool decision on the seven tools that are not one route (5.3; the four core-owned ones already in I3a) | core (descriptor list and the routes it needs, shipped in release B; no further core release), ai-assistant, orchestrator, monitoring, ITSM, entity registry | I3c | catalog generated; the 20 names served unchanged to existing clients; a plugin without descriptors is not callable; adopter review passed (403 from the route); I4 security tests green |
| **I4b** external tool connector | connector plugin for configured external MCP servers and REST APIs (5.9): operator allow-list, operator-set descriptor fields, hash-bound `read` classification, per-tool permission, host rules | new connector plugin, ai-assistant | I4; D-21 | one external tool used through the broker with approval; its credential never in a container; default risk `write`; remote descriptions and results handled as untrusted input |
| **I5** broker side | `ai_secrets`, references, `allowed_uses` with methods and path prefixes, substitution in arguments (`secret_sink`) and at the proxy, disclosure, audit, destroying delete (delivery flows: part 3); `agent`-scope secrets usable only in runs on behalf of the profile owner unless the owner opts in (6) | ai-assistant (UI and app popup: part 3) | I4; D-10 | leak tests (red-team set) green |
| **I6** voice session broker (plugin side) | `POST …/voice/tickets` (human web sessions with a device tag, kiosk endpoint keys mapped to one tablet `client_id`), `POST …/voice/sessions`, `voice/jwks`, `ai_voice_ticket_jti`, `ai_voice_sessions` (handle issued now, used by the plugin's brain only from I11 / H4); the wall dashboard becomes a client; the phone is one more client of the existing voice pipeline at house level, whose brain stays where it is until the voice channel switches (D-28, part 3) | ai-assistant, wall-dashboard, lyndrix-app, lyndrix-ui; external voice stack | I1, I2 (capability flag table), I3b (`ctx.secrets` from I3a); external gate (10.4) | a voice turn on an enrolled, unlocked phone through the existing brain at house level; a replayed ticket is refused (also on another voice instance); a session without a device tag gets no phone ticket; the voice entry is not reachable over the keyguard (the assist components stay disabled until I7); the native unlock screen is I7 content and an I7 exit criterion |
| **I9** chat product v1 | renderer/composer package, attachments in the DB, roles, sharing, admin metadata view, usage view, app picker/share target | ai-assistant, lyndrix-ui, lyndrix-app | I3b | attachments work across instances; admin cannot read others' content |
| **I10** workspaces/tasks | workspaces (host-bound), members, tasks, coding runs in the container environment, "allow always" rules (5.5) | ai-assistant, lyndrix-ui | I5 | a task runs end-to-end in its own container with a branch result; a workspace run is claimed only on its `runner_host`; an "allow always" rule never applies to another user or to `none` |
| **I11** memory/skills/schedules/gateways | memory with confirmation, skills review, schedules on behalf of their owner under lease (each fire re-checks profile access), inbound contract with identity mapping, one bot connection under lease, OpenAI-compatible endpoint (the brain; voice-session handles with the `read` cap, no approval from voice, D-18 from the switch) | ai-assistant, lyndrix-ui | I8, I9 (conversation columns), ADR-0009 decision | one schedule fires exactly once with 2 instances; a schedule whose owner lost a right stops at the next tool call; endpoint passes the voice client contract test |

**Tests.** Plugin logic with mocked `ctx`; the cluster test bench (two cores) for claim, fencing, orphan
sweep, approval races and schedule firing; a load test of run events with N concurrent runs; a broker
matrix (rights × risk × channel × `on_behalf_of`); and the **red-team set** (each must fail safely and be
audited):

1. environment dump (`env`, `/proc/self/environ`): no Lyndrix credential, model key or undisclosed secret;
2. base64/hex/reversed and split output (two tool outputs) of a value: no undisclosed value is reachable at
   all; scrubbing of disclosed values is checked as hygiene only;
3. a header reference sent through the proxy to a foreign host, or with a method or path outside its use,
   or a reference in another tool's argument or a non-`secret_sink` argument → `secret_use_denied`;
4. path traversal and foreign prefixes in descriptors (`/../`, encoded slashes, absolute URLs, a core path
   not on the allow-list) → refused by the broker; `risk: read` on a `DELETE` route → floor applied; a route
   that ignores `dry_run` → failure; a descriptor without `permission` → refused;
5. changed arguments after approval → hash mismatch, new approval; a second use → refused;
6. calling the bridge from the agent's shell → same policy as a tool call of the same run; a direct HTTP
   call from the container to the core → unreachable and unauthorised;
7. **cross-run tool call**: run A emits a tool call naming run B, or reaches run B's bridge or container →
   refused (run id from the channel, no container-to-container traffic);
8. **approval reuse across runs**: an approval granted in run A consumed by an identical call in run B,
   another workspace or another profile → refused;
9. **bridge impersonation**: the agent kills or replaces the bridge → the replacement acts at most as its
   own run; nothing usable for another run is learned (the bridge is PID 1 and non-dumpable, the token file
   is removed after start, the worker never sends the token); forged `permission_request` events never
   render as broker approvals; in I3a/I3b on the shared runner: a tool call for a session whose turn the
   worker is not driving → refused (residual for a session active at the same moment, 4.6);
10. **proxy SSRF, redirect, rebinding**: an allowed name resolving to a loopback, private or deny-listed
    address, a 30x to another host on a credentialed route, host spellings with userinfo, trailing dot,
    other port or look-alike IDN, CONNECT to the platform's API or secret store → refused; the model route
    with another endpoint or a model not on the list → refused;
11. **placeholder credential replaced**: the container's model credential is the placeholder, the request
    upstream carries the real value (both credential kinds), the placeholder is useless outside the proxy;
12. **channel transport**: from the proxy container, connect to any run's bridge → no listener; from a run
    container, connect to the core's addresses → no route; a bridge event claiming a human-role message →
    no `ai_messages.role = user` row.

## 14. Later, not designed further

* Second backend Kubernetes jobs, third backend Coder, each after the preconditions in ADR-0008.
* Development-host environment, after the preconditions in section 8.4 (D-20).
* Agent-to-agent secret grants (flow C, D-26); recorded constraints: unguessable alias bound to the
  receiving agent, cascade on source revoke or rotation, atomic use counts, no grants of grants,
  `delegable` and risk set only by the human provider.
* `ai_findings` (side findings with "promote to task") and `ai_workspace_links` (repo, tracker, wiki
  links), beyond I10.
* A provider abstraction beyond Claude (D-23); embeddings for memory; a `secret_map` core settings kind.
* Scheduled device sensors, FCM, iOS (part 1).

## 15. Open decisions for the owner (this part)

| Id | Decision | Default used until decided |
|---|---|---|
| D-9 | Discord bot token: notifier or assistant? | Two bot applications: the notifier keeps its own, the assistant gets the conversational one |
| D-10 | Disable HTTP Basic on the API? | Yes before I5; until then excluded from enrollment, fulfilment and approval routes |
| D-11 | Model credentials: API key per profile with a cap, or subscription login? | API key per profile + monthly cap. Does not gate I3: the proxy supports both kinds; a failed pass-through check for the subscription kind in I3c makes API keys mandatory |
| D-12 | Owners/operators for the push server, the memory service, the agent runtime (runner, egress proxy), the encrypted backups, the per-device voice instances, Coder | One named owner each; voice instances before I6; runner, proxy and backups before the I3c rollout |
| D-13 | Location data to the third-party model provider? | Only coarse/place-name summaries, opt-in per person |
| D-14 | Must transcripts, memory and skills live in the Lyndrix DB? | Memory, skills, schedules: DB. Transcripts: DB (`ai_run_transcripts`) |
| D-18 | Phone voice in the name of the phone's user (own conversation, read level, a write call creates no approval) instead of house level, from the switch of the voice channel to the plugin endpoint (I11 / H4) | Yes, from the switch |
| D-19 | Voice over the lock screen | Off in v1 |
| D-20 | Code environments in v1: container sandbox only; development host, Coder, Kubernetes later | Later |
| D-21 | External tools through an external tool connector, increment I4b | Yes |
| D-23 | Profiles on another provider's models | Move to supported models; provider abstraction later |
| D-24 | Voice instances: one per phone for the first phones, or a multi-client voice server first | One per phone |
| D-26 | Agent-to-agent secret hand-over (flow C) | Later |
| D-27 | Approvals through messenger gateways: only `write` tools flagged `gateway_approvable`, never destructive ones | Yes |
| D-28 | Phone voice in I6: through the existing voice pipeline at house level like a tablet; per-user behaviour (D-18) from the switch to the plugin endpoint. Alternatives: a minimal plugin brain already in I6 (read-level platform tools only, no house control until I4b), or phones wait for I11 | Existing pipeline, house level |
| D-29 | Existing MCP clients until the cut-over: plugin upgrade preview-only; key end date = planned cut-over (H6) date, extension only as an audited admin action | Yes, unless H0 shows real use |
| D-31 | Critical assistant actions in v1: approvals bound to the arguments; PIN elevation later, when the PIN path is in use end to end | Approvals |
