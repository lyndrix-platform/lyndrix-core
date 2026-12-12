# Security model: device bridge and assistant platform

> **Status: design proposal rev 2 – reviewed, not implemented.** Cross-cutting document for
> [device-bridge.md](device-bridge.md) (part 1), [assistant-platform.md](assistant-platform.md) (part 2) and
> [assistant-agents.md](assistant-agents.md) (part 3). The integrated phase plan (G0, I1…I11, H0…H6) is in
> [index.md](index.md). Written 2026-12-12 against lyndrix-core `origin/main` `f2d9d01` (API 1.15) and the
> AI-Assistant plugin `origin/main` `574a52e` (0.5.1). Section numbers are stable; the other documents link to
> them.

Normative statements use **must**. Names of new core surfaces (`ctx.service_accounts`, `ctx.secrets`,
`ctx.devices`, delegated tokens) are defined here and in [ADR-0004](adr/0004-principal-model.md) /
[ADR-0005](adr/0005-agent-identity.md); their mechanics for secrets are in
[ADR-0006](adr/0006-secret-references-and-broker.md).

## 1. Trust model

Normative:

1. **Installed plugins are trusted code.** Plugins run in the core process and can reach the DB, the Vault
   helpers and the bus. Consent, grants and audit protect users against *legitimate plugins over-asking*,
   against *other users* and against *agents*; they do not protect against a malicious plugin. Installing a
   plugin is the trust decision (admin only, pinned tags).
2. **Agent-controlled processes are untrusted**: the runner container, sandboxes, any upstream worker, and
   everything the model can instruct (shell, files, HTTP). No credential that authorizes Lyndrix API calls and no
   secret that is not flagged `disclose_to_agent` is ever placed in such a process.
3. **The policy enforcement point for agent actions is the assistant control plane** (plugin, in the core
   process), never the agent's container. Hooks inside the runner are convenience only.
4. **Devices are user-controlled; their values are claims, not evidence.** Sensor values must never be the sole
   input of an authorization or physical-security decision (presence → disarm, unlock, elevate).
5. **Push providers are untrusted transports**: they see timing and ciphertext only.
6. **Admins administer; they do not get other people's data by default**: an admin can list and revoke devices
   and disable agents, never switch on someone's grant or read another person's sensor data.
7. **Untrusted input** (attachments, web pages, repository content, gateway messages, tool results,
   plugin-provided tool descriptions) can carry prompt injection; risky actions are gated by policy regardless of
   what the text says.

Consequence of statement 1, stated so nobody relies on it: the core is **not** a boundary between plugins. Today
any plugin can import `core.components.vault.logic.kv_helper` and read any path below the `lyndrix` mount (the
AI-Assistant plugin does so in `app/logic/access.py` and `app/logic/service.py`). `ctx.secrets` confinement is
convenience and audit; the real boundaries are statements 2 and 3.

| Trust zone | Trusted for | Never trusted with |
|---|---|---|
| Browser / app WebView (remote-loaded UI) | presenting the user's own session; showing popups rendered from server records | another user's data; deciding medium/high device grants (the native layer decides) |
| App native layer (device) | device-local grants (authoritative for medium/high), local request log, Keystore-held device key | being evidence for authorization decisions (statement 4); the credential of another backend origin |
| Core process incl. plugins | policy, consent bookkeeping, audit, Vault access, minting delegated tokens | nothing is hidden from it; it is the platform (statement 1) |
| Assistant control plane (plugin, any instance) | the policy enforcement point for agent actions; holding delegated tokens for the length of one tool call | values of secrets beyond one substitution; long-lived tokens |
| Runner bridge (container on the runner host) | relaying "tool call for run X" to the control plane | any Lyndrix credential that authorizes an API call; undisclosed secrets |
| Agent container / sandbox / upstream worker | executing model-chosen actions inside its workspace volume | Lyndrix credentials, undisclosed secrets, model or git keys (the egress proxy adds them) |
| Egress proxy (outside the agent container) | adding model and git credentials; enforcing the egress allow-list and spend caps | deciding tool policy; storing request bodies |
| Push provider (self-hosted ntfy, later FCM) | delivering ciphertext and content-free wakes | plaintext content; topic secrecy is defence in depth only |
| Device (phone) | answering requests the user allowed | being the sole input of a security decision |
| External model provider | processing prompts the policy allowed to leave | secrets, raw location, other users' memory (section 4) |

## 2. Principal model

Normative, decided in [ADR-0004](adr/0004-principal-model.md).

**Principals.**

| Principal | Who | Where it can appear |
|---|---|---|
| `user:<name>` | a human Lyndrix account | HTTP (web session, API key), as `on_behalf_of` |
| `agent:<id>` | a service account of kind `agent` ([ADR-0005](adr/0005-agent-identity.md)) | HTTP with a delegated token or an expiring agent key |
| `plugin:<id>` | an in-process caller | ctx-bound facades only |
| `device:<id>` | a device key of reserved kind `device` | only on `/api/devices/self/*` ([ADR-0002](adr/0002-device-credential.md)) |

**The actor is derived by the core, never passed by the caller.**

* In-process: a ctx-bound facade (`ctx.devices`, `ctx.secrets`, `ctx.service_accounts`, …) stamps
  `plugin:<own id>`. Module-level facades for these surfaces must not exist.
* HTTP: the actor is the authenticated `ApiIdentity`. Today `ApiIdentity` (`app/core/api/security.py`) carries
  `method`, `username`, roles, `key_scopes` and `key_id` and has no acting-user concept; this design adds
  `actor`, `on_behalf_of` and `jti`.
* `ApiIdentity` must also say whether the credential is a login session and when it was issued
  (`is_session`, `issued_at`). The key store already knows `is_session` (`ResolvedApiKey.is_session` in
  `api_key_service.py`) but does not hand it to the identity. Enrollment, secret fulfilment and approvals need
  this marker (core addition in bump A, used again in bump B).

**Delegated tokens (core addition, bump B).**

| Claim | Meaning |
|---|---|
| `actor` | `agent:<id>`, the service account the token belongs to |
| `on_behalf_of` | `user:<name>` or `none` |
| `scopes[]` | non-empty list of permissions; each must be held by the agent account at mint time |
| `exp` | ≤ 15 min after issue |
| `jti` | unique id; revocable |

Mechanics: the token is an opaque random value; the core stores only its SHA-256 hash with the claims in a
`delegated_tokens` table (the API-key pattern). Nothing is signed with or derived from a root secret, and no root
secret exists. Verification is one indexed lookup, so revocation is visible on every instance at once.
Audit context (`run_id`, `workspace`, `channel`) may be stored with the token; it never influences `allows`.

**The `allows` rule.** For a delegated token, `ApiIdentity.allows(p)` is true only if

```
p ∈ scopes  AND  agent account has p  AND  (on_behalf_of = none  OR  user(on_behalf_of) has p)
```

evaluated at request time (a right removed from the user or the agent takes effect immediately). The
`superadmin` bypass never applies to a delegated token, and an account of kind `agent` must not carry the
`superadmin` flag. Routes see both identities (`identity.actor`, `identity.on_behalf_of`).

**Who can mint.** Only the plugin that owns the agent account, in process:
`ctx.service_accounts.mint_delegated(account, scopes, on_behalf_of, ttl)`. The core refuses when the account is
not owned by the calling plugin, is disabled, the scopes are empty or not held by the account, `ttl > 15 min`, or
`on_behalf_of` names a disabled account or an account of kind `agent` (no chains). The plugin decides *whether*
the user may use that profile (owner or workspace member); the core decides *what* the token can do. There is no
HTTP route that mints delegated tokens.

**`on_behalf_of = none`** (schedules, gateway messages from unmapped senders): rights are agent rights ∩ scopes,
and every tool of risk ≥ `write` needs an approval by an authenticated Lyndrix user who holds the right, bound to
the arguments ([ADR-0011](adr/0011-tool-registry.md)). An approval never changes `on_behalf_of`.

**Invariants.** Tools never receive a human credential. An agent can never exceed the human it acts for, and a
human can never exceed their own rights through an agent. From increment I3 on, the AI-Assistant plugin's own
sessions run as `agent:<profile>` on behalf of the logged-in user, and the shared bot credential in the runner is
removed in I3.

**Examples.**

1. *A child in a family workspace asks the assistant to deploy a service.* The control plane mints a token
   `{actor: agent:<family profile>, on_behalf_of: user:<child>, scopes: [orchestrator write]}`. The profile holds
   the right, the child does not, so `allows` is false and the route answers 403. The broker reports "not
   permitted for the person you act for". No approval can lift this; a parent who wants the deploy runs it in
   their own session.
2. *A schedule runs at night.* Token `on_behalf_of = none`. Read tools in agent rights ∩ scopes run. A write tool
   creates an approval request (notification to users holding the right); unanswered after 10 min it expires,
   the tool call fails closed and the schedule records `approval_expired`.
3. *A gateway message from an unmapped sender.* The channel is bound to a profile; `on_behalf_of = none`. Only
   tools in agent rights ∩ scopes are offered; write tools need an approval from an authenticated, mapped user;
   members of the channel cannot approve.
4. *An agent asks for a person's location.* The tool call goes through the broker, which mints
   `{actor: agent:<id>, on_behalf_of: user:<asker>, scopes: [device location request]}` and calls the devices HTTP
   facade. The request is served only if the device holds a local grant for `(device, location, agent:<id>)`,
   the profile is flagged `may_use_location`, and the asker is the device owner (or covered by owner decision
   D-1). In mode `ask` the phone shows a notification; every served request shows a local notification the server
   cannot suppress. The result is tagged `sensitivity: personal_location` (section 4).

## 3. Enforcement points

| Control | Enforced where (component, process) | What would bypass it and why that path is closed |
|---|---|---|
| Device consent, medium/high | app native layer on the device (authoritative grant) and core `devices` (cache, off-switch) | a server-side "on" (admin, compromised backend): has no effect, the device only serves grants switched on locally; a late answer after revoke: the answer endpoint re-checks the grant and discards it |
| Device consent, low | core `devices` request queue | another plugin claiming a different requester: the actor is stamped by `ctx.devices`, not passed |
| Device credential fencing | core `authenticate_request` | using a device key on other routes: device-kind keys are refused outside `/api/devices/self/*` |
| Enrollment | core `devices` enrollment route | Basic, scoped or non-session keys, agent accounts, stale sessions: route requires `is_session`, `issued_at` ≤ 10 min, human account, plus the native pairing code |
| Agent → Lyndrix path | assistant control plane (tool broker) | `curl` with a key from the runner environment: no Lyndrix credential exists there; the bridge credential authorizes only "tool call for run X" (equivalent to a tool call); plugins without descriptors are not callable |
| Delegated authorization | core `ApiIdentity.allows` on every plugin route | calling a route with the agent's own rights: the agent never holds a standing key in an agent process; tokens carry the intersection rule |
| Tool policy, risk floor | core tool index (path confinement, method floor) and control plane (risk, approval) | a descriptor pointing at another plugin or claiming `read` for `DELETE`: rejected by the index; plugins may only raise risk |
| Approval binding | control plane, `approval_hash` check before execution | changing arguments after approval: hash mismatch → denied; replay: single use, conditional update |
| Approver authentication | control plane approval route | gateway members or agents approving: approvers must be authenticated, mapped human users holding the right; agent accounts cannot answer approvals |
| Elevation (PIN) | PIN contract, control plane | PIN elevation is not configured end to end today and is not offered on phones in v1; without a configured PIN plugin there is no elevation |
| Secret substitution | control plane secret broker | a reference used for a foreign host or another tool argument: substitution only for a matching `allowed_uses` entry, otherwise audited refusal |
| Secret disclosure | broker + execution backend | env/file injection of a secret not flagged `disclose_to_agent`: refused; flow C grants never permit env/file use |
| Secret fulfilment | AI-Assistant plugin fulfil route | Basic, API keys, agent accounts, users outside the workspace: route requires a human web session with the grant right for that workspace |
| Model / git credentials | egress proxy outside the agent container | reading them from the sandbox: the sandbox holds a placeholder |
| Egress | egress proxy + container network | direct connections: default-deny network for agent containers, per-profile allow-list at the proxy |
| Spend caps | egress proxy (counter in the shared DB) | calling the provider directly: no model key in the container |
| Push endpoint (SSRF) | transport plugin at registration and at send | an internal URL: `https` only, host on the operator list, no redirects, no IP literals or userinfo |
| Voice ticket | voice server | replay or a PIN grant presented as ticket: own key, `aud: "voice-session"`, `typ`, single-use `jti`, `exp ≤ 60 s` |
| Memory writes | plugin memory writer | an injected "fact": writes from sessions that touched untrusted input need user confirmation; device values refused |
| Admin limits | core `devices` routes, plugin routes | admin enabling a grant: server cannot switch grants on; admin minting a key for an agent account: refused for kind `agent` |

## 4. Data classification

| Class | Examples | Stored | Logged | To the model provider | Into memory | On the bus | In backups |
|---|---|---|---|---|---|---|---|
| Secret | API keys, tokens, passwords, fulfilled secret values | Vault only, under the owning plugin's subtree | never (names and refs only) | never, unless flagged `disclose_to_agent` (then treated as disclosed) | never | never | Vault snapshots only (encrypted by Vault) |
| Personal location / sensor | coordinates, network name, activity | `device_requests.response`, sealed to the waiter's key, NULL on read, purged after the request TTL | never | coarse summary / place name only, opt-in per person (D-13) | never | never (content-free `device:answered {request_id}` only; `device:*` on the sensitive-topic list) | NULL by construction |
| Conversation content | messages, tool results, attachments | plugin DB (`ai_messages`, attachment chunks); device values only as summary or placeholder; only for profiles flagged `may_use_location` | never (ids only) | yes, within the profile's policy | only through the memory writer rules | never | yes, encrypted, per retention |
| Memory | facts, preferences, episodes | plugin DB, family and personal memory separate | never | yes, for the owning user's sessions | — | never | yes, encrypted, per retention |
| Audit metadata | the audit envelope | audit tables (section 7) | envelope fields allowed | never | never | content-free events only | yes |
| Notification content | title, body, deeplink | core notification store; push payload encrypted (RFC 8291) | not by new components; the bus currently logs `notification:routed` payloads with name-based redaction, so that topic must join the sensitive-topic list in I1 | only if a tool reads the user's own notifications | never | `notification:routed` locally, as today | yes, per notification retention |

Rules (from security finding H9 and decisions 5.5):

* Device-sourced values are tagged in tool results (`sensitivity: personal_location`, …). The broker writes only
  a coarse summary or a placeholder to the transcript; the memory writer refuses tagged values.
* Only profiles flagged `may_use_location` can call location tools; the request reason shown on the device names
  the model provider exposure.
* Memory writes from sessions that touched untrusted input (attachments, web, gateway messages from non-owners)
  need user confirmation. Skills are read-only for agents and change only through the review flow.
* Error `detail` passed to the model is scrubbed, and none is passed on 5xx.
* Bus payloads never carry values of the classes secret or personal; topics that could are on the bus's
  sensitive-topic list (today `app/core/bus.py` lists only two Vault topics and redacts by key name).

## 5. Fail-closed rules

| Condition | Behaviour |
|---|---|
| DB unreachable | device requests → `no_consent`; tool calls fail; approvals and secret fulfilment refuse (503); delegated token verification → 503, never "allow" |
| Vault unreachable | secret resolution fails, the tool call fails, the error never contains a value; fulfilment answers 503 and the submitted value is dropped, not cached |
| Tool index or descriptor fetch fails | the tool is not offered |
| Plugin without descriptors | not callable by agents |
| Approval expired, hash mismatch, decision unreadable | deny |
| PIN plugin absent or not configured | no elevation; elevated tools unavailable |
| Device offline or no push endpoint | `no_device` or `timeout`, never a "last known fix" unless the device itself marked it as cached |
| Device grant cache missing on the device | refuse |
| App `bridge_api` below `min_bridge_api` | feature hidden, component stays disabled |
| Capability index unreachable (app) | assistant role components stay disabled |
| Voice ticket key missing | voice disabled |
| Egress proxy down | model and git calls fail, runs pause |
| Spend counter unreadable | treated as cap reached; the profile stops |
| Runner lost | runs pause; chat API, approvals and secret requests keep working |
| Lease lost (gateway bot, schedules, purges) | the work stops in `lost`; no second consumer starts without the lease |
| Password check unavailable during fulfilment | refuse with retry |
| `on_behalf_of` user disabled or deleted | every token naming them fails `allows` |
| Agent account disabled | keys and delegated tokens refused, runs stop at the next tool call |
| Memory classifier or confirmation unavailable | do not write |
| Push provider unreachable | notification stays in the bell; bounded retry, no storm |

## 6. Cluster-safe state transitions

Six instances share one MariaDB. These transitions must each be **one conditional `UPDATE … WHERE <state
predicate>`** with a rowcount check, never read-modify-write:

| Transition | Predicate |
|---|---|
| device request `pending → delivered → answered → consumed` (or `denied` / `expired`) | `WHERE id=? AND state=?` |
| response read-and-wipe | `UPDATE … SET response=NULL, state='consumed' WHERE id=? AND state='answered'` |
| grant revoke (wins every race) | unconditional off; answer path re-checks `WHERE grant active` |
| approval decision (first decision wins) | `WHERE id=? AND state='pending' AND approval_hash=?` |
| approval consumption (single use) | `WHERE id=? AND state='approved' AND used=0` |
| secret request fulfil / decline / expire | `WHERE id=? AND state='pending'` |
| run claim by a runner instance | `WHERE id=? AND state='queued'` |
| pairing code consumption, voice ticket `jti` | insert-unique or `WHERE used=0` |
| delegated token revoke | `UPDATE … SET revoked=1 WHERE jti=?` |
| quota counters | count rows, or `UPDATE … SET n=n+1 WHERE key=? AND n<limit` |
| flow C `uses_left` (later) | `WHERE uses_left>0` |

Rules:

* Retry on MariaDB 1020 (snapshot isolation, "record has changed"), 1205 and 1213 with a short backoff; use READ
  COMMITTED sessions for maintenance jobs.
* **Revoke wins**: an answer, fulfilment or decision that races a revoke or disable is discarded and audited as
  such.
* **No per-instance caches** for grants, approvals, token revocation or account state. Content-free cluster events
  may wake waiters; the DB row is the truth.
* **FK-ordered deletes**: children (`device_grants`, `device_requests`, endpoints, tokens) before the parent row;
  `s.add(parent); s.flush()` before children on insert.
* **Batch purges** under `DB_STATEMENT_TIMEOUT_SECONDS`, committed per batch.
* **Leader jobs under a lease** (`ctx.on_lease`, fencing token): response purge, retention purges, audit chain
  verification, approval and request expiry, bot connections, schedules.
* Bootstrap DDL under `db_instance.advisory_lock("lyndrix_bootstrap")`.

## 7. Audit

**One envelope** (decisions section 2): `{ts, actor, on_behalf_of, channel, workspace, action, target, outcome,
request_id}`. Tables may be separate per owner; the columns are identical. Values are never stored: targets are
names, references, ids or hashes.

| Table | Owner | Records |
|---|---|---|
| `device_audit` | core `devices` | enrollment, grant changes, requests served/refused/timed out, revokes |
| `ai_tool_audit` | AI-Assistant plugin | tool calls (tool, `approval_hash` short form, outcome) |
| `ai_approval_audit` | AI-Assistant plugin | approval created, decided (who, via which channel), consumed, expired |
| `ai_secret_audit` | AI-Assistant plugin | secret requests, fulfilment, substitutions (reference, use matched, host), refusals, deletes |
| `ai_sandbox_audit` | AI-Assistant plugin | workload start/stop, egress denials, cap breaches |
| `service_account_audit` | core | account create/disable/delete, key issue/revoke, delegated token mint (no token values) |

**Integrity.** Each row carries `prev_hash` and `row_hash = SHA-256(prev_hash ‖ canonical row)`. Appends update
a chain head row with a conditional update (section 6). The leader verifies every chain daily under a lease and
writes the day's head hash to the log stream (an external reference). This detects edits by anyone below the
trust line of section 1; it does not stop a malicious plugin, which is trusted code.

**Ground truth for the owner.** The device keeps a local log of every request it served or refused; the status
list shows that log; the heartbeat compares it with the server audit and a mismatch notifies the owner.

**Who may read what.**

| Reader | Sees |
|---|---|
| The person concerned (device owner, profile owner, the user in `on_behalf_of`) | full envelope rows about their devices, their agents, their secrets and actions taken on their behalf |
| Admins | counts and metadata (who, when, outcome) of personal-data audit; full rows of operational tool audit (infrastructure tools) |
| Agents | nothing beyond their own run's outcome |

## 8. Deletion, retention and backups

| Data | Retention (default, setting) | Deletion |
|---|---|---|
| `device_requests.response` | until read, at most the request TTL (60 s); purged every minute | NULL on read |
| `device_requests` rows (no values) | 7 days (rate counting, status list) | batch purge |
| `device_audit` | 90 days | batch purge; device delete keeps audit rows with the device id |
| Notification push payload | not stored (encrypted in flight) | — |
| `ai_messages`, attachments | `transcript_retention_days` (existing setting) | purge endpoint; user "forget me" |
| Memory | until the user deletes it | user delete, "forget me" |
| `ai_secret_requests` | 30 days after decision or expiry | batch purge; the reference stays until the secret is deleted |
| Tool, approval, secret, sandbox audit | 365 days | batch purge |
| `delegated_tokens` | 24 h after `exp` | batch purge |
| Vault secrets of an agent | until deleted | **destroying delete** (`metadata delete`, all versions) on secret delete, agent delete, profile delete |

* KV v2 `delete` is soft and keeps versions; `ctx.secrets.delete` must destroy all versions. Today
  `kv_helper.py` has no delete or destroy function; this is part of bump B.
* **Backups**: DB backups must be encrypted and kept at most 30 days; Vault snapshots follow Vault's own
  encryption and the same retention. Tables holding personal values are NULL by construction
  (`device_requests.response`). A destroyed Vault secret or deleted DB row disappears from backups by expiry,
  i.e. within 30 days; this is stated to users.
* **"Forget me"** (user delete or explicit request): deletes the user's devices (children first), grants,
  requests, memory, transcripts, attachments, personal profiles and their agent subtrees (destroying), revokes
  keys and tokens, keeps audit rows with the envelope only, and completes in backups by expiry. The existing
  `_forget_personal_notifications` in `users_api.py` is the precedent for notifications.

## 9. Quotas and abuse limits

Every counter lives in the **shared DB** (row counts or conditional counters, section 6), never in instance
memory. Defaults are settings; the counting place is normative.

| Limit | Default | Counted from |
|---|---|---|
| Devices per user | 5 | `devices` rows |
| Pairing attempts per user | 5 per 10 min | enrollment audit rows |
| Device requests per (device, capability) | 12 per hour | `device_requests` rows |
| Device requests per actor | 30 per hour (all devices) | `device_requests` rows |
| Wake pings per device | 30 per hour (server); app fetches at most once per 30 s with backoff | `device_requests` / wake rows |
| Notification pushes per device | 60 per hour, quiet hours per user | push send rows |
| Secret requests per agent | 3 pending, 10 per day, duplicates by name collapse | `ai_secret_requests` rows |
| Own-password checks at fulfilment | 10 per user per 10 min | fulfilment audit rows |
| Pending approvals per run | 5 | `ai_approvals` rows |
| Delegated tokens per agent | 600 per hour | `delegated_tokens` rows |
| Gateway inbound | 20 messages per sender per minute, 300 per channel per hour | conversation message rows |
| OpenAI-compatible endpoint | 60 requests per client per minute, cost cap per client | request rows at the plugin |
| Attachments | 25 MB per file, 1 GB per user | attachment chunk rows |
| Model spend | per profile monthly cap (D-11), per user daily cap | egress proxy usage rows |

A breached spend cap stops the profile (new runs refused, running ones end after the current turn) and notifies
the profile owner. Other breaches answer 429 with `Retry-After` and are audited once per window.

## 10. Incident runbooks

API names refer to the routes defined in [device-bridge.md](device-bridge.md),
[assistant-platform.md](assistant-platform.md) and [assistant-agents.md](assistant-agents.md); none exists yet.

**Device lost or stolen**

1. Revoke the device from any other session: device revoke on the devices API (`DELETE /api/devices/{id}`).
   This revokes the device key, its tagged web sessions, push endpoint and grants (children first).
2. Check the device audit for requests served after the loss time (owner view).
3. If the user also used the phone for a web session that was not tagged, revoke sessions on the users API
   (`DELETE /api/users/{u}/api-keys/{id}`) or change the password (which signs out sessions).
4. The push topic of that device is dropped with the endpoint; nothing else to rotate.
5. Enrol the replacement phone (fresh login + pairing code); other devices get the enrollment notice.

**Agent compromised** (prompt injection succeeded, unexpected tool calls)

1. Disable the agent: profile disable in the AI-Assistant plugin, which calls `ctx.service_accounts.disable`.
   Keys and delegated tokens stop at once; schedules pause; gateway bindings stop answering.
2. Stop its runs and workloads: run stop on the control plane; the execution backend removes the containers.
3. Review `ai_tool_audit` and `ai_secret_audit` for the window: which tools, which secret uses, which hosts.
4. Rotate at the source every secret whose `allowed_uses` was exercised in the window and every secret flagged
   `disclose_to_agent` for that profile (owner action, D-8 applies to migrated credentials).
5. Inspect memory written in the window and delete injected entries; check pending skill reviews.
6. Re-enable only after the cause (attachment, channel, tool description) is removed or the tool set narrowed.

**Secret leaked through an agent**

1. Find the secret's uses in `ai_secret_audit` (reference, host, tool, run).
2. Rotate at the issuing service (owner action), then replace the value with flow B; the old Vault versions are
   destroyed by the replace.
3. Narrow `allowed_uses`; remove `disclose_to_agent` if it was set.
4. If the leak path was a substitution into a tool argument, file the tool for a descriptor review.
5. Follow "agent compromised" if the leak was model-driven.

**Push topic leaked**

1. Rotate the topic: the app re-registers (`PUT /api/devices/self/push`) on the user's request in the native
   settings, or the device is revoked and re-enrolled.
2. Check wake and push counts for the device; spoofed wakes are harmless by design (content ignored, fetch rate
   limited), notification payloads are encrypted.
3. Verify the ntfy ACL (core write-only, device read) through the ntfy owner (D-12).

## 11. Security test set

Each group must pass before the named increment ships (increments in [index.md](index.md)).

| Increment | Test | Pass condition |
|---|---|---|
| I1 | enrollment with a session older than 10 min | refused |
| I1 | enrollment with HTTP Basic, a named API key, a scoped key, an agent account | refused |
| I1 | device key on a non-device route | 401/403 |
| I1 | push endpoint `http://`, IP literal, internal host, redirecting host | refused at registration and at send |
| I2 | server-side grant flip to "on" for a medium/high capability | request not served |
| I2 | answer arriving after revoke | value discarded, audited `revoked` |
| I2 | location value on the bus, in logs, in `cluster_events`, in a backup dump | absent |
| I3 | runner environment dump (`env`, `/proc/*/environ`) | no Lyndrix credential, no model key |
| I3 | delegated token scope/intersection matrix: {agent has p, user has p, p in scopes} × all 8 combinations, plus `on_behalf_of = none` | allowed only in the all-true row (and agent ∩ scopes for `none`) |
| I3 | token with `exp` passed, revoked `jti`, disabled agent, disabled user | refused |
| I4 | descriptor path traversal (`../`, encoded, another plugin's prefix) | rejected by the index |
| I4 | `risk: read` on a `DELETE` | raised to `destructive` |
| I4 | arguments changed after approval | hash mismatch, denied |
| I4 | approval from an unmapped gateway member, from an agent account | refused |
| I5 | secret via environment dump, base64, reversed, split over two outputs | value only reachable if `disclose_to_agent`; otherwise never present in the agent process |
| I5 | reference sent to a foreign host through the proxy or into another tool argument | refused, audited |
| I5 | popup fulfilment with the fulfilling user's own password | refused |
| I5 | malformed fulfil body (wrong type, extra field, invalid JSON) | 400 without the input echoed; no value in logs |
| I5 | fulfilment via Basic, API key, agent account, user of another workspace | refused |
| I6 | voice ticket replay, expired ticket, wrong `aud`, PIN grant presented as ticket | refused |
| I8 | agent account login, Basic, password set, key mint via users API, device enrollment, approval answer | refused |
| H1+ | any upstream worker (if option B): built-in shell in a gateway profile, runtime plugin install | disabled |

## Appendix A. Review finding → where addressed

Security review ids (C, H, M, L, W, missing requirements) and the documents of rev 2.

| Finding | Where |
|---|---|
| C1 confused deputy / broker bypass | this doc §2, §3; assistant-platform.md (agent → Lyndrix path, tool broker); ADR-0004 |
| C2 secret leak by injection, unbound refs | assistant-platform.md (secrets broker, boundary, `allowed_uses`); ADR-0006; this doc §3, §11 |
| C3 sensor values on the bus | device-bridge.md (request/response path); this doc §4 |
| C4 server-decided consent | device-bridge.md (consent); this doc §1 (6), §3 |
| C5 worker blast radius, pod rights | assistant-agents.md (Hermes, option B constraints); ADR-0008, ADR-0009 |
| H1 push SSRF | device-bridge.md (push); this doc §3, §11 |
| H2 rogue enrollment | device-bridge.md (device credential); ADR-0002; this doc §11 |
| H3 self-asserted requester | this doc §1, §2; device-bridge.md (`ctx.devices`) |
| H4 scheduled tracking | device-bridge.md ("later"); index.md D-4 |
| H5 voice ticket / PIN on phones | device-bridge.md (voice); ADR-0010; this doc §3 |
| H6 descriptor and approval abuse | assistant-platform.md (tool registry); ADR-0011; this doc §11 |
| H7 popup phishing, fulfilment | assistant-agents.md (secret delivery); this doc §11 |
| H8 no short-lived keys, root secret | this doc §2; assistant-agents.md (agent identity); ADR-0005 |
| H9 sensor values in transcripts/memory | this doc §4; assistant-platform.md (chat, memory) |
| H10 dev-host isolation, Coder | assistant-platform.md (execution backend, dev-host environment); ADR-0008 |
| H11 snapshot and proxy at cut-over | assistant-agents.md (migration and cut-over); assistant-platform.md (OpenAI-compatible endpoint) |
| H12 origin binding, assist data | device-bridge.md (app, assistant role) |
| M1 audit tampering | this doc §7 |
| M2 push hygiene | device-bridge.md (push); this doc §9 |
| M3 cluster races | this doc §6 |
| M4 fail-closed | this doc §5 |
| M5 device values as claims | this doc §1 (4) |
| M6 upstream supply chain | assistant-agents.md (option B constraints); ADR-0009 |
| M7 flow C | assistant-agents.md ("later" with constraints) |
| M8 persistent prompt injection | this doc §4; assistant-platform.md (memory, skills) |
| M9 deletion and backups | this doc §8 |
| M10 cost and abuse limits | this doc §9; assistant-platform.md (spend caps) |
| L1 push metadata | device-bridge.md (push, accepted) |
| L2 error text to the model | this doc §4; assistant-platform.md (tool broker) |
| L3 audit retention of location | this doc §7, §8 |
| W1 "never logged/persisted" | device-bridge.md (sealed response, content-free events); this doc §4 |
| W2 core as Vault boundary | this doc §1; ADR-0006 |
| W3 "requester's credential" | this doc §2 |
| W4 "minted short-lived keys" | this doc §2; ADR-0005 |
| W5 PIN grant "bound to the session" | device-bridge.md (voice); not repeated anywhere |
| W6 PIN "merged and installed" | index.md, device-bridge.md: PIN elevation not in use; this doc §3 |
| W7 "same approvals for workers" | assistant-agents.md (option B consequences) |
| W8 bodies excluded from error reports | assistant-agents.md (manual body parsing); this doc §11 |
| W9 egress allow-list for dev host | assistant-platform.md (dev-host environment) |
| W10 `ctx.requester()` | this doc §2 (derived actor) |
| W11 "model never sees a secret" | assistant-platform.md (boundary); this doc §1 (2) |
| Missing 1 delegated identity | this doc §2; ADR-0004 |
| Missing 2 no API credential in agent processes | this doc §1, §3 |
| Missing 3 `allowed_uses`, disclosure flag | ADR-0006; assistant-agents.md (popup) |
| Missing 4 plugin trust model | this doc §1 |
| Missing 5 origin binding | device-bridge.md; ADR-0002 |
| Missing 6 push allow-list | device-bridge.md; ADR-0003 |
| Missing 7 approver auth, argument binding | ADR-0011; this doc §3 |
| Missing 8 data classification | this doc §4 |
| Missing 9 NetworkPolicy/PodSecurity/provisioning | ADR-0008 (core never gets pod-create rights); assistant-agents.md (option B constraints) |
| Missing 10 worker bootstrap credential | assistant-agents.md (option B constraints, separate provisioning) |
| Missing 11 fail-closed table | this doc §5 |
| Missing 12 backups, destructive deletes | this doc §8 |
| Missing 13 spend and abuse quotas | this doc §9 |
| Missing 14 incident runbooks | this doc §10 |
| Missing 15 red-team test set | this doc §11 |
