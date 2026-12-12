# Device Bridge: push, on-demand device sensors, voice on the phone

> **Status: design proposal, revision 2.2 — three review rounds applied; no open critical finding or blocker;
> implementation starts after the owner's approval. Not implemented.** Written 2026-12-12 against core 1.13.2
> (API 1.15), `lyndrix-app` 0.3.0 (untagged) and `lyndrix-ui` 1.12.x. Revisions 1, 2 and 2.1 each went through a
> security and an architecture review; every finding was decided. Revision 2.2 applies the third round (device-owner
> predicate, request ownership, A1 as a release of its own, phone voice at house level until the switch, rollback
> limits).
> Part 1 of the design set; the integrated phase plan, verification and
> operations live in [index.md](index.md). Every point that needs a real device or a fetched upstream document is
> a named G0 spike item (section 14); nothing here is claimed from memory.

Related documents: [security-model.md](security-model.md) (trust model, principal model, enforcement, fail-closed
rules, cluster-safe transitions, audit, deletion, quotas, runbooks, security tests),
[assistant-platform.md](assistant-platform.md), [assistant-agents.md](assistant-agents.md),
[ADR-0001](adr/0001-device-registry-and-consent-in-core.md), [ADR-0002](adr/0002-device-credential.md),
[ADR-0003](adr/0003-push-transport.md), [ADR-0004](adr/0004-principal-model.md),
[ADR-0005](adr/0005-agent-identity.md), [ADR-0010](adr/0010-voice-home.md).

## 1. Scope, goals, non-goals

**Goals**

1. Push notifications from Lyndrix to the phone through the Lyndrix app.
2. Device sensors on demand (location first; then battery, network, Wi-Fi name, activity, steps). Never
   continuous: a sensor is read only when an authorised caller asks. The app has a status list: what is shared,
   last request, who asked.
3. Voice with the assistant on the phone (push-to-talk), when the AI-Assistant plugin provides it.
4. The app is selectable as Android system assistant, and appears in the system's assistant list only while a
   plugin uses the feature (no further gate on the device; a device-local opt-out exists, section 11.3).
5. All APIs are agent-neutral: a user, a plugin and an agent call the same API as different principals
   (section 12). Nothing is specific to the external agent.

**Non-goals (explicit)**

* **Wake word on the phone is out of scope.** The assignment says "wake/push-to-talk"; this design narrows it to
  the assistant gesture plus push-to-talk. Third-party apps have no system hotword, and an always-on microphone
  is excluded.
* **Scheduled (periodic) sensor mode is not part of v1** (section 15).
* **No PIN elevation on phones in v1** (section 11).
* **No voice over the lock screen in v1** (D-19): over the keyguard the assist entry shows a native "unlock to use
  the assistant" screen, never the WebView (section 11.3).
* No continuous location history, no iOS, no FCM in v1, no change to the external agent or its container.
* No sensor value is ever input to an authorization or physical-security decision (security-model section 1).

## 2. Requirement traceability

Increments: G0 spikes, I1 push, I2 consent + location, I2b more sensors, I6 voice on phone, I7 assistant role
(plan in [index.md](index.md)).

| Requirement (assignment) | Answered in | Increment |
|---|---|---|
| Push notifications backend to phone via the app | 9, 6 | I1 |
| Sensors on demand, not live; or explicitly configured | 7, 8; "explicitly configured" = per-request grant, scheduled mode deferred (15) | I2, I2b |
| Settings status list: shared on/off, last request, who asked | 7.3 | I2 |
| The assistant by voice on the phone: push-to-talk, speech-to-text, dispatch, text-to-speech | 11.1 (client side; the dispatch component stays in the external voice pipeline, unchanged), [ADR-0010](adr/0010-voice-home.md) | I6 |
| Wake word | out of scope, replaced by assistant gesture + push-to-talk (1, 11) | I6, I7 |
| PIN elevation "as before" | not on phones in v1 (11, D-6) | later |
| Assistant role: app appears in the system assistant list only while a plugin uses the feature; no dialog of its own | 11.3 (listed whenever the capability is active; opt-out switch only) | G0, I7 |
| Core stays thin | 5, [ADR-0001](adr/0001-device-registry-and-consent-in-core.md) | I1, I2 |
| Plugins declare device capabilities; app activates only what is requested and granted | 5.5, 7 | I1, I2 |
| Opt-in per sensor, revocable, audit, no background tracking | 7, 8, security-model 7 | I2 |
| Push self-hosted preferred, FCM optional, with reasons | 9, [ADR-0003](adr/0003-push-transport.md) (FCM and an embedded FCM distributor weighed) | G0, I1 |
| Reuse app 0.3.0, dispatch, PIN approval, STT/TTS | 3, 11 | I1, I6 |
| Agent-neutral APIs (North Star) | 12, [ADR-0004](adr/0004-principal-model.md); agent path through the core tools `device_request` and `device_request_status` | I2 |

## 3. Current state (facts)

| Area | Fact (verified on `origin/main`) |
|---|---|
| Notifications | `ctx.notify` emits `notification:routed`; the router fans out one `OutboundMessage` per bound provider (`notification_router/logic/router_service.py`). `OutboundMessage` has a target provider and channel, no recipient; the router passes only `endpoint_name`, `notification_id` and `lyndrix_payload` in `metadata`. The store has per-user targeting (`NotificationRow.user_id`) and per-user read state (`notification_user_states`). No push code exists. |
| Devices and keys | No device concept. A login is a `UserApiKey` row labelled `web-session ·` (`api_key_service.py`); the table has no kind and no expiry column, and `User` has no disabled state. The token sits in the WebView's `localStorage`; native code cannot read it. |
| Bus | The bus logs payloads at INFO with name-based redaction; its sensitive-topic list holds two exact vault topics (`app/core/bus.py`). Bridged cluster events persist in `cluster_events` for 1 h (`cluster/logic/drivers/db.py`). `ctx.request` is local only. |
| Capabilities | `ModuleManifest` has no device field; unknown fields are dropped by older cores (`getattr`-guard). Precedents: `panels`, `ai_instructions_route`, `register_nav_entries` (per instance). |
| App | Capacitor 7 (`^7.0.0`), remote-loaded UI, `BackendSwitcherPlugin` (`getServerUrl`, `setServerUrl`, `resetServerUrl`, `getInfo`: version only; `setServerUrl` is callable from the loaded page). Only `INTERNET` declared, `allowBackup="true"`. Tags are `v0.2.0` and `v0.2.1`; 0.3.0 is not tagged. The only workflow is `release.yml` (tag-triggered); unit tests never run on PRs. |
| Voice | The voice pipeline used with Lyndrix may run one server-side client instance per `client_id` (one connection each) and detect the wake word server-side; its protocol has no push-to-talk message yet. A session endpoint `POST /jarvis/session` exists in the wall-dashboard plugin. |
| PIN elevation | The PIN approval plugin and the voice-side code exist and are released. **PIN elevation is not relied on by this design.** |
| AI-Assistant plugin | Claude Code in a sandboxed runner, text chat; no voice code. Its role in this design: [assistant-platform.md](assistant-platform.md). |

## 4. Architecture

```
 callers                                                     phone (lyndrix-app)
 -------                                                     -------------------------------------
 user (web/app)  --HTTP-->  +--------------- core `devices` component -----------------+
 plugin (ctx.devices)  ---> | registry, device key kind, push endpoint record, grants, |<--HTTPS, device key
 agent (core tools          | request queue, audit, capability index, router audience  |   (/api/devices/self/*)
   device_request, ...) --> | metadata; events device:wake_needed / device:answered    |
                            +-------+---------------------------------+----------------+   native DeviceBridge
                                    | local event device:wake_needed  | notification store   - key in Keystore file
                                    v                                 v (existing)           - PushService (UnifiedPush)
              plugin `device-bridge`: push transport(s),           notifications,           - request worker
              `app_push` adapter (audience), typed sensor facade   notification_user_states - local grants + log
                                                                                              - assist components
  AI-Assistant plugin: voice session broker (tickets, JWKS, session handles) + brain endpoint
        ---- wss + ticket ---> voice server ---> presents the ticket to the plugin; phone voice screen is the client
```

| Place | Holds | Does not hold |
|---|---|---|
| Core `devices` component | registry, device credential kind, push endpoint record, grants (server cache), request queue, audit, capability flags, `ctx.devices` + HTTP facade, router audience metadata | inbox, push transport ABC, schedules, sensor schemas, voice |
| Plugin `device-bridge` | push transport(s) (ntfy/UnifiedPush), `app_push` gateway adapter, typed sensor facade and schemas for other plugins | consent state, credentials |
| App (native + remote UI) | key storage per origin, UnifiedPush `PushService`, request worker, device-local grants and request log (keyed by origin and device id), status list UI, assist components | server-side policy |
| AI-Assistant plugin | voice session broker (tickets, JWKS, voice-session handles) and the brain (OpenAI-compatible endpoint), per [ADR-0010](adr/0010-voice-home.md) | device state |

No `voice-bridge` plugin exists. No plugin may need another plugin: every consumer treats `no_device` and
`no_transport` as normal answers.

## 5. Core component `devices` (core releases A1 and A2)

Layout per the canonical anatomy: `app/core/components/devices/{model,logic,api}`, one service singleton, router
registered in `main.py`, tables created with `ensure_table_once` under `db_instance.advisory_lock("lyndrix_bootstrap")`.
This part changes the core in **two releases**: **A1** (a core release of its own, first used by I1) and **A2**
(with I2); section 5.7 lists what each carries. (The assistant part adds a third release, B, with I3a.) Trust model and principal model:
[security-model.md](security-model.md) sections 1 and 2 ("installed plugins are trusted code; consent protects
users against legitimate plugins over-asking, other users and agents").

### 5.1 Data model (no inbox table)

Release in the last column: A1 or A2.

| Table | Columns (type, constraint) | Rel. |
|---|---|---|
| `devices` | `id` CHAR(36) PK; `username` VARCHAR(50) idx (keyed like `user_api_keys.username`); `name` VARCHAR(100); `platform` VARCHAR(16); `app_version` VARCHAR(32); `bridge_api` INT; `features` JSON; `os_permissions` JSON; `key_id` INT UNIQUE FK `user_api_keys.id`; `is_primary` BOOL; `created_at`, `last_seen_at` DATETIME; `revoked_at` DATETIME NULL | A1 |
| `device_pairings` | `id` CHAR(36) PK; `code_hash` CHAR(64); `secret_hash` CHAR(64); `source_hash` CHAR(64) (hash of the client address as the trusted-proxy rules resolve it; used only for the per-source cap); `name`, `platform`, `app_version`; `username` VARCHAR(50) NULL until confirmed; `state` (`open`/`confirmed`/`done`/`expired`); `attempts` INT; `expires_at` (5 min). The 8-digit code is unique among open rows. | A1 |
| `device_push_endpoints` | PK (`device_id` FK, `provider` VARCHAR(32)); `endpoint` TEXT (**secret column**); `webpush_pub` VARCHAR(128); `webpush_auth` VARCHAR(48) (**secret column**; the payload-encryption key material of the device as RFC 8291 defines it); `updated_at`. Secret columns are never logged, audited or exported (also not in support bundles); device key rotation regenerates both. | A1 |
| `device_grants` | PK (`device_id` FK, `capability` VARCHAR(64), `actor` VARCHAR(190)); `state` (`requested`/`off`/`on`); `mode` (`ask`/`auto`); `label` VARCHAR(100) (as reported by the device, captured there when the grant was switched on); `reported_at`; `updated_at`. No NULL allow-list exists: one row per actor. `on` is a cache of what the device reported. The authoritative grant lives on the device, keyed by `(origin, device_id)` (section 7.2). | A2 |
| `device_requests` | `id` CHAR(36) PK; `device_id` FK; `capability`; `params` JSON; `actor`, `on_behalf_of`; `reply_pub` VARBINARY(65) (the caller's ephemeral public key); `state` (`pending`, `delivered`, `answered`, `consumed`, `denied`, `expired`); `outcome` VARCHAR(24); `response` MEDIUMBLOB NULL (sealed, section 8); `created_at`, `expires_at`; idx (`actor`, `created_at`), (`device_id`, `capability`, `created_at`). No private key is ever stored. | A2 |
| `device_audit` | `id` BIGINT PK; `device_id`, `seq` BIGINT with UNIQUE (`device_id`, `seq`); the audit envelope `ts, actor, on_behalf_of, channel, workspace, action, target, outcome, request_id`; `prev_hash`, `row_hash` CHAR(64). **One hash chain per device**, compared against the device-local log (section 7.2). **Never contains values.** | A2 |
| `device_audit_anchors` | `device_id`, `purged_through_seq` BIGINT, `hash` CHAR(64), `created_at`. The retention purge writes one row per device and purge; chain verification starts at the anchor. | A2 |
| `device_capability_flags` | PK (`plugin_id`, `capability`); `active` BOOL; `updated_at`. Written idempotently by the plugin (section 5.5). | A2 |

Other tables carry no hash chain in v1: their rows are append-only by code. Additive columns:

* `user_api_keys` gains `kind` (NULL = ordinary key, `device`), `device_id` (tags web sessions created inside the
  app, section 6) and `expires_at` (A1; checked in `verify()`, section 6).
* `users` gains `disabled_at` (A1; account state, section 6).

Children are deleted before the device row (FK order); purges run as leader jobs in committed batches under
`DB_STATEMENT_TIMEOUT_SECONDS`. Retention, backups and "forget me": security-model section 8.

### 5.2 REST API

"Session" = a `web-session` identity of a human. "Principal" = any authenticated user, delegated (act-as) identity
or plugin route identity; the actor is derived by the core ([ADR-0004](adr/0004-principal-model.md)).

| Method and path | Who may call | Purpose |
|---|---|---|
| `POST /api/devices/enroll/begin` | public, rate limited, open rows capped per source (small pool per source) and globally | native layer starts a pairing; returns `pairing_id` and the 8-digit code shown only in native UI |
| `POST /api/devices/enroll/confirm {code}` | session, login <= 10 min old, human, not Basic, not scoped | binds the pairing to the user; failures are counted per user and globally |
| `POST /api/devices/enroll/complete` | public, proves knowledge of the pairing secret | returns `device_id` and the device key once, to native code |
| `GET /api/devices`, `PATCH`/`DELETE /api/devices/{id}` | owner session; admin may list and revoke only | list, rename, set primary, revoke. **This is the only place a device key is revoked.** |
| `GET /api/devices/capabilities` | any session | capability index: label, risk class, modes, `requested_by[]` with reasons, `min_bridge_api` |
| `GET /api/devices/{id}/grants` | owner | per-capability, per-actor grant view (server cache + `reported_at`) |
| `PUT /api/devices/{id}/grants` | owner | instant `off` for any capability; `on` is accepted only for `low`-risk capabilities and refused for `medium`/`high` (those are switched on on the device, section 7.2) |
| `GET /api/devices/{id}/audit` | owner sees details; admin sees counts only | status history |
| `POST /api/devices/requests` | principal with `device:request` and a grant | queue one request (the HTTP facade); returns `{request_id, state}` **at once**; the caller sends its own `reply_pub` |
| `GET /api/devices/requests/{id}?wait=<=25` | the identity whose `(actor, on_behalf_of)` equals the request's; any other caller gets 404 (not 403); request ids are random UUIDv4 | long-poll for the sealed result (section 8); idempotent until consumed; at most N open waits per principal (setting) |
| `PUT /api/devices/self/push` | device key | register or replace the push endpoint (validated, section 9) |
| `POST /api/devices/self/heartbeat` | device key | app version, `getCapabilities()` result, OS permission state, device-local grants (with their captured labels) and the device log digest; extends the key's `expires_at`. Response: the capability index for the enrolled origin (`id`, `active`, `min_bridge_api`); this is how the native layer reads the index, because the device key reaches no other route |
| `GET /api/devices/self/pending` | device key | pending sensor requests for this device |
| `POST /api/devices/self/requests/{id}/response` | device key | answer or refuse (grant re-checked in the update) |
| `GET /api/devices/self/notifications` , `POST /api/devices/self/notifications/{id}/read` | device key | catch-up view over the existing notification store; read marks `notification_user_states` |
| `POST /api/devices/self/sessions` | device key | tag a web session of the same user with this `device_id` |
| `POST /api/devices/self/rotate` | device key | rotate the device key (regenerates the push key material) |

Device keys do not appear in the users API key list (`GET /api/users/{u}/api-keys`) and cannot be revoked there;
revoking the device revokes its key and the tagged web sessions in one step.

New permissions (names indicative): `device:request` (consumers), `device:manage` (admin list/revoke).

### 5.3 Facades

* **In-process:** `ctx.devices` (a ctx-bound facade; there is no module-level facade). It stamps `plugin:<own id>`
  as actor; the caller never passes an actor. `await ctx.devices.request(user=…|device_id=…, capability, params,
  select="primary", wait=…)` returns `DeviceReply(status, value)`. The facade creates the ephemeral P-256 key pair,
  keeps the private key in the memory of that instance until the request ends or expires, and wraps the long-poll.
  If that instance is lost the request ends `expired` and the caller retries. `ctx.devices.list_for_user(user)`;
  `ctx.register_push_provider(provider_id)` only tells the core that a provider exists (to answer `no_transport`
  without waiting). Guard with `getattr(ctx, "devices", None)` on older cores.
* **HTTP:** `POST /api/devices/requests` and `GET /api/devices/requests/{id}` for authenticated principals,
  including delegated agent identities (actor `agent:<id>`, `on_behalf_of` = the human's bare username). HTTP
  callers always send their own `reply_pub` and unseal themselves; the core never holds a private key for them.
* **Agent path:** the core publishes the tools `device_request` (returns `pending {request_id}`) and
  `device_request_status` (the model polls it, as it does `assistant_secret_status`) in its own descriptor list;
  with the core's tool prefix their global names are `lyndrix_device_request` and `lyndrix_device_request_status`
  ([ADR-0011](adr/0011-tool-registry.md)). They are published by the first core release that contains both A2 and
  the tool surface of release B. The tool broker is an HTTP caller: it uses one key pair per device tool call and
  keeps the private key in the worker's memory, keyed by `(conversation_id, on_behalf_of, request_id)`, for the
  request TTL; the status tool answers `not_found` for any other run. If the run moved to another worker meanwhile,
  the result is lost and the agent asks again (rare, stated). Device tools are not offered to external MCP clients
  in v1 (the reply key is held per instance).
* **Facade rule for unattended runs.** Requests for `medium` and `high` capabilities are refused when the delegated
  identity has `on_behalf_of = none` (unmapped gateway senders, per-client endpoint keys). `may_use_location`
  cannot be set on a profile reachable from `none` channels
  ([security-model.md](security-model.md) section 2).

### 5.4 Events

| Topic | Scope | Payload |
|---|---|---|
| `device:wake_needed` | **local** (emitted by the instance that queued the request; no N-fold wakes) | `{device_id, hint}` |
| `device:answered` | cluster | `{request_id}` only: content-free |
| `device:capabilities_changed` | local | `{}`; for plugins and UIs that refresh a view. **No transport sends anything to devices because of it.** |

All `device:*` topics go on the bus's sensitive-topic list (payload never logged) and, as wake topics, on the bus
noise list. Today the sensitive list matches exact topics and the noise list is set but never read. Release A1
adds prefix matching to both and wires the noise list into `emit`, checked before the sensitive branch: a topic
that is sensitive and noisy is logged at DEBUG with `[REDACTED]`. Sensor values never travel on the bus.

### 5.5 Capability index

Manifest field `device_capabilities=[{"id": "location", "reason": "…", "modes": ["ask"], "min_bridge_api": 2}]`
(static reason text). Runtime activation is **cluster state**, not instance state: the plugin writes a row in
`device_capability_flags (plugin_id, capability, active, updated_at)` idempotently from its shared configuration
(`ctx.set_device_capability(id, active)` is a thin wrapper over that write). The index is the intersection
**declared and flag row active and plugin enabled (cluster state)**, so every instance answers the same. The table
ships with release A2; **I1 needs only the static capability `push`.** Core vocabulary: `push`, `voice_assistant`,
sensor ids; other ids are open strings. `min_bridge_api` and `min_app_version` let the app and UI hide what an old
APK cannot do. The app re-evaluates at start, on foreground and on each heartbeat; the native layer reads the
index from the heartbeat response (section 5.2). **There is no wake hint to devices** when the index changes.

### 5.6 Not in core

No inbox (push content refers to the notification store), no `PushTransport` ABC (the transport plugin handles
`device:wake_needed`), no scheduled mode, no sensor schemas, no voice, no value cache. The router gets additive
changes (release A1): it passes `required_permission`, the targeted `user_id` (if any), the endpoint's `sensitive`
flag and **the resolved recipient set** to adapters in `OutboundMessage.metadata`. Today the bell's visibility
decision is split: `NotificationService.visible_for(user_id, permission_check)` filters a per-user list over a
per-instance cache, the endpoint mute sits in `notifications/api.py` (`_muted_endpoints`), and there is no
recipient enumeration. Release A1 extracts **one predicate `(notification, username) → bool`** that includes the
mute, plus a **recipient enumeration** built on it (precedent: the recipient resolution in
`broadcast_toast_async`). The bell, the router (to resolve recipients) and the adapter (again at send time) call
the same predicate. There is no second implementation of "who may see this notification".

### 5.7 Core releases and the version gate

| Release | With | Carries |
|---|---|---|
| **A1** | own release; first used by I1, required by I3a | device registry (`devices`, `device_pairings`, `device_push_endpoints`); `user_api_keys.kind`, `device_id`, **`expires_at` and its check in `api_key_service.verify()`**; the fence in `authenticate_request`; account state **`users.disabled_at`** (disable/enable API; a disabled account is refused at `verify()`, HTTP Basic (`verify_local_login`), external-directory login (LDAP/OIDC) and the UI storage session; agent accounts use it too); session marker (`is_session`, `issued_at`) on `ApiIdentity`; push endpoint record; router audience metadata including the resolved recipients; the extracted visibility predicate and recipient enumeration (5.6); sensitive-topic prefix matching including `notification:routed`; the bus noise list wired into `emit` with prefix matching and checked before the sensitive branch (sensitive and noisy → DEBUG, `[REDACTED]`), with `device:*` on it; the cluster version gate; device keys hidden from the users API |
| **A2** | I2 | `device_grants`, the asynchronous request queue, `device_audit` (+ anchors), `ctx.devices`, `device_capability_flags` |
| **B** | I3a | assistant part ([assistant-platform.md §11](assistant-platform.md#11-core-additions-release-b)); it reuses `expires_at`, `disabled_at` and the session marker from A1, so A1 must be released first |

**A1 is a core release of its own.** It is released when its core content is merged. It does not wait for G0 or
for the device-bridge and app parts of I1. The I1 entry gate (G0 push items) applies to the device-bridge plugin,
the app and turning on enrollment in production. A1 ships enrollment disabled (a core setting, default off; while off, `/enroll/*` and `/api/devices/self/*` answer 404). Switching it on in production is the I1 step after the G0 push items. I3a needs A1 released (`expires_at` for agent keys,
`disabled_at` in `act_as`, `is_session` for fulfilment).

The `device-bridge` plugin declares `min_core_version` = A1 for I1 and A2 for I2 (a `min_core_version` per
increment).

**Cluster version gate.** Enrollment, `kind=device` keys, agent-account creation and `kind=endpoint` key issuance are refused until every live
instance reports a core version >= the release that carries the feature (the cluster instance list carries each
instance's `core_version`). "Live" means every instance whose state is not `dead`. An instance whose `core_version`
is NULL counts as below every release. Without the gate, an instance still on the previous core ignores
`user_api_keys.kind`: a device key would be an ordinary scoped key there and pass every plugin route that only
checks authentication. A mixed-version test on the HA test bench belongs to I1's exit ([index.md](index.md)
section 5).

Stated limit: the gate protects the rollout. An instance below A1 that is rolled back, or that (re)joins later on
an old image, ignores `user_api_keys.kind`, `expires_at` and `users.disabled_at`: on that instance device keys are
ordinary scoped keys, expired keys work again and disabled accounts can log in. The rollback procedure therefore
(1) suspends device keys, (2) revokes the sessions and keys of every disabled account and every expired key,
before any instance runs below A1. An instance whose `core_version` is NULL counts as below every release. The
rollback procedure also suspends endpoint keys and agent-account keys before any instance runs below B. During a forward rollout, instances still below A1 do not enforce
`disabled_at`; a disable takes full effect once every instance runs A1.

## 6. Device credential and enrollment

Decision: [ADR-0002](adr/0002-device-credential.md). A device is a `UserApiKey` row of reserved kind `device`,
scope `device:self`, no session max age, referenced by `devices.key_id`. `authenticate_request` refuses device-kind
keys outside `/api/devices/self/*` and accepts only device-kind keys there. A device key never mints keys, never
calls plugin routes. **Expiry** is `expires_at`, set to 90 days after the last heartbeat and moved forward by each
heartbeat; `verify()` refuses an expired key (A1). A key also fails when its user's account is disabled
(`users.disabled_at`, A1).

**Pairing sequence** (maximum 5 devices per user, a setting):

1. The user opens Device and privacy in the app and taps "Enroll this phone". The UI asks the native `DeviceBridge`
   to begin. **Native shows a confirmation dialog with the origin it will enroll against**; only after the user
   confirms does it call the server. Native also checks that the stored origin matches the loaded origin.
2. Native calls `POST /enroll/begin {name, platform, app_version, secret_hash}`. The server stores a pairing row
   (5 min TTL) and returns `pairing_id` and an **8-digit** code, unique among open rows. Open rows are capped per
   source (a small pool per source) and globally, so one client cannot block enrollment for everyone. Native shows
   the code in its own dialog; the code is never handed to the WebView.
3. The user types the code into the web form. The UI calls `POST /enroll/confirm {code}` with the web session. The
   server accepts only a human `web-session` identity, created <= 10 min ago (otherwise the UI asks for a fresh
   login); not Basic, not a scoped or non-session key, not an agent or bot account. `confirm` failures are counted
   per user and globally, so a user cannot probe codes across other people's open pairings.
4. Native polls `POST /enroll/complete {pairing_id, secret}`. After confirmation the server creates the key row and
   the device, returns `device_id` and the key once to native code, and notifies the user's other devices and the
   bell ("A new device was added").
5. Native stores the key (below). The WebView never sees it. After login in the app, the UI asks native to
   `POST /self/sessions` for the new session key, tagging it with the `device_id`; revoking the device ends those
   sessions.

The confirm form shows the device name and platform from the pairing row and the fixed text "Only enter a code that this
phone is showing right now"; this is the defence against an attacker who starts a pairing on their own device and
talks the user into typing the code. The route checks the identity's `is_session` and `issued_at` fields
([security-model.md](security-model.md) section 2; the session marker on `ApiIdentity` is part of release A1).

Limit stated honestly: the code proves a human holds the enrolling app instance; an attacker with a fresh stolen
session who also runs their own client can still enroll. The compensating controls are the fresh-login rule, the
native confirmation, the notification to every other device, the device cap, per-source limits on the public routes
and one-click revoke. Basic auth is excluded from enrollment (D-10).

**Origin binding in the app.** The key is stored per backend origin (exact scheme, host, port), as an Android
Keystore AES-GCM key plus an own encrypted file, excluded from backup (`dataExtractionRules`/`fullBackupContent`);
`EncryptedSharedPreferences` is deprecated and not used. Native code sends the key only to that origin, with its own
HTTP client, never through the WebView. **`BackendSwitcher.setServerUrl` shows a native confirmation dialog with the
new origin** (an app change in I1) and, once confirmed, suspends the `DeviceBridge` (no heartbeat, no push
registration, no request handling) until the user re-enrolls on the new origin. A failed decryption (restore on
another phone) means re-enroll. **Device-local grants, answer modes, the local request log and the push registration
are keyed by `(origin, device_id)`.** A new enrollment, also on the same origin, starts with no grants (section 7.2).

## 7. Consent model

### 7.1 Risk classes

| Capability | Risk | Default answer mode | Notes |
|---|---|---|---|
| `push` | low | n/a | per-endpoint mute, section 9 |
| `battery` | low | `auto` | level, charging |
| `network` (connection type) | low | `auto` | |
| `wifi_name` | medium | `ask` | SSID needs location permission and location switched on; may return `<unknown ssid>` (G0) |
| `location` | high | `ask` | single fix, coarse or fine by parameter |
| `activity`, `steps` | medium | `ask` | activity-recognition permission |
| `voice_assistant` (role) | medium | n/a | enables the assist components on this device (11.3) |

### 7.2 Rules

* **Device-local authority.** For `medium` and `high` capabilities the grant is switched on only in the app's native
  settings on the device (device credential or biometric confirmation for `high`). The server copy is a cache the
  device reports by heartbeat. **The server can only switch grants off, instantly.** A server-side "on" has no effect
  (owner decision D-3; low-risk grants may also be switched on from the web UI).
* **Keyed by origin and device.** Device-local grants, answer modes, the local request log and the push
  registration belong to `(origin, device_id)`. Switching the backend origin, or enrolling again (also on the same
  origin), starts with no grants. A dev flavour or a second backend therefore never inherits grants.
* **Native screens only.** `setServerUrl` and `beginEnrollment()` each need a native confirmation dialog that shows
  the origin. **No bridge method mutates a grant, an answer mode or the origin without a native screen the user
  operates.**
* **Per (device, capability, actor)**, always an explicit list; `null` does not exist. A plugin or agent that newly
  declares a capability appears as *requested*, never as granted.
* **A grant to an agent serves only the device owner.** A grant to an `agent:` actor means "this agent may read the
  value **for me**". The core refuses a delegated request whose `on_behalf_of` is not the device's owner
  (`no_consent`, section 8 step 2); the only exception is a parent that owner decision D-1 names and that was
  confirmed on that device. Several people can share one agent profile, so the grant row alone, keyed per actor,
  would not tell them apart.
* **What the user sees.** The native grant screen and the `ask` prompt show the **actor id and the label captured
  when the grant was switched on**. Text that arrives with a request is shown only as "reason (from server)". A
  backend therefore cannot relabel `agent:x` as something familiar after the grant exists. The native grant screen
  for an `agent:` actor states "only for requests you make yourself"; for a `plugin:` actor it states "this plugin
  decides who sees the value".
* **Two answer modes.** `ask`: the request raises a notification on the phone; the user taps to share; the read
  happens in the foreground and always works. `auto`: answered silently in the background; needs the OS
  prerequisites in section 9.5 and is shown as such; otherwise the grant falls back to `ask`.
* **Local notification.** Every served `high` request raises a notification on the device that the server cannot
  suppress: "Location shared with <actor> for <on behalf of>".
* **Device log.** The device keeps a local log of every request it served or refused (ground truth for the status
  list). The server's `device_audit` chain for that device is compared against it: the heartbeat carries a digest
  and a mismatch raises a notification. The comparison also covers tail truncation and purges: the retention purge
  writes an anchor row (`purged_through_seq`, hash), and the chain is checked from the anchor.
* **Admins** list and revoke devices (revoke = off); they never switch on a grant or read another person's values;
  they see counts only. Whether parents may see a child's location is owner decision D-1 (default: adults never,
  children only named parents confirmed once on the child's device and visible to the child).
* **Unattended callers.** `medium` and `high` capabilities are refused for `on_behalf_of = none` before a request
  is queued (section 5.3).

**Residual risk (stated).** A backend that is compromised as a whole can use the grants that exist **on its own
origin** in `auto` mode, because actor ids are server-side claims. It cannot create or widen a grant, cannot
change a label shown on the device, and cannot carry a grant to another origin. Mitigations: the device log, `ask`
as the default for high-risk capabilities, revoking on the device. The runbook "backend origin compromised" is in
[security-model.md](security-model.md) section 10.

### 7.3 Status list (Settings, Device and privacy)

One card per capability: shared on/off, Android permission state, mode, last request (time, actor, on behalf of,
outcome), plugins that request it with their reasons. Below: device list (rename, primary, revoke), the device log,
and "disable everything". The list and audit are also reachable in the browser UI; only the OS part is native.

## 8. Request and response path

Normative: values never travel on the bus and are never logged. Requests are **asynchronous**: no caller holds an
HTTP connection for the length of the device round trip, so the in-process 30 s client timeout, load-balancer read
timeouts and the cluster drain (10 s) no longer matter for correctness.

Sequence for one location request:

1. Caller: `ctx.devices.request(user="alice", capability="location", select="primary", wait=…)` (or
   `POST /api/devices/requests` with its own `reply_pub`). The core derives actor and `on_behalf_of`.
2. Checks, in the request transaction: user has devices; device selected (`device_id` | `primary` | `most_recent`);
   `no_device` immediately if the device has no push endpoint, or its last heartbeat is older than the setting;
   `no_transport` if no provider is registered; `no_consent` if no grant row is `on` for this actor; `no_consent` if
   the identity is delegated (`via_agent`) and `on_behalf_of` is not the device's owner, unless owner decision D-1
   names `on_behalf_of` as a parent confirmed on that device (a grant to an `agent:` actor means "this agent may
   read the value for me"; it never serves another person); `refused` for
   `medium`/`high` with `on_behalf_of = none`; `rate_limited` from request rows (per (device, capability) and per
   actor, counted in the table, so cluster-correct).
3. The row is inserted `pending` with `reply_pub` and a TTL by the cached answer mode: **`auto` 60 s, `ask` 5 min**
   (two settings). The call returns `{request_id, state}` at once. The instance emits `device:wake_needed` locally;
   the transport plugin sends an encrypted wake without request content (section 9).
4. The app `PushService` drops a message it cannot decrypt, ignores wake content, fetches at most once per 30 s,
   calls `GET /self/pending`, re-checks its local grant and the OS permission, shows the `ask` notification or reads
   in `auto`, and posts the answer (the state moves `pending` to `delivered` on first fetch).
5. The instance that receives the answer runs one conditional `UPDATE … SET state='answered', response=<sealed>
   WHERE id=? AND state='delivered' AND device_id=? AND <grant for this actor is still on>` and checks the rowcount.
   The value is sealed to `reply_pub` (ECDH P-256, HKDF, AES-GCM, request id as context), so the row holds no
   plaintext. It then emits the cluster event `device:answered {request_id}`.
6. The caller learns the result by **long-poll**: `GET /api/devices/requests/{id}?wait=<=25` (the facade wraps this
   for plugins). The core answers only the identity whose `(actor, on_behalf_of)` equals the request's; any other
   caller gets 404, and the request stays answerable for its creator. A poll that is cut (drain, load balancer, restart) is retried by the caller and loses nothing. The
   poll that returns the value runs, in one transaction, `UPDATE … SET response=NULL, state='consumed' WHERE id=? AND
   state='answered'`; rowcount 1 means the caller owns the value and unseals it in memory. If that very response is
   lost in transit, the request stays `consumed` without a value and the caller asks again (rare, stated).
7. The leader purges every minute: expired rows lose `response`. Rows past their TTL end `expired`.

**Who holds the reply key.**

| Caller | Key pair | If it is lost |
|---|---|---|
| Plugin through `ctx.devices` | created by the facade; private key in the memory of that instance until the request ends or expires | request ends `expired`; the plugin retries |
| HTTP caller | its own; the core never sees the private key | the caller asks again |
| Tool broker (agent path) | one pair per device tool call; private key in the worker's memory keyed by `(conversation_id, on_behalf_of, request_id)`, TTL = request TTL; the status tool answers `not_found` for any other run | the run moved to another worker: result lost, the agent asks again |

No private reply key is ever written to a table.

Honest limit: sealing protects the row, backups, the cluster event table and other readers of the database. The
receiving instance sees the plaintext in memory, and an installed plugin is trusted code (security-model section 1).

**Result codes:** `pending` (not yet answered), `ok`, `denied` (user refused or revoked in flight), `no_consent`,
`no_device`, `no_transport`, `expired` (TTL, or the holder of the reply key was lost), `rate_limited`, `refused`
(unattended caller for a medium/high capability), `unsupported` (app too old). **Fail closed:** database
unreachable gives `no_consent`; an offline device ends `expired`, never a last known fix unless the device marked its
own value (security-model section 5 holds the rule set). **Races** follow security-model section 6: each transition
is one conditional `UPDATE` with a rowcount check, retried on 1020/1205/1213; revoke wins (the answer update
re-checks the grant and discards late values); no per-instance grant caches.

**Timing budget** (targets, measured in G0): wake delivered and fetched <= 15 s (p95), device read <= 20 s for
`auto`. An `ask` request waits for a human and may be answered minutes later; its TTL is 5 min. **Multi-device:** one
device answers per request (`select`); no broadcast. Values handed to an assistant are tagged `sensitivity:
personal_location` and handled per [assistant-platform.md](assistant-platform.md) (coarse summaries only in
transcripts, never in memory).

## 9. Push

Decision: [ADR-0003](adr/0003-push-transport.md). UnifiedPush with a self-hosted ntfy server; FCM deferred (an
embedded FCM distributor is a considered option there).

1. **Every message is encrypted.** UnifiedPush requires an RFC 8291 (Web Push) body for every message, wakes
   included. *Notifications* carry `{notification_id, title, body (truncated), deeplink, importance}` (<= 4096 bytes)
   to the device's registered key; the provider sees ciphertext and timing only, and the phone can display without a
   fetch. A *sensor wake* is an encrypted message **without request content**; the request itself is fetched over
   HTTPS. The app drops a message it cannot decrypt; such a message is not a wake. The core stores no push content.
2. **Endpoint validation (SSRF).** `https` only; host must be on the operator-configured push-server list for the
   provider; no redirects, no userinfo or IP literals; response body ignored; 2 s timeout; checked at registration and
   at every send. Endpoints and topics are never logged (the bus redaction is by key name; endpoint fields are not
   on it, hence `device:*` is sensitive). The endpoint and `webpush_auth` are secret columns (section 5.1).
3. **Hygiene.** Wake and notification rate limits in the plugin and the app; the app ignores wake content, fetches
   at most once per 30 s and backs off. Topics have >= 128 random bits. **Who can publish** is a G0 check (G0-9):
   does delivery work when the core publishes with its own server token and anonymous publishing is denied? ntfy's
   documentation asks for anonymous write on the UnifiedPush topics, so the answer is not assumed. If it does not
   work, anonymous publishing to push topics is accepted and stated: anyone who learns a topic can publish, which is
   harmless because undecryptable messages are dropped and rate-limited. Devices only read.
4. **Recipients, read state and preferences.** The `app_push` adapter receives the **resolved recipient set** from
   the router, which comes from the core's visibility decision for the bell, and checks it again with the same core
   function at send time ([5.6](#56-not-in-core)). The push carries `notification_id`; reading on any client marks
   it through `notification_user_states`, and the app dismisses the local copy on the next sync. **I1 preferences are
   a per-endpoint mute only**, in `/api/me/preferences` under `notifications.push.*`; per-device preferences and
   quiet hours come in I2. Default binding policy: `app_push` is bound implicitly for endpoints of severity >=
   warning; operators can opt out.
5. **Deeplinks and content.** A `deeplink` is an in-app route of the enrolled origin; no external URL is ever
   opened from a push. Notification endpoints carry a `sensitive` flag (operator-set, default off, owner decision
D-30): for a sensitive
   endpoint the push shows a neutral text and the content only in the app. The opt-in screen states that shown
   notifications are readable by apps with notification-listener access, and by Android's notification history.
6. **Android constraints.** A UnifiedPush broadcast is not an exemption for starting a foreground service from the
   background; the distributor's 5-second raise is unverified (G0-2). `auto` therefore requires background-location
   permission, a battery-optimisation exemption and Android 14 `FOREGROUND_SERVICE_LOCATION`; otherwise the grant is
   `ask`. A force-stopped app receives nothing. Doze: ntfy's instant delivery uses a foreground service (documented).
   Lock screen default `VISIBILITY_PRIVATE`.
7. **Operational prerequisites.** One named owner for the ntfy service (hardening, auth and ACL, version pin,
   backup) before the I1 production rollout (D-12). This is deployment work with its own owner and sits **outside
   G0's exit**. Reachability from outside a private network is D-2 (default: private network only, stated in the
   app; payloads are encrypted either way). A distributor app must be installed on each phone.

## 10. App and native bridge

`DeviceBridge` is a second Capacitor plugin class next to `BackendSwitcherPlugin`. **Every `DeviceBridge` method
checks natively, independent of the Capacitor version, that the call comes from the main frame and that the page
origin equals the enrolled origin;** other callers are refused. `BackendSwitcherPlugin.setServerUrl` gets the same
check and a native confirmation (section 6).

**Framework version.** The app pins the exact Capacitor version, and every update goes through a review. A vendor
advisory of December 2026 reports that embedded frames can call the native bridge in the 8.x and 9.x lines; it lists
8.3.9, 8.7.0 and 9.2.0 as patched and does not list the 7.x line as affected. The fix accepts bridge calls only from
the main frame of allowed origins. G0 decides (G0-10): stay on 7.x with a written risk note, or move to a patched
release and configure the trusted origin. A move goes only to a patched release. The native checks above hold either
way.

| Method | Purpose |
|---|---|
| `getCapabilities()` | `{bridge_api, features[], os_permissions{}}` |
| `beginEnrollment()` / `status()` | pairing (section 6; native confirmation shows the origin), suspended/ready, origin |
| `getGrants()` / `openGrantSettings(capability)` | read device-local grants; opens the native settings screen where the user changes them |
| `getRequestLog()` | the device log for the status list |
| `registerPush()` / `unregisterPush()` | UnifiedPush registration |
| `attachSession(keyId)` | tag a web session with this device |
| `openAssistantSettings()` | hint + deep link (11.3) |

No method switches a grant on, changes an answer mode or sets the origin.

**Version negotiation.** The UI gates a feature on `Capacitor.isPluginAvailable('DeviceBridge')`, the plugin being
active in the capability index, and `bridge_api >= min_bridge_api`. The heartbeat reports the same set, so the server
status list and `unsupported` replies are accurate. **Storage** as in section 6.

| Capability | Android permission(s) | Requested |
|---|---|---|
| push | `POST_NOTIFICATIONS` (API 33) | on the opt-in screen, never at startup |
| location | `ACCESS_FINE_LOCATION`/`ACCESS_COARSE_LOCATION`; for `auto`: `ACCESS_BACKGROUND_LOCATION` (user enables it in system settings), `FOREGROUND_SERVICE`, `FOREGROUND_SERVICE_LOCATION` | when the user switches the grant on; background only when choosing `auto` |
| wifi_name | location permission + location switched on (SSID can read `<unknown ssid>`; exact set per API level is G0-6) | with the grant |
| activity, steps | `ACTIVITY_RECOGNITION` | with the grant |
| battery, network | none (network state permission as needed) | install time |
| voice | `RECORD_AUDIO`, `MODIFY_AUDIO_SETTINGS` | install time declared; runtime on first use |

**PR CI for the app repo** (unit tests including Robolectric for receiver, grant store and component enabling; lint;
debug build) is a G0 deliverable **before** native work; today only the tag-triggered release workflow exists.

## 11. Voice on the phone and the Android assistant role

### 11.1 Voice, client side

The broker that hands out voice tickets and the brain behind the audio pipeline are two things in the AI-Assistant
plugin ([ADR-0010](adr/0010-voice-home.md), [assistant-platform.md](assistant-platform.md)); the audio pipeline stays;
the wall dashboard becomes a client of the broker. The dispatch component stays inside the external voice
pipeline, unchanged. Phone side:

* The voice entry shows only while the capability `voice_assistant` is active for the enrolled origin (the
  capability flag table ships with A2, so I6 needs I2).
* The app requests a ticket: `aud: "voice-session"`, `typ`, `device_id`, `user`, `exp` <= 60 s to connect, single-use
  `jti`, signed with its own key (not the PIN key), connection over `wss` only. `user` is the session's user and
  `device_id` the `device_id` tag of the presenting web session (set by `POST /api/devices/self/sessions`); a
  session without a device tag gets no phone ticket, and request bodies never set `user` or `device_id`. The
  WebSocket goes directly to the voice server; the plugin router does not carry WebSockets.
* **Single use is enforced by the issuer.** The voice server presents the ticket to the assistant plugin
  (`POST …/voice/sessions {ticket}`); the plugin verifies signature, `aud` and `exp`, consumes the `jti` in its own
  table (conditional insert, cluster-safe) and returns a voice-session handle. The voice instance additionally
  accepts only tickets whose `device_id` equals its own client id. The public key is served at
  `GET /api/plugins/<assistant>/voice/jwks` (key id, rotation with overlap); the private key sits in Vault and is
  readable by installed plugins, which the trust model states (security-model section 1, statement 1).
* **Identity in I6 (owner decision D-28).** In I6 an enrolled phone is one more client of the existing voice
  pipeline, at house level, like a wall tablet. The ticket and its consumption by the issuer authenticate device
  and user to the voice server from I6 on. The pipeline's brain stays where it is until the voice channel
  switches to the plugin endpoint.
* **Stated risk until the switch.** A phone has the rights of a wall tablet. Mitigations: a ticket only for a web
  session tagged with an enrolled device; the device unlocked (section 11.3, keyguard); push-to-talk; no PIN
  elevation on phones; the backend and the voice server are reachable only from the private network until the owner decides otherwise (same default as D-2).
* **Identity from the switch (I11 / H4).** The voice-session handle issued since I6 is used by the plugin's brain
  from the switch on. Then the session runs `on_behalf_of = <ticket user>`: a per-user conversation, transcripts
  owned by that user, tool risk capped at `read`. A write call creates **no approval**; the voice answer says
  "open the app" and the user starts the action there. Owner decision D-18 (default: yes), applying from the
  switch. Tablets and home-automation clients get tickets bound to their tablet `client_id` and stay `none` /
  house level, with short transcript retention (default 7 days).
* **External gate for I6, in full.** (1) the push-to-talk message in the voice protocol; (2) ticket verification
  and the JWKS fetch on the voice side; (3) one server-side voice client instance per device **or** a multi-client
  voice server. Item 3 is deployment work outside these repositories with its own owner (D-12); the first phones use
  one instance per phone (D-24). The wake word stays out of scope.
* **No PIN elevation in v1.** Approvals of elevated runs follow the PIN contract (tap plus question hash), never
  voice. Elevation on phones is a later decision with preconditions: PIN client ids bound to accounts and per-device
  keys (D-6).
* `RECORD_AUDIO` and `MODIFY_AUDIO_SETTINGS` are declared; the audio capture module moves into a shared client
  package; foreground only. AudioWorklet and audio focus behaviour is G0-5.

### 11.2 What this part does not own

Broker, ticket signing, JWKS, session handles and brain: part 2. This document fixes only the phone contract above.

### 11.3 Android assistant role

**What the requirement is.** The app must appear in Android's list (Settings, Default apps, Digital assistant app)
only while a plugin uses the feature. The role cannot be requested by an app dialog (`requestable="false"` in the
platform role definition), so **the app never shows its own role-request dialog and never calls a role-request
intent**. Selecting the app stays a user action in system settings.

**Facts from AOSP** (recorded as facts; the G0 checks confirm them on the reference phone):

* A package qualifies for the assistant role only with a `sessionService`, a `recognitionService` and
  `supportsAssist="true"` in its voice-interaction XML.
* An exported `ACTION_ASSIST` activity qualifies on its own, so it stays disabled too.
* The settings intent is `Settings.ACTION_VOICE_INPUT_SETTINGS` first, `ACTION_MANAGE_DEFAULT_APPS_SETTINGS` as the
  fallback. `ACTION_MANAGE_DEFAULT_APP` is a system API and is not used.
* The platform re-evaluates the role on every package change; a holder that stops qualifying loses the role.

**Target variant (A).**

* The `VoiceInteractionService`, its session service, a minimal `RecognitionService` stub, the
  `voice-interaction-service` XML and the ASSIST activity ship in the manifest with `android:enabled="false"`.
* `DeviceBridge` enables or disables them with `PackageManager.setComponentEnabledSetting(…, DONT_KILL_APP)`. **There
  is no extra device-side gate:** the components are enabled whenever the capability `voice_assistant` is active
  for the enrolled origin (declared, flag row active, plugin enabled; section 5.5). A device-local **opt-out** switch
  ("do not offer this app as assistant", native settings) keeps the components disabled; the default is offered.
* **Hysteresis.** The app disables the components only after two consecutive heartbeats without the capability. It
  re-evaluates at start, on foreground and on heartbeat; there is no wake hint from the server.
* If the app currently holds the role, the components are never disabled; the app shows a hint with a deep link to
  the system setting so the user can pick another assistant first.
* The assist session calls `setDisabledShowContext(SHOW_WITH_ASSIST | SHOW_WITH_SCREENSHOT)`, ignores
  `onHandleAssist`/`onHandleScreenshot` and never uploads screen content.
* **Keyguard.** Voice over the lock screen is off in v1 (D-19). When the device is locked, the assist entry shows a
  native "unlock to use the assistant" screen. It never starts `MainActivity` and never shows the WebView, which
  holds a live web session. After unlocking, the normal voice screen is used. G0 keeps an observation item (G0-4f):
  which activity shows over the keyguard on the reference phone.
* The hint and deep link open the system assistant settings: `ACTION_VOICE_INPUT_SETTINGS` first, the default-apps
  screen as the fallback; G0-4e checks which opens the digital-assistant screen on the reference phone.

**G0 items that decide between target and fallback** (reference phone, plus at least one other vendor build if
available):

| Item | Pass | Fail |
|---|---|---|
| G0-4a: listing after runtime enable | the app appears in the digital-assistant list after `setComponentEnabledSetting(ENABLED)` without reinstall or reboot | not listed until reinstall or reboot |
| G0-4b: listing after disable | the app disappears from the list after disable | stays listed |
| G0-4c: disable while holding the role | the system falls back cleanly to its default, no stuck state, no crash | stale or broken selection |
| G0-4d: confirm the AOSP requirement | listing fails without `recognitionService` (stub declared) and works with it | the platform lists without it: record the difference, keep the stub |
| G0-4e: settings intent | the chosen intent opens the digital-assistant screen | opens a wrong or empty screen |
| G0-4f: keyguard observation | note which activity shows over the keyguard; the native unlock screen shows and no WebView starts | the WebView starts: block I7 until fixed |

All of a, b, c passing selects the target variant. Any failure of a, b or c selects the fallback.

**Fallback variant (B, accepted by the owner).** The components ship enabled in the package. The app offers at most
a hint with a deep link to the system assistant settings; it has no dialog of its own. When no plugin provides
`voice_assistant`, the voice session shows a "not configured" state. All other rules (no screen context, keyguard
screen) are unchanged.

## 12. Agent-neutral use

A user, a plugin and an agent call the same API. A user calls it over HTTP with a session; a plugin through
`ctx.devices`, which stamps `plugin:<own id>`; an agent through the core tools `device_request` and
`device_request_status`, which the tool broker runs as a delegated identity (actor `agent:<id>`, `on_behalf_of` =
the human's bare username or `none`). The delegated credential is an in-process act-as handle that never leaves the
process ([ADR-0004](adr/0004-principal-model.md)). The consent allow-list names actors, never asserted strings, and
an agent can never exceed the user it acts for: a grant to an agent serves only requests on behalf of the device's
owner (section 7.2). With `on_behalf_of = none`, `medium` and `high` capabilities are refused
(section 5.3). Agent accounts: [ADR-0005](adr/0005-agent-identity.md); one audit envelope across devices, tools,
secrets and approvals.

## 13. Privacy and security summary

Finding ids: security review C*/H*/M*/L*; architecture review A-B*/A-M*/A-m*; second round S2-*/A2-*. The third
round (S3-*, A3-*) is mapped in [security-model.md, Appendix C](security-model.md#appendix-c-review-3-finding-map);
the rows below that carry third-round ids name the sections of this part.

| Finding | Addressed in |
|---|---|
| C3 values on the bus | 5.4, 8 (no values on the bus, sealed response, content-free event, sensitive topics) |
| C4 server decides consent | 7.2 (device-local authority, server only off, explicit lists, keyed by origin and device) |
| S2-C1 grants not bound to origin | 6, 7.2, 10 (keyed by `(origin, device_id)`, native confirmations, native origin check) |
| S2-M5 `none` device requests | 5.3, 7.2 (refused for medium/high) |
| S2-M6 server-supplied labels | 7.2 (label captured at grant time, "reason (from server)") |
| H1 SSRF via push endpoint | 9.2 |
| H2 stolen session enrolls a device | 6 (fresh web-session, pairing code, native confirmation, notification, cap, expiry) |
| S2-M1, A2-M4 device-key expiry and disabled accounts | 5.7, 6 (`expires_at` and `users.disabled_at` in A1) |
| S2-L1 pairing denial of service | 5.2, 6 (per-source pools, global cap, 8 digits, failure counters) |
| S2-M2 recipients | 5.6, 9.4 (core visibility decision, re-check at send) |
| S2-M3, A2-m4 ntfy publish rights, wake encryption | 9.1, 9.3, ADR-0003 (G0-9) |
| S2-M4 deeplinks, key material | 5.1, 9.2, 9.5 |
| S2-L2 notification exposure | 9.5 (`sensitive` flag, listener statement) |
| S2-M10, A2-m6 framework version | 10 (exact pin, G0-10, native origin check) |
| S2-M14, S2-L3, S2-L5 voice ticket, identity, keyguard | 11.1, 11.3 |
| A2-M1 `ask` and synchronous requests | 5.2, 5.3, 8 (asynchronous requests) |
| A2-M3 mixed-version fence | 5.7 (cluster version gate) |
| A2-M5, A2-m11 capability index, assistant gate | 5.5, 11.3 (flag table, hysteresis, opt-out only) |
| A2-M7 voice external gate | 11.1, 14 |
| A2-m9 device keys in the users API | 5.2 |
| S2-L4, A2-m7 audit chain | 5.1, 7.2 (per device, anchors) |
| H3 self-asserted requester | 5.3, 12 (ctx-bound facade, derived actor) |
| H4 scheduled location | 1, 15 (not in v1) |
| H5 voice ticket and PIN on phones | 11.1 |
| H9 values into transcripts and memory | 8 (tag, coarse summaries; part 2 rules) |
| H12 origin binding, assist data | 6 (origin binding), 11.3 (no assist context, keyguard) |
| sec-M1 audit tamper | 5.1, 7.2 (hash chain per device, device log) |
| sec-M2 push hygiene | 9.2, 9.3, 9.6 |
| sec-M3 cluster races | 8 (conditional updates, revoke wins) |
| sec-M4 fail-closed | 8 and security-model section 5 |
| sec-M5 values are claims | 1 (non-goal) |
| L1 push metadata | 9 and ADR-0003 (accepted) |
| L3 audit visibility | 7.2, 5.2 (owner details, admin counts) |
| A-B3 principal model | 5.3, 12 |
| A-B4 reply path | 8 |
| A-M1 reuse `UserApiKey` | 6, ADR-0002 |
| A-M2 core size | 5.6, ADR-0001 |
| A-M3 static capabilities | 5.5 |
| A-M4 push content | 9.1, ADR-0003 |
| A-M5 audience and preferences | 9.4 |
| A-M6 multi-device, offline | 8 |
| A-M7 versions, CI | 10 |
| A-m1 MariaDB specifics | 5.1, 8 |
| A-m2 allow-list `null` | 5.1, 7.2 |
| A-m3 timing budget | 8 |
| A-m4 gates | 11.1, 14 |
| A-m8 scheduled mode | 15 |
| A-m10 `ctx.requester()` | 5.3 |
| A-m11 wake word narrowing | 1, 2 |
| A-M8 voice homes | 4, 11.1 |
| S3-H2 device-owner predicate | 7.2, 8 step 2, 12 |
| S3-M2 request ownership, reply key | 5.2, 5.3, 8 |
| S3-M5, A3-m6 rollback, late join, disabled accounts | 5.7 |
| S3-H3, A3-M6, S3-M6 phone voice in I6 | 11.1, 14 (D-28) |
| S3-L7 plugin actor grants | 7.2 |
| S3-L9 long-poll waits | 5.2 |
| A3-M1 A1 as its own release | 5, 5.7, 14 |
| A3-m1, A3-m2, A3-m15, A3-m16 noise list, heartbeat index, visibility predicate, `devices.username` | 5.4, 5.2, 5.6, 5.1 |
| A3-m7, A3-m8, A3-m19 D-12 timing, G0 gates, dispatch | 16, 14, 11.1 |

## 14. Increments for this part

Integrated plan, dependencies and verification: [index.md](index.md). Core releases for this part: **A1** (a
release of its own, released when merged; first used by I1) and **A2** (with I2); `min_core_version` of the `device-bridge` plugin is A1 for I1 and A2 for I2. Every increment:
own branch per repo, tests, CI green, CodeQL before the PR, independent review, release per Lyndrix rules, one
merge = one deploy and a check; core changes reach production only after sign-off.

**G0 spikes (reference phone, owner-run, written checklist).**

* **Entry item (D-15):** the reference phone (model and Android version) is named before G0 starts.
* **Trial counts:** percentiles need at least 30 wakes over two nights per condition.
* **Who builds:** the implementation team builds the spike app and the RFC 8291 encryption harness in a `test/`
  branch of the app repository; the owner installs and runs them.
* **Failure path:** if the push spike (G0-1 or G0-3) fails and FCM is unacceptable, the owner decides through D-2 and
  the ADR-0003 revisit.
* **Not in G0's exit:** push-server hardening is deployment work with its own owner, due before the I1 production
  rollout (9.7).

| Id | Spike | Pass | Fail consequence |
|---|---|---|---|
| G0-1 | UnifiedPush/ntfy wake under Doze (screen off, 30+ min; with and without battery exemption; >= 30 wakes over two nights per condition) | p95 wake-to-fetch <= 15 s with exemption | revisit FCM (ADR-0003) |
| G0-2 | Does a UnifiedPush message let a `location` foreground service start from the background; tap-to-share and background location | `auto` possible, or `ask` works every time | `auto` dropped, `ask` only |
| G0-3 | Encrypted messages end to end, notifications **and wakes**: server-side RFC 8291 encryption, ntfy relay of a binary body, connector 3.x decryption and display; an undecryptable message is dropped | notification shows decrypted text; wake triggers a fetch; garbage is dropped | fall back to wake-then-fetch for notifications; revisit ADR-0003 |
| G0-4 | Assistant list behaviour (11.3, items a to f) | per table | fallback variant B |
| G0-5 | `getUserMedia` with manifest permissions; AudioWorklet and audio focus in the remote-loaded page | capture and playback work | voice screen blocked |
| G0-6 | Wi-Fi name permission set on Android 13 and 14; activity and step APIs without Play Services | values returned | capability not offered |
| G0-7 | Crypto: P-256 ECDH, HKDF, AES-GCM with the core's declared dependencies (`pycryptodome`; `cryptography` is not declared in the core requirements) and RFC 8291 in the plugin | round trip with a reference implementation | add a declared dependency (release A2) |
| G0-8 | Credential backup/restore on a new phone | decrypt fails, re-enroll works | adjust backup rules |
| G0-9 | ntfy publish rights: the core publishes with its own token, anonymous publishing is denied, UnifiedPush delivery still works. Test server: a throwaway push server with authentication on a development host, defined in the spike branch by the implementation team; never the production server | delivery works | accept anonymous publishing to push topics and state it (9.3) |
| G0-10 | Framework version decision: stay on 7.x with a written risk note, or move to a patched release and configure the trusted origin | decision recorded; native origin check works either way | n/a (a move goes only to a patched release) |

Also in G0: app PR CI, tag app 0.3.0 after an SSO test, ADR-0001 to 0003 confirmed against the results.

| Increment | Scope and repos | Entry gate | Exit criteria | Tests |
|---|---|---|---|---|
| **I1** push to phone | uses **core release A1** (section 5.7; released on its own when merged); `device-bridge` 0.1 (`min_core_version` = A1; ntfy transport, `app_push`, encrypted payloads and wakes); app `DeviceBridge` (`getCapabilities`, Keystore storage, `PushService`, enrollment, native confirmations for `setServerUrl` and enrollment, native main-frame and origin check); UI device list, per-endpoint push mute; `notification:routed` on the sensitive list; static capability `push` only | for the device-bridge plugin, the app and turning on enrollment: G0 push items (G0-1, G0-3, G0-8, G0-9) passed, G0-10 decided; ntfy owner named; push-server hardening done before the production rollout | a real encrypted notification on the reference phone, read state synced, enrollment and revoke work; device keys expire; **mixed-version test on the HA bench: enrollment refused until every instance runs A1** | server simulator, Robolectric (receiver, key store), device checklist (Doze, offline, ntfy down), mixed-version test |
| **I2** consent and location | **core release A2**: grants, asynchronous request queue with long-poll, sealed response, audit with one chain per device and anchors, `ctx.devices`, `device_capability_flags`; per-device push preferences and quiet hours; status list, native grant settings, `ask` and `auto` | I1 | revoke/offline/denied/rate-limit matrix green on simulator and device; **an `ask` request answered after 2 min succeeds**; origin switch plus re-enroll carries no grant and requests from the new origin are refused; `none` requests for medium/high refused; no value in logs, bus table or backups | simulator (races, revoke in flight), security tests of security-model section 11, device checklist |
| **I2b** more sensors | battery, network, Wi-Fi name, activity, steps; typed schemas in `device-bridge` | I2, G0-6 | each sensor with its permission flow | as I2 |
| **I6** voice on phone | voice screen, ticket client, shared audio package; in the assistant plugin: ticket verification endpoint, JWKS, session handles (used by the plugin's brain only from I11 / H4); the phone is one more client of the existing voice pipeline at house level (D-28); repos: ai-assistant, wall-dashboard, app, UI, plus the external voice stack | I1, I2 (capability flag table) and I3b (not all of I3); **external gate in full** (11.1): push-to-talk message, ticket verification and JWKS fetch, per-device voice instance or multi-client server (owner D-12) | a voice turn on an enrolled, unlocked phone through the existing brain at house level; a replayed ticket is refused; a session without a device tag gets no phone ticket; the voice entry is not reachable over the keyguard (the assist components stay disabled until I7); the native unlock screen is I7 content and an I7 exit criterion | contract test of the ticket (incl. replay across instances), device checklist |
| **I7** assistant role | native assist components, capability-driven enabling with hysteresis and opt-out, native keyguard screen, hint and deep link; needs the flag table from A2 | G0-4 result, I2, I6 | variant A: listing appears and disappears with the capability; over the keyguard the native unlock screen shows and no WebView starts; variant B: not-configured state | Robolectric (component enabling, hysteresis), device checklist |

## 15. Later, not designed further

* **Scheduled (periodic) sensors.** Not in v1. Constraints recorded: one actor, a purpose, an end date of at most
  7 days renewed on the device, a persistent notification while active, never for location without a separate owner
  decision (D-4).
* FCM transport and the embedded FCM distributor (revisit triggers in ADR-0003), iOS, PIN elevation on phones (D-6),
  voice over the lock screen (D-19), `auto` extras beyond location.

## 16. Open decisions for the owner (this part)

| Id | Decision | Default used |
|---|---|---|
| D-1 | May an admin or parent see another adult's or a child's location? | Adults never; children only named parents, confirmed once on the child's device |
| D-2 | Must push work outside a private network? | Private network only first, stated in the app; payloads encrypted either way |
| D-3 | Device-local consent for medium/high capabilities? | Yes (with native confirmations, keyed by origin and device) |
| D-4 | Scheduled location? | Not in v1 |
| D-5 | Background `auto` or `ask`? | `ask` default, `auto` explicit opt-in |
| D-6 | PIN elevation on phones? | Not in v1 |
| D-12 | Owner of ntfy, of the other operated services, of the encrypted backups and of the per-device voice instances? | One named owner each: ntfy before the I1 production rollout; voice instances before I6; runtime, proxy and backups before the I3c rollout |
| D-13 | Location data to the third-party model provider? | Only coarse summaries, opt-in per person |
| D-15 | Reference phone (model, Android version) and who runs the on-device tests? | **G0 entry item**: the owner's phone, written checklist; the implementation team builds the spike, the owner runs it |
| D-18 | Phone voice runs in the name of the phone's user (own conversation, read level, a write call creates no approval) instead of house level, from the switch of the voice channel to the plugin endpoint (I11 / H4) | Yes, from the switch |
| D-19 | Voice over the lock screen | Off in v1 (native unlock screen) |
| D-24 | Voice instances: one per phone for the first phones, or a multi-client voice server first | One per phone |
| D-28 | Phone voice in I6: through the existing voice pipeline at house level like a tablet; per-user behaviour (D-18) from the switch to the plugin endpoint. Alternatives: a minimal plugin brain already in I6 (read-level platform tools only, no house control until I4b), or phones wait for I11 | Existing pipeline, house level |
| D-30 | Infrastructure notifications in pushes: show content, or neutral text by default for infrastructure endpoints | Show content (`sensitive` off by default) |
