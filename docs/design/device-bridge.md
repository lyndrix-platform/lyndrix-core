# Device Bridge: push, on-demand device sensors, voice on the phone

> **Design proposal, revision 2. Reviewed, not implemented.** Written 2026-12-12 against core 1.13.2 (API 1.15),
> `lyndrix-app` 0.3.0 (untagged) and `lyndrix-ui` 1.12.x. Revision 1 went through a security and an architecture
> review; every finding was decided. Part 1 of the design set; the integrated phase plan, verification and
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
   plugin uses the feature.
5. All APIs are agent-neutral: a user, a plugin and an agent call the same API as different principals
   (section 12). Nothing is specific to the external agent.

**Non-goals (explicit)**

* **Wake word on the phone is out of scope.** The assignment says "wake/push-to-talk"; this design narrows it to
  the assistant gesture plus push-to-talk. Third-party apps have no system hotword, and an always-on microphone
  is excluded.
* **Scheduled (periodic) sensor mode is not part of v1** (section 15).
* **No PIN elevation on phones in v1** (section 11).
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
| The assistant by voice on the phone: push-to-talk, speech-to-text, dispatch, text-to-speech | 11 (client side), [ADR-0010](adr/0010-voice-home.md) | I6 |
| Wake word | out of scope, replaced by assistant gesture + push-to-talk (1, 11) | I6, I7 |
| PIN elevation "as before" | not on phones in v1 (11, D-6) | later |
| Assistant role: app appears in the system assistant list only while a plugin uses the feature; no dialog of its own | 11.3 | G0, I7 |
| Core stays thin | 5, [ADR-0001](adr/0001-device-registry-and-consent-in-core.md) | I1 |
| Plugins declare device capabilities; app activates only what is requested and granted | 5.5, 7 | I1, I2 |
| Opt-in per sensor, revocable, audit, no background tracking | 7, 8, security-model 7 | I2 |
| Push self-hosted preferred, FCM optional, with reasons | 9, [ADR-0003](adr/0003-push-transport.md) | G0, I1 |
| Reuse app 0.3.0, dispatch, PIN approval, STT/TTS | 3, 11 | I1, I6 |
| Agent-neutral APIs (North Star) | 12, [ADR-0004](adr/0004-principal-model.md) | I1, I2 |

## 3. Current state (facts)

| Area | Fact (verified on `origin/main`) |
|---|---|
| Notifications | `ctx.notify` emits `notification:routed`; the router fans out one `OutboundMessage` per bound provider (`notification_router/logic/router_service.py`). `OutboundMessage` has a target provider and channel, no recipient; the router passes only `endpoint_name`, `notification_id` and `lyndrix_payload` in `metadata`. The store has per-user targeting (`NotificationRow.user_id`) and per-user read state (`notification_user_states`). No push code exists. |
| Devices and keys | No device concept. A login is a `UserApiKey` row labelled `web-session ·` (`api_key_service.py`); the table has no kind and no expiry column. The token sits in the WebView's `localStorage`; native code cannot read it. |
| Bus | The bus logs payloads at INFO with name-based redaction; its sensitive-topic list holds two exact vault topics (`app/core/bus.py`). Bridged cluster events persist in `cluster_events` for 1 h (`cluster/logic/drivers/db.py`). `ctx.request` is local only. |
| Capabilities | `ModuleManifest` has no device field; unknown fields are dropped by older cores (`getattr`-guard). Precedents: `panels`, `ai_instructions_route`, `register_nav_entries` (per instance). |
| App | Capacitor 7 (`^7.0.0`), remote-loaded UI, `BackendSwitcherPlugin` (`getServerUrl`, `setServerUrl`, `resetServerUrl`, `getInfo`: version only). Only `INTERNET` declared, `allowBackup="true"`. Tags are `v0.2.0` and `v0.2.1`; 0.3.0 is not tagged. The only workflow is `release.yml` (tag-triggered); unit tests never run on PRs. |
| Voice | Tablet clients are server-side instances per `client_id`; wake word is server-side; no push-to-talk message in protocol v0. A session endpoint `POST /jarvis/session` exists in the wall-dashboard plugin. |
| PIN elevation | The PIN approval plugin and the voice-side code exist and are released; the elevation path is not configured end to end (the voice side has no keys). **PIN elevation is not in use**, and this design does not rely on it. |
| AI-Assistant plugin | Claude Code in a sandboxed runner, text chat; no voice code. Its role in this design: [assistant-platform.md](assistant-platform.md). |

## 4. Architecture

```
 callers                                                     phone (lyndrix-app)
 -------                                                     -------------------------------------
 user (web/app)  --HTTP-->  +--------------- core `devices` component -----------------+
 plugin (ctx.devices)  ---> | registry, device key kind, push endpoint record, grants, |<--HTTPS, device key
 agent (HTTP, delegated     | request queue, audit, capability index, router audience  |   (/api/devices/self/*)
        token)  ----------> | metadata; events device:wake_needed / device:answered    |
                            +-------+---------------------------------+----------------+   native DeviceBridge
                                    | local event device:wake_needed  | notification store   - key in Keystore file
                                    v                                 v (existing)           - PushService (UnifiedPush)
              plugin `device-bridge`: push transport(s),           notifications,           - request worker
              `app_push` adapter (audience), typed sensor facade   notification_user_states - local grants + log
                                                                                              - assist components
  AI-Assistant plugin: voice session broker (tickets) + brain endpoint  ---- wss + ticket ---> phone voice screen
```

| Place | Holds | Does not hold |
|---|---|---|
| Core `devices` component | registry, device credential kind, push endpoint record, grants, request queue, audit, capability index, `ctx.devices` + HTTP facade, router audience metadata | inbox, push transport ABC, schedules, sensor schemas, voice |
| Plugin `device-bridge` | push transport(s) (ntfy/UnifiedPush), `app_push` gateway adapter, typed sensor facade and schemas for other plugins | consent state, credentials |
| App (native + remote UI) | key storage per origin, UnifiedPush `PushService`, request worker, device-local grants and request log, status list UI, assist components | server-side policy |
| AI-Assistant plugin | voice session broker (tickets) and the brain (OpenAI-compatible endpoint), per [ADR-0010](adr/0010-voice-home.md) | device state |

No `voice-bridge` plugin exists. No plugin may need another plugin: every consumer treats `no_device` and
`no_transport` as normal answers.

## 5. Core component `devices` (core API bump A)

Layout per the canonical anatomy: `app/core/components/devices/{model,logic,api}`, one service singleton, router
registered in `main.py`, tables created with `ensure_table_once` under `db_instance.advisory_lock("lyndrix_bootstrap")`.
Bump A is the only core API change of this part; it is extended additively in I2. Trust model and principal model:
[security-model.md](security-model.md) sections 1 and 2 ("installed plugins are trusted code; consent protects
users against legitimate plugins over-asking, other users and agents").

### 5.1 Data model (no inbox table)

| Table | Columns (type, constraint) |
|---|---|
| `devices` | `id` CHAR(36) PK; `user_id` VARCHAR(100) idx; `name` VARCHAR(100); `platform` VARCHAR(16); `app_version` VARCHAR(32); `bridge_api` INT; `features` JSON; `os_permissions` JSON; `key_id` INT UNIQUE FK `user_api_keys.id`; `is_primary` BOOL; `created_at`, `last_seen_at` DATETIME; `revoked_at` DATETIME NULL |
| `device_pairings` | `id` CHAR(36) PK; `code_hash` CHAR(64); `secret_hash` CHAR(64); `name`, `platform`, `app_version`; `user_id` NULL until confirmed; `state` (`open`/`confirmed`/`done`/`expired`); `attempts` INT; `expires_at` (5 min) |
| `device_push_endpoints` | PK (`device_id` FK, `provider` VARCHAR(32)); `endpoint` TEXT (secret, never logged); `webpush_pub` VARCHAR(128), `webpush_auth` VARCHAR(48) (payload-encryption key material of the device, public part and auth secret as RFC 8291 defines them); `updated_at` |
| `device_grants` | PK (`device_id` FK, `capability` VARCHAR(64), `actor` VARCHAR(190)); `state` (`requested`/`off`/`on`); `mode` (`ask`/`auto`); `reported_at`; `updated_at`. No NULL allow-list exists: one row per actor. `on` is a cache of what the device reported. |
| `device_requests` | `id` CHAR(36) PK; `device_id` FK; `capability`; `params` JSON; `actor`, `on_behalf_of`; `reply_pub` VARBINARY(65) (waiter's ephemeral public key); `state` (`pending`, `delivered`, `answered`, `consumed`, `denied`, `expired`); `outcome` VARCHAR(24); `response` MEDIUMBLOB NULL (sealed, section 8); `created_at`, `expires_at`; idx (`actor`, `created_at`), (`device_id`, `capability`, `created_at`) |
| `device_audit` | `id` BIGINT PK; `device_id`, `seq` BIGINT with UNIQUE (`device_id`, `seq`); the audit envelope `ts, actor, on_behalf_of, channel, workspace, action, target, outcome, request_id`; `prev_hash`, `row_hash` CHAR(64) (hash chain, verified daily by the leader). **Never contains values.** |

`user_api_keys` gains two additive columns: `kind` (NULL = ordinary key, `device`) and `device_id` (tags web
sessions created inside the app, section 6). Children are deleted before the device row (FK order); purges run as
leader jobs in committed batches under `DB_STATEMENT_TIMEOUT_SECONDS`. Retention, backups and "forget me":
security-model section 8.

### 5.2 REST API

"Session" = a `web-session` identity of a human. "Principal" = any authenticated user, delegated agent token or plugin
route identity; the actor is derived by the core ([ADR-0004](adr/0004-principal-model.md)).

| Method and path | Who may call | Purpose |
|---|---|---|
| `POST /api/devices/enroll/begin` | public, rate limited, capped open rows | native layer starts a pairing; returns `pairing_id` and the code shown only in native UI |
| `POST /api/devices/enroll/confirm {code}` | session, login <= 10 min old, human, not Basic, not scoped | binds the pairing to the user |
| `POST /api/devices/enroll/complete` | public, proves knowledge of the pairing secret | returns `device_id` and the device key once, to native code |
| `GET /api/devices`, `PATCH`/`DELETE /api/devices/{id}` | owner session; admin may list and revoke only | list, rename, set primary, revoke |
| `GET /api/devices/capabilities` | any session | capability index: label, risk class, modes, `requested_by[]` with reasons, `min_bridge_api` |
| `GET /api/devices/{id}/grants` | owner | per-capability, per-actor grant view (server cache + `reported_at`) |
| `PUT /api/devices/{id}/grants` | owner | instant `off` for any capability; `on` is accepted only for `low`-risk capabilities and refused for `medium`/`high` (those are switched on on the device, section 7.2) |
| `GET /api/devices/{id}/audit` | owner sees details; admin sees counts only | status history |
| `POST /api/devices/requests` | principal with `device:request` and a grant | one request (the HTTP facade); blocks up to `timeout` <= 45 s and returns the result |
| `PUT /api/devices/self/push` | device key | register or replace the push endpoint (validated, section 9) |
| `POST /api/devices/self/heartbeat` | device key | app version, `getCapabilities()` result, OS permission state, device-local grants and the device log digest |
| `GET /api/devices/self/pending` | device key | pending sensor requests for this device |
| `POST /api/devices/self/requests/{id}/response` | device key | answer or refuse (grant re-checked in the update) |
| `GET /api/devices/self/notifications` , `POST /api/devices/self/notifications/{id}/read` | device key | catch-up view over the existing notification store; read marks `notification_user_states` |
| `POST /api/devices/self/sessions` | device key | tag a web session of the same user with this `device_id` |
| `POST /api/devices/self/rotate` | device key | rotate the device key |

New permissions (names indicative): `device:request` (consumers), `device:manage` (admin list/revoke).

### 5.3 Facades

* **In-process:** `ctx.devices` (a ctx-bound facade; there is no module-level facade). It stamps `plugin:<own id>`
  as actor; the caller never passes an actor. `await ctx.devices.request(user=…|device_id=…, capability, params,
  select="primary", timeout=45)` returns `DeviceReply(status, value)`; `ctx.devices.list_for_user(user)`;
  `ctx.register_push_provider(provider_id)` only tells the core that a provider exists (to answer `no_transport`
  without waiting). Guard with `getattr(ctx, "devices", None)` on older cores.
* **HTTP:** `POST /api/devices/requests` for authenticated principals, including agents with a delegated token
  (`actor = agent:<id>`, `on_behalf_of = user:<name>`).

### 5.4 Events

| Topic | Scope | Payload |
|---|---|---|
| `device:wake_needed` | **local** (emitted by the instance that queued the request; no N-fold wakes) | `{device_id, hint}` |
| `device:answered` | cluster | `{request_id}` only: content-free |
| `device:capabilities_changed` | local | `{}` |

All `device:*` topics go on the bus's sensitive-topic list (payload never logged). The current list matches exact
topics, so bump A adds prefix matching. Sensor values never travel on the bus.

### 5.5 Capability index

Manifest field `device_capabilities=[{"id": "location", "reason": "…", "modes": ["ask"], "min_bridge_api": 2}]`
(static reason text) plus the runtime call `ctx.set_device_capability(id, active)`. The index is the intersection
**declared and active and plugin enabled**. Runtime flags are per instance, so a plugin calls it on every instance
from its own shared configuration (the `register_nav_entries` pattern). Core vocabulary: `push`, `voice_assistant`,
sensor ids; other ids are open strings. `min_bridge_api` and `min_app_version` let the app and UI hide what an old
APK cannot do. The app re-evaluates at start, on foreground and on each heartbeat; `device:capabilities_changed`
produces a content-free wake hint to devices.

### 5.6 Not in core

No inbox (push content refers to the notification store), no `PushTransport` ABC (the transport plugin handles
`device:wake_needed`), no scheduled mode, no sensor schemas, no voice, no value cache. The router gets one additive
change: it passes `required_permission` (from the resolved endpoint state) and the targeted `user_id` (if any) to
adapters in `OutboundMessage.metadata`.

## 6. Device credential and enrollment

Decision: [ADR-0002](adr/0002-device-credential.md). A device is a `UserApiKey` row of reserved kind `device`,
scope `device:self`, no session max age, referenced by `devices.key_id`. `authenticate_request` refuses device-kind
keys outside `/api/devices/self/*` and accepts only device-kind keys there. A device key never mints keys, never
calls plugin routes. It expires 90 days after the last heartbeat, and when its user is disabled.

**Pairing sequence** (maximum 5 devices per user, a setting):

1. The user opens Device and privacy in the app and taps "Enroll this phone". The UI asks the native `DeviceBridge`
   to begin; native checks that the stored origin matches the loaded origin.
2. Native calls `POST /enroll/begin {name, platform, app_version, secret_hash}`. The server stores a pairing row
   (5 min TTL) and returns `pairing_id` and a 6-digit code. Native shows the code in its own dialog; the code is
   never handed to the WebView.
3. The user types the code into the web form. The UI calls `POST /enroll/confirm {code}` with the web session. The
   server accepts only a human `web-session` identity, created <= 10 min ago (otherwise the UI asks for a fresh
   login); not Basic, not a scoped or non-session key, not an agent or bot account.
4. Native polls `POST /enroll/complete {pairing_id, secret}`. After confirmation the server creates the key row and
   the device, returns `device_id` and the key once to native code, and notifies the user's other devices and the
   bell ("A new device was added").
5. Native stores the key (below). The WebView never sees it. After login in the app, the UI asks native to
   `POST /self/sessions` for the new session key, tagging it with the `device_id`; revoking the device ends those
   sessions.

The confirm form shows the device name and platform from the pairing row and the fixed text "Only enter a code that this
phone is showing right now"; this is the defence against an attacker who starts a pairing on their own device and
talks the user into typing the code. The route checks the identity's `is_session` and `issued_at` fields
([security-model.md](security-model.md) section 2; the session marker on `ApiIdentity` is part of bump A).

Limit stated honestly: the code proves a human holds the enrolling app instance; an attacker with a fresh stolen
session who also runs their own client can still enroll. The compensating controls are the fresh-login rule, the
notification to every other device, the device cap, per-source rate limits on the public routes and one-click revoke.
Basic auth is excluded from enrollment (D-10).

**Origin binding in the app.** The key is stored per backend origin (exact scheme, host, port), as an Android
Keystore AES-GCM key plus an own encrypted file, excluded from backup (`dataExtractionRules`/`fullBackupContent`);
`EncryptedSharedPreferences` is deprecated and not used. Native code sends the key only to that origin, with its own
HTTP client, never through the WebView. `BackendSwitcher.setServerUrl` suspends the `DeviceBridge` (no heartbeat,
no push registration, no request handling) until the user re-enrolls on the new origin. A failed decryption (restore
on another phone) means re-enroll.

## 7. Consent model

### 7.1 Risk classes

| Capability | Risk | Default answer mode | Notes |
|---|---|---|---|
| `push` | low | n/a | per-endpoint preferences, section 9 |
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
* **Per (device, capability, actor)**, always an explicit list; `null` does not exist. A plugin or agent that newly
  declares a capability appears as *requested*, never as granted.
* **Two answer modes.** `ask`: the request raises a notification on the phone; the user taps to share; the read
  happens in the foreground and always works. `auto`: answered silently in the background; needs the OS
  prerequisites in section 9.5 and is shown as such; otherwise the grant falls back to `ask`.
* **Local notification.** Every served `high` request raises a notification on the device that the server cannot
  suppress: "Location shared with <actor> for <on behalf of>".
* **Device log.** The device keeps a local log of every request it served or refused (ground truth for the status
  list). The server audit is hash-chained; the heartbeat carries a digest and a mismatch raises a notification.
* **Admins** list and revoke devices (revoke = off); they never switch on a grant or read another person's values;
  they see counts only. Whether parents may see a child's location is owner decision D-1 (default: adults never,
  children only named parents confirmed once on the child's device and visible to the child).

### 7.3 Status list (Settings, Device and privacy)

One card per capability: shared on/off, Android permission state, mode, last request (time, actor, on behalf of,
outcome), plugins that request it with their reasons. Below: device list (rename, primary, revoke), the device log,
and "disable everything". The list and audit are also reachable in the browser UI; only the OS part is native.

## 8. Request and response path

Normative: values never travel on the bus and are never logged.

Sequence for one location request:

1. Caller: `ctx.devices.request(user="alice", capability="location", select="primary")` (or HTTP). The core derives
   actor and `on_behalf_of`.
2. Checks, in the request transaction: user has devices; device selected (`device_id` | `primary` | `most_recent`);
   `no_device` immediately if the device has no push endpoint, or its last heartbeat is older than the setting;
   `no_transport` if no provider is registered; `no_consent` if no grant row is `on` for this actor; `rate_limited`
   from request rows (per (device, capability) and per actor, counted in the table, so cluster-correct).
3. The waiter creates an **ephemeral key pair** (P-256) in memory and the row is inserted `pending` with `reply_pub`,
   TTL 60 s. The instance emits `device:wake_needed` locally; the transport plugin sends a content-free wake.
4. The app `PushService` ignores ping content, fetches at most once per 30 s, calls `GET /self/pending`, re-checks
   its local grant and the OS permission, shows the `ask` notification or reads in `auto`, and posts the answer
   (the state moves `pending` to `delivered` on first fetch).
5. The instance that receives the answer runs one conditional `UPDATE … SET state='answered', response=<sealed>
   WHERE id=? AND state='delivered' AND device_id=? AND <grant for this actor is still on>` and checks the rowcount.
   The value is sealed to `reply_pub` (ECDH P-256, HKDF, AES-GCM, request id as context), so the row holds no
   plaintext. It then emits the cluster event `device:answered {request_id}`.
6. The waiter wakes on the event (low-rate polling as fallback), and in one transaction reads the row and runs
   `UPDATE … SET response=NULL, state='consumed' WHERE id=? AND state='answered'`; rowcount 1 means it owns the value.
   It unseals in memory and returns `DeviceReply(ok, value)`.
7. The leader purges every minute: expired rows lose `response`; TTL equals the request TTL. A lost waiter means
   `timeout`: the value is unrecoverable by design.

Honest limit: sealing protects the row, backups, the cluster event table and other readers of the database. The
receiving instance sees the plaintext in memory, and an installed plugin is trusted code (security-model section 1).

**Result codes:** `ok`, `denied` (user refused or revoked in flight), `no_consent`, `no_device`, `no_transport`,
`timeout`, `rate_limited`, `unsupported` (app too old). **Fail closed:** database unreachable gives `no_consent`;
an offline device gives `timeout`, never a last known fix unless the device marked its own value (security-model section 5 holds the
rule set). **Races** follow security-model section 6: each transition is one
conditional `UPDATE` with a rowcount check, retried on 1020/1205/1213; revoke wins (the answer update re-checks the
grant and discards late values); no per-instance grant caches.

**Timing budget** (targets, measured in G0): wake delivered and fetched <= 15 s (p95), device read <= 20 s, consumer
timeout 45 s, request TTL 60 s. **Multi-device:** one device answers per request (`select`); no broadcast.
Values handed to an assistant are tagged `sensitivity: personal_location` and handled per
[assistant-platform.md](assistant-platform.md) (coarse summaries only in transcripts, never in memory).

## 9. Push

Decision: [ADR-0003](adr/0003-push-transport.md). UnifiedPush with a self-hosted ntfy server; FCM deferred.

1. **Two payload kinds.** Notifications go as an RFC 8291 (Web Push) encrypted payload to the device's registered
   key, <= 4096 bytes: `{notification_id, title, body (truncated), deeplink, importance}`; the provider sees
   ciphertext and timing only, and the phone can display without a fetch. Sensor requests stay **content-free wake
   plus HTTPS fetch**. The core stores no push content.
2. **Endpoint validation (SSRF).** `https` only; host must be on the operator-configured push-server list for the
   provider; no redirects, no userinfo or IP literals; response body ignored; 2 s timeout; checked at registration and
   at every send. Endpoints and topics are never logged (the bus redaction is by key name; endpoint fields are not
   on it, hence `device:*` is sensitive).
3. **Hygiene.** Wake and notification rate limits in the plugin and the app; the app ignores ping content for sensor
   wakes, fetches at most once per 30 s and backs off. Topics have >= 128 random bits; ntfy ACL: core write-only,
   device read-only.
4. **Read state and preferences.** The push carries `notification_id`; reading on any client marks it through
   `notification_user_states`, and the app dismisses the local copy on the next sync. Per-user push preferences live in
   `/api/me/preferences` under `notifications.push.*`, per endpoint and per device, with quiet hours. Default binding
   policy: `app_push` is bound implicitly for endpoints of severity >= warning; operators can opt out. The adapter
   resolves recipients itself (users holding the required permission, minus personal mutes, with a device and push
   grant).
5. **Android constraints.** A UnifiedPush broadcast is not an exemption for starting a foreground service from the
   background; the distributor's 5-second raise is unverified (G0-2). `auto` therefore requires background-location
   permission, a battery-optimisation exemption and Android 14 `FOREGROUND_SERVICE_LOCATION`; otherwise the grant is
   `ask`. A force-stopped app receives nothing. Doze: ntfy's instant delivery uses a foreground service (documented).
   Lock screen default `VISIBILITY_PRIVATE`; endpoints marked sensitive show no content.
6. **Operational prerequisites.** One named owner for the ntfy service (hardening, auth and ACL, version pin,
   backup) before I1 (D-12); reachability from outside the home network is D-2 (default: internal only, stated in
   the app; payloads are encrypted either way). A distributor app must be installed on each phone.

## 10. App and native bridge

`DeviceBridge` is a second Capacitor plugin class next to `BackendSwitcherPlugin`; the Capacitor version is pinned
(a newer release adds an origin check for WebView permission requests that affects the switchable origin).

| Method | Purpose |
|---|---|
| `getCapabilities()` | `{bridge_api, features[], os_permissions{}}` |
| `beginEnrollment()` / `status()` | pairing (section 6), suspended/ready, origin |
| `getGrants()` / `openGrantSettings(capability)` | device-local grants; opens the native settings screen |
| `getRequestLog()` | the device log for the status list |
| `registerPush()` / `unregisterPush()` | UnifiedPush registration |
| `attachSession(keyId)` | tag a web session with this device |
| `openAssistantSettings()` | hint + deep link (11.3) |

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
the wall dashboard becomes a client of the broker. Phone side:

* The voice entry shows only while the capability `voice_assistant` is active and the user enabled it on this device.
* The app requests a ticket: `aud: "voice-session"`, `typ`, `device_id`, `user`, `exp` <= 60 s to connect, single-use
  `jti`, signed with its own key (not the PIN key), connection over `wss` only. The WebSocket goes directly to the
  voice server; the plugin router does not carry WebSockets.
* Push-to-talk needs an additive protocol message in the voice stack: an **external entry gate for I6**, coordinated
  with its owners. The wake word stays out of scope.
* **House and read level only; no PIN elevation in v1.** Approvals of elevated runs follow the PIN contract (tap plus
  question hash), never voice. Elevation on phones is a later decision with preconditions: PIN client ids bound to
  accounts and per-device keys (D-6).
* `RECORD_AUDIO` and `MODIFY_AUDIO_SETTINGS` are declared; the audio capture module moves into a shared client
  package; foreground only. AudioWorklet and audio focus behaviour is G0-5.

### 11.2 What this part does not own

Broker, ticket signing and brain: part 2. This document fixes only the phone contract above.

### 11.3 Android assistant role

**What the requirement is.** The app must appear in Android's list (Settings, Default apps, Digital assistant app)
only while a plugin uses the feature. The role cannot be requested by an app dialog (`requestable="false"` in the
platform role definition), so **the app never shows its own role-request dialog and never calls a role-request
intent**. Selecting the app stays a user action in system settings.

**Target variant (A).**

* The `VoiceInteractionService`, its session service, the `voice-interaction-service` XML and the ASSIST activity
  ship in the manifest with `android:enabled="false"`.
* `DeviceBridge` enables or disables them with `PackageManager.setComponentEnabledSetting(…, DONT_KILL_APP)`, driven by
  the runtime capability `voice_assistant` (declared and active and plugin enabled), evaluated at app start and on a
  capability-index change. A device-side opt-in remains as a plain switch in the app's native settings: it decides
  whether the components are enabled on this device and is not a prerequisite dialog.
* If the app currently holds the role, the components are never disabled; the app shows a hint with a deep link to
  the system setting so the user can pick another assistant first.
* A minimal `RecognitionService` stub is declared (the platform comment lists `recognitionService`; whether it is
  required for listing is a spike result).
* The assist session calls `setDisabledShowContext(SHOW_WITH_ASSIST | SHOW_WITH_SCREENSHOT)`, ignores
  `onHandleAssist`/`onHandleScreenshot`, never uploads screen content, and over the keyguard offers house/read level
  only. It starts `MainActivity` with an extra through `startAssistantActivity`.
* The hint and deep link opens the system assistant settings. Which intent is right (`Settings.ACTION_VOICE_INPUT_SETTINGS`
  or the default-apps screen `Settings.ACTION_MANAGE_DEFAULT_APPS_SETTINGS`) is spike G0-4; the app uses the one that
  opens the digital-assistant screen on the reference phone and falls back to the other.

**G0 spike items that decide between target and fallback** (reference phone, plus at least one other vendor build if
available):

| Item | Pass | Fail |
|---|---|---|
| G0-4a: listing after runtime enable | the app appears in the digital-assistant list after `setComponentEnabledSetting(ENABLED)` without reinstall or reboot | not listed until reinstall or reboot |
| G0-4b: listing after disable | the app disappears from the list after disable | stays listed |
| G0-4c: disable while holding the role | the system falls back cleanly to its default, no stuck state, no crash | stale or broken selection |
| G0-4d: `RecognitionService` stub | answer recorded: listing works with and without the stub (declare it if either is required) | n/a (either result is informative) |
| G0-4e: settings intent | the chosen intent opens the digital-assistant screen | opens a wrong or empty screen |

All of a, b, c passing selects the target variant. Any failure of a, b or c selects the fallback.

**Fallback variant (B, accepted by the owner).** The components ship enabled in the package. The app offers at most
a hint with a deep link to the system assistant settings; it has no dialog of its own. When no plugin provides
`voice_assistant`, the voice session shows a "not configured" state. All other rules (no screen context, keyguard
limits) are unchanged.

## 12. Agent-neutral use

A user, a plugin and an agent call the same API. A user calls it over HTTP with a session; a plugin through
`ctx.devices`, which stamps `plugin:<own id>`; an agent over HTTP with a **delegated token** (`actor = agent:<id>`,
`on_behalf_of = user:<name>`, scopes, expiry <= 15 min) that the owning plugin mints. The consent allow-list names
actors, never asserted strings, and an agent can never exceed the user it acts for. Agents reach devices through
the HTTP facade, not a plugin facade. Principal model: [ADR-0004](adr/0004-principal-model.md); agent accounts:
[ADR-0005](adr/0005-agent-identity.md); one audit envelope across devices, tools, secrets and approvals.

## 13. Privacy and security summary

Finding ids: security review C*/H*/M*/L*; architecture review A-B*/A-M*/A-m*.

| Finding | Addressed in |
|---|---|
| C3 values on the bus | 5.4, 8 (no values on the bus, sealed response, content-free event, sensitive topics) |
| C4 server decides consent | 7.2 (device-local authority, server only off, explicit lists) |
| H1 SSRF via push endpoint | 9.2 |
| H2 stolen session enrolls a device | 6 (fresh web-session, pairing code, notification, cap, expiry) |
| H3 self-asserted requester | 5.3, 12 (ctx-bound facade, derived actor) |
| H4 scheduled location | 1, 15 (not in v1) |
| H5 voice ticket and PIN on phones | 11.1 |
| H9 values into transcripts and memory | 8 (tag, coarse summaries; part 2 rules) |
| H12 origin binding, assist data | 6 (origin binding), 11.3 (no assist context) |
| sec-M1 audit tamper | 5.1, 7.2 (hash chain, device log) |
| sec-M2 push hygiene | 9.2, 9.3, 9.5 |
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

## 14. Increments for this part

Integrated plan, dependencies and verification: [index.md](index.md). Core API change: **bump A only**. Every
increment: own branch per repo, tests, CI green, CodeQL before the PR, independent review, release per Lyndrix
rules, one merge = one deploy and a check; core changes reach production only after sign-off.

**G0 spikes (reference phone, owner-run, written checklist; D-15).**

| Id | Spike | Pass | Fail consequence |
|---|---|---|---|
| G0-1 | UnifiedPush/ntfy wake under Doze (screen off, 30+ min; with and without battery exemption) | p95 wake-to-fetch <= 15 s with exemption | revisit FCM (ADR-0003) |
| G0-2 | Does a UnifiedPush message let a `location` foreground service start from the background; tap-to-share and background location | `auto` possible, or `ask` works every time | `auto` dropped, `ask` only |
| G0-3 | Encrypted payload end to end: server-side RFC 8291 encryption, ntfy relay of a binary body, connector 3.x decryption and display | notification shows decrypted text | fall back to wake-then-fetch for notifications |
| G0-4 | Assistant list behaviour (11.3, items a to e) | per table | fallback variant B |
| G0-5 | `getUserMedia` with manifest permissions; AudioWorklet and audio focus in the remote-loaded page | capture and playback work | voice screen blocked |
| G0-6 | Wi-Fi name permission set on Android 13 and 14; activity and step APIs without Play Services | values returned | capability not offered |
| G0-7 | Crypto: P-256 ECDH, HKDF, AES-GCM with the core's declared dependencies (`pycryptodome`; `cryptography` is not declared in the core requirements) and RFC 8291 in the plugin | round trip with a reference implementation | add a declared dependency (bump A) |
| G0-8 | Credential backup/restore on a new phone | decrypt fails, re-enroll works | adjust backup rules |

Also in G0: app PR CI, tag app 0.3.0 after an SSO test, ntfy hardening (a separate infrastructure change),
ADR-0001 to ADR-0004 accepted.

| Increment | Scope and repos | Entry gate | Exit criteria | Tests |
|---|---|---|---|---|
| **I1** push to phone | core bump A (registry, key kind, endpoint record, capability index, router audience metadata); `device-bridge` 0.1 (ntfy transport, `app_push`, encrypted payload); app `DeviceBridge` (`getCapabilities`, Keystore storage, `PushService`, enrollment); UI device list, push preferences | G0 passed, ntfy owner named | a real encrypted notification on the reference phone, read state synced, enrollment and revoke work | server simulator, Robolectric (receiver, key store), device checklist (Doze, offline, ntfy down) |
| **I2** consent and location | grants, request queue, sealed response, audit with hash chain, status list, native grant settings, `ask` and `auto` | I1 | revoke/offline/denied/rate-limit matrix green on simulator and device; no value in logs, bus table or backups | simulator (races, revoke in flight), security tests of security-model section 11, device checklist |
| **I2b** more sensors | battery, network, Wi-Fi name, activity, steps; typed schemas in `device-bridge` | I2, G0-6 | each sensor with its permission flow | as I2 |
| **I6** voice on phone | voice screen, ticket client, shared audio package | **external gate:** push-to-talk message in the voice stack; broker in the AI-Assistant plugin (part 2) | a voice turn on the phone at house/read level | contract test of the ticket, device checklist |
| **I7** assistant role | native assist components, capability-driven enabling or the fallback, hint and deep link | G0-4 result, I6 | variant A: listing appears and disappears with the capability; variant B: not-configured state | Robolectric (component enabling), device checklist |

## 15. Later, not designed further

* **Scheduled (periodic) sensors.** Not in v1. Constraints recorded: one actor, a purpose, an end date of at most
  7 days renewed on the device, a persistent notification while active, never for location without a separate owner
  decision (D-4).
* FCM transport (revisit triggers in ADR-0003), iOS, PIN elevation on phones (D-6), `auto` extras beyond location.

## 16. Open decisions for the owner (this part)

| Id | Decision | Default used |
|---|---|---|
| D-1 | May an admin or parent see another adult's or a child's location? | Adults never; children only named parents, confirmed once on the child's device |
| D-2 | Must push work outside the home network? | Internal only first, stated in the app; payloads encrypted either way |
| D-3 | Device-local consent for medium/high capabilities? | Yes |
| D-4 | Scheduled location? | Not in v1 |
| D-5 | Background `auto` or `ask`? | `ask` default, `auto` explicit opt-in |
| D-6 | PIN elevation on phones? | Not in v1 |
| D-12 | Owner of ntfy (and of the other operated services)? | One named owner before I1 |
| D-13 | Location data to the third-party model provider? | Only coarse summaries, opt-in per person |
| D-15 | Reference phone and who runs the on-device tests? | The owner's phone, written checklist |
