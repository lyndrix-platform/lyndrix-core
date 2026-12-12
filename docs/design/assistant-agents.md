# Assistant Platform, part 3: secret delivery, agent identity, the external agent, cut-over

> **Status: design proposal, revision 2.2 — three review rounds applied; no open critical finding or blocker;
> implementation starts after the owner's approval. Not implemented.**
> Written 2026-12-12 against lyndrix-core `origin/main` `f2d9d01` (API 1.15) and the AI-Assistant plugin
> `origin/main` `574a52e` (0.5.1). Parts: [device-bridge.md](device-bridge.md) (part 1),
> [assistant-platform.md](assistant-platform.md) (part 2), this document (part 3). Cross-cutting rules:
> [security-model.md](security-model.md). Phase plan, verification and operations: [index.md](index.md).
> Decisions: [ADR-0004](adr/0004-principal-model.md), [ADR-0005](adr/0005-agent-identity.md),
> [ADR-0009](adr/0009-hermes-integration.md).

## 1. Scope and principles

This part covers how secrets get **into** the store (flows A and B; flow C later), the identity of every
assistant profile, the integration decision for the external agent (the upstream open-source project Hermes,
called "the external agent" below), and migration and cut-over. How the broker **uses** a stored secret
(references, `allowed_uses`, substitution, egress proxy) is part 2 ([assistant-platform.md](assistant-platform.md),
secrets broker; [ADR-0006](adr/0006-secret-references-and-broker.md)).

Principles:

1. **Base = the existing AI-Assistant plugin.** Everything extends it; nothing parallel is invented.
2. **Everything through the backend API and the React UI.** Every capability is an API route; the web UI, the
   app and other plugins use it with the same rights model.
3. **The API is usable by agents** – through the tool broker with a delegated identity (an in-process act-as
   handle, [security-model.md §2](security-model.md#2-principal-model)), never with a standing key in the agent's
   process; an external MCP client holds only a path-fenced endpoint key of an agent account.
4. **The external agent stays live and unchanged until cut-over**: its container, configuration and deployment
   repository are not changed by this program. Reading its use happens only in the H0 inventory, on the owner's
   explicit order and by the method the owner picks (section 5.4); one of those methods reads the agent's data
   and is owner-only.

## 2. Requirement traceability (assignment part 3)

| Requirement | Section | Increment |
|---|---|---|
| Base = existing AI-Assistant plugin, nothing parallel | 1, 5 | I3a onward |
| Everything via backend API + React; API usable by agents | 1, 3.4, 4.3 | I3a, I4 |
| Agent asks for a secret → popup for the authorized user → value straight into Vault, never into chat/context | 3.1 | I5 |
| Alternatively a key-value field in the plugin/profile configuration | 3.2 | I5 |
| Agent-to-agent handover only as reference / short-lived grant with audit; plaintext only in the tool call | 3.3 (later, D-26), part 2 broker | later |
| Profile per user = agent identity; own rights; own Vault path; new sub-profile = new account | 4 | I3a (default profile), I8 |
| Integrate the external agent natively, not via API; container fully replaced | 5 | H0 → D-7 → I9–I11, I4b, H1–H6 |
| Evaluate embed vs rebuild: license, upstream maintenance, resources, data migration | 5.1–5.3, 6.1 | H0 |
| Cut-over with parallel run and rollback | 6.2–6.4 | H1–H6 |
| Container stays live and unchanged until cut-over | 1, 5.4, 6.3 | all |

## 3. Secret delivery

### 3.1 Flow A: an agent asks, a human answers in a popup

```
agent ── tool call assistant_secret_request{name, fields, purpose, proposed_uses, proposed_scope} ──► control plane
control plane ── INSERT ai_secret_requests (pending, with the run's channel and on_behalf_of) ──► shared DB
control plane ── ctx.notify(endpoint "secret_request") ──► bell / SSE; push if a push adapter is bound
human (web or app, own web session) ── GET /secret-requests/{id} ──► popup rendered from the record
human ── POST /secret-requests/{id}/fulfil (values, allowed_uses, disclose_to_agent, scope) ──► plugin
plugin ── ctx.secrets.write(agents/<agent-id>/secrets/<name> or workspaces/<workspace-id>/secrets/<name>, CAS) ──► Vault
plugin ── conditional UPDATE state pending → fulfilled ──► shared DB, audit row
agent ◄── tool result {state: "fulfilled", ref: "secret://agent/<name>" or "secret://workspace/<name>"}
          (on its next assistant_secret_status call or run event)
```

Step by step:

1. The agent calls the tool `assistant_secret_request`. It only creates a request record; the human's answer in the popup
   is the gate, so the call itself needs no approval, also with `on_behalf_of = none` (such requests are marked,
   see the hardening table). Quotas apply. The control plane validates the request, enforces the quotas and
   creates the record. The agent receives `{request_id, state: "pending"}`.
2. The plugin notifies the people who may fulfil the requested scope (see "Who may fulfil") through `ctx.notify`
   on its declared endpoint `secret_request`. Push is an optional channel when a push adapter is bound to that
   endpoint; the plugin never needs another plugin.
3. A human opens the popup in the web UI or the app. The popup is rendered **from the server record**, never
   from agent text.
4. The human types the value(s), confirms or narrows `allowed_uses`, decides `disclose_to_agent` and the scope,
   and submits. The request goes from the browser to the plugin route with the human's web session; it never
   passes through the chat endpoint, the runner, the transcript or the model.
5. The plugin writes the value straight into Vault via `ctx.secrets` (check-and-set), then marks the request
   fulfilled with one conditional update. A race with cancel/expiry loses cleanly: the write is destroyed if the
   update affects no row.
6. The agent learns only `fulfilled` and the reference. The value never enters the chat, the agent's context,
   logs, error responses, the bus or memory.

**Scopes.** A secret has one of two scopes, the same words in every document:

| Scope | Stored under | Usable by | Who may fulfil |
|---|---|---|---|
| `agent` | `…/agents/<agent-id>/secrets/<name>` | runs of that profile on behalf of the profile owner; in runs on behalf of anyone else and in `none` runs only if the owner ticked "usable by everyone who can use this profile" in the popup (the popup then states that sentence) | the **profile owner** only |
| `workspace` | `…/workspaces/<workspace-id>/secrets/<name>` | runs in that workspace | a workspace member holding `plugin:lyndrix.plugin.ai_assistant:secrets:provide` |

There is no run scope. A short-lived secret is an `agent` or `workspace` secret with `ai_secrets.expires_utc` set;
it is destroyed when it expires.

Hardening rules (normative):

| Rule | Detail |
|---|---|
| Name and field keys | `^[a-z0-9_.-]{1,48}$`; agent-chosen labels are not shown, only keys |
| Purpose | shown as a quoted claim ("the agent says: …"), plain text, ≤ 280 characters, no markup or links |
| Request origin | the popup shows "requested in a run started by <channel / user>"; a run with `on_behalf_of = none` is shown as "requested in a run started by an unmapped sender on <channel>" and visibly marked |
| Proposed hosts | hosts in the proposed `allowed_uses` that are not on the workspace's egress allow-list are highlighted |
| `http_header` uses | each carries a host, a header, `methods[]` and `path_prefixes[]`; the default is the preset of the chosen provider (presets per known API), never `*`; the popup states: "the agent can do anything this credential can do on these paths" |
| `tool_arg` uses | only into tool arguments the descriptor marks `secret_sink: true`; the popup lists the tool and argument |
| Own API-key format | a value in the platform's own API-key format is refused for any use |
| Fixed warning | "Never enter your own Lyndrix, e-mail or bank password." – part of the popup, not configurable |
| Own-password check | the server checks a submitted value against the fulfilling user's own password hash (Argon2 verify in `asyncio.to_thread`): at most **5 checks per user per day**; a match is answered with the generic refusal, revokes all other sessions of the user, notifies the user and is audited ([security-model.md §9](security-model.md#9-quotas-and-abuse-limits)); users without a local password hash (OIDC/LDAP only) skip this check, which is stated in the popup |
| Who may fulfil | a `web-session` identity (`is_session`, [security-model.md §2](security-model.md#2-principal-model)) of an enabled human account (not kind `agent`, not `bot`): for scope `agent` the profile owner, for scope `workspace` a member of that workspace holding `plugin:lyndrix.plugin.ai_assistant:secrets:provide`; HTTP Basic, named or scoped API keys and delegated identities are rejected |
| Body handling | the fulfil and key-value routes read the raw body manually and validate it themselves (the pattern of the PIN plugin); they never use a pydantic body model, because the core registers no `RequestValidationError` handler and FastAPI's default 422 response echoes the input; errors name the field, never its value |
| Logging | access logs carry the route and request id only; the plugin never logs bodies of these routes |
| Quotas | ≤ 3 pending per agent, 10 per agent per day, a duplicate pending name collapses into the existing request |
| Expiry | pending requests expire after 24 h (setting); expired requests cannot be fulfilled |
| What the popup shows | agent and profile, workspace, the run (link) and its origin, requested keys, the quoted purpose, the proposed `allowed_uses` (methods and paths) and `disclose_to_agent`, the proposed scope, who else can fulfil, expiry; for scope `agent` the opt-in "usable by everyone who can use this profile" (default off) |
| HTTP Basic | excluded from fulfilment regardless of D-10 (Basic disabled before I5 by default) |

`allowed_uses`, `disclose_to_agent` and the scope are set by the human: the agent may propose them, the popup
shows the proposal and the default is the narrowest (header use for exactly one host with the provider preset,
`disclose_to_agent: false`, scope `agent`). Setting `disclose_to_agent: true` shows the text "the agent will be
able to read this value" ([ADR-0006](adr/0006-secret-references-and-broker.md)). Results of calls that receive a
secret through a `secret_sink` argument are scrubbed and by contract not written to a readable store.

Request record `ai_secret_requests`:

| Column | Type / meaning |
|---|---|
| `id` | UUID |
| `agent_id`, `workspace_id`, `run_id` | who asks, in which workspace and run |
| `on_behalf_of` | the human's bare username or `none` (from the run's delegated identity) |
| `origin_channel` | the channel that started the run (web, app, gateway with sender mapped / unmapped, schedule, endpoint key) |
| `name` | target secret name (pattern above) |
| `fields` | JSON list of keys (single value or key-value set; optional file field for certificates) |
| `purpose` | quoted claim, ≤ 280 chars |
| `proposed_uses`, `proposed_disclose` | agent proposal, display only |
| `proposed_scope` | `agent` / `workspace` (default `agent`) |
| `state` | `pending` → `fulfilled` / `declined` / `expired` / `cancelled` |
| `dedupe_key` | `(agent_id, name)` while pending, unique |
| `created_at`, `expires_at` | 24 h default |
| `decided_by`, `decided_at`, `decided_via` | human account, time, `web` / `app` |
| `result_ref` | reference after fulfilment; never the value |
| `allowed_uses`, `disclose_to_agent`, `scope`, `expires_utc` | the human's final choice, copied to the secret metadata |

Audit: every transition writes the envelope of [security-model.md §7](security-model.md#7-audit) to
`ai_secret_audit` (no values).

### 3.2 Flow B: key-value editor in the plugin's profile settings

A write-only key-value editor in the **plugin's own React UI** (profile and workspace settings pages), not a core
settings kind (`secret_map` is deferred). It lists the secrets with metadata (name, scope, set/last changed, by
whom, `allowed_uses`, `disclose_to_agent`, last use) and lets authorized humans add, replace and delete entries. A
value is never shown or returned. Rules are the same as in flow A: web session of an enabled human, the same "who
may fulfil" rule per scope, manual body parsing, the own-password check with its limits, `http_header` methods and
paths with presets, name pattern, destroying delete.

### 3.3 Flow C: agent-to-agent handover (later, owner decision D-26)

Not in v1; owner decision D-26 (default: later). Recorded constraints for when it is designed (security review
M7):

* alias references are unguessable (≥ 128 bit) and bound to `to_agent` and to the delegated identity's agent;
* revoking or rotating the source reference cascades to all grants;
* `uses` are counted atomically (`WHERE uses_left > 0`);
* grants of grants are forbidden;
* `delegable` and risk are set only by the human provider, never by an agent;
* grants never permit env/file injection.

### 3.4 API

Routes under `/api/plugins/lyndrix.plugin.ai_assistant/`; tools are published through the tool registry under the
plugin's reserved prefix `assistant`, so their global names are `assistant_secret_request` and
`assistant_secret_status`.

| Endpoint / tool | Caller | Purpose |
|---|---|---|
| tool `assistant_secret_request` | agent (via broker) | create a request; returns `request_id` |
| tool `assistant_secret_status` | agent (via broker) | `{state, ref}` for its own requests |
| `GET /secret-requests?state=pending` | human | requests the caller may fulfil |
| `GET /secret-requests/{id}` | human | popup data from the record |
| `POST /secret-requests/{id}/fulfil` | human web session | values + final `allowed_uses`, `disclose_to_agent`, scope |
| `POST /secret-requests/{id}/decline` | human web session | decline with optional note |
| `DELETE /secret-requests/{id}` | profile owner | cancel |
| `GET /profiles/{id}/secrets`, `GET /workspaces/{id}/secrets` | profile owner; workspace members holding `plugin:lyndrix.plugin.ai_assistant:secrets:provide` | metadata only |
| `PUT /profiles/{id}/secrets/{name}`, `PUT /workspaces/{id}/secrets/{name}` | human web session (who-may-fulfil rule) | set or replace (flow B) |
| `PATCH …/secrets/{name}` | human web session (who-may-fulfil rule) | change `allowed_uses` / `disclose_to_agent` / `expires_utc` |
| `DELETE …/secrets/{name}` | human web session (who-may-fulfil rule) | destroying delete |

Notification: the plugin declares a notification endpoint `secret_request` (severity `warning`) and uses
`ctx.notify` (exists in `context.py`); push is an optional binding of that endpoint.

## 4. Agent identity

Decided in [ADR-0005](adr/0005-agent-identity.md); mechanics in
[security-model.md §2](security-model.md#2-principal-model).

### 4.1 One service account per profile

* Every assistant profile is one core service account of kind `agent` with the username `agent-<profile-id>`
  (no colon; `agent:<profile-id>` is its notation in audit rows and grant actor ids). A new sub-profile is a new
  account; nothing else is needed to give it an identity. From release B human usernames may not contain `:`
  and may not start with `agent-`; existing accounts are checked at the migration.
* Kinds of profiles (generic): a house profile (voice/guest, few read tools, short turns, flagged `ai_profiles.house_level`),
  personal profiles (one per person, own memory, own secrets), an engineering profile (workspace tools, sandboxed
  execution), a document-management profile (one connector).
* Ownership: each account has a human owner (the person for a personal profile, an admin for house and
  engineering profiles) and an owning plugin (the AI-Assistant plugin). Release B stores them as `users.kind`
  (`human` · `agent`), `users.owner` (username of the human owner) and `users.owning_plugin`.

An account of kind `agent` cannot: log in, use HTTP Basic or OIDC/LDAP, have a password, mint keys, enroll
devices, fulfil secret requests, answer approvals, or carry the `superadmin` flag. Admins cannot mint keys or set
passwords for it through the users API; they can disable it (`users.disabled_at`, the same account state as for
humans).

### 4.2 Core API needed

| API | Release | Use in the plugin |
|---|---|---|
| `users.disabled_at`, disable/enable API; `user_api_keys.expires_at` checked in `verify()` | A1 (a core release of its own; must be released before I3a) | account state for humans and agents; expiring keys |
| `ctx.service_accounts.ensure(name, roles, owner)` | B | create/update profile accounts on profile create/edit |
| `ctx.service_accounts.act_as(agent, on_behalf_of, scopes)` | B | per HTTP request of a tool call, in the control plane: an in-process act-as handle, single use per request, accepted only from the in-process client (no token row) |
| `ctx.service_accounts.issue_key(account, scopes, ttl)` | B | expiring **endpoint key** (reserved kind `endpoint`, an allow-list of one or two exact route prefixes of the issuing plugin, never a plugin-wide prefix, refused on every other path) for an out-of-process client mapped to one profile (e.g. an OpenAI-compatible client, the voice server, a new MCP client) |
| `ctx.service_accounts.revoke_keys`, `disable`, `enable`, `delete` | B | lifecycle |
| `ctx.secrets.read/write/list/delete` (CAS, destroying delete, confined to `plugins/<own id>/**`) | B | the agent and workspace subtrees |
| `ApiIdentity.on_behalf_of`, `.via_agent`, `.subject`, `.is_session`, `.issued_at` | A1 (`is_session`, `issued_at`), B (the rest) | route checks (fulfilment requires `is_session`) |

Agent-account creation is refused until every live instance reports a core version ≥ B (cluster version gate,
[security-model.md §5](security-model.md#5-fail-closed-rules)).

### 4.3 Vault subtree and rights

* Per agent: `plugins/lyndrix.plugin.ai_assistant/agents/<agent-id>/secrets/<name>` (KV v2 under the `lyndrix`
  mount); workspace-scoped secrets under `…/workspaces/<workspace-id>/secrets/<name>` (part 2), plus metadata
  (`allowed_uses`, `disclose_to_agent`, provided_by, scope, `expires_utc`, created, last used). Model credentials
  per profile (D-11) live there too and are used only by the egress proxy.
* Rights: **roles on the account ∩ act-as scopes ∩ the acting user** (`on_behalf_of`); for `on_behalf_of =
  none` (only on `house_level` profiles), roles ∩ scopes and approvals for risk ≥ `write`. Tool groups of part 2
  map to roles on the account.

### 4.4 Lifecycle

| Step | Effect |
|---|---|
| Create profile | `ensure` account, assign roles, create subtree, optional model key via flow B |
| Disable | `disable`: keys and act-as handles refused at once; schedules stop; gateway bindings stop answering; running runs fail at their next tool call |
| Re-enable | `enable`; nothing is restored automatically except schedules the owner resumes |
| Delete | destroy the Vault subtree (all versions) → delete memory/skills owned only by the profile → `delete` account; audit rows stay |

### 4.5 The plugin's own sessions in I3a

Today every session acts through the shared bot account `ai-assistant` whose unscoped key is placed into the
runner (`LYNDRIX_API_KEY`). In I3a (core release B; runs still on the existing runner):

1. A default profile account is created with `ensure`; the plugin's chat sessions run as `agent:<default
   profile>` on behalf of the logged-in user.
2. The agent reaches Lyndrix only through the broker. Until I4 the broker runs today's catalog `Tool` classes as
   code, with permissions from the mapping table reviewed in I3a; write tools run only with `dry_run: true`
   until I3b ([assistant-platform.md §5.1](assistant-platform.md#51-the-only-path)). The control plane calls
   `act_as` per HTTP request of a tool call, and every tool call is audited with actor and `on_behalf_of`. `LYNDRIX_API_URL`/`LYNDRIX_API_KEY` are removed from the runner environment and from the
   agent instructions (`app/logic/instructions.py`).
3. "Vault spaces" (plaintext to the agent) are removed.
4. The `identity.username` consumers in the plugins that get tools (orchestrator, monitoring, ITSM, entity
   registry, ai-assistant) are audited: a delegated call shows the agent account as `username`; routes that act
   for the human read `identity.subject` and say so in their descriptor (`subject: "on_behalf_of"`).
5. The bot account is disabled and its keys revoked; it is deleted after I8. Rollback of I3a: re-enable the bot
   account and re-issue its key; the previous plugin version restores the key variable.

Exit of I3a: no Lyndrix credential in the runner; every tool call audited with actor and `on_behalf_of`; the
`username` consumer audit done.

Direct imports of core internals at the plugin's `origin/main`, and what replaces them:

| Location (plugin `origin/main`) | Internal import | Replacement |
|---|---|---|
| `app/logic/access.py` `ensure_assistant_user` | `core.components.auth.logic.hashing`, `.models.User`, `core.components.database.logic.db_service` | `ctx.service_accounts.ensure` |
| `app/logic/access.py` `issue_api_key`, `assistant_key_valid`, `revoke_assistant_keys` | `core.components.auth.logic.api_key_service` | `ctx.service_accounts.act_as` / `revoke_keys`; validity checks become unnecessary |
| `app/logic/access.py` `read_vault_space` | `core.components.vault.logic.kv_helper.read_secret_dict` | removed with the vault spaces |
| `app/logic/service.py` `store_oauth_token` | `kv_helper.read_secret_dict`, `write_secret_dict` and `ctx._get_settings_vault_path()` | `ctx.secrets` (or the settings API); the model credential moves to the egress proxy in I3c |

## 5. Integration of the external agent

Decision record: [ADR-0009](adr/0009-hermes-integration.md), status **proposed – owner decision after H0**
(D-7). H0 runs at the start of the program, in parallel with G0 (D-25).

### 5.1 Requirement and upstream facts

The requirement: integrate the external agent **natively** into the plugin, **not through an API**, replace its
container **completely**, and invent nothing parallel.

| Topic | Fact (public upstream repository and docs) |
|---|---|
| License | MIT; one addendum: forks must not reuse the upstream Google OAuth client id. No CLA found. |
| Packaging | an application, not a library: no supported wheel/sdist for `requirements.txt` installs; internal paths are not API; installation by clone and its own environment |
| Embedding surface | `AIAgent` with injectable persistence, memory manager and callbacks; stable extension surface = its plugin API |
| Runtime | synchronous loop; process-global tool registry; core dependencies exact-pinned and marked for Python 3.14 (Lyndrix: 3.11, vendored plugin dependencies) |
| State | per-profile home: settings file, secrets file, persona file, SQLite session DB (only SQLite implemented), two small memory files, skill files, schedule file; one writer per home |
| Memory service | separate project (Honcho, AGPL-3.0: API, worker, PostgreSQL/pgvector, embeddings); run unmodified as a service |
| Model providers | several providers supported upstream; the plugin's runtime supports one (provider abstraction "later", D-23) |
| Cadence | daily canaries, frequent release candidates, stable 1.0.x in December 2026 |

Why it is an application: upstream itself declares no library contract, pins its own dependency set and keeps
its state in files of a home directory; embedding it means owning a fork of those internals.

### 5.2 Options

**A – embed as a library: rejected.** Dependency and Python collision with core, non-API internals, a
process-global registry, a synchronous loop, and agents with shell tools inside the process that holds the
core's DB and Vault access ([security-model.md §1](security-model.md#1-trust-model), statement 2).

**C-scoped – recommended lean.** Extend the plugin's existing runtime (Claude Agent SDK loop, sessions,
approvals) with the building blocks the external agent's profiles actually use. Costed against the features in
use, not upstream's feature list:

| Building block | Exists today | Delivered by |
|---|---|---|
| Agent loop, sessions, streaming | yes (runner, `ai_sessions`/`ai_messages`, SSE) | I3b (control plane `any`, run queue, DB streaming), I3c (per-run containers, transcript store `ai_run_transcripts`) |
| Approvals with persistence and binding | in-memory in the bridge | I3b (kinds `tool` and `builtin`) |
| Tool access through the broker | hard-coded catalog | I3a (broker on today's catalog), I4 (registry, MCP-compatible) |
| External tools (home automation, task tracker, code hosting) | used by the external agent through its own tools | I4b (external tool connector, D-21; [assistant-platform.md §5.9](assistant-platform.md)) |
| Profiles as identities, persona/system prompts per profile | no | I8 (identity), I9 (profile settings, persona) |
| OpenAI-compatible endpoint for voice and home automation | no | I11 (endpoint, `chat/completions` only); voice session broker I6 ([ADR-0010](adr/0010-voice-home.md)) |
| Memory (per user, family separate), import of the two memory files | no | I11 |
| External memory service as a tool-backed service | no | I11 (tool), isolation per domain before personal use |
| Skills (versioned, reviewed, read-only for agents) | no | I11 |
| Schedules under a lease, one owner each, running on behalf of the owner | no | I11 |
| Conversational gateway adapter (chat bot under a lease, inbound contract) | no | I11; a second messenger gateway is dropped at cut-over unless H0 shows use (D-22) |
| Engineering shell in a sandboxed workload | runner container | I3c (per-run containers), I10 (workspaces); dev host, Coder, Kubernetes sandboxes later (D-20) |
| Profiles on another provider's models | upstream only | moved to supported models or retired (D-23) |
| Delegation to sub-agents | no | only if H0 shows use; otherwise not rebuilt |

This is the only option that satisfies "native, not through an API, container replaced, nothing parallel".

**B – managed upstream worker: only as a time-boxed bridge**, if the H0 inventory crosses the thresholds of the
ADR-0009 criteria table. Consequences: a second permanent runtime and session store, policy enforced twice, and
upstream built-in tools (terminal, file, browser, delegation, cron) bypass the Lyndrix broker. Constraints:

* image built from a pinned digest with pinned plugins; no runtime plugin or skill installs; toolset allow-lists;
* shell tools only in sandboxed engineering workloads; **no gateway on shell-capable profiles**, because under B
  the messenger gateway tokens are disclosed to the worker (a bot gateway authenticates inside its own protocol,
  not through an HTTP header the egress proxy could add);
* per-domain memory isolation;
* model and HTTP-header credentials only through the egress proxy;
* on the Docker backend the core **does** hold workload-create rights on the runner host (it holds the
  container-engine socket, [security-model.md §1](security-model.md#1-trust-model)); a separate minimal
  provisioning controller applies only to a later Kubernetes backend ([ADR-0008](adr/0008-execution-backend.md));
* a written exit date.

### 5.3 Decision criteria

The criteria, with numeric thresholds, are **one table in [ADR-0009](adr/0009-hermes-integration.md)**
("Decision criteria"). It includes the rows "external tools in use", "model/provider" and "effort". This document
does not repeat it; the H0 inventory (section 5.4) collects exactly the evidence that table asks for.

### 5.4 H0 inventory

Read-only. Starts at the beginning of the program, in parallel with G0; it depends only on the owner's order
(D-16 for the method, D-25 for the timing). Collected per profile: connected gateways, tools actually called
(names and counts, no arguments) including external tools (home automation, task tracker, code hosting),
schedules (count, creator, target channel), skills (count; which were loaded), memory backend use (on/off,
size), model and provider, voice latency (p50/p95 per turn), and whether the external agent performs real
plugin upgrades through the MCP endpoint (owner decision D-29).

Constraint: **the container, its configuration and its deployment repository stay unchanged until cut-over.**
The inventory starts only after the owner gives an explicit order on *how* the agent's use may be read, choosing
among:

| Method | Reads the agent's data? | Notes |
|---|---|---|
| The owner runs the upstream's own export/status commands and hands over a redacted result | no (owner action, default of D-16) | credential values never leave the owner's hands; only names are recorded |
| Analysis of an encrypted snapshot of the data volume, restored in a scratch environment without egress, gateways and schedules disabled by configuration before start | **yes – reads the agent's data, owner-only** | the only method that needs a snapshot; snapshot rules of section 6.3 apply |
| Client-side observation: voice pipeline timings, tool-gateway logs of calls arriving from the agent | no | gives latency and tool usage without touching the agent |

Output: one table per profile (no secrets, no conversation content), attached to ADR-0009 as evidence. The
owner decides D-7 from it; the result scopes I11 and H1.

## 6. Migration and cut-over

### 6.1 Content map

| Data | Today (external agent) | Target (C-scoped) | Target (B bridge) | Method |
|---|---|---|---|---|
| Profiles, persona prompts | per-profile settings and persona files | `ai_profiles` + service accounts | rendered worker configuration | recreate as policy; compare in shadow |
| Credentials | per-profile secrets files | Vault agent subtrees via flow B | same; model and header credentials via the egress proxy; gateway tokens disclosed to the worker | owner enters via flow B; rotation per D-8 |
| Memory files | two files per profile | plugin memory (per user) | worker home | export, review with the owner, import |
| Long-term memory | external memory service | unchanged service behind a tool, per-domain workspace | unchanged service | no move; isolation fixed first |
| Skills | skill files per profile | plugin skills (versioned, reviewed) | worker read-only directory | convert, review, import |
| Sessions | SQLite per profile | read-only history import (optional) | worker home | export, import as archive |
| Schedules | schedule file per profile | `ai_schedules` under a lease, each with an owner | worker scheduler | recreate; an owner is set before enabling; one side at a time |
| External tools | the external agent's own tool integrations | external tool connector (I4b), credentials in the connector or via `allowed_uses` | worker tools | reconfigure per tool; risk floor `write` until an operator classifies it `read` |
| Gateways | bot tokens, channel settings | plugin gateway adapter (one consumer per token); second messenger gateway only if H0 shows use (D-22) | worker adapter | per-channel switch |
| Voice endpoint | upstream OpenAI-compatible server | plugin endpoint (`chat/completions`) | plugin endpoint in front of the worker (allow-listed paths only) | URL switch at the client |

### 6.2 Steps H0–H6

| Step | Content | Entry | Exit criterion | Rollback |
|---|---|---|---|---|
| H0 Inventory | section 5.4, by the method the owner picked; a snapshot exists only for the data-volume method | owner order (D-16, D-25); parallel to G0 | inventory table complete; owner decides D-7; a snapshot, if any, is deleted unless the owner extends it | nothing changed |
| H1 Shadow profile | one profile recreated on the plugin (C-scoped) or as a bridge worker (B) with copied, reviewed data; no gateways, no schedules | D-7; for C-scoped: the I11 blocks the profile uses and I4b if it uses external tools | shadow answers a fixed test set equivalent to the live profile | delete the shadow |
| H2 Secrets and identity | credentials for the shadow entered via flow B into its subtree; audit views | H1 | no plain secret file needed by the shadow | destroy the shadow's subtree |
| H3 Shadow traffic | one test voice client on the plugin endpoint; answers compared with the live path | H2 | agreed quality and latency (ADR-0009 criteria) | point the client back |
| H4 Per-channel switch | chat bot first, voice last: disconnect on the old side, connect on the plugin; move that channel's schedules | owner sign-off; D-8, D-9 | each switch reversible within minutes | reconnect the old side, re-enable its schedules, switch the URL back |
| H5 Soak | two weeks; old side kept stopped-but-restorable | H4 | no open regressions; existing MCP clients moved to new endpoint keys of agent accounts | restart the old side from its unchanged data |
| H6 Decommission | stop and remove the old container and helpers, remove its deployment definition (owner-approved change in the infrastructure repository), delete plain credential files and any snapshot the owner extended; end the frozen MCP contract for existing clients (their keys expire at the planned H6 date; an extension is an audited admin action, D-29) | owner sign-off | old definition removed | none after H6 (by design) |

### 6.3 Safety rules

* **Snapshot**: taken only if the owner picks the data-volume method of section 5.4; encrypted to the owner's key
  only; deleted at the end of H0 unless the owner extends it (then deleted at H6 at the latest).
* **Scratch restore**: no egress; gateways and schedules disabled by configuration **before** start.
* **One consumer per bot token**: a token is connected on exactly one side at any time; the plugin holds it
  under a cluster lease.
* **One owner per schedule**: a schedule is enabled on exactly one side, and on the plugin it runs on behalf of
  its owner.
* **Never two processes on one home directory.**
* **Voice endpoint**: path allow-list (`chat/completions` only); approval, steer and stop are never exposed;
  per-client credentials (expiring, path-fenced endpoint keys, ADR-0005) mapped to one `house_level` profile,
  rate- and cost-limited.
* **Credential rotation at cut-over is an owner decision (D-8)**: credentials taken from plain files are treated
  as exposed and are rotated by their owner, ordered per channel. The agents' standing rule is "never rotate"; no
  agent rotates anything without that order.

### 6.4 Data migration rules

Memory and skills are imported only after the owner reviewed them (they can carry earlier prompt injections);
imported memory is assigned per user, family memory separately; device-derived facts are not imported; session
archives are read-only and follow transcript retention.

## 7. Review findings → where addressed

Review 1:

| Finding | Where |
|---|---|
| C5 worker blast radius | 5.2 (B constraints, workload-create rights stated); ADR-0009 |
| H7 popup phishing, fulfilment mechanism | 3.1 hardening table |
| H8 no short-lived keys, root secret | 4; ADR-0005; security-model §2 |
| H11 snapshot, endpoint proxy, rotation | 5.4, 6.3 |
| sec-M6 upstream supply chain | 5.2 (B constraints) |
| sec-M7 flow C | 3.3 |
| A-B2 recommendation reinterprets the requirement | 5.2, 5.3; ADR-0009 (deferred, C-scoped lean) |
| A-M10 key model, root secret | 4.2; ADR-0005 |
| A-M12 gateway migration | 5.2 table (gateway adapter in I11), 6.1, 6.3 (one consumer per token); details in assistant-platform.md (gateways) |
| W7, W8 | 5.2 (B consequences), 3.1 (body handling) |

Review 2: every finding is mapped in [security-model.md, Appendix B](security-model.md#appendix-b-review-2-finding-map).
Review 3: every finding is mapped in [security-model.md, Appendix C](security-model.md#appendix-c-review-3-finding-map).

## 8. Increments for this part

Integrated plan and gates: [index.md §4](index.md#4-integrated-plan).

| Increment | Scope | Entry gate | Exit criteria | Tests |
|---|---|---|---|---|
| H0 | inventory per 5.4 | owner order on the method (D-16) and the timing (D-25); parallel to G0 | inventory complete; D-7 decided | — |
| I3a (identity side) | default profile account, `act_as` per HTTP request of a tool call, bot key and vault spaces removed, `username` consumer audit | ADR-0004…0008 accepted in their revision 2.2 form (not G0); core release A1 released; ships core release B | no Lyndrix credential in the runner; every tool call audited with actor and `on_behalf_of`; consumer audit done | I3a rows of [security-model.md §11](security-model.md#11-security-test-set) |
| I5 (delivery side) | flows A and B, scopes `agent`/`workspace`, request records with origin, popup in web and app, `ctx.notify` endpoint, metadata views | I3a (release B: `ctx.secrets`, `is_session`), I4; HTTP Basic disabled (D-10) or excluded from the routes | a request fulfilled from the app ends in Vault; agent sees only the reference | I5 rows of [security-model.md §11](security-model.md#11-security-test-set) (own-password limits, scope owner rule, methods/paths, 422 echo, wrong identity kinds); cluster race fulfil vs expiry |
| I8 | all profiles as service accounts, sub-profile creation, subtrees, per-profile model key, lifecycle UI, audit views | I3a, I5 | one non-default profile runs end to end as `agent:` with act-as handles; disable stops it immediately | act-as matrix; I8 rows of §11; delete destroys all versions |
| H1–H3 | shadow profile, secrets, shadow voice traffic | D-7; for C-scoped: the I11 blocks the profile uses (including the endpoint) and I4b when external tools are in use | test set and latency criteria met | replay set; no-egress scratch check |
| H4–H6 | per-channel switch, soak, decommission | owner sign-off per step; D-8 per channel; D-9 for the chat bot | old container removed | rollback drill per channel before the switch |

Every increment: own branch and PR per repo, tests, CI green, CodeQL before the PR, independent review,
release per Lyndrix rules, one merge = one deploy and a check; core changes to production only after sign-off.

## 9. Open decisions for the owner

| Id | Decision | Default used until decided |
|---|---|---|
| D-7 | Managed upstream worker (B) vs scoped rebuild on the plugin runtime (C-scoped) | decide after H0 with the ADR-0009 criteria; lean C-scoped; B only time-boxed |
| D-8 | Rotate every migrated credential at cut-over | yes, ordered per channel by the owner |
| D-9 | Chat bot: one token shared by notifier and assistant, or two bot applications | two bot applications: the notifier keeps its own, the assistant gets the conversational one; one consumer per token |
| D-10 | Disable HTTP Basic on the API | yes before I5; until then excluded from enrollment, fulfilment and approval routes |
| D-11 | Model credentials: API key per profile with cap vs subscription login | API key per profile + monthly cap (recommendation); does not gate I3 – the proxy substitutes either kind; a failed pass-through check for the subscription kind in I3c makes API keys mandatory |
| D-12 | Owners for the push server, the memory service, the agent runtime and egress proxy, the encrypted backups, the per-device voice instances | one named owner each; push server before the I1 production rollout; voice instances before I6; runtime, proxy and backups before the I3c rollout; the others before the increment that needs them |
| D-14 | Transcripts/memory/skills in the Lyndrix DB | memory, skills, schedules, transcripts: DB |
| D-16 | How H0 may read the external agent's actual use (section 5.4) | the owner runs the upstream export and status commands and hands over a redacted result |
| D-21 | External tools through an external tool connector (I4b) | yes |
| D-22 | Second messenger gateway at cut-over | dropped unless H0 shows use |
| D-23 | Profiles on another provider's models | moved to supported models; provider abstraction later |
| D-25 | Run the read-only inventory H0 now, parallel to G0 | yes |
| D-26 | Agent-to-agent secret hand-over (flow C) | later |
| D-29 | Existing MCP clients until the cut-over: plugin upgrade preview-only; key end date = planned cut-over (H6) date, extension only as an audited admin action | yes, unless H0 shows real use |
