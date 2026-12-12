# Assistant Platform, part 3: secret delivery, agent identity, the external agent, cut-over

> **Status: Revision 3 — owner decisions of the first decision round applied; under review. Not implemented.**
> Revision 3 applies the owner's answers (owner decisions D-n, [index.md §7](index.md#7-decisions-for-the-owner)) and
> the result of the inventory H0.
> Written 2026-12-12 against lyndrix-core `origin/main` `f2d9d01` (API 1.15) and the AI-Assistant plugin
> `origin/main` `574a52e` (0.5.1). Parts: [device-bridge.md](device-bridge.md) (part 1),
> [assistant-platform.md](assistant-platform.md) (part 2), this document (part 3). Cross-cutting rules:
> [security-model.md](security-model.md). Phase plan, verification and operations: [index.md](index.md).
> Decisions: [ADR-0004](adr/0004-principal-model.md), [ADR-0005](adr/0005-agent-identity.md),
> [ADR-0009](adr/0009-hermes-integration.md).

## 1. Scope and principles

This part covers how secrets get **into** the store (flows A and B, shares as flow C, intake grants for the move),
the identity of every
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
   repository are not changed by this program, and nothing changes for it or its tool clients until the owner
   accepts the proof of concept (owner decision D-29). Its use was read only in the H0 inventory, on the owner's
   explicit order (section 5.4).

## 2. Requirement traceability (assignment part 3)

| Requirement | Section | Increment |
|---|---|---|
| Base = existing AI-Assistant plugin, nothing parallel | 1, 5 | I3a onward |
| Everything via backend API + React; API usable by agents | 1, 3.4, 4.3 | I3a, I4 |
| Agent asks for a secret → popup for the authorized user → value straight into Vault, never into chat/context | 3.1 | I5 |
| Alternatively a key-value field in the plugin/profile configuration | 3.2 | I5 |
| Agent-to-agent handover only as reference / short-lived grant with audit; plaintext only in the tool call | 3.3 (shares, D-26), part 2 §6.1–6.2 | I5 (same owner), I8 (other users, requests) |
| Profile per user = agent identity; own rights; own Vault path; new sub-profile = new account | 4 | I3a (default profile), I8 |
| Integrate the external agent natively, not via API; container fully replaced | 5 | H0 (done) → D-7 (decided), D-7b → I9–I11, I4b, I10b → PoC → H1–H6 |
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

### 3.3 Flow C: shares between profiles and users (owner decision D-26)

Flow C is the **share model** of part 2 ([assistant-platform.md §6.1](assistant-platform.md#61-shares) and
[§6.2](assistant-platform.md#62-resolution-at-call-time-and-share-requests)): a share is a reference grant to another
profile, never a copy. The secret's human owner sets `share_policy` (`none` default, `own_profiles` from I5,
`on_request` from I8) and creates shares with a subset of the secret's `allowed_uses`; an agent can only ask, with
`assistant_secret_share_request`, and only the secret's owner approves. A shared secret is usable only in runs on
behalf of the grantee profile's owner; a share cannot be shared on, never permits disclosure into a run, and is
revoked at once by the owner or an admin (revoke wins, cascade on delete). The constraints recorded in revision 2.2
for flow C (unguessable references, cascade, no grants of grants, set only by the human provider, no env/file
injection) all hold for shares; the use counter `uses_left` is not needed, because a share is revocable and
optionally expiring instead. The residual of cross-user shares is stated in
[security-model.md §1.1](security-model.md#11-residual-risks-accepted-by-owner-decisions).

### 3.3a Intake grant for the move (owner decision D-8)

Credentials of the external agent move into the vault through a one-time **intake grant**
([assistant-platform.md §6.4](assistant-platform.md#64-intake-grant-moving-credentials-without-rotation)): the owner
names the target profile and the expected reference names with their uses; the plugin issues an endpoint key fenced
to the intake route with scope `plugin:lyndrix.plugin.ai_assistant:secrets:intake`; the migrating side posts each
expected name once; the answer never echoes a value. The values never pass through a chat, a model context, a run
container or the bus. **No rotation** unless the owner orders it (D-8); the residual (old plaintext copies stay
valid until H6) is stated in [security-model.md §1.1](security-model.md#11-residual-risks-accepted-by-owner-decisions).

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

* Every assistant profile and every **sub-profile** is one core service account of kind `agent` with the username
  `agent-<profile-id>` (no colon; `agent:<profile-id>` is its notation in audit rows and grant actor ids). A
  sub-profile (`ai_profiles.parent_profile_id`, `kind` = `standard` or `voice`) is a new account with its own rights;
  it inherits neither rights nor secrets from its parent and uses the parent's secrets only through shares
  (section 3.3). The voice sub-profile of a user is created at the user's first phone voice turn (owner decision
  D-28). From release B human usernames may not contain `:`
  and may not start with `agent-`; existing accounts are checked at the migration.
* Kinds of profiles (generic): a house profile (voice/guest, few read tools, short turns, flagged `ai_profiles.house_level`),
  personal profiles (one per person, own memory, own secrets), an engineering profile (workspace tools, sandboxed
  execution), a document-management profile (one connector).
* Ownership: each account has a human owner (the person for a personal profile, an admin for house and
  engineering profiles) and an owning plugin (the AI-Assistant plugin). Release B stores them as `users.kind`
  (`human` · `agent` · `device`), `users.owner` (username of the human owner; set for every non-human account) and
  `users.owning_plugin`.
* **Device accounts** (owner decision D-18): a shared device (wall tablet, kiosk) is enrolled for an account of
  kind `device` owned by a human; the house profile runs from it with `via_device` = that account from H4. Phones
  never get a device account: they run as the signed-in user (D-28).
* **Owner routing**: a notification addressed to an `agent` or `device` account is delivered to its owner by the
  core's notification router (release B), audited as a routing decision.
* **Approvers** (owner decision D-27): the run's human principal plus the humans listed for the profile in
  `ai_profile_approvers` (default: the profile's owner); agent and device accounts never approve; decisions only in
  Lyndrix (web UI or app).
* **Identity details** (owner decision D-18): display name, avatar and description of a profile are edited in the
  identity editor (UI in I9, API in I8); they change presentation, never rights.

An account of kind `agent` or `device` cannot: log in, use HTTP Basic or OIDC/LDAP, have a password, mint keys, enroll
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
| Create profile or sub-profile | `ensure` account, assign roles, create subtree, model access via flow B or a share (D-11) |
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

Decision record: [ADR-0009](adr/0009-hermes-integration.md). The target is decided: the external agent moves
completely into the plugin and stays the brain there, also for voice (owner decision D-7); an API bridge is not an
end state. The inventory H0 has run (D-16, D-25). The recommended way there is section 5.5, status **proposed —
supervisor recommendation, owner confirmation D-7b**.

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
| Memory service | a separate memory service project (AGPL-3.0: API, worker, PostgreSQL/pgvector, embeddings); run unmodified as a service |
| Model providers | several providers supported upstream; the plugin supports the supported model family first, behind a `ModelProvider` interface (D-23) |
| Cadence | daily canaries, frequent release candidates, stable 1.0.x in December 2026 |

Why it is an application: upstream itself declares no library contract, pins its own dependency set and keeps
its state in files of a home directory; embedding it means owning a fork of those internals.

### 5.2 Options

**A – embed as a library: rejected.** Dependency and Python collision with core, non-API internals, a
process-global registry, a synchronous loop, and agents with shell tools inside the process that holds the
core's DB and Vault access ([security-model.md §1](security-model.md#1-trust-model), statement 2).

**C-scoped – rebuild on the plugin runtime, staged by profile class (recommended, section 5.5).** Extend the
plugin's existing runtime (agent loop, sessions, approvals) with the building blocks the external agent's profiles
actually use, as the inventory showed them:

| Building block | Needed by | Delivered by |
|---|---|---|
| Agent loop, sessions, streaming | all | I3b (control plane `any`, run queue, DB streaming), I3c (per-run containers, transcript store `ai_run_transcripts`) |
| Direct runtime for fast voice turns, voice sub-profiles | voice profiles | I6 ([ADR-0013](adr/0013-voice-on-the-phone.md)) |
| Approvals with persistence and binding | all | I3b; device-confirmed in I6b |
| Tool access through the broker, registry | all | I3a (today's catalog), I4 (registry, MCP-compatible) |
| External tools (home automation and similar) | voice and operator profiles | I4b (connector catalog and per-profile MCP servers, D-21) |
| Profiles as identities, persona per profile, sub-profiles | all | I8 (identity), I9 (identity editor) |
| OpenAI-compatible endpoint (`chat/completions` only) for house clients and API consumers | voice house profile, API consumers | I11 (brain endpoint); per-consumer endpoint keys |
| Memory with confirmation, `MemoryProvider`, import of the memory files after review | operator profile | I11 |
| Profile-scoped skills edited by the profile's agent (versioned, pending after untrusted input) | operator profile | I11 (D-35) |
| Bounded agent-created follow-up schedules (`assistant_schedule_followup`) | operator profile | I11 |
| Conversational gateway adapter under a lease | operator profile | I11 (one chat gateway; no second messenger, D-22) |
| Engineering shell in a sandboxed workload; remote development host with brokered SSH key | operator profile | I3c, I10, I10b |
| Supervision of other agents | operator profile | I10 (workspaces and tasks, agent-to-agent messages); never a raw terminal multiplexer |

This is the only option that satisfies "native, not through an API, container replaced, nothing parallel".

**B – managed upstream worker: only as a time-boxed fallback for the operator profile**, if that profile's
building blocks miss their increments. Consequences: a second runtime and session store for that profile, policy
enforced twice, and upstream built-in tools (terminal, file, browser, delegation, cron) bypass the Lyndrix broker.
Constraints:

* image built from a pinned digest with pinned plugins; no runtime plugin or skill installs; toolset allow-lists;
* shell tools only in sandboxed engineering workloads; **no gateway on shell-capable profiles**, because under B
  the messenger gateway tokens are disclosed to the worker (a bot gateway authenticates inside its own protocol,
  not through an HTTP header the egress proxy could add);
* per-domain memory isolation;
* model and HTTP-header credentials only through the egress proxy;
* on the container-host backend the core **does** hold workload-create rights on the runner host (it holds the
  container-engine socket, [security-model.md §1](security-model.md#1-trust-model)); a separate minimal
  provisioning controller applies only to a later Kubernetes backend ([ADR-0008](adr/0008-execution-backend.md));
* a written exit date.

### 5.3 Decision criteria

The criteria, with numeric thresholds, are **one table in [ADR-0009](adr/0009-hermes-integration.md)**
("Decision criteria"), together with its evaluation against the inventory. It includes the rows "external tools in
use", "model/provider" and "effort". This document does not repeat it.

### 5.4 H0 inventory

**Done.** The inventory ran read-only on the owner's order (D-16, D-25); the external agent's container,
configuration and deployment repository were not changed. Collected per profile: connected gateways, tools actually
called (names and counts, no arguments), schedules, skills, memory use, model and provider, voice latency, and how
plugin upgrades were performed (D-29). The result tables (no secrets, no conversation content) are evidence for
ADR-0009 and are not part of this public design.

What it showed, in neutral form:

* every profile in regular use already runs on the supported model family;
* the voice profiles use registry-style tools only: no skills, no memory, no schedules;
* upstream-only built-in tools are a marginal share of tool calls; the bulk of tool calls is a plain shell, in the
  chat operator profile;
* one chat gateway carries traffic; the second messenger is unused;
* the chat operator profile uses agent-created follow-up schedules, skills it edits itself, its memory files and
  supervision of other agents through a terminal multiplexer;
* the external agent performs real plugin upgrades through the REST API (not through the MCP tool);
* some per-person profiles on another provider are dormant, and some components carry no traffic;
* a voice latency baseline was measured; it is the reference of the latency gate in H3.

### 5.5 Recommended option

**C-scoped, staged by profile class** ([ADR-0009](adr/0009-hermes-integration.md), owner confirmation D-7b):

1. **Voice house profile and API consumers.** The house profile moves to the brain endpoint (`chat/completions`
   only). Every API consumer gets its own endpoint key and rate limit; callers that use other API shapes (async runs,
   responses-style) move to the plugin run API or to `chat/completions`, per caller.
2. **Elevated voice profile**, rebuilt as a per-user voice sub-profile (D-28). No shell on any voice profile.
3. **Chat operator profile last**, after its prerequisites (section 6.5).

The managed upstream worker (option B) is only a **time-boxed fallback for the operator profile**, if its blocks
miss their increments.

**Facts that would change the recommendation:** unreviewed skill self-editing must continue; terminal-multiplexer
supervision must keep working through the cut-over; a second messenger becomes active; the latency gate of H3
fails.

## 6. Migration and cut-over

Nothing in this section starts before the owner accepts the proof of concept (D-29, D-32; milestone PoC in
[index.md §4](index.md#4-integrated-plan)).

### 6.1 Content map

| Data | Today (external agent) | Target (C-scoped) | Target (B fallback, operator profile only) | Method |
|---|---|---|---|---|
| Profiles, persona prompts | per-profile settings and persona files | `ai_profiles` (with sub-profiles) + service accounts | rendered worker configuration | recreate as policy; compare in shadow |
| Credentials | per-profile secrets files | vault agent subtrees, through intake grants (section 3.3a) | same; model and header credentials via the egress proxy; gateway tokens disclosed to the worker | intake grant per profile; no rotation unless the owner orders it (D-8) |
| Memory files | two files per profile | plugin memory (per user) | worker home | export, review with the owner, import |
| Long-term memory | external memory service | optional per user behind `MemoryProvider` (D-12), per-domain isolation | unchanged service | no move; isolation fixed first |
| Skills | skill files per profile | profile-scoped skills (versioned, D-35) | worker read-only directory | convert, review, import |
| Sessions | SQLite per profile | read-only history import (optional) | worker home | export, import as archive |
| Schedules | schedule file per profile | `ai_schedules` under a lease, each with an owner; agent-created ones as bounded follow-up schedules | worker scheduler | recreate; an owner is set before enabling; one side at a time |
| External tools | the external agent's own tool integrations | connector catalog or per-profile MCP servers (I4b), credentials through `allowed_uses` | worker tools | reconfigure per tool; risk floor `write` until classified `read` |
| Gateways | bot tokens, channel settings | plugin gateway adapter (one consumer per token, D-9); no second messenger (D-22) | worker adapter | per-channel switch |
| Voice endpoint and API consumers | upstream OpenAI-compatible server and other API shapes | plugin endpoint (`chat/completions`) or plugin run API; one endpoint key per consumer | plugin endpoint in front of the worker (allow-listed paths only) | URL switch at the client |
| Tool clients of the generated MCP endpoint | existing keys | one endpoint key per client before H5 | same | new key per client after PoC acceptance |

### 6.2 Steps H0–H6

| Step | Content | Entry | Exit criterion | Rollback |
|---|---|---|---|---|
| H0 Inventory | section 5.4 | owner order (D-16, D-25) | **done**: inventory complete; ADR-0009 recommendation (D-7b) | nothing changed |
| H1 Shadow profile | per profile class in the order of 6.5: one profile recreated on the plugin with copied, reviewed data; no gateways, no schedules | PoC accepted (D-29, D-32); D-7b confirmed; the I11 blocks the class uses in use; I4b if it uses external tools; for the operator profile also I10b | shadow answers a fixed test set equivalent to the live profile | delete the shadow |
| H2 Secrets and identity | credentials for the shadow moved by intake grants into its subtree; audit views | H1 | no plain secret file needed by the shadow | destroy the shadow's subtree; close the intake |
| H3 Shadow traffic | for voice: one test client on the plugin endpoint, answers and latency compared with the live path on a fixed replay set | H2 | test set met; **latency gate**: p95 not above the baseline measured in H0 by more than 0.5 s | point the client back |
| H4 Per-channel switch | per channel class, prerequisites of 6.5 met: disconnect on the old side, connect on the plugin; move that channel's schedules | owner sign-off; D-9 for the chat bot | each switch reversible within minutes | reconnect the old side, re-enable its schedules, switch the URL back |
| H5 Soak | two weeks; old side kept stopped-but-restorable | H4 | no open regressions; every tool client and API consumer on its own endpoint key of an agent account | restart the old side from its unchanged data |
| H6 Decommission | stop and remove the old container and helpers, remove its deployment definition (owner-approved change in the infrastructure repository), delete plaintext credential copies on the owner's order (D-8); retire what is not moved (D-36); existing MCP keys end at the cut-over date (an extension is an audited admin action, D-29) | owner sign-off | old definition removed | none after H6 (by design) |

### 6.3 Safety rules

* **Snapshot** (rule of H0, kept for any later inventory): taken only if the owner picks a method that reads the
  agent's data; encrypted to the owner's key only; deleted at the end of H0 unless the owner extends it (then deleted
  at H6 at the latest).
* **Scratch restore**: no egress; gateways and schedules disabled by configuration **before** start.
* **One consumer per bot token**: a token is connected on exactly one side at any time; the plugin holds it
  under a cluster lease.
* **One owner per schedule**: a schedule is enabled on exactly one side, and on the plugin it runs on behalf of
  its owner.
* **Never two processes on one home directory.**
* **Voice endpoint**: path allow-list (`chat/completions` only); approval, steer and stop are never exposed;
  per-client credentials (expiring, path-fenced endpoint keys, ADR-0005) mapped to one `house_level` profile,
  rate- and cost-limited.
* **No rotation at cut-over unless the owner orders it (D-8)**: credentials move through intake grants and stay
  valid; old plaintext copies are removed at H6 on the owner's order. The agents' standing rule is "never rotate";
  no agent rotates anything without that order. Residual: [security-model.md §1.1](security-model.md#11-residual-risks-accepted-by-owner-decisions).
* **Nothing changes before the PoC is accepted (D-29)**: no key expiry, no forced `dry_run`, no change to the
  external agent's container or access until the owner accepts the proof of concept.

### 6.4 Data migration rules

Memory and skills are imported only after the owner reviewed them (they can carry earlier prompt injections);
imported memory is assigned per user, family memory separately; device-derived facts are not imported; session
archives are read-only and follow transcript retention.

### 6.5 Order of the move and prerequisites per channel class

| Order | Channel class | Prerequisites (besides PoC accepted and D-7b) |
|---|---|---|
| 1 | Voice house profile and API consumers | brain endpoint (I11); the latency gate in H3; one endpoint key and rate limit per consumer; callers of other API shapes moved to the plugin run API or `chat/completions`; for wall tablets the ticket broker (I11) and device accounts (release B) |
| 2 | Elevated voice profile → per-user voice sub-profile | I6 (voice sub-profile, direct runtime); I6b for approvals; no shell on any voice profile; external tools through I4b |
| 3 | Chat operator profile | gateway adapter under a lease (I11); bounded agent-created schedules (`assistant_schedule_followup`, rounds and interval capped, owner = the human principal); profile-scoped skills (D-35); memory import after the owner's review; I10b engineering environment (remote development host, brokered SSH key, approvals on); supervision through workspaces and tasks (I10) and agent-to-agent messages, never a raw terminal multiplexer |
| all | every channel | each tool client of the generated MCP endpoint on its own endpoint key before H5 (one shared account is replaced); credentials moved by intake grants |

**What is not moved** (owner decision D-36, open, default: retire): dormant per-person profiles on another
provider, a helper profile used on two days, a home-automation conversation adapter without traffic, the unused
messenger and the unused board feature.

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
| A-B2 recommendation reinterprets the requirement | 5.2, 5.3, 5.5; ADR-0009 (target D-7; recommended staged C-scoped, D-7b) |
| A-M10 key model, root secret | 4.2; ADR-0005 |
| A-M12 gateway migration | 5.2 table (gateway adapter in I11), 6.1, 6.3 (one consumer per token); details in assistant-platform.md (gateways) |
| W7, W8 | 5.2 (B consequences), 3.1 (body handling) |

Review 2: every finding is mapped in [security-model.md, Appendix B](security-model.md#appendix-b-review-2-finding-map).
Review 3: every finding is mapped in [security-model.md, Appendix C](security-model.md#appendix-c-review-3-finding-map).

## 8. Increments for this part

Integrated plan and gates: [index.md §4](index.md#4-integrated-plan). Entry gates and exit criteria agree with the
step table there.

| Increment | Scope | Entry gate | Exit criteria | Tests |
|---|---|---|---|---|
| H0 | inventory per 5.4 | owner order (D-16, D-25) | **done**; ADR-0009 recommendation (D-7b) | — |
| I3a (identity side) | default profile account, `act_as` per HTTP request of a tool call, bot key and vault spaces removed, `username` consumer audit | ADR-0004…0008 accepted in their revision 2.2 form (not G0); core release A1 released; ships core release B | no Lyndrix credential in the runner; every tool call audited with actor and `on_behalf_of`; consumer audit done | I3a rows of [security-model.md §11](security-model.md#11-security-test-set) |
| I5 (delivery side) | flows A and B, scopes `agent`/`workspace`, request records with origin, popup in web and app, `ctx.notify` endpoint, metadata views; shares between profiles of the same owner (flow C, `own_profiles`); intake grants (3.3a) | I3c and I4; HTTP Basic disabled (D-10) or excluded from the routes | a request fulfilled from the app ends in Vault; agent sees only the reference; a sub-profile uses its owner's secret through a share and loses it at revoke; an intake accepts each expected name once and never echoes a value | I5 rows of [security-model.md §11](security-model.md#11-security-test-set); cluster race fulfil vs expiry |
| I8 | all profiles and sub-profiles as service accounts, sub-profile API, subtrees, per-profile model access, lifecycle UI, audit views; identity API; `ai_profile_approvers`; shares to other users' profiles and share requests (`on_request`) | I5 | one non-default profile runs end to end as `agent:` with act-as handles; disable stops it immediately; a share request is decidable only by the secret's owner | act-as matrix; I8 rows of §11; delete destroys all versions |
| I10b (operator prerequisite) | engineering environment on a remote development host, brokered SSH key, approvals on | I10; owner order | no key material in any run | I10b checks of [assistant-platform.md §8.4](assistant-platform.md#84-environments-and-coding-agents) |
| PoC milestone | I1, I9, I6, I6b, I4b in use | those increments | the owner accepts (D-32); D-29 ends | device checklist |
| H1–H3 | shadow profile per class, secrets by intake grants, shadow traffic | PoC accepted; D-7b confirmed; the I11 blocks the class uses (including the endpoint) in use; I4b when external tools are in use; I10b for the operator profile | test set met; latency gate for voice (p95 ≤ H0 baseline + 0.5 s) | replay set |
| H4–H6 | per-channel switch in the order of 6.5, soak, decommission | owner sign-off per step; prerequisites of 6.5; D-9 for the chat bot | each switch reversible within minutes; H5: every tool client on its own endpoint key; old container removed | rollback drill per channel before the switch |

Every increment: own branch and PR per repo, tests, CI green, CodeQL before the PR, independent review,
release per Lyndrix rules, one merge = one deploy and a check; core changes to production only after sign-off.

## 9. Owner decisions (this part)

The authoritative list is [index.md §7](index.md#7-decisions-for-the-owner); the rows below agree with it.

| Id | Decision | Status |
|---|---|---|
| D-7 | Target for the external agent | decided: it moves completely into the plugin and stays the brain there, also for voice; an API bridge is not an end state |
| D-7b | Which option of ADR-0009 gets there | open, default: rebuild on the plugin runtime in stages by profile class (5.5); the managed upstream worker only as a time-boxed fallback for the operator profile |
| D-8 | Moving credentials | decided: step by step through the API into the vault (intake grants, 3.3a), no rotation unless the owner orders it; old copies removed at H6 on the owner's order |
| D-9 | Bot and service tokens | decided: one token per profile; the assistant's conversational bot gets its own token, the notifier keeps its own; one consumer per token |
| D-10 | Disable HTTP Basic on the API | decided: yes; until then excluded from enrollment, fulfilment and approval routes |
| D-11 | Model credentials | decided: model access per profile as a shareable secret with caps on the profile and on the secret |
| D-12 | Who runs the operated services | decided: the owner and the operator run every service; the external memory service is optional and selectable per user |
| D-14 | Where transcripts, memory and skills live | open, see [ADR-0012](adr/0012-storage-of-transcripts-memory-skills-files.md); until decided the database |
| D-16 | How the inventory H0 may read the external agent's use | decided: read access granted for a read-only inventory; H0 has run |
| D-18 | Device accounts; agent identities | decided: shared devices get device accounts with a human owner; phones run as the signed-in user; agent-to-agent inside Lyndrix; identity details editable in the UI |
| D-21 | External tools | decided: connector catalog in a git repository, extendable by agents through proposals; MCP servers per user profile, restrictable by the admin |
| D-22 | WhatsApp gateway | decided: dropped, not planned |
| D-23 | Other model providers | decided: the supported model family first; `ModelProvider` interface now; other providers later (I12) |
| D-25 | Run the read-only inventory H0 now | decided: yes; H0 has run |
| D-26 | Credential hand-over between profiles and users | decided: shares (a reference grant, never a copy), set per secret through `share_policy` |
| D-29 | Existing MCP clients and the external agent before the cut-over | decided: nothing changes for them until the owner accepts the proof of concept; then key expiry at the cut-over date with audited extension |
| D-35 | Profile-scoped skills editable by the profile's own agent | open, default: yes, versioned, pending after untrusted input, daily edit cap |
| D-36 | What is not moved at the cut-over | open, default: retire the items listed in 6.5 |
