# Assistant Platform: the AI-Assistant plugin as a self-hosted chat platform

> **Status: Revision 3 — owner decisions of the first decision round applied; under review. Not implemented.**
> Revision 3 applies the owner's answers to the open decisions of revision 2.2 (section 15, cited as "owner
> decision D-n"); the map from each decision to the sections that apply it is in
> [security-model.md, Appendix D](security-model.md). Everything revision 3 does not change stays as reviewed in
> revision 2.2.
> Revision 2.2 was written 2026-12-12 against `origin/main` of lyndrix-core (API 1.15.0), the AI-Assistant plugin 0.5.1
> (runner image 0.2.0), the IaC Orchestrator 1.10.1, the wall-dashboard plugin 0.4.0 and the
> discord-notifier plugin. Revision 1 was reviewed by an independent security and an independent
> architecture review (section 12). Revisions 2.1 and 2.2 apply the second and third rounds of both reviews as
> decided by the supervisor; the map from review-2 findings to sections is in
> [security-model.md, Appendix B](security-model.md#appendix-b-review-2-finding-map), the map for review 3 in
> [Appendix C](security-model.md#appendix-c-review-3-finding-map).
> Part of the document set described in [index.md](index.md), which also holds the integrated phase plan,
> verification and operations. Decision records: [ADR-0006](adr/0006-secret-references-and-broker.md),
> [ADR-0007](adr/0007-assistant-placement.md), [ADR-0008](adr/0008-execution-backend.md),
> [ADR-0010](adr/0010-voice-home.md), [ADR-0011](adr/0011-tool-registry.md),
> [ADR-0012](adr/0012-storage-of-transcripts-memory-skills-files.md) (proposed),
> [ADR-0013](adr/0013-voice-on-the-phone.md) (proposed), [ADR-0014](adr/0014-user-presence-confirmation.md)
> (proposed, part 1).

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

**Non-goals.** Implementation; a second agent runtime for code execution (the direct runtime of section 4.7
runs no code and no built-in tools); Kubernetes, workspace-manager or development-host execution in v1
(section 14); model providers beyond the supported model family and embeddings in v1 (section 14, I12); wake
word on the phone; full access over the lock screen (locked turns are capped, section 10.5, owner decision
D-33); admin access to others' conversations unless the user shares them (section 7, owner decision D-17);
WhatsApp (not planned, owner decision D-22).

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
| R1 | Chat UI (web + app): history, streaming, attachments, voice, multi-user with roles | 7, 10 | I9 (phone voice: I6 turn API and direct runtime, 10.5; house brain endpoint I11) |
| R2 | Workspaces with context, files, tasks, agent sessions, history; replace terminal-multiplexer agents and task files | 8 | I10 |
| R3 | Native tool connection through plugins (registry, MCP-compatible, rights per tool/workspace, PIN for critical actions); external systems such as home automation, task tracker, code hosting | 5 | I4 (plugins), I4b (external tool connector) |
| R4 | Secrets in the Lyndrix Vault: references instead of plaintext, audit, never in chat/logs/memory | 6 | I3a (spaces removed), I5 (broker) |
| R5 | Code environments: development host, Coder, cluster sandboxes; coding agents steered from chat | 4.3, 8.4 | I3c (container backend), I10 (coding runs); development host, Coder, Kubernetes later (section 14, D-20) |
| R6 | Memory, skills, profiles as plugin data; migration incl. crons and gateways | 9, 10 | I8, I11, H* (part 3) |
| R7 | Core thin, everything plugin/connector | 1, 11 | I3a/I4 (core release B only) |
| R8 | Check the existing plugin first and build on it | 3 | all |
| R9 | API usable by humans and agents (part 3) | 1, 5.4 | I3a, I8 |

Narrowings, each an owner decision: the v1 code environment is the per-run container with a workspace
volume on the container host; Kubernetes-native execution and a workspace manager are later backends behind
the backend contract (section 4.3, ADR-0008, D-20). External tools go through the connector of section 5.9:
a versioned catalog repository and MCP servers per profile (D-21).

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
| direct-runtime turns (4.7): phone voice turns and other `runtime: direct` profiles, run in the instance that received the request | |
| speech connector (10.6), share and intake routes (6.1–6.4) | |
| schedules (fired under a cluster lease), gateways (bot connections under a lease) | |
| attachments (DB), profiles, memory, skills, workspaces, tasks | |

While no runner is alive the plugin reports `degraded` through `ctx.set_status` (non-blocking), new runs
stay `queued`, and the chat API keeps answering. **Runner loss pauses container runs, never the chat API and
never direct-runtime turns** (4.7).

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
| `actor`, `on_behalf_of`, `channel` | principal envelope (actor `agent:<profile>`; `on_behalf_of` = a bare username or none; channel `web`/`app`/`voice`/`gateway:<id>`/`schedule`/`openai:<client>`/`agent` (10.8)) |
| `status` | `queued` → `running` ⇄ `waiting_approval` → `succeeded`/`failed`/`cancelled`; `interrupted` (runner lost, resumable) |
| `owner_instance`, `owner_incarnation`, `claim_token`, `claimed_utc`, `heartbeat_utc` | claim and fencing, DB clock |
| `cancel_requested` (bool), `resume_ref` | cooperative cancel; SDK session id for `resume` from the transcript store |
| `attempt`, `not_before`, `error`, `cost_usd`, `tokens_in/out` | retries, scheduling, outcome, accounting |
| `runtime` | `container` (default; claimed by a runner) · `direct` (claimed at insert by the receiving instance, 4.7); copied from the profile at enqueue |
| `locked`, `first_token_ms` | direct turns only: the locked-turn flag of 10.5 (stamped at enqueue, never changed) and the measured time to the first text chunk (4.7) |
| `via_device` | the device account of a shared device (10.7), else NULL |
| `parent_run_id`, `from_profile`, `chain` | set for a run started by `assistant_agent_message` (10.8): the source run, the source profile, the list of profile ids in the chain |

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

**`RunSpec` is engine-neutral** (owner decision D-20). It carries only: `run_id`, `kind`, `image_digest` (a
content digest, never a tag), `limits` (`cpu`, `memory_bytes`, `pids`, `wall_clock_s`), `volume`
(`VolumeRef`, mount point `/workspace`), `egress` (the proxy address the backend must make the only way
out), `env_file` (opaque bytes the backend must deliver without a command line), `labels` (`run_id`,
`claim_token`) and `bridge` (`attach` or `unix_socket`). It carries **no** container-engine field (no network
name, no capability list, no security-option string, no mount syntax, no namespace, no pod field): each
backend maps the neutral fields to its own primitives and states in its contract row (below) how it meets
each guarantee.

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
  both kinds. If the subscription kind fails the check, API keys are required. Model access is a secret per
  profile with the sink `model_provider`, shareable like any other secret (owner decision D-11, section 6.3);
  the proxy resolves it for the run's profile, directly or through a share.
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

**Model calls through the `ModelProvider` interface.** The proxy's model route does not speak one vendor
API directly: it calls a `ModelProvider` (4.8). The same interface is used by the direct runtime (4.7), so
request shape, tool-call mapping, usage accounting, spend reservation and the credential sink are defined
once. v1 has one implementation, for the supported model family (owner decision D-23).

**Backend contract (owner decision D-20).** The container host is the only v1 backend. Later backends are
additive, and each must meet the same guarantees; the table is normative for every backend and repeated in
[ADR-0008](adr/0008-execution-backend.md).

| Guarantee | Container host (v1) | Kubernetes-native (later) | Workspace manager (later) |
|---|---|---|---|
| Volume | engine volume per workspace (host-bound) or ephemeral per run | persistent volume claim per workspace (zone-bound) or ephemeral volume | the manager's workspace storage, one per Lyndrix workspace |
| Network isolation | per-run internal network or inter-container traffic off; only the proxy port reachable | default-deny network policy per run pod; egress only to the proxy | template-level network rules; egress only to the proxy; verified per template |
| Bridge channel | engine attach/exec stream or per-run Unix socket; no listener | pod attach/exec through the runner component; no listener | the manager's agent or exec channel through the runner component; no listener |
| Egress proxy placement | one proxy container per runner host | proxy deployment in the run namespace, reachable only from run pods | proxy reachable only from workspaces of the template |
| Limits | CPU, memory, pids at create; wall clock by the worker | pod resource limits and namespace quota; wall clock by the worker | template quotas; wall clock by the worker |
| Image pinning | pre-pulled by digest | image by digest, admission policy refusing tags | template pins the image by digest |
| Credentials in the zone | none (placeholders only) | none; no service-account token mounted | none; no manager token inside the workspace |
| Cleanup | `stop`, `list_active` by labels, orphan sweep | job TTL, `list_active` by labels | workspace stop/delete through the manager API, `list_active` by labels |
| Who holds create rights | the core socket manager on runner hosts (trust statement, security-model.md section 1) | a **runner component** with namespaced rights, never the core pod | a runner component with a template-scoped token, never the core |

**Conformance suite.** Every backend passes one suite before it may claim a run, run by CI against a real
instance of the backend: no credential in the zone (red-team 1, 11), no reachability except the proxy port
(red-team 10, 12), bridge channel without a listener and run id from the channel (red-team 7, 9), limits
enforced (a fork bomb and a memory hog are contained), image only by digest, `list_active` finds every run it
started after a worker restart, cleanup leaves no volume of an ephemeral run, `RunSpec` round trip without any
engine-specific field. A backend that fails one item is not enabled.

**Second and third backend (later).** Kubernetes-native jobs once the runner role lives in the cluster (core
`docs/ha/kubernetes/manifests.md`: Kubernetes pods carry no `runner` role because it needs a container host),
created by a runner component with namespaced rights, never by the core pod. A workspace manager and the
development host only after the preconditions in section 8.4 and ADR-0008. See section 14.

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

### 4.7 Direct runtime

A profile with `ai_profiles.runtime = direct` (9.1) runs its model loop **inside the plugin worker** of the
instance that received the turn, with no container, no runner and no agent CLI. Purpose: latency for phone voice
and quick answers (the voice sub-profile with a small fast model, owner decision D-28;
[ADR-0013](adr/0013-voice-on-the-phone.md)). The direct runtime is **not an execution backend**: it starts no
workload and implements no part of `ExecutionBackend`; it lives in the plugin's control plane next to the broker.

**What it does.** The loop is the plugin's own code over the `ModelProvider` interface (4.8): it builds the
request from the profile's persona, the conversation's `ai_messages` (bounded window; the direct runtime keeps no
SDK transcript and writes no `ai_run_transcripts`), and the tool schemas of the profile's tool groups; it streams
the answer; for each tool call in the answer it hands the call to the broker in its own process (5.4 steps 3–10;
steps 1–2 are replaced by the loop's own run row, so there is no channel to bind); it appends the tool result and
asks the model again, until a final answer or a limit.

| May | May not |
|---|---|
| call the model through `ModelProvider` with the profile's model access (6.3) | use built-in SDK tools, a shell, files, a volume or a workspace environment |
| call registry tools through the broker, with the same policy, approvals, elevation rules, scrubbing and audit as container runs | start stdio MCP servers or any process; use per-profile MCP servers only through the broker (5.9) |
| read the conversation's messages; take image and text attachments as input blocks | receive `disclose_to_agent` secrets (there is no environment to put them in); reach any host except the model provider |
| stream text to the caller | outlive its limits; be resumed automatically after an instance loss |

A profile with `runtime = direct` cannot set `built_in_tools`, `egress_allow` or a workspace environment; the
profile API refuses the combination (enforced in the plugin's profile routes and again by the loop at start).

**Model credential.** The worker resolves the profile's model access (a secret with the sink `model_provider`,
directly or through a share, 6.2) through `ctx.secrets` for each model request, hands it to the provider
implementation as an opaque value, and drops it when the request ends. It never appears in run events, logs,
transcripts, error text (scrubber) or the model context. The value is held by a trusted process (the core
process) and no agent-controlled process exists in this runtime, so the boundary statement of section 6 holds.
Before I5 the operator-configured model credential of the plugin is used (the same one the egress proxy holds
from I3c).

**Spend.** Before each model request the loop reserves spend with the **same counters and the same
reservation function** as the egress proxy (4.3): input estimate plus `max_tokens` at the model's price, a
conditional counter update that refuses when spent + reserved would exceed a cap, settlement from the final usage,
a broken or cancelled stream charged the full reservation. Caps checked: the using profile's cap, the cap of the
secret that supplies model access (owner's cap, also when used through a share, 6.3), the user's cap. The counter
and the `ModelProvider` interface are built by whichever of I3c and I6 lands first.

**Streaming.** The loop writes text deltas straight to the SSE response of the request it serves (same process)
and, coalesced as in 4.2 (at most one row per 250 ms), into `ai_run_events`, so a reconnect or another instance can
read the turn. The final answer becomes an `ai_messages` row; the deltas are purged as in 4.2.

**Cluster-safe state.** A direct turn is an `ai_runs` row with `runtime = direct`, inserted **already claimed**:
one `INSERT` with `status='running'`, `owner_instance`, `owner_incarnation`, `claim_token` and
`heartbeat_utc = UTC_TIMESTAMP()`. Every later write carries `WHERE claim_token=?` and every event insert the
fencing predicate of 4.2; the heartbeat runs every 10 s while the turn lives. The orphan sweep of 4.2 applies
unchanged: an orphaned direct turn becomes `interrupted`, a tool call that was executing is `outcome_unknown` and
never re-executed, and the turn is **not** resumed (the user asks again).

**Cancellation.** The client closing the stream (push-to-talk cancelled, app backgrounded) cancels the turn at
once: the in-flight model stream is aborted, no further tool call starts, an executing tool call runs to its own
timeout and is never retried. `POST /runs/{id}/cancel` works from any instance as in 4.2 (`cancel_requested`, the
cluster event); the loop checks the flag between steps and on the event.

**Approvals.** The risk rule of 5.4 step 4 applies. A call that needs a decision creates an approval
(`run_id` = this turn), sets the run to `waiting_approval` and ends the loop with a tool result that tells the
model "approval pending, shown in the app"; no worker waits. The decision route (5.6) **re-claims** the run on the
deciding instance with `UPDATE ai_runs SET status='running', owner_instance=?, owner_incarnation=?, claim_token=?
WHERE id=? AND status='waiting_approval'` (rowcount checked), consumes the approval with the predicate of
security-model.md section 6 (`run_id=?`), executes the call through the broker, writes the tool result and one
short model request that phrases the outcome (within the limits below), posts it as a message into the
conversation and notifies the user. Deny or expiry ends the run with a fixed message. Locked turns create no
approvals (10.5).

**Placement and limits.** Any instance serves direct turns; there is no runner and no lease. Settings (admin
maximum, per-profile value within it): `max_turns` = model round trips per turn (default 6 for direct profiles),
`direct_max_tool_calls` per turn (default 4), `direct_turn_timeout_s` (default 45), `direct_tool_timeout_s`
(default 15), `direct_max_concurrent` per instance and per user (counted from `ai_runs` rows with
`runtime='direct' AND status='running'`). A breached limit ends the turn with a fixed message and an audit row;
a breached concurrency cap answers 429.

**Why no sandbox is needed, and what remains.** Nothing the model emits is executed: the loop parses only the
provider's structured tool-call blocks, and the only effects are broker tool calls and text. No process the model
can instruct holds a credential, a file or a socket. What remains is **prompt injection** through tool results,
conversation text, attachments and per-profile MCP results: the model can be talked into requesting harmful tool
calls. That is handled where it is handled for container runs: the broker's policy, the risk floor, the
`allows` intersection (agent ∩ user ∩ scopes), approvals bound to the arguments, the locked-turn cap (10.5),
result scrubbing and `location_to_model` (9.3). A bug in the loop is a bug in the core process; the loop
therefore uses the provider's structured output only, never evaluates text, and caps every size.

**Latency target and measurement.** First text chunk below **1.5 s** on the reference setup (a current flagship
phone on a current Android release, on-device speech recognition, the private network). `first_token_ms` is
measured server side from the turn API receiving the request to the first text chunk written to the stream, and
stored on the run; the app records end of speech to first chunk and first audio on the device. I6 exit: p50 of
`first_token_ms` below 1.5 s over at least 50 turns, p95 and the device-side figures reported.

### 4.8 Model provider interface

The two places that talk to a model API, the egress proxy's model route (4.3) and the direct runtime (4.7), call
one interface (owner decision D-23):

```python
class ModelProvider(Protocol):
    def info(self) -> ProviderInfo        # provider id, models with prices and context limits, endpoints allowed at the proxy
    async def count_tokens(self, req: ModelRequest, cred: ModelCredential) -> int
    def stream(self, req: ModelRequest, cred: ModelCredential) -> AsyncIterator[ModelEvent]
                                          # neutral request: model, system, messages, tools, max_tokens
                                          # neutral events: text_delta, tool_call {id, name, args}, usage, stop, error
    def map_tools(self, tools: list[ToolSpec]) -> list[dict]   # registry tool schema → provider format
    def usage(self, final: ModelEvent) -> Usage                # tokens in/out (incl. cache) for settlement
```

* **Credential sink.** `ModelCredential` is resolved by the caller from a secret whose `allowed_uses` contain a
  `model_provider` use for this provider (6.3); the implementation places it into the provider's header and never
  logs or returns it.
* **Around every call** (enforced at both call sites, not inside the implementation): the model must be on the
  profile's `allowed_models`; spend is reserved before and settled after (4.3); the provider endpoint is the
  implementation's own, never a URL from a request.
* **At the proxy** the container's CLI speaks the supported family's wire format; in v1 the proxy uses the
  interface for the endpoint allow-list, the model check, the header and the usage parsing, and does not translate
  requests. A second provider at the proxy needs translation or a CLI that speaks it; that is I12 (section 14).
* **One implementation in v1**, for the supported model family. Profiles of the external agent that use other
  providers move to the supported family at the cut-over (part 3).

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
`assistant_secret_status`, `assistant_approval_status`, `assistant_secret_share_request` (6.2, from I8),
`assistant_agent_message` (10.8, from I10), `assistant_skill_edit` (9.4) and `assistant_schedule_followup` (8.3), both from I11, and the memory tools.

**Core tools at the start** (allow-listed in core code): readiness, health, cluster, plugin list, AI plugin
index and guide, plugin operations, plugin upgrade, `device_request`, `device_request_status`, `device_latest`
(5.8; global names `lyndrix_device_request`, `lyndrix_device_request_status`, `lyndrix_device_latest`). The core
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
| `secret_sink` (per argument, in `input_schema`) | bool | marks an argument that may receive a `tool_arg` secret (section 6); review-checked |
| `elevation` | enum | `none` · `pin` |
| `sensitivity` | enum | `none` · `personal` · `personal_location` (results are summarised, section 9.3) |
| `result_max_bytes` | int | ≤ 64 KiB; longer results are truncated with a marker |

The field `gateway_approvable` of revision 2.2 is removed from v1 and its name is reserved: approvals are decided
only in Lyndrix (5.6, owner decision D-27). The broker refuses a descriptor that sets it, so a later meaning cannot
be smuggled in by an old descriptor.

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
5. **Approvers** are authenticated Lyndrix users holding the right, deciding in the web UI or the app; chat
   gateways never decide (5.6).
6. **Descriptions** ≤ 500 characters, plain text, untrusted documentation.
7. **Error scrubbing**: a route's `detail` passes the scrubber (resolved secret values, credential
   formats), is cut to 300 characters, and is dropped entirely on 5xx (replaces today's 500-character
   pass-through in `mcp/backend.py`).
8. **Schema enforcement**: arguments are validated against `input_schema` before policy; unknown keys
   are an error; the validated bytes are what the route receives.
9. **Profiles select tool groups**; a voice or house profile sees a handful of tools, never a full catalog. A
   sub-profile's tool groups are a subset of what its owner may use (9.1).
10. **Adopter review** (each I4 adopter): every descriptor names its `permission` list; a delegated identity
    without that permission gets 403 **from the route itself**; descriptors with `subject: on_behalf_of`
    read `identity.subject`; arguments marked `secret_sink` are neither stored readably nor echoed.

### 5.4 Broker sequence for one tool call

The broker runs in the process that calls the route: for a container run, the runner worker that owns it; for a
direct-runtime turn, the instance that serves it (4.7); for an MCP caller, the instance that received the request
(for an approved MCP write call or an approved call of a direct turn: the instance that records the decision, 5.7,
4.7).

1. The model emits `mcp__lyndrix__<tool>(args)`; the bridge handler emits `tool_call_requested`. (Direct runtime:
   the loop takes the tool call from the provider's structured output.)
2. The runner worker attaches the channel's run id (4.6) and its claim token; a fenced or finished run is
   refused. (Direct runtime: the loop's own run row and claim token.)
3. The broker loads the run's principal (`actor = agent:<profile>`, `on_behalf_of`, channel, workspace) and
   the cached descriptor; validates the arguments.
4. **Policy**: the profile's tool groups and the workspace tool policy allow the tool; the user right
   check (`on_behalf_of` holds `permission`) and the agent right check; the risk rule (allow / ask / deny per
   profile, workspace and channel). With `on_behalf_of = none` every tool of risk ≥ write needs an approval.
   Phone voice turns (10.5): `read` tools run, a `write` or `destructive` call creates an approval that is shown
   in the app, never decided by voice. Locked turns (`ai_runs.locked`) are capped at `read`, refuse tools tagged
   `sensitivity ≠ none` and device capabilities of medium and high risk, and create no approval. Voice-session
   runs of streaming-audio clients (10.4, from I11) are house-level and follow the `none` rule.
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
   `approval_id`, and, where set, `via_device` (the device account of a shared device, 10.7), `share_id` (a secret
   used through a share, 6.2) and `from_profile` (a turn started by another profile, 10.8); no argument values for
   secrets or device data. This row is the only record of the act-as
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
`path_template`, `risk`, `required_permission`, `presence_policy`, `summary` (rendered by the plugin
from the validated arguments, never model text), `state`, `decided_by`, `decided_channel`, `decided_device_id`,
`presence_challenge_id`, `decided_utc`, `expires_utc` (created + 10 min), `consumed_by_call`. There is no `used`
column. The column `gateway_approvable` of revision 2.2 is dropped from the DDL; `presence_policy`,
`decided_device_id` and `presence_challenge_id` are part of the I3b DDL (NULL until I6b), so I6b needs no
migration.

* `decided_channel` ∈ `web` (web session), `web_reauth` (web session re-authenticated within the last 10 minutes,
  `issued_at` of the session marker), `app` (the app's web view with its web session), `app_presence` (the
  device-confirmed path of 5.6).
* `presence_policy` is stamped at creation from immutable facts: `required` when `risk = destructive` and the
  profile has `destructive_requires_presence = true` (9.1), else `none`.

States: `pending → approved | denied | expired`; `approved → consumed`.

* **Decision**: `UPDATE … SET state=?, decided_by=?, decided_channel=?, decided_device_id=?,
  presence_challenge_id=?, decided_utc=now WHERE id=? AND state='pending' AND approval_hash=? AND expires_utc >
  now`; rowcount 0 → "already decided, expired or changed" (first decision wins). The UI posts the full hash of
  the row it rendered; the card shows its first 8 hex characters. **Before** this statement the plugin's decision
  route checks the channel rule of 5.6: the decider is an allowed approver (9.1, `ai_profile_approvers`) holding the
  right; for `presence_policy = required` the decision must arrive as `app_presence` with a verified presence
  signature when the decider has a device with a registered presence key, otherwise as `web_reauth`. The presence
  challenge is consumed by the core (`ctx.devices.verify_presence`, one conditional update on
  `device_presence_challenges`) before the decision `UPDATE`; a consumed challenge whose decision `UPDATE` then
  finds rowcount 0 is spent and the user retries. The statement itself stays one conditional update; the channel
  check reads only the approval row, the profile flag and the decider's devices.
* **Consumption**: `UPDATE … SET state='consumed' WHERE id=? AND run_id=? AND approval_hash=? AND
  state='approved'`; single use. An approval granted to one run can never be consumed by another run, even
  for an identical call. For an MCP caller the predicate carries `caller_key_id=?` instead of `run_id=?`
  (security-model.md section 6). For `presence_policy = required` the predicate additionally carries
  `AND decided_channel IN ('app_presence','web_reauth')` (defence in depth: a row decided through another channel
  by a bug in the route is never executed).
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

Approvals are decided **only in Lyndrix**: the web UI or the app (owner decision D-27). Who may decide: a human
who holds the tool's right (and the workspace membership) and is either the run's `on_behalf_of` or listed in
`ai_profile_approvers` for the run's profile (9.1; default: the profile's owner). Notifications follow the same
set: for a run with a human principal that human first, then the approvers; for `on_behalf_of = none` the
approvers; a notification addressed to a non-human account is delivered to its owner by the core's owner routing
(section 11).

| Channel of the decision | Allowed when | `decided_channel` |
|---|---|---|
| Web UI | `web-session` identity of an allowed approver; a popup and a bell entry appear on every open page of that user (SSE), the card is rendered from the `ai_approvals` row (section 7). For `presence_policy = required`: only with a re-authentication within the last 10 minutes, and only if the decider has no device with a presence key | `web` · `web_reauth` |
| App | the notification action opens the app's web view; the approval is posted there with the device-tagged web session, as in the web UI | `app` |
| **App, device-confirmed** (I6b) | the steps below; required for `presence_policy = required` when the decider has a device with a registered presence key | `app_presence` |
| Chat gateway | **never**. A gateway may post "approval waiting" with a deep link into the web UI or the app; the link carries the approval id only | — |
| Voice | **never by voice**. A `write` or `destructive` call from a phone voice turn creates an approval that the same user's phone shows (native screen from I6b, before that the app's approval view); locked turns create none (10.5) | — |
| OpenAI-compatible endpoint | never (approval, steer and stop are not exposed there) | — |
| Agent accounts, device accounts, HTTP Basic, non-session API keys | never (D-10); an agent cannot approve its own or another agent's call | — |

**Device-confirmed approval (I6b).** The presence key is the core's user-presence key of part 1 (a key pair in the
phone's hardware keystore that requires user authentication for every use, registered through
`PUT /api/devices/self/presence-key`; [ADR-0014](adr/0014-user-presence-confirmation.md)). The steps:

1. For each device with a registered presence key of an allowed approver, the plugin creates a challenge when it
   sends the approval notification (endpoint `approval_request`, section 7):
   `ctx.devices.presence_challenge(device_id, "approval", payload_hash, display)` with
   `payload_hash = SHA-256(JCS{approval_id, approval_hash})` and `display` = the server-rendered preview bound to
   the row (plugin, tool, risk, summary, profile, on behalf of, expiry, the first 8 hex characters of
   `approval_hash`; scrubbed, references by name, never model text). It keeps, with the approval, which challenge it
   created for which device. An approver who opens the
   approval in the app after the challenge expired asks for a new one with
   `POST /api/plugins/lyndrix.plugin.ai_assistant/approvals/{id}/presence-challenge` (device-tagged web session;
   the device is the session's tag).
2. The notification's action opens the **native** approval screen of the app, not the web view. The screen
   fetches the challenge with the device key (`GET /api/devices/self/presence-challenges/{id}`, part 1) and renders
   it natively from `display`; the device key cannot reach plugin routes, which is why the preview travels in the
   challenge.
3. The user chooses approve or deny; the keystore asks for the fingerprint or screen lock; the app signs
   `JCS{purpose, challenge_id, nonce, payload_hash, decision}` (`purpose = "approval"`) with the presence key, so the
   signature binds `approval_id`, `approval_hash`, the decision and the nonce (byte layout: ADR-0014).
4. The native screen hands `{challenge_id, decision, signature}` to the app's page, which posts
   `POST …/approvals/{id}/decide {decision, approval_hash, challenge_id, signature}` with its device-tagged web
   session.
5. The plugin accepts only when (a) the presenting session is a device-tagged web session of an enabled human who
   is an allowed approver holding the right, (b) `challenge_id` is one the plugin created for this
   approval and the session's device, (c) `ctx.devices.verify_presence(challenge_id, signature, decision)` returns
   `{device_id, username, decision}` with `username` = the session's user, `device_id` = the session's tag and
   `decision` = the posted decision (the core rebuilds the statement from the challenge row, checks the signature,
   purpose, nonce and expiry, and consumes the challenge with one conditional update), and (d) the decision
   `UPDATE` of 5.5 succeeds with `decided_channel = 'app_presence'`, `decided_device_id` and `presence_challenge_id`
   recorded. Any failure leaves the approval `pending`.

Revision 2.2 said "the native layer cannot approve, and no device-key approval path will be added". That sentence
was about the device credential, which proves only that the phone is enrolled, not that its user is present; it
still holds for the device credential. The presence key is a separate key with per-use user authentication, and
the device-confirmed path additionally requires the user's web session.

Residual, stated: key attestation is recorded when the platform offers it but not enforced in v1 (part 1), so a
modified app could register a software key without per-use user authentication; then a device-confirmed decision
proves possession of the phone and the session, not the user's presence. It is never weaker than the `app` channel,
which it replaces only for `destructive` calls.

**PIN (owner decision D-31): prepared, not wired.** The PIN plugin can later accept a presence signature as an
elevation factor through `ctx.devices.verify_presence`; in v1 critical actions use approvals bound to the
arguments. A spoken or voice-typed PIN on phones is not offered.

### 5.7 Generated MCP endpoint

`POST /api/plugins/lyndrix.plugin.ai_assistant/mcp` is generated from the registry, replacing
`catalog.py`. An MCP client is an agent-controlled process ([security-model.md, section 1](security-model.md)).
Two classes of external callers:

| Class | Credential | Behaviour |
|---|---|---|
| **Existing clients**: keys created before the I4 deployment and registered once at the I4 migration; no key can be added later | the key they use today. **Until the owner accepts the proof of concept** (milestone PoC, section 13): no `expires_at` is set and nothing is forced. **After acceptance, once a cut-over date exists**: each listed key gets `expires_at` = that date; an extension is an explicit, audited admin action | **unchanged until the PoC is accepted** (owner decision D-29): the 20 names, their arguments, the `dry_run` defaults, immediate answers and the error text are byte-compatible with today; the routes are called with the caller's own credential; the broker adds only its audit row (invisible to the client). Contract tests replay recorded calls of today's endpoint against the generated one in CI and compare responses byte for byte. **After acceptance**: the revision 2.2 mechanism applies (broker confinement and the scrubbed error text, `dry_run: true` forced on `lyndrix_plugin_upgrade` unless the inventory H0 shows real upgrades, key expiry at the cut-over date) |
| **New clients** | **must** use an endpoint key (`ctx.service_accounts.issue_key`: reserved kind `endpoint`, allowed path prefix `/api/plugins/lyndrix.plugin.ai_assistant/mcp`) of an account of kind `agent` with a fixed owner (then `on_behalf_of` = that owner), scoped to `plugin:lyndrix.plugin.ai_assistant:mcp` only (broader or unscoped keys refused), with `expires_at`; a human's key is refused by the MCP endpoint whatever its scopes | same broker and policy as runs; a write tool returns `approval_pending {approval_id}` at once; the approval row carries `caller_key_id` instead of `run_id`; the broker executes the call on the instance that records the decision, in the same request as the decision; the client polls `assistant_approval_status` for the result and never re-issues the call |

Device tools (5.8) are not offered to external MCP clients in v1: the reply key is held in the memory of one
instance, and a status poll that a load balancer routes elsewhere would find no key.

**Residual risk until the PoC is accepted (stated; owner decision D-29 lowers the revision 2.2 default).** An
existing client keeps today's rights without an end date: its key, often a human's unscoped key, sits in an
agent-controlled process; `lyndrix_plugin_upgrade` and the two other write tools execute without preview or
approval; route error text reaches the client unscrubbed (up to 500 characters, as today). What still holds: no
key can be added to the existing-client list after the I4 migration, every call is audited by the broker, and an
admin can revoke a listed key at any time. The residual ends when the owner accepts the PoC and the cut-over
date is set; until then the owner is advised to keep the listed keys to the minimum the inventory H0 shows.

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
| `lyndrix_device_latest` (risk `read`) | the core's latest-report route of part 1 for a subscription (facade `ctx.devices.latest`) | returns the latest sealed periodic report of a subscription whose subscriber is the run's profile; the broker unseals it with the profile's durable subscriber key, read from the profile's vault subtree for this call only, and summarises it per `sensitivity` and `location_to_model` (9.3); the core serves it only under the same device-owner predicate as a request (`on_behalf_of` = the device's owner or a confirmed parent, part 1). Subscriptions are created by the profile's owner in the UI, never by the model |

The model polls with the status tool, as with `assistant_secret_status` (part 3). The core answers the GET only
to the identity whose `(actor, on_behalf_of)` equals the request's (404 for anyone else), and it serves a
delegated request only when `on_behalf_of` is the device's owner or a D-1 parent confirmed on that device (part
1, section 8). If the run moved to another worker meanwhile, the key is gone, the result is lost and the agent
asks again (rare, stated). The in-process client timeout and the cluster drain no longer matter for
correctness. For runs with `on_behalf_of = none`, and for locked turns (10.5), medium and high device
capabilities are refused (9.3). The three tools are published by the first core release that contains A2 and the
tool surface of release B, and they are not offered to external MCP clients in v1 (5.7). The durable subscriber key
of `lyndrix_device_latest` is the one exception to "reply keys live only in memory": it is a profile secret in the
vault, readable by installed plugins (trust statement, security-model.md section 1), never by the model.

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
  remote side (with the plugin-descriptor limits). `permission`, `risk`, `subject`, `sensitivity` and
  `secret_sink` are operator-set per tool. Remote tools are offered only from an operator allow-list (default:
  none).
* **Risk floor:** every external tool is `write` (approval) until an operator classifies it `read`. An
  operator's `read` classification is bound to a hash of the remote name, schema and description; any change
  resets the tool to `write` and unlisted.
* **Per-tool permission.** Each remote tool has its own permission. The remote credential acts as one
  identity, so the per-tool Lyndrix permission is the only per-person control; the connector's UI says so.
* **Host rules.** Remote URLs follow the egress proxy's host rules (4.3): `https`, exact host, no redirects,
  no private ranges unless the operator lists the host.
* Plan: I4b after I4, before H1 and before the PoC (D-21): the PoC includes one home-automation tool through
  the connector.

**Connector catalog repository (owner decision D-21).** Connector definitions are versioned in a git repository on
a git server, not edited in a database form:

```
connectors/<name>/connector.yaml   # base URL, auth by secret reference names, tools with schema, proposed risk class
connectors/<name>/README.md        # human documentation (not shown to the model)
```

Versions are git tags `<name>/v<semver>`. `connector.yaml` names credentials only as `secret://` reference names;
a value in the repository is refused at sync.

| Step | Rule | Cluster-safe transition / enforcement |
|---|---|---|
| Configure | an admin adds a catalog repository (URL, read-only credential as a secret reference, allowed hosts) in the connector plugin's settings | admin route, permission `plugin:<connector id>:admin` |
| Sync | the connector plugin fetches the configured repositories **read-only** under the lease `connector:catalog_sync`, parses each tagged version, computes `content_hash` = SHA-256 over the canonical form of `connector.yaml`, and records `connector_versions (connector, version, git_commit, content_hash, fetched_utc, state: available·active·retired, activated_by, activated_utc)` | idempotent upsert on `(connector, version)`; a tag whose content changed after first sight gets a new row marked `available` and an admin notification (a moved tag is never silently adopted) |
| Activate | a new version becomes active **only by an admin action** in the UI | `UPDATE connector_versions SET state='active', activated_by=?, activated_utc=now WHERE id=? AND state='available' AND content_hash=?` (the hash the admin saw), then the previous active row of that connector → `retired` in the same transaction |
| Classify | the operator's per-tool classification (`permission`, `risk`, `sensitivity`, `secret_sink`, allow-list entry) is bound to the `content_hash` of the version it was made for; a new version starts with every changed tool at `write` and unlisted | broker: a tool whose classification hash differs from the active version's hash is not offered |
| Propose (agent) | an agent may extend a connector only by **proposing**: it pushes a branch `proposal/<slug>` with a git credential whose `allowed_uses` permit only that (a `git` use limited to the catalog repository and the ref pattern `proposal/*`), and opens a merge request through a code-hosting tool; a human reviews and merges; an admin activates the resulting tag | the git server enforces the ref restriction (branch protection, credential limited to `proposal/*`); the egress proxy's git route additionally refuses ref updates outside `proposal/` where it can read them (verification item, I4b); **no self-activation**: activation needs an admin web session, which no agent account can hold (owner decision D-34) |

A merged change does nothing until an admin activates it; a changed tool is `write` and unlisted until classified
again. The same proposal rule applies to skills (9.4).

**MCP servers per profile (owner decision D-21).** A user attaches remote MCP servers to one of their own
profiles, restrictable by the admin. They live in the AI-Assistant plugin, because they are bound to a profile:

| Column of `ai_profile_mcp_servers` | Meaning |
|---|---|
| `id`, `profile_id`, `owner` | the profile and its human owner (the only person who may attach, change or remove) |
| `url` | the server's endpoint; Streamable HTTP transport only |
| `secret_id` (NULL) | a secret of the profile whose `allowed_uses` contain an `http_header` use for exactly this host (section 6); resolved by the broker per call |
| `tool_allow` (JSON) | the tools the owner picked in the UI, each with its classification (`risk`, `sensitivity`) and `classified_hash` |
| `state` | `pending_review` · `active` · `disabled` |
| `classified_hash` | SHA-256 over the remote names, schemas and descriptions of the allowed tools at classification; a change resets every changed tool to `write` and removes it from `tool_allow` until the owner picks it again |
| `created_utc` | |

* **Transport.** Remote HTTP only. A stdio MCP server is a process and exists only inside run containers (task
  and coding runs whose workspace policy allows it); never in the core process, never in the direct runtime.
* **Call path.** The broker is the client: tools appear to the model as `pm_<server short id>_<remote name>`
  (prefix `pm` reserved, names visible only within that profile), pass broker steps 3–10, and the broker calls the
  server in its own process with the egress host rules of 4.3 (https, exact host, port 443, no redirects, pinned
  resolution, private ranges refused unless the host is on the admin host allow-list). The SDK or library used as
  MCP client, its session handling and its timeouts are a verification item of I4b.
* **Risk floor `write`** for every remote tool until the owner classifies it `read`; `destructive` can only be
  raised to by the owner or the admin. The classification is bound to `classified_hash`.
* **Results are untrusted input**: scrubbed, size-capped (`result_max_bytes`), wrapped as untrusted tool output;
  a run that saw them writes memory only as `pending` (9.2).
* **Per-tool permission.** Each attached server has one permission `plugin:lyndrix.plugin.ai_assistant:pm:<id>`
  held by the owner; the `allows` rule therefore limits it to runs on behalf of the owner (and, through shares, to
  nobody else: a per-profile MCP server is not shareable in v1).
* **Admin policy** (plugin settings): `profile_mcp_enabled` (default `false`), `profile_mcp_host_allow` (list of
  exact hosts; empty = none), `profile_mcp_max_per_profile` (default 3). A server whose host leaves the allow-list
  is set `disabled` at once (`UPDATE … SET state='disabled' WHERE id=? AND state<>'disabled'`).
* **House-level profiles**: not available without admin review: a server attached to a `house_level` profile
  starts `pending_review` and becomes `active` only by an admin action (`UPDATE … SET state='active' WHERE id=? AND
  state='pending_review' AND classified_hash=?`).
* Audit: every call writes `ai_tool_audit` with `action = "tool:pm/<server id>/<name>"`; attach, classify and
  remove write `ai_tool_audit` rows with `action = "pm:attach|classify|remove"`.

Residual, stated: a user-attached server is a third party that sees the arguments of every call made to it and can
return text designed to steer the model. The owner's classification, the `write` floor, approvals and the host
allow-list bound what it can trigger inside Lyndrix; they do not bound what the user chooses to send to it.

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
name another agent's or workspace's path. A secret shared to the run's profile (6.1) is named like an own secret,
`secret://agent/<name>`; names are unique per profile across its own secrets and its active shares (the share
route and the secret routes refuse a collision), so a reference never has two meanings.

**Metadata** (`ai_secrets`, no values): `scope`, `owner_id`, `name`, `allowed_uses` (JSON),
`disclose_to_agent`, `share_policy` (6.1), `spend_cap_month` (only for secrets with a `model_provider` use, 6.3),
`provided_by`, `description`, `vault_version`, `created_utc`, `expires_utc`, `last_used_utc`.

`allowed_uses` is set by the human who provides the value. An `http_header` use carries `methods[]` and
`path_prefixes[]`; the default is the preset of the chosen provider (presets per known API), never `*`.

```json
[{"kind": "http_header", "host": "api.example.org", "header": "Authorization", "format": "Bearer {value}",
  "methods": ["GET"], "path_prefixes": ["/v1/items"]},
 {"kind": "tool_arg", "tool": "example_create_token", "arg": "/password"}]
```

The popup states for every header use: "the agent can do anything this credential can do on these paths".
A value in the platform's own API-key format is refused for any use. Two further use kinds exist: `model_provider`
(`provider`, `models[]`; the sink of model access, 6.3) and `git` (`host`, `repository`, `ref_pattern`; used by
the egress proxy's git route, for example `proposal/*` for connector proposals, 5.9).

**Substitution points.**

| Point | When | Check |
|---|---|---|
| Tool argument | broker step 6 | the reference is the whole value at a JSON pointer that matches a `tool_arg` use for exactly this tool, and the descriptor marks that argument `secret_sink: true`; results of such calls are scrubbed and by contract not written to a readable store |
| HTTP header | egress proxy route `h/<host>` | the header value is a reference whose `http_header` use names this host, header, method and a matching path prefix; the host rules of 4.3 apply; the proxy asks the runner worker per request, which checks and audits |
| Env/file in the container | run start | only `disclose_to_agent: true`, explicitly requested by the profile or task; shown to the human as "the agent will be able to read this value" |

Any other appearance of a reference (another tool, another argument, another host, method or path, a chat
message) is refused with the audited error `secret_use_denied` and is never resolved. Secrets reach other
profiles only through shares (6.1, owner decision D-26).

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
until I5 only the model and git credentials configured in the egress proxy are available to runs, and direct
turns (I6) use the same operator-configured model credential; other values come back as references in I5.

**Fail closed.** Vault unreachable → resolution fails → the tool call fails with an error that contains
no reference value; metadata missing → no use matches; share row missing, revoked, expired or unreadable → no use
matches.

### 6.1 Shares

**A share is a reference grant, never a copy** (owner decisions D-9, D-11, D-26). Example: a sub-profile "mail"
uses its owner's main-profile mail credential without a second copy in the vault.

| Column of `ai_secret_shares` | Meaning |
|---|---|
| `id` | UUID |
| `secret_id` | the shared secret (`ai_secrets`, scope `agent`; workspace secrets are shared through workspace membership, not through shares) |
| `grantee_profile_id` | the profile that may use it |
| `granted_by` | the human who created the share (always the secret's owner) |
| `allowed_uses` (JSON) | a subset of the secret's `allowed_uses`; checked as a subset at creation and intersected with the secret's current uses at every call |
| `expires_utc` (NULL) | optional end |
| `state` | `active` · `revoked` |
| `created_utc` | |
| `active_key` | generated column (`secret_id` + `grantee_profile_id` while `state='active'`, else NULL) with a unique index: at most one active share per pair |

**`share_policy`** on the secret, set only by its human owner in the UI (never by an agent, never by an admin):

| Value | Meaning | Increment |
|---|---|---|
| `none` (default) | not shareable | — |
| `own_profiles` | the owner may share it to profiles they own (main profile ↔ sub-profiles) | I5 |
| `on_request` | additionally to other users' profiles, created by the owner directly or through an approved share request (6.2) | I8 |

**Rules.**

* **Principal rule.** A shared secret is usable only in runs **on behalf of the grantee profile's owner**. Runs on
  behalf of anyone else and `none` runs cannot use it; the "usable by everyone who can use this profile" opt-in of
  part 3 does not travel through a share. A `house_level` profile therefore needs its own secret, not a share.
* **No share of a share.** The share route accepts only secrets whose owner is the caller and whose profile owns
  the secret directly; a secret reached through a share cannot be shared on.
* **No disclosure through a share.** A share never permits env/file injection, whatever the secret's
  `disclose_to_agent` says.
* **Cascade.** Every change of the secret takes effect for every share at the next call: deleting or expiring the
  secret revokes its shares in the same transaction (`UPDATE ai_secret_shares SET state='revoked' WHERE
  secret_id=? AND state='active'`); a replaced value is what the share resolves from then on (it holds no copy);
  narrowing the secret's `allowed_uses` narrows every share. Disabling the grantee profile or its owner makes the
  share unusable (the run cannot start or the `allows` rule refuses).
* **Revoke wins.** `UPDATE ai_secret_shares SET state='revoked' WHERE id=? AND state='active'`, by the secret's
  owner or an admin. Resolution reads the share row at call time with no cache (6.2), so no call starts after the
  revoke commits; a call that resolved just before it completes (stated, as for every revoke).
* **Visibility.** The grantee profile's owner sees the share's metadata (secret name, owner, allowed uses,
  expiry), never a value; the secret's owner sees every share of the secret and its last use.
* **Audit.** Create, revoke, cascade and every use write `ai_secret_audit` with the envelope plus `secret_owner`,
  `share_id`, `grantee_profile_id` and `on_behalf_of`; the use row also lands in the tool audit (5.4 step 9).
* **Spend and quotas.** At most 20 active shares per secret and 50 per grantee profile (settings).

Residual risk of shares across users, stated (owner decision D-26 replaces "no grants in v1"): a share to another
user's profile lets that user's agent act with the owner's credential within the shared uses, steered by whatever
that user and the content their runs read put into the model. The owner's choice of uses, the principal rule, the
grantee's own rights in the `allows` rule, approvals for write tools and the audit rows naming both people bound
it; nothing bounds what the credential's own system allows inside those uses (the residual on header credentials
above applies).

### 6.2 Resolution at call time and share requests

The broker (tool arguments, step 6 of 5.4) and the egress proxy (header and git uses, through the runner worker)
resolve a reference in this order, each step fail-closed:

1. Parse `secret://agent/<name>` (or `workspace`); anything else → `secret_use_denied`.
2. Look up an **own** secret of the run's profile with that name. If found, apply the use check of section 6
   and the principal rule of part 3 (owner, or the owner's opt-in). Done.
3. Otherwise look up an **active share** with `grantee_profile_id` = the run's profile whose secret has that name,
   reading share and secret in one statement: `… WHERE s.grantee_profile_id=? AND s.state='active' AND
   (s.expires_utc IS NULL OR s.expires_utc > now) AND sec.name=? AND (sec.expires_utc IS NULL OR sec.expires_utc
   > now)`. None → `secret_use_denied`.
4. Principal check: the run's `on_behalf_of` equals the grantee profile's owner; else `secret_use_denied`.
5. Use check: the requested use matches an entry of the intersection of the share's and the secret's current
   `allowed_uses` (same matching as section 6: tool and `secret_sink` argument, or host, header, method and path,
   or provider and model, or git host, repository and ref pattern). Env/file disclosure never matches.
6. Read the value through `ctx.secrets` from the **owner's** subtree, use it for this call only, scrub results,
   write the audit rows of 6.1. Spend for a `model_provider` use is reserved against both caps (6.3).

**Share requests (I8).** Tool `assistant_secret_share_request {secret_ref_name, to_profile, reason}`:

* `secret_ref_name` is resolved relative to the calling run's profile and must be an **own** secret with
  `share_policy = on_request` (otherwise the tool answers `not_shareable`, without saying whether the secret
  exists); `to_profile` must be a profile of the same owner or a peer of the calling profile
  (`ai_profile_peers`, 9.1), so the tool cannot be used to enumerate profiles.
* The call creates an approval of kind `builtin` (hash over `{run_id, actor, on_behalf_of, workspace_id, kind:
  "builtin", tool: "assistant_secret_share_request", input: {secret_id, to_profile, reason}}`) whose only allowed
  approver is the **secret's owner**, notified through `approval_request`. The approval card shows the secret's
  name and uses, the target profile and its owner, and the reason as a quoted claim.
* Approving creates the share with the `allowed_uses` the owner picks on the card (a subset of the secret's); the
  share insert and the approval consumption run in one transaction with the predicates of 5.5 and 6.1. An agent
  never sees a value, only `{state, share_id}` through `assistant_approval_status`.
* Quotas: ≤ 3 pending share requests per profile, 10 per profile per day.

### 6.3 Model access as a secret

Model access is a secret per profile with a `model_provider` use (`provider`, `models[]`) and an optional
`spend_cap_month` (owner decision D-11). The profile names it in `ai_profiles.model_access_ref` (9.1). It is
resolved by the egress proxy (container runs) and by the direct runtime (4.7), directly or through a share, and
never reaches an agent-controlled process (the container holds a placeholder, 4.3). Spend of every model request
is reserved against **the using profile's cap and the owning secret's cap** (and the user's cap); the first cap
reached stops the request. A shared model credential is therefore bounded by its owner's cap whoever uses it. The
model in the request must be both on the profile's `allowed_models` and in the use's `models[]`.

### 6.4 Intake grant: moving credentials without rotation

The "never rotate" rule stays (owner decision D-8): nothing is exchanged unless the owner orders it. To move a
credential from the external agent's files into the vault without passing it through a chat, a model or a person's
clipboard, the owner creates a one-time **intake grant**:

| Item | Design |
|---|---|
| Create | the owner, in the UI (web session of the target profile's owner), names the target profile, the expected reference names (each with its `allowed_uses`, `disclose_to_agent` and `share_policy`, chosen by the owner now) and an expiry in hours (default 24, maximum 72) |
| Rows | `ai_secret_intakes (id, target_profile_id, created_by, expected JSON, key_id, state: open·closed·expired, created_utc, expires_utc)` and `ai_secret_intake_items (intake_id, name, accepted_utc)` with a unique key on `(intake_id, name)` |
| Key | the plugin issues an endpoint key through `ctx.service_accounts.issue_key` for the target profile's agent account: kind `endpoint`, the exact route prefix `/api/plugins/lyndrix.plugin.ai_assistant/secrets/intake`, scope `plugin:lyndrix.plugin.ai_assistant:secrets:intake` only, `expires_at` = the intake's expiry. It is shown once to the owner, who hands it to the migrating side |
| Route | `POST /api/plugins/lyndrix.plugin.ai_assistant/secrets/intake {name, value}`, once per name, over TLS; write-only (the answer is `{name, accepted}` and never echoes the value); body parsed manually as in part 3 (no validation error echoes input) |
| Checks | the key's `key_id` selects exactly one open intake; `name` is one of its expected names; the value passes the same refusals as the popup (the platform's own API-key format) |
| Acceptance (cluster-safe) | `INSERT INTO ai_secret_intake_items … ` (a duplicate key means "already accepted" → 409), then `ctx.secrets` write with CAS and the metadata row; if the vault write fails the item row is deleted in the same request and the name stays open. When the last expected name is accepted: `UPDATE ai_secret_intakes SET state='closed' WHERE id=? AND state='open'` and the key is revoked |
| Expiry | a leader job under the lease `ai_assistant:intake_expiry`: `UPDATE … SET state='expired' WHERE id=? AND state='open' AND expires_utc <= now`, then key revocation |
| Audit | create, every accepted or refused name, close and expiry write `ai_secret_audit` (names only) |
| Quotas | ≤ 3 open intakes per owner; ≤ 50 names per intake; 10 failed posts per intake close it |

The values never pass through a chat, a model context, a run container or the bus. The H steps of part 3 use intake
grants for every credential they move.

Residual risk, stated (owner decision D-8 lowers the default "rotate on move"): the moved values stay valid, so
every plaintext copy that existed before the move (files of the external agent, its backups, shell histories)
remains a working credential until the old copies are removed at H6 on the owner's order. The intake key itself is
a bearer credential for writes into one profile until the intake closes; it can add only the expected names, once
each.

### 6.5 Leak tests for shares, intake and model access

Added to the red-team set (section 13): a reference to a shared secret in a run on behalf of someone other than the
grantee owner, in a `none` run, or for a use outside the share's subset → `secret_use_denied`; a share of a share →
refused; a revoked or expired share or a deleted secret → `secret_use_denied` at the next call, also on another
instance; a share request for a secret with `share_policy ≠ on_request` → `not_shareable` with no existence
oracle; a share request approved by anyone but the secret's owner → refused; the intake route with another key, a
second post of the same name, an unexpected name, after expiry → refused, and the value never in logs, errors or
the response; model access used through a share beyond the owner's cap → refused; a model not in `models[]` →
refused.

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

**Voice.** Phone voice turns arrive through the turn API (10.5) with `channel=voice` from I6, run as the
user's voice sub-profile on behalf of the signed-in user, and appear in that user's own conversations (owner
decision D-28). Tablet and home-automation turns keep the existing pipeline until the switch (H4); from then they
arrive through the OpenAI-compatible endpoint (10.3) and appear in the house profile's conversations with short
retention (10.3, 10.7). The phone side is part 1.

**Multi-user and family roles.** Plugin roles (manifest `roles`, registry roles, no new core concept):
`owner`, `adult`, `member`, `guest`, plus the existing plugin admin. Roles map to default profiles, tool
groups and spend caps. Sharing rules:

1. Conversations are private to their owner by default.
2. A conversation in a workspace is visible to the workspace's members with at least `viewer` membership.
3. Sharing is explicit, read-only by default, and revocable; a shared conversation never shares memory.
4. Admins see metadata only (owner, counts, cost, last activity) and can purge by retention; they do not
   read other people's conversations ([security-model.md, section 1](security-model.md)), unless the user
   shares them (below). The current admin "all sessions" content view is reduced to that in I9.

**Conversation privacy setting (owner decision D-17, I9).** Per-user setting `share_content_with_admins`
(default off; label "Share personal data with administration"), changed only by the user in a web session.

* While it is off, no admin route returns content of that user's conversations, messages, attachments or run
  events; the metadata view stays.
* While it is on, an admin holding `plugin:lyndrix.plugin.ai_assistant:admin_read` can open that user's
  conversations read-only. Every read (conversation list with titles, one conversation, one attachment) writes a
  row to `ai_admin_access_audit (id, admin, user, conversation_id, object, ts, request_id)` before the content is
  returned; if the audit insert fails the read is refused (fail closed). The user sees the list of these reads in
  their settings.
* Switching it off takes effect at once: the check reads the setting on every request (no cache), so the next
  admin request after the change is refused; an open admin page loses access at its next fetch.
* Enforced in the plugin's admin content routes; the React UI only hides what the routes refuse. Memory follows
  the same setting (9.2); secrets, device values and anything not stored as conversation content are never shown.

**Approval popups and notifications (web and app).** The plugin declares the notification endpoint
`approval_request` (severity `warning`) and notifies the allowed approvers of 5.6 through `ctx.notify`; push is a
binding of that endpoint (part 1). In the web UI an open page shows a popup card for a new approval addressed to
its user (event `approval_created` on the plugin's per-user event stream, carrying the id only; the card is
fetched from the row); in the app the
notification opens the approval view, from I6b the native device-confirmed screen. Notification content may show
the tool and the plugin-rendered argument summary (owner decision D-30); **secret values never appear**:
arguments that carry references show the reference name, and every text passes the scrubber before it reaches the
notification router. A chat gateway may receive "approval waiting" with a deep link only (5.6).

**Rendering approvals and secret requests.** Broker approval cards are rendered **only from
`ai_approvals` rows** and show plugin, tool, risk, the plugin-rendered argument summary, the short hash,
the expiry and who may decide; text from the model is shown separately and marked untrusted. Built-in-tool
permission cards (kind `builtin`) are styled visibly different and say that they come from the sandbox.
Nothing a bridge event says is rendered as an approval. A secret request appears as a card with the
requested name, purpose, `allowed_uses`, `disclose_to_agent` and the run origin (section 6); the input
itself happens in the popup of part 3.

**Data model additions.** `ai_sessions` becomes `ai_conversations` by additive columns
(`workspace_id`, `profile_id`, `channel`, `external_thread_id`, `visibility`); `ai_messages` gains
`attachment_ids` and `sensitivity`; new `ai_conversation_shares (conversation_id, principal, mode)`; new
`ai_admin_access_audit` (above). Where conversation content and attachments are stored long term is pending
[ADR-0012](adr/0012-storage-of-transcripts-memory-skills-files.md); `ai_run_transcripts` stays as designed for
I3c.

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

**Bounded follow-up schedules created by an agent (I11).** An agent may create a schedule itself only in a bounded
form, through the tool `assistant_schedule_followup {prompt, every_minutes, rounds, deliver_to}`: "every N minutes,
K rounds, deliver to a channel". The owner is the **human principal of the creating run** (never `none`: runs with
`on_behalf_of = none` cannot create schedules); the profile is the creating run's profile; `every_minutes` ≥ 5 and
`rounds` ≤ 24 (admin settings cap both), at most 5 active follow-ups per owner; `deliver_to` is a channel or
conversation the owner already uses. The row is an ordinary `ai_schedules` row with `rounds_left`, fired under the
same lease and fire-row rule; each fire decrements `rounds_left` with `UPDATE … SET rounds_left = rounds_left - 1
WHERE id=? AND rounds_left > 0` and the schedule disables itself at zero. The owner sees and can stop it in the UI;
creation is audited. Unbounded or cron schedules are created only by humans.

`on_behalf_of = none` exists only for unmapped gateway senders (10.1), per-client endpoint keys
(tablets, home automation; 10.3), wall-tablet voice through a device account from H4 (10.7, with `via_device`),
and agent-to-agent messages between two `house_level` profiles (10.8), and only on profiles flagged
`house_level` (9.1). For such runs: risk ≥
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
  * *Development host* (later increment **I10b**, an engineering environment on a remote development host reached
    with a brokered SSH key the agent never sees; approvals on; a prerequisite only of moving the operator profile at
    the cut-over, part 3): the key is held by the worker (agent socket forwarded into that run only, or the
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

**Columns added in revision 3** (all additive):

| Column | Meaning |
|---|---|
| `parent_profile_id` (NULL) | set for a sub-profile: the profile it belongs to; one level only (a sub-profile has no sub-profiles) |
| `kind` | `standard` (default) · `voice` (the profile phone voice turns run as, 10.5) |
| `runtime` | `container` (default) · `direct` (4.7) |
| `voice_id` (NULL) | default voice for server speech (10.6); the device setting overrides it |
| `destructive_requires_presence` | default `true`: a `destructive` approval of this profile's runs needs the device-confirmed channel when the decider has a presence key (5.5, 5.6) |
| `model_access_ref` | the reference name of the model-access secret (6.3), own or shared |
| `display_name`, `avatar_sha256` (NULL) | identity shown in the UI and gateways; the avatar is an `ai_blobs` row |

**Sub-profiles (owner decision D-28).** A sub-profile has its parent's owner, its **own agent account**
(`agent-<profile-id>`, created with `ctx.service_accounts.ensure`), its own model, tool groups that are a subset of
what the owner may use (checked when saved and again by the `allows` rule at every call) and its own spend cap;
personal memory is the owner's, as for every profile of that owner (9.2). **Nothing is inherited implicitly**: secrets reach it only through shares (6.1), tool groups
only by explicit choice, approvers and peers only by explicit rows. A sub-profile cannot be `house_level` unless its
parent is. Each human has at most one enabled profile of `kind = voice` (unique on `owner` while `kind='voice'` and
`enabled`, through a generated key column); the plugin creates it at the first phone voice turn as a sub-profile
of the user's default profile, from the role's voice template (`runtime = direct`, a small fast model, read tools of
the role's voice tool group). Deleting a parent deletes its sub-profiles first (lifecycle of part 3).

**`ai_profile_approvers (profile_id, username)`** (owner decision D-27): who receives and may decide approvals of
the profile's runs besides the run's human principal (5.6). Default when no row exists: the profile's owner. Rows
are set by the profile's owner (for `house_level` profiles by an admin); only enabled human accounts can be listed,
never an agent or device account. A notification for a non-human account is routed to its owner by the core
(section 11).

**`ai_profile_peers (profile_id, peer_profile_id, created_by, created_utc)`** (I10): the profiles this profile may
message through `assistant_agent_message` (10.8). Set by the owner of `profile_id`; a peer of another owner also
needs that owner's consent row (`ai_profile_peers` row in the other direction), so nobody can make another
person's profile a target unilaterally.

**Identity editor (I8 API, I9 UI).** One profile page: display name, avatar, persona, model and model access,
runtime, voice, sub-profiles, tool groups, secrets and shares, peers, approvers, gateway identities, per-profile
MCP servers (5.9), spend cap. Every field is a route of the profile API (API-first); the page holds no logic.
Changes to `runtime`, tool groups, approvers, peers and `house_level` are audited (`ai_tool_audit`,
`action = "profile:<field>"`). Before I8 the I9 page shows only what exists then (display name, persona, model,
voice, tool groups of the user's own profiles).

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
7. Storage: the plugin DB (pending [ADR-0012](adr/0012-storage-of-transcripts-memory-skills-files.md); the owner
   decides).

**`MemoryProvider` interface (owner decision D-12, I11).** The rules above are enforced by the plugin's memory
writer **before** any provider is called; a provider only stores and retrieves:

```python
class MemoryProvider(Protocol):
    def info(self) -> MemoryProviderInfo                         # id, external: bool, supports: search, summaries
    async def write(self, owner: str, item: MemoryItem) -> str     # item already confirmed/pending, scrubbed, classified
    async def search(self, owner: str, query: str, limit: int) -> list[MemoryHit]
    async def delete(self, owner: str, item_id: str) -> None       # "forget" and "forget me" reach the provider
    async def export(self, owner: str) -> AsyncIterator[MemoryItem]
```

* The **built-in provider** (the `ai_memory` table) is the default and the only one the platform needs.
* An **external memory service** is an optional add-on: the admin configures it (URL, credential as a secret
  reference, host allow-list); each user selects it in their profile settings (`memory_provider` per user, default
  `builtin`). It receives only what that user's settings allow (`memory_external_kinds`: a subset of `fact`,
  `preference`, `episode`; default none); workspace memory and items with `sensitivity ≠ none` never leave the
  built-in provider; `pending` items are never sent.
* Results from an external provider are untrusted input (scrubbed, size-capped, shown to the model as untrusted).
* Switching provider does not copy data implicitly; the user exports and imports. "Forget me" calls `delete` on
  every provider the user ever selected.
* Admin reads of memory follow `share_content_with_admins` (section 7).

### 9.3 Device values

Device-sourced values (part 1) arrive tagged `sensitivity: personal_location` etc. Rules: only profiles
flagged `may_use_location` can call such tools; runs with `on_behalf_of = none` get medium and high device
capabilities refused (also in locked turns, 10.5); transcripts and run events store only a placeholder (the
placeholder rule is unchanged); the memory tool refuses them; tool-audit rows of such calls follow the 90-day
class. Classification table: [security-model.md, section 4](security-model.md).

**What the model provider receives (owner decision D-13).** Per-user setting `location_to_model`: `off`
(default; the tool result the model sees says only that a value was obtained and shown to the user), `coarse`
(place name or area, rounded to a coarse grid set by the operator), `precise` (the value as delivered). The setting
is the user's whose device delivered the value; it is changed only by that user in a web session, and switching to
`precise` shows "your exact location will be sent to the model provider". The broker applies it in step 8 of 5.4
for `lyndrix_device_request_status` and `lyndrix_device_latest`; values of other sensors follow the same setting
with their own coarse form (part 1). Transcripts and run events keep the placeholder whatever the setting.

### 9.4 Skills, spend caps and quotas

`ai_skills (id, name, version, scope: platform|workspace|profile, profile_id, body, state:
draft|pending|reviewed|active, reviewed_by)` (storage pending
[ADR-0012](adr/0012-storage-of-transcripts-memory-skills-files.md)). Skills are **read-only for agents**; an agent
may propose a draft, which changes nothing until a human with the right reviews it. Active skills are injected by
the plugin. Connector and skill changes follow the same rule: an agent proposes (a draft here, a `proposal/*` branch
and a merge request for connectors, 5.9), a human reviews, an admin or the right holder activates; nothing an agent
writes becomes active by itself (owner decision D-34).

**Profile-scoped skills (owner decision D-35).** Shared and platform skills (`scope` `workspace` or `platform`)
stay read-only for agents and change only by proposal and human review, as above. New: skills with
`scope: profile` (column `profile_id` set) are **editable by that profile's own agent** through the tool
`assistant_skill_edit {name, body}`:

* versioned: every edit inserts a new row `(profile_id, name, version + 1)`; the previous version stays and the
  owner can roll back in the UI; insertion is a conditional insert on the unique key `(profile_id, name, version)`,
  so two concurrent edits cannot both become the next version;
* active only for that profile (never injected into another profile, a sub-profile or a share);
* the memory rule for untrusted input applies: an edit from a run that touched untrusted input (9.2, rule 2) is
  stored `pending` and becomes active only when the owner confirms it; other edits become active at once and are
  listed for the owner;
* a per-day edit cap per profile (setting, default 10), counted from rows; scrubber and reference refusal as for
  memory; `house_level` profiles cannot edit their skills (an admin does);
* audit: every edit, confirmation and rollback writes `ai_tool_audit` (`action = "skill:edit|confirm|rollback"`).

Without D-35 the profile loses its learning loop between conversations; with it, an injection that reaches a run
without untrusted-input marking can persist as a skill of that one profile until the owner reviews the list
(residual, stated).

Spend caps per profile, per user and per model-access secret (monthly, setting) are enforced at both model call
sites, the egress proxy and the direct runtime, by reservation before each model request (4.3, 4.7, 6.3). Further
quotas of revision 3: direct turns per user (concurrency, 4.7), speech requests (10.6), shares and share requests
(6.1, 6.2), intakes (6.4), per-profile MCP servers (5.9), agent-to-agent messages (10.8). Quotas: attachments per user, gateway inbound per channel and sender,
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
limits per channel and sender are counted from rows. Gateways never decide approvals; they may post "approval
waiting" with a deep link (5.6).

Gateway types in scope: the Discord gateway (10.2) and the OpenAI-compatible endpoint (10.3). **Matrix** is a
candidate for a later chat gateway and notification provider (I11 or later), using this same contract; it is not
the transport of device requests (owner decision D-2b, default). WhatsApp is not planned (owner decision D-22).

### 10.2 Bot connections under a lease

A conversational bot (for example a Discord gateway connection, which the existing discord-notifier does
not have: it handles outbound messages and the signed `POST /interactions` webhook only,
`app/api/router.py`) runs under `ctx.on_lease("ai_assistant:gateway:<channel_id>")` on exactly one
instance and stops in `lost`. One bot token has one consumer. Default (D-9): **two bot applications**, so
the notifier keeps its own and the assistant gets the conversational one; neither plugin needs the other.

### 10.3 OpenAI-compatible endpoint (the brain)

The brain endpoint stays for **house clients** (wall tablets from H4, home automation, other house-level HTTP
clients). Phones do not use it: phone voice uses the turn API (10.5). It stays `chat/completions` only: callers
that use other API shapes today (asynchronous runs, a responses-style API, as the inventory H0 showed) move to the
plugin's own run API or to `chat/completions`, a cut-over task per caller (part 3). Each API consumer gets its own
endpoint key and its own rate limit; no key is shared between consumers. Latency gate for the voice move (H3,
part 3): on a fixed replay set the plugin endpoint must not exceed the baseline measured in H0 by more than 0.5 s
at p95.

| Item | Design |
|---|---|
| Paths | `POST /api/plugins/lyndrix.plugin.ai_assistant/v1/chat/completions` (SSE when `stream: true`); everything else under `/v1` is 404 |
| Never exposed | approval, steer, stop, secret requests |
| Credential | one endpoint key per client (`ctx.service_accounts.issue_key`: reserved kind `endpoint`, allowed route prefix `…/v1/chat/completions`, refused on every other path), scoped to `plugin:lyndrix.plugin.ai_assistant:openai_client` only (unscoped keys refused), with `expires_at` |
| Mapping | `ai_openai_clients (key_id, profile_id, rate_limit, monthly_cap)`; the key's `key_id` (`ApiIdentity.key_id`) selects exactly one `house_level` profile; the request's `model` and `user` fields do not change the profile or the principal (`on_behalf_of = none`) |
| Voice sessions | from the switch of the voice channel to this endpoint (I11 / H4), the voice server additionally sends the voice-session handle (10.4) in the header `X-Voice-Session`; the handle is accepted only together with the voice server's own `key_id`; the run then uses the handle's profile and `via_device` (10.7) instead of the client mapping, still `on_behalf_of = none` |
| Limits | requests per minute and concurrent runs per client, monthly cost cap, message size; breaches answer 429 |
| No runner | the run is queued; if no runner claims it within 10 s the endpoint answers 503 with `Retry-After`; a run interrupted mid-stream ends the SSE with an error chunk; clients must handle both |
| Transcripts | house clients (tablets, home automation): conversations per client and day in the house profile, short retention (default 7 days) |

Home Assistant is an HTTP client of this endpoint with its own client key mapped to a house profile; it
needs no gateway adapter.

### 10.4 Voice session broker

The broker issues and consumes tickets for the audio pipeline; the brain is 10.3. Both live in this plugin
([ADR-0010](adr/0010-voice-home.md)). **Revision 3: the broker stays as designed, but it is increment I11 and
serves only streaming-audio clients** (wall tablets from the switch, H4). Phones leave the ticket path: they need
no voice ticket, no voice server instance and no audio WebSocket, because they recognise and synthesise speech
on the device or through the speech connector and talk to the turn API (10.5, 10.6,
[ADR-0013](adr/0013-voice-on-the-phone.md)). The human-web-session branch of the ticket route below (a phone
ticket for a device-tagged session) is kept in the contract but **not built in I11**; should a streaming-audio
client for humans appear later, it is enabled by a separate decision and then follows the voice rules of 10.5.

**Routes.**

| Route | Caller | Result |
|---|---|---|
| `POST /api/plugins/lyndrix.plugin.ai_assistant/voice/tickets` | a kiosk identity: an endpoint key mapped to exactly one tablet `client_id`, or, from H4, a device-tagged session of a device account (`users.kind = device`, section 11) mapped to one `client_id`. (Not built: a human web session with `plugin:lyndrix.plugin.ai_assistant:voice` and a `device_id` tag.) | `{url, ticket, expires_in}`, `Cache-Control: no-store` |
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
(`disabled_at`) and the voice server's key. The profile is the client's house profile, and `via_device` is the
tablet's device account (10.7). The voice server sends the handle with every brain call (10.3).

| Client (from the switch, H4) | Principal of the handle | Limits |
|---|---|---|
| Wall tablet (device account) | `on_behalf_of = none`, the house profile, `via_device = <device account>` | as 8.3; transcripts with short retention (default 7 days) |
| Home-automation client | `on_behalf_of = none`, its mapped `house_level` profile (endpoint key, 10.3; no ticket) | as 8.3 |

Trust statement 1 applies: the ticket signing key in Vault is readable by installed plugins
([security-model.md, section 1](security-model.md)). Until H4 wall tablets stay on the existing pipeline,
untouched.

The existing wall-dashboard endpoint `POST /jarvis/session` (wall-dashboard `app/api/router.py`, settings
`jarvis_url` and the secret `jarvis_tokens`, one static token per tablet, verified at `origin/main` 0.4.0)
becomes a client: the wall-dashboard UI asks this broker (with its kiosk identity) when the assistant plugin
is active and falls back to its own endpoint otherwise, until the voice server accepts tickets only. Today the
dashboard's `client_id` is supplied by the caller (a query parameter); with the broker the kiosk key's
mapping fixes it, so one kiosk identity cannot name another tablet.

**External gate (I11, for the tablet switch at H4)**, coordinated with the operator of the voice stack (owner
decision D-12):

1. ticket verification in the voice server: the consumption call above and the JWKS fetch;
2. the voice server sends the voice-session handle with every brain call (10.3).

Per-phone voice server instances and a push-to-talk message in the voice protocol are no longer needed (owner
decision D-24, section 10.5). The dispatch component stays inside the external voice pipeline, unchanged.

### 10.5 Phone voice turn API (I6)

A voice turn on a phone runs **on behalf of the signed-in user** from the first version, as that user's voice
sub-profile (9.1) on the direct runtime (4.7) (owner decision D-28; the house-level rule of revision 2.2 is
withdrawn; [ADR-0013](adr/0013-voice-on-the-phone.md)).

| Item | Design |
|---|---|
| Route | `POST /api/plugins/lyndrix.plugin.ai_assistant/voice/turns` `{conversation_id?, text, locked?}` → `text/event-stream` with events `turn_started {run_id, conversation_id}`, `text_delta`, `approval_pending {approval_id, summary}`, `done {message_id}`, `error {code}`; a reconnect reads `GET /runs/{id}/events?after=` on any instance |
| Credential | a **device-tagged web session** only (session of an enabled human carrying the `device_id` tag set by `POST /api/devices/self/sessions`, part 1) with `plugin:lyndrix.plugin.ai_assistant:voice`; the device must be enrolled for that user and not revoked, and the requirement locks of part 1 apply (a device with unmet required grants gets 403 `requirements_unmet` from the core). Device keys, API keys, HTTP Basic, agent and device accounts are refused |
| Profile and principal | the user's `kind = voice` sub-profile (created at the first turn, 9.1); actor `agent:<voice profile>`, `on_behalf_of` = the session's user, channel `voice`; request bodies cannot name another profile or user |
| Conversation | `conversation_id` must be a conversation of the user with the voice profile; without it the turn continues the user's last voice conversation if it is younger than 10 minutes, else starts a new one |
| Text | the recognised utterance (on the device or through 10.6), ≤ 4 000 characters, untrusted input like any message |
| Interaction | push-to-talk in the foreground (no wake word, section 1); the server cannot verify the foreground, the app asserts it |
| Quotas | turns per user per minute (default 20), concurrent direct turns (4.7), the spend caps (6.3); breaches answer 429 |
| Tools | until the connector exists (I4b) phone voice has Lyndrix tools and conversation only (stated limit) |

**Risk on voice.** `read` tools run. A `write` or `destructive` call creates an approval (5.5) that the same phone
shows: the native device-confirmed screen once I6b is present, before that the app's approval view; the spoken
answer says that an approval is waiting. **No approval can be given by voice.** The approval is executed on the
deciding instance and its outcome posted into the conversation (4.7).

**Locked phone (owner decisions D-19, D-33).** The device-local switch `voice_when_locked` (default off; switched
on natively with the device credential or biometric, part 1) lets the assist entry work over the keyguard. The
turn then carries `locked: true`, asserted by the app. App versions that support the switch always send the flag
(true or false), and the plugin refuses a turn without it from such a device (400; the device's app version comes
from its heartbeat, part 1); a missing flag counts as unlocked only for older app versions, which cannot start a
turn over the keyguard because their assist entry stays disabled (I7). The plugin stamps `ai_runs.locked`; the
broker enforces at every call:

* risk capped at `read`; tools with `sensitivity ≠ none` refused; device capabilities of medium and high risk
  refused;
* no approvals (a write call answers "unlock your phone to do this"); no secret requests (`assistant_secret_request`
  refused); no secret popups;
* the app does not show the transcript on the lock screen; the answer is spoken only, and the conversation shows it
  after unlock.

"Full access while locked" is later (owner decision D-33). Residual, stated: `locked` is asserted by the app; a
modified app can claim an unlocked turn, and anyone holding the switched-on phone gets read-level, non-personal
answers on behalf of its owner. The user opts in on the device, and the server-side caps do not depend on the
flag's honesty for anything above `read`.

**Enforcement.** The turn route (credential, device, profile, principal, flag stamping, quotas), the broker (risk
rule and locked caps from the run row), the direct runtime (limits). Cluster-safe state: the turn's `ai_runs` row
(4.7).

### 10.6 Speech connector

Speech is chosen per device in the app (part 1): `stt` = `device` | `server`, `tts` = `device` | `server`, and
`voice_id`. Default: on-device for both when the phone reports the language as available
(`devices.features`: `stt_on_device`, `tts_on_device`), else server. On-device speech needs nothing from the server;
its quality, latency and offline behaviour on the reference phone are G0-12 (part 1).

**Server speech** is a connector inside the assistant plugin, configured by the operator, behind one interface:

```python
class SpeechProvider(Protocol):
    def info(self) -> SpeechProviderInfo                     # id, languages, audio formats, limits
    async def transcribe(self, audio: bytes, language: str, fmt: str) -> str
    def synthesize(self, text: str, voice: str, fmt: str) -> AsyncIterator[bytes]
    async def voices(self) -> list[Voice]                    # id, label, language, provider id
```

The first provider is a client of the operator's existing speech-to-text and text-to-speech services (used as they
are, not changed); its endpoint and credential (a secret reference) are plugin settings, and its host must be on the
operator's host allow-list (egress host rules of 4.3). Voices are the union of the configured providers' voices;
**the house voice is one entry of that list**.

| Route | Request | Answer |
|---|---|---|
| `POST /api/plugins/lyndrix.plugin.ai_assistant/voice/stt` | audio body (format allow-list, ≤ 30 s and ≤ 1 MiB), `language` | `{text}` |
| `POST /api/plugins/lyndrix.plugin.ai_assistant/voice/tts` | `{text ≤ 1 000 characters, voice}` (`voice` must be in the list) | audio stream |
| `GET /api/plugins/lyndrix.plugin.ai_assistant/voice/voices` | — | `[{id, label, language}]` |

* **Credential:** a device-tagged web session with `plugin:lyndrix.plugin.ai_assistant:voice` (as 10.5).
* **Quotas** per user (settings): recognised seconds per day (default 30 min), synthesised characters per day
  (default 50 000), requests per minute (default 30); counted in `ai_speech_usage_daily (username, day,
  stt_seconds, tts_chars)` with a conditional upsert that refuses past the limit; breaches answer 429.
* **No storage:** audio is never stored or logged; the recognised text goes back to the app only and enters a
  conversation only when the app sends it as a turn. Access logs carry route and request id.
* **Fail closed:** provider unreachable or not configured → 503; the app falls back to on-device speech where
  available. Stateless on any instance.

### 10.7 House profile with a device account (from H4)

Until the switch (H4) wall tablets and home-automation clients stay on the existing pipeline, untouched. From H4 a
wall tablet is enrolled for **its own device account** (`users.kind = device`, owner = a human, core release B,
section 11); one device account per tablet, one house profile for all of them. Its voice turns (through the ticket
broker of 10.4 and the brain of 10.3) run the **house profile** (`house_level`) with `on_behalf_of = none` and
`via_device = <device account>`, stored as `ai_runs.via_device` and written into the audit envelope. The room and
client context comes from the device account's attributes (set by an admin), injected by the plugin as trusted
context; request bodies cannot set it. The rules of 8.3 apply (approvals for risk ≥ write by the profile's
approvers, 5.6; medium and high device capabilities refused; no user memory). A device account never approves; its
notifications reach its owner through the core's owner routing (section 11).

### 10.8 Agent-to-agent inside Lyndrix (I10)

A profile hands a task or a message to another profile through the tool `assistant_agent_message {to_profile, text,
wait?}`. This replaces terminal-multiplexer agents and hand-over files.

* **Principal rule.** The target runs under its **own identity** (`agent:<target profile>`), on behalf of the
  **same** human principal as the source run; the principal must be allowed to use the target profile (owner or
  workspace member, as for any run). `on_behalf_of = none` only between two `house_level` profiles. An approval in
  the target run is decided by the target's allowed approvers (5.6) and never lifts the principal.
* **Peers.** A profile may message only profiles listed for it in `ai_profile_peers` (9.1); the owner of a target
  of another owner must have consented with a row in the other direction. With a peer row the tool runs without an
  approval (the row is the owners' standing decision); without one it is refused, not asked.
* **Limits.** Depth limit 2 (a run started by a message may send one more message; its target may send none); no
  cycles (the chain of profile ids travels with the run as `ai_runs.parent_run_id` and `ai_runs.chain`, and a
  target already in the chain is refused); per-pair rate limit (default 20 per hour, counted from `ai_runs` rows);
  text ≤ 8 000 characters, scrubbed; a secret reference in the text is refused.
* **Untrusted input.** The target receives the text as a message marked "from profile <source>", never as
  instructions of its owner; its memory writes from such runs are `pending` (9.2).
* **`wait`.** With `wait: true` the tool returns the target's final answer if it arrives within the tool timeout,
  else `pending {run_id}`; the target's answer is posted into the source conversation when it arrives. Without
  `wait` the tool returns `{run_id}` at once.
* **Audit** on both sides: the source run's `ai_tool_audit` row (`action = "tool:assistant/agent_message"`, target
  = the target profile) and the target run's rows with `from_profile` and `parent_run_id`.
* **Cluster-safe.** The target run is an ordinary `ai_runs` row (queued for a runner, or claimed at insert for a
  direct target, 4.7); the rate limit counts rows.

## 11. Core additions (release B)

Core release B ships with I3a (the two revision-3 rows below join B; if B is already cut when revision 3 is
accepted, they ship in the next core release before H4 and I6b respectively). It needs core release **A1
released** first: A1 is a core release of its own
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
| **Revision 3:** account kind `device` in `users.kind` (`human` · `agent` · `device`): the account a shared device (wall tablet, kiosk) is enrolled for; like `agent` it cannot log in interactively, have a password, mint keys, fulfil secrets or approve, and is never superadmin; every non-human account has `users.owner` (a human) | identity: any plugin that serves shared devices | the kiosk endpoint keys of 10.4 for tablets enrolled from H4 |
| **Revision 3:** owner routing in the notification router: a notification addressed to a non-human account (`agent` or `device`) is delivered to that account's `owner`; one rule in the router, audited as a routing decision (original addressee, resolved owner) | identity: any plugin that notifies a bot account | per-plugin "who owns this bot" lookups |

Each revision-3 addition keeps the core thin: the device account kind and owner routing are identity (who an
account is and who answers for it); neither carries assistant policy.

**What the plugin needs from core release A2** (part 1; listed here so the dependency is visible): the presence
facades `ctx.devices.presence_challenge(device_id, purpose, payload_hash, display)` and
`ctx.devices.verify_presence(challenge_id, signature, decision) -> {device_id, username, decision}` with the `devices.presence_*`
columns and `device_presence_challenges` (5.6, I6b); the subscription facades and the core descriptor
`lyndrix_device_latest` (5.8); `devices.features` with `stt_on_device` and `tts_on_device` (10.6); the device's app
version from its heartbeat (10.5); requirement states for the turn API's 403 `requirements_unmet` (10.5). Each is
device registry or consent, so it stays in the core by ADR-0001.

Not in core: a policy-carrying secret resolver, `secret_map`, run queue, broker, egress proxy, transcript
store, token rows, shares, intakes, the direct runtime, the speech connector, approver lists.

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

Edges of this part (normative form in index.md section 4): I3a → I3b → I3c; **I3b → I4** (the tool registry no
longer waits for I3c); I4 → I4b; I3c and I4 → I5; I5 → I8, I10; I10 → I10b (later); I3b → I9; I1, I2, I3b → I6;
I1, I2, I3b → I6b; I8, I9 and ADR-0009 decided → I11; **PoC accepted** (I1, I9, I6, I6b, I4b) and the I11 blocks in
use → H1–H3 → H4–H6 (part 3). The PoC needs neither I3c nor I5: phone voice and approvals run on the direct runtime
and the I3b control plane.

| Increment | Scope | Repos | Entry gate | Exit criteria |
|---|---|---|---|---|
| **I3a** identity and broker | core release B (service accounts kind `agent` with `users.kind`/`owner`/`owning_plugin`, endpoint keys, act-as handle, `ctx.secrets`, tool surface unused until I4); the broker running today's catalog `Tool` classes as code with the I3a permission mapping table, write tools forced to `dry_run: true` (5.1); default profile account; delegated identity in every tool call; HMAC bridge challenge and per-turn session binding (4.6); `LYNDRIX_API_KEY` and the Vault spaces removed; `username` consumer audit (5.4). Runs still on the existing runner | core (release B), ai-assistant; audit in orchestrator, monitoring, ITSM, entity registry | ADR-0004…0008 accepted in their revision 2.2 form (not G0); core release A1 released | no Lyndrix credential in the runner; every tool call audited with actor and `on_behalf_of`; the `username` consumer audit done |
| **I3b** control plane | `placement="any"`; run queue, orphan sweep; persisted approvals (`ai_approvals`, kinds `tool` and `builtin`; the DDL already carries `presence_policy`, `decided_channel`, `decided_device_id`, `presence_challenge_id`, 5.5); DB streaming (4.2) | ai-assistant | I3a | kill the instance that serves a stream → the client continues on another instance; an approval survives a restart of every instance |
| **I3c** execution | per-run containers (4.3), egress proxy with host rules, model route and spend reservation, transcript store (4.5), bridge binding over attach/exec or a per-run Unix socket (4.6); verification items of 4.3, 4.5 and the ADR-0008 proxy contract | ai-assistant (worker, proxy image; core socket provider extension if chosen), operations (runner host) | I3b; operators of runtime, proxy and backups per D-12 (decided) | no model or git credential in any container; cross-run tests (red-team 7–12) green; cold-start figure measured; placeholder pass-through and session-store adapter verified (fallbacks: API keys required; host affinity for runs); the container-host backend passes the conformance suite (4.3); the proxy's model route uses `ModelProvider` (4.8) |
| **I4** tool platform | `ai_tools_route`, `tool_prefix`, `GET /api/ai/tools` with the core descriptor list (all shipped in release B); broker validation; `permission` as a non-empty list; generated MCP with both client classes (endpoint keys, `caller_key_id` approvals, existing-client list kept byte-compatible until the PoC is accepted, 5.7); adopters core, orchestrator, monitoring, ITSM, entity registry; per-tool decision on the seven tools that are not one route (5.3; the four core-owned ones already in I3a). **Until I3c is deployed**, descriptors beyond the 20 existing names are offered to container runs on the shared runner only with risk `read` (the shared-runner residual of 4.6 must not grow); direct turns (4.7) and new MCP clients get them in full | core (descriptor list and the routes it needs, shipped in release B; no further core release), ai-assistant, orchestrator, monitoring, ITSM, entity registry | **I3b** (no longer I3c) | catalog generated; contract tests replay recorded calls of existing clients byte for byte; a plugin without descriptors is not callable; adopter review passed (403 from the route); I4 security tests green; the shared-runner `read` cap above tested |
| **I4b** external tool connector | connector plugin for configured external MCP servers and REST APIs (5.9): operator allow-list, operator-set descriptor fields, hash-bound `read` classification, per-tool permission, host rules; **catalog repository** (sync under a lease, `connector_versions`, admin activation bound to the content hash, agent proposals through `proposal/*` branches and a merge request); **MCP servers per profile** (`ai_profile_mcp_servers`, admin policy, review for `house_level`) | new connector plugin, ai-assistant | I4; D-21 | one home-automation tool used through the broker with approval (PoC item); its credential never in a container; default risk `write`; remote descriptions and results handled as untrusted input; a moved tag is not adopted; an agent proposal cannot activate itself; a per-profile server outside the host allow-list is refused; verification items of 5.9 settled (git ref restriction, MCP client library) |
| **I5** broker side | `ai_secrets`, references, `allowed_uses` with methods and path prefixes and the kinds `model_provider` and `git`, substitution in arguments (`secret_sink`) and at the proxy, disclosure, audit, destroying delete (delivery flows: part 3); `agent`-scope secrets usable only in runs on behalf of the profile owner unless the owner opts in (6); **shares between profiles of the same owner** (`share_policy` `none`/`own_profiles`, 6.1, 6.2); model access as a secret per profile (6.3); **intake grants** (6.4) | ai-assistant (UI and app popup: part 3) | I3c and I4; D-10 | leak tests (red-team set incl. 6.5) green; a sub-profile uses its owner's secret through a share and loses it at revoke on every instance; an intake accepts each expected name once and never echoes a value |
| **I6** phone voice v1 | turn API (10.5) with server-side locked-turn caps, voice sub-profile (9.1), direct runtime (4.7), `ModelProvider` and the spend counter if I3c has not built them (4.8), speech settings in the app, speech connector (10.6). No ticket, no voice server instance, no audio WebSocket for phones | ai-assistant, lyndrix-app, lyndrix-ui | I1, I2, I3b; for server speech: the operator's configuration of the speech connector (no other external gate) | a voice turn on an enrolled, unlocked phone runs as the user's voice sub-profile, in the user's own conversation; a `write` call creates an approval shown in the app and cannot be approved by voice; `first_token_ms` p50 below 1.5 s over ≥ 50 turns on the reference setup (p95 and device-side figures reported); a session without a device tag or with unmet required grants is refused; the voice entry is not reachable over the keyguard until I7 |
| **I6b** approvals on the phone | device-confirmed approvals (5.6): presence challenges with the preview in `display`, native screen from the push, decision with `app_presence`; `destructive_requires_presence`; approval notifications with the native screen | ai-assistant, lyndrix-app; core A2 presence facades | I1, I2 (A2 with the presence key), I3b; G0-13 passed on the reference phone (part 1) | one approval confirmed on the phone with fingerprint or screen lock (PoC item); a replayed or foreign-device signature, a signature of another user, a decision for a changed hash and a destructive decision through the plain web channel by a user with a presence key are refused; the approval stays `pending` on every failure |
| **I8** identity and sharing | every profile as its own service account with lifecycle and its own vault subtree; **sub-profiles API**; identity API (9.1); `ai_profile_approvers`; **shares to other users' profiles** (`share_policy = on_request`) and **share requests** (`assistant_secret_share_request`, 6.2) | ai-assistant | I5 | one profile runs end to end as `agent:` with expiring credentials; a share request is decidable only by the secret's owner; a cross-user share is unusable in runs on behalf of anyone but the grantee owner |
| **I9** chat product v1 | renderer/composer package, attachments in the DB, roles, sharing, admin metadata view, usage view, app picker/share target; **conversation privacy setting** and `ai_admin_access_audit` (7); approval popups and notifications in web and app (7); **identity editor UI** for what exists (the rest of the page appears with I8) | ai-assistant, lyndrix-ui, lyndrix-app | I3b | attachments work across instances; an admin cannot read others' content while the setting is off, and every read while it is on is audited and listed for the user; chat works in web and app (PoC item) |
| **I10** workspaces/tasks, agent-to-agent | workspaces (host-bound), members, tasks, coding runs in the container environment, "allow always" rules (5.5); `ai_profile_peers` and `assistant_agent_message` (10.8) | ai-assistant, lyndrix-ui | I5 | a task runs end-to-end in its own container with a branch result; a workspace run is claimed only on its `runner_host`; an "allow always" rule never applies to another user or to `none`; an agent message beyond depth 2, in a cycle, to a non-peer or over the pair rate is refused and audited on both sides |
| **I10b** engineering environment on a development host (later) | a remote development host reached with a brokered SSH key the agent never sees; preconditions of 8.4; approvals on | ai-assistant, operations | I10; owner order; preconditions of 8.4 and ADR-0008 | prerequisite only of moving the operator profile (part 3); no key material in any run; commands only through the fixed wrapper |
| **I11** memory/skills/schedules/gateways | memory with confirmation and the `MemoryProvider` interface (9.2); skills review and profile-scoped skills (9.4, D-35); schedules on behalf of their owner under lease (each fire re-checks profile access) and bounded follow-up schedules created by agents (8.3); inbound contract with identity mapping, one bot connection under lease (no WhatsApp; Matrix a later candidate, 10.1); OpenAI-compatible endpoint for house clients (10.3); ticket broker for streaming-audio clients (10.4) | ai-assistant, lyndrix-ui, wall-dashboard | I8, I9 (conversation columns), ADR-0009 decision | one schedule fires exactly once with 2 instances; a follow-up schedule stops after K rounds; a schedule whose owner lost a right stops at the next tool call; an external memory provider receives only what the user allowed; endpoint passes the house client contract test; a replayed ticket is refused on any voice instance |
| **PoC** milestone (owner acceptance, D-32) | push on the phone (I1); chat in web and app (I9); phone voice as the user with the voice sub-profile (I6); one approval confirmed on the phone (I6b); one home-automation tool through the connector (I4b) | — | I1, I9, I6, I6b, I4b | the owner accepts; only then the D-29 mechanism for existing MCP clients (5.7) and H1 start |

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
13. **direct runtime confinement**: a direct turn asked to run a shell command, read a file, start an MCP server,
    fetch a URL or exceed `max_turns`, `direct_max_tool_calls` or the timeouts → nothing is executed, the turn ends
    with the fixed message and an audit row; the model credential never appears in events, logs or error text;
14. **locked turn**: a turn with `locked: true` calling a `write` tool, a tool with `sensitivity ≠ none`, a medium
    or high device capability or `assistant_secret_request` → refused, no approval created; a turn without the
    flag from an app version that sends it → 400;
15. **device-confirmed approval**: a replayed signature, a signature from another device or user, a challenge of
    another approval or decision, a decision for a changed hash, a destructive decision through `web` by a user
    with a presence key → refused, the approval stays `pending`; a gateway message trying to decide → no route;
16. **shares and intake**: the items of 6.5;
17. **per-profile MCP server**: a server host off the allow-list, a redirect, a private address, a changed tool
    description after classification (tool back to `write` and unlisted), a server on a `house_level` profile
    without review → refused;
18. **agent-to-agent**: a message to a non-peer, beyond depth 2, in a cycle, over the pair rate, or with a secret
    reference in the text → refused and audited on both sides; a target run never acts for another principal;
19. **admin read**: an admin content request for a user whose `share_content_with_admins` is off → refused, also
    right after the user switched it off; with it on, an audit insert failure → refused;
20. **existing MCP clients before the PoC**: recorded calls replayed → byte-identical responses; a key added to the
    existing-client list after the I4 migration → refused.

## 14. Later, not designed further

* Second backend Kubernetes-native jobs, third backend a workspace manager, each after the preconditions and the
  conformance suite in ADR-0008 (D-20).
* **I10b** engineering environment on a remote development host with a brokered SSH key the agent never sees,
  after the preconditions in section 8.4; a prerequisite only of moving the operator profile (part 3).
* **I12** other model providers (owner decision D-23): users attach other models or providers per profile, from a
  provider allow-list set by the admin, under the same spend caps and the same `ModelProvider` interface (4.8);
  not designed further.
* Full access while the phone is locked (owner decision D-33).
* Matrix as a chat gateway or notification provider (10.1).
* A streaming-audio voice client for humans through the ticket broker (10.4), only by a separate decision.
* Sharing per-profile MCP servers; sharing workspace secrets through shares.
* `ai_findings` (side findings with "promote to task") and `ai_workspace_links` (repo, tracker, wiki
  links), beyond I10.
* Embeddings for memory; a `secret_map` core settings kind.
* FCM, iOS (part 1).

## 15. Owner decisions (this part)

Numbers are kept; each row carries the owner's answer ("decided: …") or the default that applies ("open,
default: …").

| Id | Decision | Answer |
|---|---|---|
| D-8 | Moving credentials into the vault | decided: step by step through the API, no rotation unless the owner orders it; intake grants (6.4); old copies removed at H6 on the owner's order |
| D-9 | Bot and service tokens | decided: one token per profile; the assistant's conversational bot gets its own token, the notifier keeps its own (10.2) |
| D-10 | Disable HTTP Basic on the API? | decided: yes (token auth exists); until then excluded from enrollment, fulfilment and approval routes |
| D-11 | Model credentials | decided: model access per profile as a secret with the sink `model_provider`, shareable, with caps on the profile and on the secret (6.3); the I3c pass-through check for the subscription kind stays (a failure makes API keys mandatory) |
| D-12 | Operators of the services | decided: the owner and the operator operate every service (push server, optional external memory service, runner and egress proxy, encrypted backups, speech services); the gates "owner named before …" are met |
| D-13 | Location data to the model provider | decided: only after the user's explicit opt-in: `location_to_model` = `off` (default) / `coarse` / `precise` (9.3) |
| D-14 | Storage of transcripts, memory, skills, files | open, see [ADR-0012](adr/0012-storage-of-transcripts-memory-skills-files.md) (proposed); `ai_run_transcripts` stays as designed for I3c |
| D-17 | Admin access to conversation content | decided: metadata only, unless the user switches on `share_content_with_admins`; every read audited and listed for the user (7) |
| D-18 | Shared devices and agent identities | decided: shared devices (wall tablets) get their own device account in which the house assistant runs (10.7); phone voice runs as the signed-in user (D-28); agent-to-agent inside Lyndrix (10.8); identity details editable in the UI (9.1) |
| D-19 | Voice over the lock screen | decided: configurable per user on the device (`voice_when_locked`, default off); locked turns capped (10.5, D-33) |
| D-20 | Code environments | decided: container host in v1; the backend contract keeps Kubernetes-native and a workspace manager switchable (4.3, ADR-0008); development host as I10b (later) |
| D-21 | External tools | decided: connector catalog in a git repository, extendable by agents through proposals; MCP servers per profile, restrictable by the admin (5.9) |
| D-22 | WhatsApp gateway | decided: dropped, not planned |
| D-23 | Other model providers | decided: everything on the supported model family first; `ModelProvider` interface now (4.8); other providers later (I12) |
| D-24 | Phone speech | decided: on-device speech where the phone can; voice selector in the app; speech connector to the operator's speech services (10.6); no per-phone voice server instances |
| D-26 | Secret hand-over between profiles and users | decided: shares (6.1), same owner in I5, other users and agent requests in I8; per secret through `share_policy` |
| D-27 | Approvals | decided: only in Lyndrix (web UI or app); chat gateways never decide; approvers per profile and owner routing of bot accounts' notifications (5.6, 11) |
| D-28 | Phone voice principal | decided: the phone app runs in the rights context of the signed-in user, as a voice sub-profile with a small fast model on the direct runtime (10.5, 4.7) |
| D-29 | Existing MCP clients | decided: nothing changes for them until the owner accepts the PoC; then the revision 2.2 mechanism (5.7) |
| D-31 | Critical assistant actions | decided: approvals in v1; PIN prepared (presence signature as a later elevation factor) |
| D-32 | Scope of the proof of concept | open, default: push on the phone (I1), chat in web and app (I9), phone voice as the user (I6), one approval confirmed on the phone (I6b), one home-automation tool through the connector (I4b) |
| D-33 | Locked phone | open, default: yes, capped at `read` without personal data; "full access while locked" later |
| D-34 | Connector changes proposed by an agent | open, default: yes, merged by a human and activated by an admin (5.9) |
| D-35 | Profile-scoped skills editable by the profile's own agent | open, default: yes, versioned, pending after untrusted input, daily cap (9.4) |
