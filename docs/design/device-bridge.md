# Device Bridge: push, device sensors, voice and approvals on the phone

> **Status: Revision 3 — owner decisions of the first decision round applied; under review. Not implemented.**
> Written 2026-12-12 against core 1.13.2 (API 1.15), `lyndrix-app` 0.3.0 (untagged) and `lyndrix-ui` 1.12.x.
> Revisions 1, 2 and 2.1 each went through a security and an architecture review; revision 2.2 applied the third
> round. Revision 3 applies the owner's answers to the open decisions (section 16): required grants with hard
> enforcement, background answers and periodic reports, the visibility rule for adults and children, approvals
> confirmed on the phone with a user-presence key, and phone voice as the signed-in user.
> Part 1 of the design set; the integrated phase plan, verification and
> operations live in [index.md](index.md). Every point that needs a real device or a fetched upstream document is
> a named G0 spike item (section 14); nothing here is claimed from memory.

Related documents: [security-model.md](security-model.md) (trust model, principal model, enforcement, fail-closed
rules, cluster-safe transitions, audit, deletion, quotas, runbooks, security tests),
[assistant-platform.md](assistant-platform.md), [assistant-agents.md](assistant-agents.md),
[ADR-0001](adr/0001-device-registry-and-consent-in-core.md), [ADR-0002](adr/0002-device-credential.md),
[ADR-0003](adr/0003-push-transport.md), [ADR-0004](adr/0004-principal-model.md),
[ADR-0005](adr/0005-agent-identity.md), [ADR-0010](adr/0010-voice-home.md),
[ADR-0014](adr/0014-user-presence-confirmation.md); ADR-0013 (voice on the phone: user principal, direct runtime,
on-device speech) is part of the assistant documents.

## 1. Scope, goals, non-goals

**Goals**

1. Push notifications from Lyndrix to the phone through the Lyndrix app.
2. Device sensors (location first; then battery, network, Wi-Fi name, activity, steps), **on request or as periodic
   reports**, each only under a grant the person switched on *on the device*. Per capability and actor the person
   chooses off, `ask` (tap to share) or `auto` (answered in the background); per capability the person sets a
   report interval in minutes (0 = only on request, at least 15 otherwise). The app has a status list: what is
   shared, with whom, how often, last request, who asked.
3. Voice with the assistant on the phone (push-to-talk) **as the signed-in user**, through the user's voice
   sub-profile, with speech recognition and synthesis on the device where it can, otherwise through the assistant
   plugin's speech connector.
4. Approvals of assistant actions confirmed on the phone with fingerprint or screen lock (a user-presence key,
   [ADR-0014](adr/0014-user-presence-confirmation.md)).
5. The app is selectable as Android system assistant, and appears in the system's assistant list only while a
   plugin uses the feature (no further gate on the device; a device-local opt-out exists, section 11.3).
6. All APIs are agent-neutral: a user, a plugin and an agent call the same API as different principals
   (section 12). Nothing is specific to the external agent.

**Non-goals (explicit)**

* **Wake word on the phone is out of scope.** The assignment says "wake/push-to-talk"; this design narrows it to
  the assistant gesture plus push-to-talk. Third-party apps have no system hotword, and an always-on microphone
  is excluded.
* **No continuous live stream of sensor values.** Periodic reports have a floor of 15 minutes
  (`DEVICE_REPORT_MIN_INTERVAL_MINUTES`); shorter intervals would need a permanently visible foreground service and
  are not in v1 (section 15).
* **No PIN elevation on phones in v1** (owner decision D-31): the PIN path is prepared (section 5.3, presence
  facade) but not wired; critical actions use approvals. A spoken or voice-typed PIN is never accepted.
* **No full access while the phone is locked** (owner decision D-33): with the locked-phone switch on, a locked
  turn is capped at `read` without personal data (section 11.3).
* No location history in the core (one latest sealed report per subscription, overwritten), no iOS, no FCM in v1,
  no change to the external agent or its container (owner decision D-29).
* No sensor value is ever input to an authorization or physical-security decision (security-model section 1).
* Requirement enforcement (section 7.4) applies to the app on the device; browser sessions on other machines are
  not gated in v1.

## 2. Requirement traceability

Increments: G0 spikes, I1 push, I2 consent, location, required grants and presence key, I2b more sensors, I2c
periodic reports, I6 voice on phone, I6b approvals on the phone, I7 assistant role and locked-phone switch (plan in
[index.md](index.md)).

| Requirement (assignment) | Answered in | Increment |
|---|---|---|
| Push notifications backend to phone via the app | 9, 6 | I1 |
| Sensors on demand, not live; or explicitly configured | 7, 8; "explicitly configured" = a grant in mode `auto` with a report interval set on the device (periodic reports, 8, floor 15 min); a continuous live stream stays out | I2, I2b, I2c |
| Settings status list: shared on/off, last request, who asked | 7.3 | I2 |
| The assistant by voice on the phone: push-to-talk, speech-to-text, dispatch, text-to-speech | 11.1 (turn API as the signed-in user; speech on the device or through the speech connector), ADR-0013, [ADR-0010](adr/0010-voice-home.md) (amended) | I6 |
| Wake word | out of scope, replaced by assistant gesture + push-to-talk (1, 11) | I6, I7 |
| PIN elevation "as before" | not on phones in v1; approvals confirmed with the presence key instead (10, ADR-0014); PIN prepared (5.3) | I6b; PIN later |
| Assistant role: app appears in the system assistant list only while a plugin uses the feature; no dialog of its own | 11.3 (listed whenever the capability is active; opt-out switch only) | G0, I7 |
| Core stays thin | 5 (one sentence per addition, 5.1), [ADR-0001](adr/0001-device-registry-and-consent-in-core.md) | I1, I2, I2c |
| Plugins declare device capabilities; app activates only what is requested and granted | 5.5, 7 | I1, I2 |
| Opt-in per sensor, revocable, audit, no background tracking | 7, 8, security-model 7. "No background tracking" is replaced by the owner's ruling (D-4, D-5): background answers and periodic reports are allowed with per-sensor opt-in on the device; a continuous live stream stays out | I2, I2c |
| Push self-hosted preferred, FCM optional, with reasons | 9, [ADR-0003](adr/0003-push-transport.md) (FCM and an embedded FCM distributor weighed) | G0, I1 |
| Reuse app 0.3.0, dispatch, PIN approval, STT/TTS | 3, 11 (the existing STT/TTS services are reused as clients through the speech connector; dispatch stays with the wall tablets until H4) | I1, I6 |
| Agent-neutral APIs (North Star) | 12, [ADR-0004](adr/0004-principal-model.md); agent path through the core tools `device_request`, `device_request_status` and `device_latest` | I2, I2c |

## 3. Current state (facts)

| Area | Fact (verified on `origin/main`) |
|---|---|
| Notifications | `ctx.notify` emits `notification:routed`; the router fans out one `OutboundMessage` per bound provider (`notification_router/logic/router_service.py`). `OutboundMessage` has a target provider and channel, no recipient; the router passes only `endpoint_name`, `notification_id` and `lyndrix_payload` in `metadata`. The store has per-user targeting (`NotificationRow.user_id`) and per-user read state (`notification_user_states`). No push code exists. |
| Devices and keys | No device concept. A login is a `UserApiKey` row labelled `web-session ·` (`api_key_service.py`); the table has no kind and no expiry column, and `User` has no disabled state. The token sits in the WebView's `localStorage`. |
| Bus | The bus logs payloads at INFO with name-based redaction; its sensitive-topic list holds two exact vault topics (`app/core/bus.py`). Bridged cluster events persist in `cluster_events` for 1 h (`cluster/logic/drivers/db.py`). `ctx.request` is local only. |
| Capabilities | `ModuleManifest` has no device field; unknown fields are dropped by older cores (`getattr`-guard). Precedents: `panels`, `ai_instructions_route`, `register_nav_entries` (per instance). |
| App | Capacitor 7 (`^7.0.0`), remote-loaded UI, `BackendSwitcherPlugin` (`getServerUrl`, `setServerUrl`, `resetServerUrl`, `getInfo`: version only; `setServerUrl` is callable from the loaded page). Only `INTERNET` declared, `allowBackup="true"`. Tags are `v0.2.0` and `v0.2.1`; 0.3.0 is not tagged. The only workflow is `release.yml` (tag-triggered); unit tests never run on PRs. |
| Voice | The voice pipeline used with Lyndrix may run one server-side client instance per `client_id` (one connection each) and detect the wake word server-side; its protocol has no push-to-talk message yet. A session endpoint `POST /jarvis/session` exists in the wall-dashboard plugin. Phones do not use this pipeline in this design (section 11.1). |
| PIN elevation | The PIN approval plugin and the voice-side code exist and are released. **PIN elevation is not relied on by this design.** |
| AI-Assistant plugin | Claude Code in a sandboxed runner, text chat; no voice code. Its role in this design: [assistant-platform.md](assistant-platform.md). |

## 4. Architecture

```
 callers                                                     phone (lyndrix-app)
 -------                                                     -------------------------------------
 user (web/app)  --HTTP-->  +--------------- core `devices` component -----------------+
 plugin (ctx.devices)  ---> | registry, device key kind, push endpoint record, grants, |<--HTTPS, device key
 agent (core tools          | required grants + states, guardians, request queue,      |   (/api/devices/self/*)
   device_request,          | subscriptions + one latest sealed report each, presence  |
   device_latest, ...) ---> | keys + challenges, audit, capability index, router       |   native DeviceBridge
                            | audience metadata; events device:wake_needed/answered    |   - key in Keystore file
                            +-------+---------------------------------+----------------+   - presence key (Keystore,
                                    | local event device:wake_needed  | notification store     per-use user auth)
                                    v                                 v (existing)           - PushService (UnifiedPush)
              plugin `device-bridge`: push transport(s),           notifications,           - request + report worker
              `app_push` adapter (audience), typed sensor facade   notification_user_states - local grants, intervals, log
                                                                                              - native screens (grants,
  AI-Assistant plugin: turn API (SSE) on the user's voice sub-profile, speech connector       requirements, approvals,
  (stt/tts/voices), approvals (device-confirmed via ctx.devices.verify_presence);              speech, locked voice)
  ticket broker only for streaming-audio clients (I11)                                       - assist components
        <--- device-tagged web session (turns, speech, approvals) --- phone voice screen / native locked voice
```

| Place | Holds | Does not hold |
|---|---|---|
| Core `devices` component | registry, device credential kind, push endpoint record, grants (server cache), required grants and their device-reported states, exemptions, guardians and delegations, request queue, subscriptions and one latest sealed report per subscription, presence public keys and challenges, audit, capability flags, `ctx.devices` + HTTP facade, router audience metadata | inbox, push transport ABC, scheduling of reports, sensor schemas, report history, voice, approval logic |
| Plugin `device-bridge` | push transport(s) (ntfy/UnifiedPush), `app_push` gateway adapter, typed sensor facade and schemas for other plugins | consent state, credentials |
| App (native + remote UI) | key storage per origin, presence key, UnifiedPush `PushService`, request and report worker, device-local grants, report intervals and request log (keyed by origin and device id), native screens (grants, requirements, guardians, approvals, speech, locked voice), status list UI, assist components | server-side policy |
| AI-Assistant plugin | turn API and voice sub-profiles (ADR-0013), speech connector, approvals and approvers, ticket broker for streaming-audio clients ([ADR-0010](adr/0010-voice-home.md), from I11) | device state, presence keys |

No `voice-bridge` plugin exists. No plugin may need another plugin: every consumer treats `no_device` and
`no_transport` as normal answers.

## 5. Core component `devices` (core releases A1 and A2)

Layout per the canonical anatomy: `app/core/components/devices/{model,logic,api}`, one service singleton, router
registered in `main.py`, tables created with `ensure_table_once` under `db_instance.advisory_lock("lyndrix_bootstrap")`.
This part changes the core in **two releases**: **A1** (a core release of its own, first used by I1) and **A2**
(with I2; I2c uses the subscription part); section 5.7 lists what each carries. (The assistant part adds a third
release, B, with I3a; B also carries the account kind `device` and owner routing, section 6.) Trust model and
principal model: [security-model.md](security-model.md) sections 1 and 2 ("installed plugins are trusted code;
consent protects users against legitimate plugins over-asking, other users and agents").

### 5.1 Data model (no inbox table)

Release in the last column: A1 or A2.

| Table | Columns (type, constraint) | Rel. |
|---|---|---|
| `devices` | `id` CHAR(36) PK; `username` VARCHAR(50) idx (keyed like `user_api_keys.username`); `name` VARCHAR(100); `platform` VARCHAR(16); `app_version` VARCHAR(32); `bridge_api` INT; `features` JSON; `os_permissions` JSON; `key_id` INT UNIQUE FK `user_api_keys.id`; `is_primary` BOOL; `created_at`, `last_seen_at` DATETIME; `revoked_at` DATETIME NULL | A1 |
| `devices` (additive) | `presence_pub` VARBINARY(256) NULL (public key of the user-presence key; P-256 in v1); `presence_alg` VARCHAR(16) NULL (`ES256` in v1); `presence_registered_at` DATETIME NULL; `presence_attestation` MEDIUMBLOB NULL (key attestation certificate chain as the platform returned it; recorded, not enforced in v1); `report_intervals` JSON NULL (`{capability: minutes}` as the device last reported; 0 = only on request) | A2 |
| `device_pairings` | `id` CHAR(36) PK; `code_hash` CHAR(64); `secret_hash` CHAR(64); `source_hash` CHAR(64) (hash of the client address as the trusted-proxy rules resolve it; used only for the per-source cap); `name`, `platform`, `app_version`; `username` VARCHAR(50) NULL until confirmed; `state` (`open`/`confirmed`/`done`/`expired`); `attempts` INT; `expires_at` (5 min). The 8-digit code is unique among open rows. | A1 |
| `device_push_endpoints` | PK (`device_id` FK, `provider` VARCHAR(32)); `endpoint` TEXT (**secret column**); `webpush_pub` VARCHAR(128); `webpush_auth` VARCHAR(48) (**secret column**; the payload-encryption key material of the device as RFC 8291 defines it); `updated_at`. Secret columns are never logged, audited or exported (also not in support bundles); device key rotation regenerates both. | A1 |
| `device_grants` | PK (`device_id` FK, `capability` VARCHAR(64), `actor` VARCHAR(190)); `state` (`requested`/`off`/`on`); `mode` (`ask`/`auto`); `label` VARCHAR(100) (as reported by the device, captured there when the grant was switched on); `reported_at`; `updated_at`. No NULL allow-list exists: one row per actor. `on` is a cache of what the device reported. The authoritative grant lives on the device, keyed by `(origin, device_id)` (section 7.2). | A2 |
| `device_requests` | `id` CHAR(36) PK; `device_id` FK; `capability`; `params` JSON; `actor`, `on_behalf_of`; `reply_pub` VARBINARY(65) (the caller's ephemeral public key); `state` (`pending`, `delivered`, `answered`, `consumed`, `denied`, `expired`); `outcome` VARCHAR(24); `response` MEDIUMBLOB NULL (sealed, section 8); `created_at`, `expires_at`; idx (`actor`, `created_at`), (`device_id`, `capability`, `created_at`). No private key is ever stored. | A2 |
| `device_grant_requirements` | `id` CHAR(36) PK; `capability` VARCHAR(64); `actor` VARCHAR(190); `mode` (`ask`/`auto`); `interval_minutes` INT NULL (NULL = no periodic report required; otherwise >= `DEVICE_REPORT_MIN_INTERVAL_MINUTES`); `audience_scope` VARCHAR(80) (`all` \| `group:<name>`); `enforcement` (`app_locked`/`sign_in_blocked`); `grace_hours` INT NOT NULL default 24; `reason` VARCHAR(200); `created_by` VARCHAR(50); `created_at`; `revoked_at` DATETIME NULL. At most one active row per (`capability`, `actor`, `audience_scope`): a unique key on a generated column that is NULL once `revoked_at` is set. Rows are never updated except `revoked_at`; a change is revoke plus a new row. | A2 |
| `device_requirement_states` | PK (`device_id` FK, `requirement_id` FK); `state` (`open`/`met`/`declined`); `due_at` DATETIME (written once when the row is created, section 7.4); `reported_at` DATETIME NULL. The server inserts the row `open` on first evaluation (insert-ignore, first writer wins); afterwards only the device's heartbeat moves `state`, and only forward in `reported_at`. | A2 |
| `device_requirement_exemptions` | `id` CHAR(36) PK; `requirement_id` FK NULL (NULL = every requirement); `username` VARCHAR(50) NULL; `device_id` CHAR(36) NULL (exactly one of `username`, `device_id`); `reason` VARCHAR(200) NOT NULL; `created_by`; `created_at`; `expires_at` NULL; `revoked_at` NULL | A2 |
| `device_guardians` | PK (`child_username` VARCHAR(50), `guardian_username` VARCHAR(50)); `state` (`proposed`/`active`/`revoked`); `proposed_by` VARCHAR(50); `confirmed_on_device_at` DATETIME NULL; `confirmed_device_id` CHAR(36) NULL; `created_at`; `revoked_at` NULL | A2 |
| `device_guardian_delegations` | `id` CHAR(36) PK; `child_username`; `guardian_username` (the delegating guardian; the pair must be `active` in `device_guardians`); `reader_username` VARCHAR(50); `created_at`; `shown_on_device_at` DATETIME NULL (set when the child's device reports it displayed the delegation); `revoked_at` NULL. Unique active (`child_username`, `reader_username`). | A2 |
| `device_subscriptions` | `id` CHAR(36) PK; `device_id` FK; `capability` VARCHAR(64); `actor` VARCHAR(190); `on_behalf_of` VARCHAR(50) NULL; `reply_pub` VARBINARY(65) (durable P-256 public key of the subscriber); `min_interval_minutes` INT (>= `DEVICE_REPORT_MIN_INTERVAL_MINUTES`); `state` (`active`/`cancelled`); `cancel_reason` VARCHAR(32) NULL; `created_at`; `last_report_at` DATETIME NULL; idx (`device_id`, `state`). At most one active row per (`device_id`, `capability`, `actor`, `on_behalf_of`), by a unique key on a generated column that is NULL once cancelled. | A2 |
| `device_reports` | PK `subscription_id` FK; `sealed` MEDIUMBLOB (ciphertext, section 8); `seq` BIGINT (device counter, strictly increasing per subscription); `reported_at`; `expires_at` (= `reported_at` + 2 × the effective interval). **One latest sealed value per subscription, overwritten; no history.** | A2 |
| `device_presence_challenges` | `id` CHAR(36) PK; `device_id` FK; `purpose` VARCHAR(32) (`approval`, `guardian_delegation`; `elevation` reserved for the PIN plugin); `payload_hash` CHAR(64); `nonce` CHAR(43) (256 random bits, base64url); `display` JSON (<= 8 kB, rendered by the requesting plugin, scrubbed, never a secret value); `created_by` VARCHAR(190) (the plugin actor); `created_at`; `expires_at` (`DEVICE_PRESENCE_CHALLENGE_TTL_SECONDS`, default 300); `state` (`open`/`used`); idx (`device_id`, `state`) | A2 |
| `device_audit` | `id` BIGINT PK; `device_id`, `seq` BIGINT with UNIQUE (`device_id`, `seq`); the audit envelope `ts, actor, on_behalf_of, channel, workspace, action, target, outcome, request_id`; `prev_hash`, `row_hash` CHAR(64). **One hash chain per device**, compared against the device-local log (section 7.2). **Never contains values.** | A2 |
| `device_audit_anchors` | `device_id`, `purged_through_seq` BIGINT, `hash` CHAR(64), `created_at`. The retention purge writes one row per device and purge; chain verification starts at the anchor. | A2 |
| `device_admin_audit` | `id` BIGINT PK; `ts`; `actor`; `action` (`requirement_created`, `requirement_revoked`, `exemption_created`, `exemption_revoked`, `guardian_proposed`, `guardian_revoked`, `delegation_created`, `delegation_revoked`, `presence_key_revoked`, `device_revoked`); `target` VARCHAR(190); `reason` VARCHAR(200) NULL; `outcome`. Append-only by code; no values. Admin actions that are not tied to one device go here; their effect on a device is also written to that device's chain. | A2 |
| `device_capability_flags` | PK (`plugin_id`, `capability`); `active` BOOL; `updated_at`. Written idempotently by the plugin (section 5.5). | A2 |

Other tables carry no hash chain in v1: their rows are append-only by code. Additive columns:

* `user_api_keys` gains `kind` (NULL = ordinary key, `device`), `device_id` (tags web sessions created inside the
  app, section 6) and `expires_at` (A1; checked in `verify()`, section 6).
* `users` gains `disabled_at` (A1; account state, section 6).

Children are deleted before the device row (FK order); purges run as leader jobs in committed batches under
`DB_STATEMENT_TIMEOUT_SECONDS`. Retention, backups and "forget me": security-model section 8. Revoking a device
deletes its presence key columns, open challenges, requirement states, subscriptions and reports in the same job.

**New core settings (A2).** `DEVICE_PERIODIC_REPORTS_ENABLED` (default `false`; the operator turns periodic reports
on), `DEVICE_REPORT_MIN_INTERVAL_MINUTES` (default 15; values below 15 are refused at startup, because 15 minutes is
the platform's floor for periodic background work), `DEVICE_MAX_SUBSCRIPTIONS_PER_DEVICE` (default 10),
`DEVICE_PRESENCE_CHALLENGE_TTL_SECONDS` (default 300), `DEVICE_MAX_OPEN_PRESENCE_CHALLENGES` (per device, default 5).

**Why each A2 addition belongs in the core (thin-core rule).**

* `device_grant_requirements`, `device_requirement_states`, `device_requirement_exemptions`: a required grant is
  consent state that gates device-tagged sessions in `authenticate_request`, which only the core controls; a plugin
  cannot refuse core sessions, and the audited override must live where the gate lives.
* `device_guardians`, `device_guardian_delegations`: who may receive another person's device values is consent
  state, and the device-owner predicate that reads it is one of the core's request checks (section 8 step 2).
* `device_subscriptions`, `device_reports`: the periodic form of the request/response channel the allowance names,
  with the same consent checks and sealing; the core stores one ciphertext it cannot read per subscription and no
  history, so it is not a value cache.
* `devices.presence_*`, `device_presence_challenges`: key material registered by a device for the account it is
  enrolled for belongs to the device registry; plugins consume only a verdict, and no plugin keeps a second device
  key registry.
* `devices.report_intervals`: a cached device-reported grant parameter, like `device_grants.mode`.
* `device_admin_audit` and the settings: the audit and switches of the additions above.

### 5.2 REST API

"Session" = a `web-session` identity of a human. "Device-tagged session" = a session whose key row carries
`device_id` (section 6). "Principal" = any authenticated user, delegated (act-as) identity or plugin route
identity; the actor is derived by the core ([ADR-0004](adr/0004-principal-model.md)). Rows marked A2 ship with A2.

| Method and path | Who may call | Purpose |
|---|---|---|
| `POST /api/devices/enroll/begin` | public, rate limited, open rows capped per source (small pool per source) and globally | native layer starts a pairing; returns `pairing_id` and the 8-digit code shown only in native UI |
| `POST /api/devices/enroll/confirm {code, for_account?}` | session, login <= 10 min old, human, not Basic, not scoped | binds the pairing to the user (or, from release B, to a device account the user owns, section 6); failures are counted per user and globally |
| `POST /api/devices/enroll/complete` | public, proves knowledge of the pairing secret | returns `device_id` and the device key once, to native code |
| `GET /api/devices`, `PATCH`/`DELETE /api/devices/{id}` | owner session; admin (`devices:admin`) may list and revoke only | list, rename, set primary, revoke. **This is the only place a device key is revoked.** |
| `GET /api/devices/capabilities` | any session | capability index: label, risk class, modes, `requested_by[]` with reasons, `retention`, `required_for`, `min_bridge_api` |
| `GET /api/devices/{id}/grants` | owner; admin (A2: metadata view) | per-capability, per-actor grant view (server cache + `reported_at`, mode, report interval) |
| `PUT /api/devices/{id}/grants` | owner | instant `off` for any capability; `on` is accepted only for `low`-risk capabilities and refused for `medium`/`high` (those are switched on on the device, section 7.2) |
| `GET /api/devices/{id}/audit` | owner and admin (`devices:admin`) see the same metadata: who asked what, when, outcome; never values | status history |
| `POST /api/devices/requests` | principal with `device:request` and a grant | queue one request (the HTTP facade); returns `{request_id, state}` **at once**; the caller sends its own `reply_pub` |
| `GET /api/devices/requests/{id}?wait=<=25` | the identity whose `(actor, on_behalf_of)` equals the request's; any other caller gets 404 (not 403); request ids are random UUIDv4 | long-poll for the sealed result (section 8); idempotent until consumed; at most N open waits per principal (setting) |
| `GET /api/devices/requirements` (A2) | `devices:admin` | every requirement with per-device state (`open`/`met`/`declined`, "claimed, not delivering", exempt) |
| `POST /api/devices/requirements` (A2) | `devices:admin`, session | create a required grant (fields of `device_grant_requirements`); refused by the cluster version gate until every live instance runs A2; an `interval_minutes` value is refused while `DEVICE_PERIODIC_REPORTS_ENABLED` is off |
| `DELETE /api/devices/requirements/{id}` (A2) | `devices:admin`, session | revoke (sets `revoked_at`; locks it caused end at once) |
| `POST /api/devices/requirements/exemptions`, `DELETE /api/devices/requirements/exemptions/{id}` (A2) | `devices:admin`, session; `reason` mandatory | exempt a user or a device from one or every requirement |
| `GET /api/devices/{id}/requirements` (A2) | owner; admin | the requirements that apply to this device and their state |
| `GET /api/devices/guardians` (A2) | `devices:admin` (all); a user sees the rows where they are child or guardian | guardians and delegations |
| `POST /api/devices/guardians {child_username, guardian_username}` (A2) | `devices:admin`, session | propose a guardian; it becomes `active` only when confirmed on the child's device (section 7.5) |
| `DELETE /api/devices/guardians/{child}/{guardian}` (A2) | `devices:admin` or the guardian | revoke; the child's device switches the guardian's grants off at the next heartbeat |
| `POST /api/devices/guardians/{child}/delegations {reader_username}` (A2) | the active guardian, with a session not older than 10 min or a presence-confirmed statement (purpose `guardian_delegation`) | add a further reader for that child (section 7.5) |
| `DELETE /api/devices/guardians/{child}/delegations/{id}` (A2) | the guardian, the reader or `devices:admin` | revoke a delegation |
| `POST /api/devices/subscriptions` (A2) | principal with `device:request` and a cached `auto` grant | create a subscription; the caller sends its durable `reply_pub`; returns `{subscription_id, effective_interval_minutes, device_interval_minutes}` |
| `DELETE /api/devices/subscriptions/{id}` (A2) | the identity whose `(actor, on_behalf_of)` equals the subscription's, or the device owner | cancel |
| `GET /api/devices/subscriptions/{id}/latest` (A2) | the identity whose `(actor, on_behalf_of)` equals the subscription's; any other caller gets 404 | `{status, sealed, reported_at}`, status `ok` \| `no_report` \| `expired` \| `cancelled` (section 8) |
| `GET /api/devices/{id}/subscriptions` (A2) | owner; admin (metadata) | the subscriptions of a device; the owner can cancel each |
| `DELETE /api/devices/{id}/presence-key` (A2) | owner; admin | remove a device's presence key (lost phone, suspicion); open challenges end |
| `PUT /api/devices/self/push` | device key | register or replace the push endpoint (validated, section 9) |
| `POST /api/devices/self/heartbeat` | device key | app version, `getCapabilities()` result, OS permission state, device-local grants (with their captured labels and modes), report intervals, requirement states, guardian confirmations, delegations shown, speech availability (`stt_on_device`, `tts_on_device`) and the locked-voice switch in `features`, the device log digest; extends the key's `expires_at`. Response: the capability index for the enrolled origin (`id`, `active`, `min_bridge_api`), the active subscriptions of this device (A2), proposed guardians and active delegations for its user (A2), and the audit rows the device did not write itself since its last heartbeat (reads, subscription changes, admin actions; A2). This is how the native layer reads the index, because the device key reaches no other route except those listed here |
| `GET /api/devices/self/requirements` (A2) | device key | the requirements that apply to this device: id, capability, actor, the actor's label from the index, mode, interval, enforcement, reason, `created_by`, `due_at` |
| `GET /api/devices/self/pending` | device key | pending sensor requests for this device |
| `POST /api/devices/self/requests/{id}/response` | device key | answer or refuse (grant re-checked in the update) |
| `POST /api/devices/self/reports` (A2) | device key | `[{subscription_id, seq, sealed}]`, at most one per subscription per call (section 8) |
| `PUT /api/devices/self/presence-key` (A2) | device key; only after the native confirmation screen | register or replace the presence key: `{presence_pub, alg, attestation?, proof}`; `proof` is a signature with the new key over `JCS{purpose:"presence_key_registration", device_id, presence_pub}` made after a user authentication |
| `DELETE /api/devices/self/presence-key` (A2) | device key; native confirmation | remove the key |
| `GET /api/devices/self/presence-challenges/{id}` (A2) | device key; only challenges of this device | `{purpose, payload_hash, nonce, display, expires_at}` for the native confirmation screen |
| `GET /api/devices/self/notifications` , `POST /api/devices/self/notifications/{id}/read` | device key | catch-up view over the existing notification store; read marks `notification_user_states` |
| `POST /api/devices/self/sessions` | device key | tag a web session of the same user with this `device_id`; 403 `requirements_unmet` while a `sign_in_blocked` requirement is unmet (A2) |
| `POST /api/devices/self/rotate` | device key | rotate the device key (regenerates the push key material; the presence key is unaffected) |

Device keys do not appear in the users API key list (`GET /api/users/{u}/api-keys`) and cannot be revoked there;
revoking the device revokes its key and the tagged web sessions in one step.

New permissions (names indicative): `device:request` (consumers, also for subscriptions), `devices:admin` (admin
list and revoke, requirements, exemptions, guardian proposals; replaces the indicative `device:manage` of
revision 2.2).

**Error codes added in A2.** `requirements_unmet` (403; body lists requirement ids and enforcement),
`periodic_reports_disabled` (subscription or requirement interval while the switch is off), `subscription_limit`,
`no_presence_key`, `presence_invalid` (signature, purpose or nonce mismatch), `presence_expired`, `presence_used`.

### 5.3 Facades

* **In-process:** `ctx.devices` (a ctx-bound facade; there is no module-level facade). It stamps `plugin:<own id>`
  as actor; the caller never passes an actor. `await ctx.devices.request(user=…|device_id=…, capability, params,
  select="primary", wait=…)` returns `DeviceReply(status, value)`. The facade creates the ephemeral P-256 key pair,
  keeps the private key in the memory of that instance until the request ends or expires, and wraps the long-poll.
  If that instance is lost the request ends `expired` and the caller retries. `ctx.devices.list_for_user(user)`;
  `ctx.register_push_provider(provider_id)` only tells the core that a provider exists (to answer `no_transport`
  without waiting). Guard with `getattr(ctx, "devices", None)` on older cores.
* **Requirement state (A2):** `ctx.devices.requirement_state(username, requirement_id)` → `met` \| `open` \|
  `declined` \| `exempt` \| `not_applicable`, aggregated over the user's devices (`met` if every applicable device
  is `met` or exempt). Plugins use it to explain why a feature is off; it grants nothing.
* **Subscriptions (A2):** `await ctx.devices.subscribe(user=…|device_id=…, capability, min_interval_minutes,
  select="primary")` → `{subscription_id, status}`; the facade creates a durable P-256 key pair and writes the
  private key into the calling plugin's vault subtree (`devices/subscriptions/<subscription_id>`) through the same
  confined vault access that `ctx.secrets` generalises in release B (A2 carries this one narrow helper, so I2c does
  not wait for B). `await ctx.devices.unsubscribe(subscription_id)` cancels and deletes the private key.
  `await ctx.devices.latest(subscription_id)` → `DeviceReport(status, value, measured_at, reported_at)`: it reads
  the sealed row, reads the private key, unseals in memory and checks subscription id, `seq` and timestamps inside
  the plaintext. Vault unreachable → `status = "unavailable"`, never a stale value. The trust-model sentence applies
  unchanged: installed plugins are trusted code and can read the vault.
* **Presence (A2, [ADR-0014](adr/0014-user-presence-confirmation.md)):**
  `await ctx.devices.presence_challenge(device_id, purpose, payload_hash, display)` → `{challenge_id, expires_at}`;
  refused with `no_presence_key` if the device has none, and when the device has `DEVICE_MAX_OPEN_PRESENCE_CHALLENGES`
  open challenges. `await ctx.devices.verify_presence(challenge_id, signature, decision)` → `{device_id, username,
  decision}` or a `PresenceError` (`presence_invalid`, `presence_expired`, `presence_used`, `no_presence_key`). The
  signed statement is `JCS{purpose, challenge_id, nonce, payload_hash, decision}` with `decision` in `approve`,
  `deny`, `confirm`; the core rebuilds it from the challenge row and the decision, verifies the signature with the
  device's current `presence_pub`, checks that the device is not revoked and its user not disabled, and consumes the
  challenge with one conditional `UPDATE … SET state='used' WHERE id=? AND state='open' AND expires_at > now`
  (rowcount 1 or the error). For approvals the assistant plugin sets `payload_hash = SHA-256(JCS{approval_id,
  approval_hash})`, so the signed statement binds `purpose: "approval"`, `approval_id`, `approval_hash`, `decision`
  and the nonce. The core decides only "this enrolled device's presence key signed this statement after a user
  authentication"; whether that user may approve is the plugin's decision. A missing facade (older core) never counts
  as a verified presence. **PIN (owner decision D-31):** the PIN plugin can later accept `verify_presence` with
  purpose `elevation` as an elevation factor; not wired in v1.
* **HTTP:** `POST /api/devices/requests` and `GET /api/devices/requests/{id}` for authenticated principals,
  including delegated agent identities (actor `agent:<id>`, `on_behalf_of` = the human's bare username). HTTP
  callers always send their own `reply_pub` and unseal themselves; the core never holds a private key for them. The
  same holds for `POST /api/devices/subscriptions` and `…/latest`.
* **Agent path:** the core publishes the tools `device_request` (returns `pending {request_id}`),
  `device_request_status` (the model polls it, as it does `assistant_secret_status`) and, with A2's subscriptions,
  `device_latest` (risk `read`; returns the latest report of a subscription of this profile, summarised per
  `sensitivity`) in its own descriptor list; with the core's tool prefix their global names are
  `lyndrix_device_request`, `lyndrix_device_request_status` and `lyndrix_device_latest`
  ([ADR-0011](adr/0011-tool-registry.md)). They are published by the first core release that contains both A2 and
  the tool surface of release B. The tool broker is an HTTP caller: it uses one key pair per device tool call and
  keeps the private key in the worker's memory, keyed by `(conversation_id, on_behalf_of, request_id)`, for the
  request TTL; the status tool answers `not_found` for any other run. If the run moved to another worker meanwhile,
  the result is lost and the agent asks again (rare, stated). For `device_latest` the subscriber key is durable: it
  lives in the agent profile's vault subtree and the broker reads it for the call. **Agent subscriptions are created
  by the assistant plugin on the user's action in the profile settings**, not by a model tool in v1: the plugin
  creates the key pair, stores the private key in the profile's subtree and calls `POST /api/devices/subscriptions`
  through an act-as handle (actor `agent:<id>`, `on_behalf_of` = that user). Device tools are not offered to
  external MCP clients in v1 (the reply key is held per instance or per profile).
* **Facade rule for unattended runs.** Requests and subscriptions for `medium` and `high` capabilities are refused
  when the delegated identity has `on_behalf_of = none` (unmapped gateway senders, per-client endpoint keys, house
  profiles). `may_use_location` cannot be set on a profile reachable from `none` channels
  ([security-model.md](security-model.md) section 2).

### 5.4 Events

| Topic | Scope | Payload |
|---|---|---|
| `device:wake_needed` | **local** (emitted by the instance that queued the request; no N-fold wakes) | `{device_id, hint}` |
| `device:answered` | cluster | `{request_id}` only: content-free |
| `device:reported` (A2) | cluster | `{subscription_id}` only: content-free; for consumers that refresh a view |
| `device:requirements_changed` (A2) | cluster | `{}`; emitted on requirement, exemption or state changes so every instance drops nothing cached (there is no per-instance requirement cache; the event is for UIs) |
| `device:capabilities_changed` | local | `{}`; for plugins and UIs that refresh a view. **No transport sends anything to devices because of it.** |

All `device:*` topics go on the bus's sensitive-topic list (payload never logged) and, as wake topics, on the bus
noise list. Today the sensitive list matches exact topics and the noise list is set but never read. Release A1
adds prefix matching to both and wires the noise list into `emit`, checked before the sensitive branch: a topic
that is sensitive and noisy is logged at DEBUG with `[REDACTED]`. Sensor values never travel on the bus; nor do
sealed reports or presence signatures.

### 5.5 Capability index

Manifest field `device_capabilities=[{"id": "location", "reason": "…", "modes": ["ask", "auto"], "min_bridge_api":
2, "retention": "latest", "required_for": ["family-map"]}]` (static reason text). `retention` (`none` \| `latest` \|
`history:<days>`) declares what the consumer keeps itself; the native grant screen shows it, and undeclared history
is a contract breach. `required_for` names features of the plugin that need the capability; without an admin
requirement (section 7.4) it only switches that feature off, and the UI says why. Runtime activation is **cluster
state**, not instance state: the plugin writes a row in `device_capability_flags (plugin_id, capability, active,
updated_at)` idempotently from its shared configuration (`ctx.set_device_capability(id, active)` is a thin wrapper
over that write). The index is the intersection **declared and flag row active and plugin enabled (cluster state)**,
so every instance answers the same. The table ships with release A2; **I1 needs only the static capability `push`.**
Core vocabulary: `push`, `voice_assistant`, sensor ids; other ids are open strings. `min_bridge_api` and
`min_app_version` let the app and UI hide what an old APK cannot do. The app re-evaluates at start, on foreground and
on each heartbeat; the native layer reads the index from the heartbeat response (section 5.2). **There is no wake
hint to devices** when the index changes.

### 5.6 Not in core

No inbox (push content refers to the notification store), no `PushTransport` ABC (the transport plugin handles
`device:wake_needed`), no scheduling of reports (the core stores subscriptions; the device wakes itself), no sensor
schemas, no voice, no approval logic, no value cache: the only stored device values are the sealed latest reports,
one per subscription, which the core cannot read and does not keep beyond `expires_at`. The router gets additive
changes (release A1): it passes `required_permission`, the targeted `user_id` (if any), the endpoint's `sensitive`
flag and **the resolved recipient set** to adapters in `OutboundMessage.metadata`. Today the bell's visibility
decision is split: `NotificationService.visible_for(user_id, permission_check)` filters a per-user list over a
per-instance cache, the endpoint mute sits in `notifications/api.py` (`_muted_endpoints`), and there is no
recipient enumeration. Release A1 extracts **one predicate `(notification, username) → bool`** that includes the
mute, plus a **recipient enumeration** built on it (precedent: the recipient resolution in
`broadcast_toast_async`). The bell, the router (to resolve recipients) and the adapter (again at send time) call
the same predicate. There is no second implementation of "who may see this notification". Owner routing of
notifications addressed to non-human accounts is release B ([assistant-platform.md](assistant-platform.md)).

### 5.7 Core releases and the version gate

| Release | With | Carries |
|---|---|---|
| **A1** | own release; first used by I1, required by I3a | device registry (`devices`, `device_pairings`, `device_push_endpoints`); `user_api_keys.kind`, `device_id`, **`expires_at` and its check in `api_key_service.verify()`**; the fence in `authenticate_request`; account state **`users.disabled_at`** (disable/enable API; a disabled account is refused at `verify()`, HTTP Basic (`verify_local_login`), external-directory login (LDAP/OIDC) and the UI storage session; agent accounts use it too); session marker (`is_session`, `issued_at`) on `ApiIdentity`; push endpoint record; router audience metadata including the resolved recipients; the extracted visibility predicate and recipient enumeration (5.6); sensitive-topic prefix matching including `notification:routed`; the bus noise list wired into `emit` with prefix matching and checked before the sensitive branch (sensitive and noisy → DEBUG, `[REDACTED]`), with `device:*` on it; the cluster version gate; device keys hidden from the users API |
| **A2** | I2 (subscriptions first used by I2c) | `device_grants` (modes `ask`/`auto` for every capability), the asynchronous request queue, `device_audit` (+ anchors), `device_admin_audit`, `ctx.devices`, `device_capability_flags`; **required grants** (`device_grant_requirements`, `device_requirement_states`, `device_requirement_exemptions`) and their check in `authenticate_request` for device-tagged sessions and in the device-key fence; **guardians** (`device_guardians`, `device_guardian_delegations`) in the device-owner predicate; **subscriptions** (`device_subscriptions`, `device_reports`, `devices.report_intervals`, the confined vault helper for subscriber keys); **presence** (`devices.presence_*`, `device_presence_challenges`, the presence facades); the settings of 5.1 |
| **B** | I3a | assistant part ([assistant-platform.md §11](assistant-platform.md#11-core-additions-release-b)); for this part also `users.kind = device` (device accounts, section 6) and owner routing in the notification router; it reuses `expires_at`, `disabled_at` and the session marker from A1, so A1 must be released first |

**A1 is a core release of its own.** It is released when its core content is merged. It does not wait for G0 or
for the device-bridge and app parts of I1. The I1 entry gate (G0 push items) applies to the device-bridge plugin,
the app and turning on enrollment in production. A1 ships enrollment disabled (a core setting, default off; while off, `/enroll/*` and `/api/devices/self/*` answer 404). Switching it on in production is the I1 step after the G0 push items. I3a needs A1 released (`expires_at` for agent keys,
`disabled_at` in `act_as`, `is_session` for fulfilment).

The `device-bridge` plugin declares `min_core_version` = A1 for I1 and A2 for I2, I2b and I2c (a
`min_core_version` per increment). The assistant plugin declares A2 for I6b (presence facades).

**Cluster version gate.** Enrollment, `kind=device` keys, agent-account creation and `kind=endpoint` key issuance are refused until every live
instance reports a core version >= the release that carries the feature (the cluster instance list carries each
instance's `core_version`). From A2 the same gate refuses creating requirements, exemptions, guardians, subscriptions
and presence keys until every live instance runs A2: an instance below A2 does not enforce requirements and does not
know the subscription and presence tables. "Live" means every instance whose state is not `dead`. An instance whose `core_version`
is NULL counts as below every release. Without the gate, an instance still on the previous core ignores
`user_api_keys.kind`: a device key would be an ordinary scoped key there and pass every plugin route that only
checks authentication. A mixed-version test on the HA test bench belongs to I1's exit and, for the A2 gate, to I2's
exit ([index.md](index.md) section 5).

Stated limit: the gate protects the rollout. An instance below A1 that is rolled back, or that (re)joins later on
an old image, ignores `user_api_keys.kind`, `expires_at` and `users.disabled_at`: on that instance device keys are
ordinary scoped keys, expired keys work again and disabled accounts can log in. The rollback procedure therefore
(1) suspends device keys, (2) revokes the sessions and keys of every disabled account and every expired key,
before any instance runs below A1. An instance whose `core_version` is NULL counts as below every release. The
rollback procedure also suspends endpoint keys and agent-account keys before any instance runs below B. During a forward rollout, instances still below A1 do not enforce
`disabled_at`; a disable takes full effect once every instance runs A1.

**Rollback below A2.** An instance below A2 does not enforce required grants: a device-tagged session that is
locked by an unmet requirement works there. The rollback procedure therefore (3) revokes the device-tagged sessions
of every device with an unmet `app_locked` or `sign_in_blocked` requirement before any instance runs below A2, or
the operator records that requirements are suspended for the rollback window. Subscriptions and presence need no
step: below A2 no report is written or read and `verify_presence` does not exist, which the assistant plugin treats
as "not verified" (destructive approvals that need a device-confirmed decision wait and expire). Sealed reports
stay in the table until an A2 instance purges them by `expires_at`.

## 6. Device credential and enrollment

Decision: [ADR-0002](adr/0002-device-credential.md). A device is a `UserApiKey` row of reserved kind `device`,
scope `device:self`, no session max age, referenced by `devices.key_id`. `authenticate_request` refuses device-kind
keys outside `/api/devices/self/*` and accepts only device-kind keys there. A device key never mints keys, never
calls plugin routes. **Expiry** is `expires_at`, set to 90 days after the last heartbeat and moved forward by each
heartbeat; `verify()` refuses an expired key (A1). A key also fails when its user's account is disabled
(`users.disabled_at`, A1). A device can additionally hold a **user-presence key** (A2; section 10, ADR-0014): a
second key pair that never authenticates an HTTP request and only signs statements after a user authentication.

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
5. Native stores the key (below). The WebView never sees it. If requirements apply to the user (section 7.4),
   native now shows the **requirement screen** before anything else. After login in the app, the UI asks native to
   `POST /self/sessions` for the new session key, tagging it with the `device_id`; revoking the device ends those
   sessions. While a `sign_in_blocked` requirement is unmet this call answers 403 `requirements_unmet`, so
   enrollment completes only as far as the requirement screen.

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
another phone) means re-enroll. **Device-local grants, answer modes, report intervals, the local request log, the
presence key and the push registration are keyed by `(origin, device_id)`.** A new enrollment, also on the same
origin, starts with no grants and no presence key (section 7.2).

**Device accounts for shared devices (release B, owner decision D-18).** From release B `users.kind` has the value
`device`: the account a shared device (wall tablet, kiosk) is enrolled for, with `users.owner` naming a human. A
device account cannot log in, so its devices are enrolled by the owner: `POST /enroll/confirm {code, for_account}`
with the owner's fresh session binds the pairing to a device account the confirming human owns. For the device
registry such a device differs from a personal one in four points: requirements never apply to device accounts (the
audience excludes kind `device`); it cannot register a presence key (there is no single person whose presence it
would prove); medium and high capabilities cannot be granted on it (a request for them would be on behalf of
`none` or of an account that is not a person); and notifications addressed to the device account are delivered to
its owner by the router's owner routing (release B), while the device itself receives pushes as the visibility
predicate decides for the device account. Wall tablets stay on the existing pipeline until the switch (H4).

## 7. Consent model

### 7.1 Risk classes

| Capability | Risk | Answer modes (default when switched on) | Periodic report | Notes |
|---|---|---|---|---|
| `push` | low | n/a | n/a | per-endpoint mute, section 9 |
| `battery` | low | `ask`, `auto` (`auto`) | yes | level, charging |
| `network` (connection type) | low | `ask`, `auto` (`auto`) | yes | |
| `wifi_name` | medium | `ask`, `auto` (`ask`) | yes | SSID needs location permission and location switched on, in the background also background location; may return `<unknown ssid>` (G0-6, G0-11) |
| `location` | high | `ask`, `auto` (`ask`) | yes | single fix, coarse or fine by parameter; `auto` and reports need background location (section 10) |
| `activity`, `steps` | medium | `ask`, `auto` (`ask`) | yes | activity-recognition permission; background sources are G0-11 |
| `voice_assistant` (role) | medium | n/a | n/a | enables the assist components on this device (11.3) |

### 7.2 Rules

* **Device-local authority.** For `medium` and `high` capabilities the grant is switched on only in the app's native
  settings on the device (device credential or biometric confirmation for `high`). The server copy is a cache the
  device reports by heartbeat. **The server can only switch grants off, instantly.** A server-side "on" has no effect
  (owner decision D-3; low-risk grants may also be switched on from the web UI). The server may **request** a grant
  (the capability index) and an admin may **require** one (section 7.4); in both cases the person switches it on
  natively or declines.
* **Three choices per capability and actor** (owner decisions D-4, D-5): off, `ask` (the request raises a
  notification; the user taps to share; the read happens in the foreground and always works) or `auto` (answered in
  the background without a tap). `auto` is allowed for **every** capability, including `location`, `activity`,
  `steps` and `wifi_name`. When a medium or high grant is switched on, the screen preselects `ask`; the person picks
  `auto` explicitly. `auto` needs the OS prerequisites of section 10; without them the grant works as `ask` and the
  status list says so.
* **Report interval per capability.** On the same native screen the person sets, per capability, a report interval
  in minutes: 0 (default) = only on request; otherwise at least `DEVICE_REPORT_MIN_INTERVAL_MINUTES` (15). Reports go
  only to actors whose grant is `auto` and that hold an active subscription (section 8). The field is shown only
  while the operator has switched `DEVICE_PERIODIC_REPORTS_ENABLED` on.
* **Keyed by origin and device.** Device-local grants, answer modes, report intervals, the local request log, the
  presence key and the push registration belong to `(origin, device_id)`. Switching the backend origin, or enrolling
  again (also on the same origin), starts with no grants. A dev flavour or a second backend therefore never inherits
  grants.
* **Native screens only.** `setServerUrl` and `beginEnrollment()` each need a native confirmation dialog that shows
  the origin. **No bridge method mutates a grant, an answer mode, a report interval, a requirement decision, a
  guardian confirmation, the origin, a presence key or an approval decision without a native screen the user
  operates** (section 10).
* **Per (device, capability, actor)**, always an explicit list; `null` does not exist. A plugin or agent that newly
  declares a capability appears as *requested*, never as granted.
* **A grant to an agent serves only the device owner.** A grant to an `agent:` actor means "this agent may read the
  value **for me**". The core refuses a delegated request or subscription whose `on_behalf_of` is not the device's
  owner (`no_consent`, section 8 step 2); the only exceptions are an active guardian of the device's user confirmed on
  that device and a reader that guardian delegated (section 7.5). Several people can share one agent profile, so the
  grant row alone, keyed per actor, would not tell them apart.
* **What the user sees.** The native grant screen and the `ask` prompt show the **actor id and the label captured
  when the grant was switched on**, the consumer's declared `retention` and, for a required grant, "required by your
  administrator" with the reason. Text that arrives with a request is shown only as "reason (from server)". A backend
  therefore cannot relabel `agent:x` as something familiar after the grant exists. The native grant screen for an
  `agent:` actor states "only for requests you make yourself"; for a `plugin:` actor it states "this plugin decides
  who sees the value"; for a `user:` actor it names that person.
* **Local notifications.** An on-demand `auto` answer of a `high` capability raises a notification on the device
  that the server cannot suppress ("Location shared with <actor> for <on behalf of>"); device-local choice "each
  time" (default) or "daily summary". Periodic reports raise no notification per report; a daily summary ("shared N
  times with <actors>") is on by default and can be switched off only on the device.
* **Device log.** The device keeps a local log of every request it served or refused and every report it sent
  (ground truth for the status list). The heartbeat answer adds the server-side rows the device did not write
  (reads of latest reports, subscription changes, admin actions affecting this device), so both sides hold the same
  sequence. The server's `device_audit` chain for that device is compared against it: the heartbeat carries a digest
  and a mismatch raises a notification. The comparison also covers tail truncation and purges: the retention purge
  writes an anchor row (`purged_through_seq`, hash), and the chain is checked from the anchor.
* **Admins** list and revoke devices (revoke = off), see grants, modes, report intervals, requirement states and the
  audit metadata, create required grants and exemptions, and propose guardians. **They never switch on a grant, and
  they receive another adult's values only through a grant that person confirmed on the device** (section 7.5).
* **Unattended callers.** `medium` and `high` capabilities are refused for `on_behalf_of = none` before a request
  or subscription is created (section 5.3).

**Residual risk (stated): compromised backend.** A backend that is compromised as a whole can use the grants that
exist **on its own origin** in `auto` mode, because actor ids are server-side claims. Since revision 3 this includes
`location` and every other capability in `auto`, and it includes **subscriptions**: such a backend can create a
subscription for any actor with an `auto` grant and an interval > 0 and receive a report every interval, sealed to a
key it chose. It cannot create or widen a grant, cannot shorten the interval the person set below the floor, cannot
change a label shown on the device, cannot carry a grant to another origin and cannot suppress the device's
notifications and daily summary. Mitigations: the device log and daily summary, `ask` as the preselected mode for
medium and high capabilities, intervals of 0 by default, `DEVICE_PERIODIC_REPORTS_ENABLED` off by default, revoking
on the device. The runbook "backend origin compromised" is in [security-model.md](security-model.md) section 10.

**Residual risk (stated): background answers.** With `auto` a value leaves the phone without the person touching
it, at any time the backend asks (on-demand) or at the set interval (reports). Owner decisions D-4 and D-5 accept
this for every capability, with per-sensor opt-in on the device. What remains for the person is the local
notification for on-demand `high` answers, the daily summary for reports and the status list; a person who
switches the summary off sees reports only in the status list. A delegated reader of a child and an actor of a
required grant use the same paths and are listed the same way.

### 7.3 Status list (Settings, Device and privacy)

One card per capability: shared on/off per actor with mode (`ask`/`auto`), report interval, Android permission
state (and whether `auto` currently works or falls back to `ask`), the consumer's declared retention, required
grants with their reason and state, last request (time, actor, on behalf of, outcome), last report per subscription,
reads of reports, plugins that request it with their reasons. Below: guardians and delegated readers (for a child),
the presence key (registered on, remove), the device list (rename, primary, revoke), the device log, the daily
summary switch, and "disable everything". The list and audit are also reachable in the browser UI; the OS part and
every switch that turns something on are native.

### 7.4 Required grants (owner decision D-3)

An admin can require a grant: `POST /api/devices/requirements {capability, actor, mode, interval_minutes?,
audience_scope, enforcement, grace_hours?, reason}`. The server never switches anything on; the person confirms or
declines each requirement on a **native** requirement screen, shown after enrollment or first sign-in and whenever a
new requirement appears in `GET /api/devices/self/requirements` ("required by your administrator", actor id and
label, mode, interval, reason, who created it). Confirming is a high-risk native action (device credential or
biometric) and switches the grant on with the required mode and, if given, an interval not above the required one.

**When a requirement is met (device-side check, reported by heartbeat).** The local grant for (capability, actor) is
on; for a required mode `auto` the grant is `auto` and its OS prerequisites hold (otherwise the device reports
`open` with reason `os_prerequisite`); for a required mode `ask` either mode meets it; for a required
`interval_minutes` the capability's report interval is > 0 and <= the required interval. Declining on the screen, or
later switching the grant off, lowering the mode or raising the interval above the requirement, reports `declined`.

**Due time and grace.** The server writes `device_requirement_states.due_at` once, when it first evaluates the pair:
for a device enrolled after the requirement was created, `due_at` = enrollment time (the screen is part of
enrollment); for a device that existed before, or a user who joins the audience group later, `due_at` = first
evaluation + `grace_hours` (default 24). A requirement counts as **unmet** for a device when it applies (audience
includes the device's user, not revoked, no active exemption for that user or device), `now >= due_at` and the
device has not reported `met` after the row was created. Unknown state (no heartbeat since the row was created)
therefore counts as unmet once due: **fail closed**.

**Server behaviour, exactly.** Enforcement applies to the app on the device: device-tagged sessions and the device
key. It does not apply to a browser session on another machine in v1 (stated limit, below).

| Enforcement | Device key | Device-tagged session | `POST /api/devices/self/sessions` |
|---|---|---|---|
| `sign_in_blocked` (any unmet) | reaches only the enrollment routes, `POST /self/heartbeat` and `GET /self/requirements`; every other `/self/*` route answers 403 `requirements_unmet` | refused with 403 `requirements_unmet` on every authenticated route except logout | 403 `requirements_unmet`: no new device-tagged session is issued |
| `app_locked` (any unmet, none `sign_in_blocked`) | unaffected | 403 `requirements_unmet` on every authenticated route except logout; the shell shows only "complete the requirements" and calls `openRequirements()` | allowed |

The check sits in `authenticate_request` (one query per request for identities with a `device_id` tag and for
device keys, answered from the tables, no per-instance cache). Sessions are **refused, not deleted**: once every
requirement is met (or exempted, or revoked) they work again. A grant switched off later is reported `declined` at
the next heartbeat and the lock applies at once. Unauthenticated routes (configuration, locales) stay reachable.

**Exemptions.** An admin exempts a user or a device from one or every requirement (`device_requirement_exemptions`,
reason mandatory, optional expiry, audited in `device_admin_audit` and the device chain), so nobody is locked out by a
broken phone or a missing OS feature.

**Device-reported state (residual risk, stated).** The state is a claim of the app. A modified app can report
`met` and deliver nothing. The consumer then sees missing values (requests ending `no_consent` or `expired`,
subscriptions without reports), and the requirement view shows the device as **"claimed, not delivering"** when a
subscription of the requirement's actor has had no report for 2 × the required interval, or the last request for
that actor did not end `ok`. The design does not try to prove a sensor value; values are claims anyway (section 1).

**Stated limits.** A user who is locked out of the app can still sign in with a browser on another machine in v1;
requirement enforcement is only as hard as the app. Requirements can name any actor, also `user:<admin>`: an admin can
make app use conditional on sharing a sensor with themselves. The person sees that actor and the reason on the
native screen and can decline (and lose app access); the requirement, its creator and every read are audited and
listed to the person. This is the owner's ruling (D-3) together with D-1: the value still flows only through a grant
the person confirmed.

### 7.5 Visibility, guardians and delegations (owner decision D-1)

* **Adults.** Admins see, for every user, devices, grants and their modes, report intervals, requirement states and
  the audit metadata (who asked what, when, outcome), and can revoke. **Values of an adult are delivered only
  through a grant that person confirmed on the device; this holds for admins too.** An admin who wants a value needs
  a grant to `user:<admin>` (or to an actor the admin uses) on that person's device, requested or required, and
  confirmed by that person. Every read appears in that person's device log and status list.
* **Children.** A child is a user with an active guardian. An admin proposes a guardian
  (`POST /api/devices/guardians`); the pair becomes `active` only when it is **confirmed once on the child's device**
  on a native screen (device credential) that names the guardian and the capabilities and modes the guardian will
  receive. Confirming switches on device-local grants for actor `user:<guardian>`; the guardian's agent requests on
  behalf of the guardian pass the device-owner predicate on that device. The child sees the guardian in the status
  list. Device-local authority stays: the child can switch a guardian grant off like any grant; if the family wants
  it to stay on, the guardian can ask an admin for a required grant (section 7.4), which makes app use conditional on
  it. Because the activation needs the child's unlocked device, an admin cannot turn an adult into a "child" without
  that person's confirmation.
* **Delegations.** An admin who is not the assigned guardian sees a child's values only with the guardian's consent:
  the guardian adds the admin (or another person) as a further reader (`device_guardian_delegations`), with a fresh
  session or a presence-confirmed statement. The child's device learns the delegation at the next heartbeat, shows it
  natively and in the status list, raises a local notification ("<reader> can now see <capabilities>, added by
  <guardian>") and only then serves the reader under the guardian's grants (`shown_on_device_at`). The guardian, the
  reader or an admin can revoke it; the child can switch the underlying grants off.
* A delegation does not widen what a compromised backend can do: actor ids are server-side claims, so such a backend
  can already claim to be the guardian. For an intact backend the control is that only the guardian creates it, and
  that it is visible on the child's device before it works.

**Residual risk (stated): admin visibility.** Revision 2.2 limited admins to counts. Revision 3 shows admins the
audit metadata of every user (who asked, when, outcome; never values). Metadata can itself be revealing (for example
how often a person's location was asked for); it is shown only to holders of `devices:admin`, and reading it is not
logged per view in v1.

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
   the identity is delegated (`via_agent`) and `on_behalf_of` is not the device's owner, unless `on_behalf_of` is an
   active guardian of the device's user confirmed on that device, or a reader that guardian delegated whose
   delegation the device has shown (section 7.5; a grant to an `agent:` actor means "this agent may read the value
   for me"; it never serves another person); `refused` for
   `medium`/`high` with `on_behalf_of = none`; `rate_limited` from request rows (per (device, capability) and per
   actor, counted in the table, so cluster-correct).
3. The row is inserted `pending` with `reply_pub` and a TTL by the cached answer mode: **`auto` 60 s, `ask` 5 min**
   (two settings). The call returns `{request_id, state}` at once. The instance emits `device:wake_needed` locally;
   the transport plugin sends an encrypted wake without request content (section 9).
4. The app `PushService` drops a message it cannot decrypt, ignores wake content, fetches at most once per 30 s,
   calls `GET /self/pending`, re-checks its local grant (including the device-owner rule) and the OS permission,
   shows the `ask` notification or reads in `auto`, and posts the answer (the state moves `pending` to `delivered` on
   first fetch).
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

**Sequence for one periodic report subscription (I2c).** Steps P1 to P10; every transition is one conditional
statement with a rowcount check, retried on MariaDB 1020/1205/1213 (security-model section 6).

* **P1 Who creates it.** A consumer with an `auto` grant: a plugin through `ctx.devices.subscribe(...)` (the facade
  creates the durable key pair and stores the private key in the plugin's vault subtree), an HTTP caller through
  `POST /api/devices/subscriptions` with its own durable `reply_pub`, or the assistant plugin for an agent profile on
  the user's action in the profile settings (private key in the profile's subtree, call through an act-as handle).
  The core derives actor and `on_behalf_of`; the caller never names them.
* **P2 Checks, in the insert transaction.** `DEVICE_PERIODIC_REPORTS_ENABLED` is on (else
  `periodic_reports_disabled`); device selected as in step 2; the cached grant for (device, capability, actor) is `on`
  with mode `auto` (else `no_consent`); the device-owner predicate of step 2 (guardian and shown delegation as the
  only exceptions); `refused` for medium/high with `on_behalf_of = none`; `min_interval_minutes` >=
  `DEVICE_REPORT_MIN_INTERVAL_MINUTES`; fewer than `DEVICE_MAX_SUBSCRIPTIONS_PER_DEVICE` active rows on the device
  and a per-actor creation rate limit (else `subscription_limit` / `rate_limited`); the app's `bridge_api` supports
  reports (else `unsupported`). The insert relies on the unique key on active rows: a second active subscription for
  the same (device, capability, actor, `on_behalf_of`) fails and the existing id is returned. The answer carries the
  device's reported interval for that capability; 0 means "only on request until the person sets an interval", and
  the subscription stays `active` but receives nothing.
* **P3 Audit.** One `subscription_created` row in the device's chain (actor, `on_behalf_of`, capability, minimum
  interval). No wake is sent: a report needs no server push.
* **P4 How the device learns it.** The device wakes itself with periodic background work at its smallest report
  interval (>= 15 min; the OS may defer it, G0-11) and sends a heartbeat. The heartbeat answer lists the active
  subscriptions of this device (`id`, `capability`, `actor`, `on_behalf_of`, `reply_pub`, `min_interval_minutes`). A
  subscription created between two heartbeats starts at the next one.
* **P5 Local checks, per subscription.** The local grant for `(origin, device_id, capability, actor)` is on and
  `auto`; the capability's report interval is > 0; the device-owner rule holds (an `agent:` actor only for
  `on_behalf_of` = the device's owner, an active guardian confirmed here, or a delegated reader already shown here);
  the OS permission is present; at least max(capability interval, `min_interval_minutes`) has passed since the last
  report for this subscription. A subscription that fails the grant check is reported back as refused and the device
  logs it; the server cancels it (P9).
* **P6 Sealing.** The device reads the sensor once per capability per run and builds, per subscription, the
  plaintext `{subscription_id, capability, value, measured_at, reported_at, seq}`; `seq` increases per subscription.
  It seals it to that subscriber's durable `reply_pub`: a fresh device-side ephemeral P-256 key per report, ECDH,
  HKDF-SHA-256 with the subscription id in the info string, AES-GCM with the subscription id as associated data. The
  sealed blob is `ephemeral public key || nonce || ciphertext`. It posts `POST /api/devices/self/reports` and records
  each report in the device log.
* **P7 Write and overwrite.** Per item, in one transaction: `UPDATE device_subscriptions SET last_report_at=now WHERE
  id=? AND device_id=? AND state='active' AND <cached grant for this actor is on and auto>`; rowcount 1, then upsert
  `device_reports` (`sealed`, `seq`, `reported_at`, `expires_at` = `reported_at` + 2 × effective interval) only if the
  new `seq` is greater than the stored one; otherwise the item is discarded (`rate_limited` if it arrives sooner than
  `min_interval_minutes` minus a tolerance). **One latest sealed value per subscription, overwritten; the core keeps
  no history.** One `report_written` row in the device chain; the cluster event `device:reported {subscription_id}`.
* **P8 Read.** `ctx.devices.latest(id)` or `GET /api/devices/subscriptions/{id}/latest`: the core answers only the
  identity whose `(actor, on_behalf_of)` equals the subscription's (404 for anyone else). Reads do not consume: the
  value stays readable until overwritten or expired. The status is `ok`, `no_report`, `expired` (past `expires_at`) or
  `cancelled`. The consumer unseals in memory and checks subscription id, `seq` (not lower than the last it saw) and
  `reported_at` inside the plaintext against the row, so a replayed older ciphertext (for example from a backup) is
  detected. The first read of each report writes one `report_read` row (repeated reads of the same report are not
  repeated); the device receives it with the next heartbeat answer and lists it.
* **P9 Cancel.** `UPDATE … SET state='cancelled', cancel_reason=? WHERE id=? AND state='active'`, and the report row
  is deleted in the same transaction, when: the consumer unsubscribes; the device owner cancels in the status list;
  the heartbeat reports the grant off, not `auto`, or the capability interval 0 (in the same transaction that updates
  the grant cache: revoke wins); the device refused it in P5; the device is revoked; the subscriber's agent account
  or plugin is disabled. `DEVICE_PERIODIC_REPORTS_ENABLED` switched off makes the heartbeat list no subscription and
  refuses every report; existing rows expire by the purge. One `subscription_cancelled` row per cancellation.
* **P10 Expiry and purge.** The leader deletes `device_reports` rows past `expires_at` every minute, in committed
  batches. An offline device therefore leaves no stale value: `latest` answers `expired`, never an old fix.

**Who holds the reply key.**

| Caller | Key pair | If it is lost |
|---|---|---|
| Plugin through `ctx.devices` (request) | created by the facade; private key in the memory of that instance until the request ends or expires | request ends `expired`; the plugin retries |
| Plugin through `ctx.devices` (subscription) | durable; private key in the plugin's vault subtree, read per `latest` call | the plugin cancels and subscribes again |
| HTTP caller | its own; the core never sees the private key | the caller asks again or subscribes again |
| Tool broker (agent path, request) | one pair per device tool call; private key in the worker's memory keyed by `(conversation_id, on_behalf_of, request_id)`, TTL = request TTL; the status tool answers `not_found` for any other run | the run moved to another worker: result lost, the agent asks again |
| Assistant plugin (agent subscription) | durable; private key in the profile's vault subtree, read by the broker for `lyndrix_device_latest` | the user re-creates the subscription |

No private reply key is ever written to a core table.

Honest limit: sealing protects the row, backups, the cluster event table and other readers of the database. The
receiving instance sees the plaintext in memory, and an installed plugin is trusted code (security-model section 1).
A durable subscriber key has no forward secrecy: whoever obtains it can open the latest report and every older
ciphertext still present in backups. Backups therefore keep at most what their retention allows, and a suspected
key leak means cancel and re-subscribe.

**Result codes:** `pending` (not yet answered), `ok`, `denied` (user refused or revoked in flight), `no_consent`,
`no_device`, `no_transport`, `expired` (TTL, or the holder of the reply key was lost), `rate_limited`, `refused`
(unattended caller for a medium/high capability), `unsupported` (app too old); for subscriptions also
`periodic_reports_disabled`, `subscription_limit`, `no_report`, `cancelled`, `unavailable` (vault unreachable in the
facade). **Fail closed:** database unreachable gives `no_consent`; an offline device ends `expired`, never a last
known fix unless the device marked its own value (security-model section 5 holds the rule set). **Races** follow
security-model section 6: each transition is one conditional `UPDATE` with a rowcount check, retried on
1020/1205/1213; revoke wins (the answer and report updates re-check the grant and discard late values); no
per-instance grant or requirement caches.

**Timing budget** (targets, measured in G0): wake delivered and fetched <= 15 s (p95), device read <= 20 s for
`auto`. An `ask` request waits for a human and may be answered minutes later; its TTL is 5 min. Reports arrive at the
set interval or later; how much later under Doze is G0-11. **Multi-device:** one device answers per request
(`select`); no broadcast. Values handed to an assistant are tagged `sensitivity: personal_location` and handled per
[assistant-platform.md](assistant-platform.md): what reaches the external model provider follows the user's
setting `location_to_model` (`off` default, `coarse`, `precise`; owner decision D-13), transcripts keep the
placeholder rule, and values never go into memory.

## 9. Push

Decision: [ADR-0003](adr/0003-push-transport.md). UnifiedPush with a self-hosted ntfy server; FCM deferred (an
embedded FCM distributor is a considered option there).

**Scope (owner decision D-2).** In the proof of concept push runs **only inside the private network**: the ntfy
server, the backend and the phone's distributor connection are reachable there only, and the app states it. Later
the push path may move to a public ntfy endpoint (payloads are encrypted either way; topic secrecy, publish rights
(G0-9) and rate limits then face the internet, and fetches still need the backend), or Matrix may be used as a
**notification provider or chat gateway** through the notification router (I11). Matrix is not the transport of
device requests or wakes (owner decision D-2b, open, default: no).

1. **Every message is encrypted.** UnifiedPush requires an RFC 8291 (Web Push) body for every message, wakes
   included. *Notifications* carry `{notification_id, title, body (truncated), deeplink, importance}` (<= 4096 bytes)
   to the device's registered key; the provider sees ciphertext and timing only, and the phone can display without a
   fetch. A *sensor wake* is an encrypted message **without request content**; the request itself is fetched over
   HTTPS. The app drops a message it cannot decrypt; such a message is not a wake. The core stores no push content.
   Periodic reports need no push (section 8).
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
5. **Deeplinks and content (owner decision D-30).** A `deeplink` is an in-app route of the enrolled origin, or a
   native screen of the app (requirement screen, approval screen); no external URL is ever opened from a push.
   **Notifications show their content; secret values never appear in a notification.** Payloads from the assistant
   pass its scrubber before they reach the router; approval notifications show the tool, the risk and the argument
   summary rendered by the owning plugin, with secrets referenced by name only. Notification endpoints carry a
   `sensitive` flag (operator-set, default off): for a sensitive endpoint the push shows a neutral text and the
   content only in the app. The opt-in screen states that shown notifications are readable by apps with
   notification-listener access, and by Android's notification history.
6. **Android constraints.** A UnifiedPush broadcast is not an exemption for starting a foreground service from the
   background; the distributor's 5-second raise is unverified (G0-2). On-demand `auto` for `location` therefore
   requires background-location permission, a battery-optimisation exemption and, on Android 14 and later,
   `FOREGROUND_SERVICE_LOCATION` if a foreground service is used; otherwise the grant works as `ask`. A force-stopped
   app receives nothing. Doze: ntfy's instant delivery uses a foreground service (documented).
   Lock screen default `VISIBILITY_PRIVATE`.
7. **Operational prerequisites.** The ntfy service exists and is run by the owner and the operator (owner decision
   D-12; hardening, auth and ACL, version pin, backup before the I1 production rollout). This is deployment work and
   sits **outside G0's exit**. A distributor app must be installed on each phone.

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

| Method | Purpose | Native screen |
|---|---|---|
| `getCapabilities()` | `{bridge_api, features[], os_permissions{}}` | none (read) |
| `beginEnrollment()` / `status()` | pairing (section 6; native confirmation shows the origin), suspended/ready, origin | enrollment confirmation |
| `getGrants()` / `openGrantSettings(capability)` | read device-local grants, modes and report intervals; opens the native settings screen where the user changes grant, mode (off/`ask`/`auto`) and the capability's report interval | grant screen (I2; interval field from I2c) |
| `getRequirements()` / `openRequirements()` (I2) | read open requirements; open the native requirement screen (confirm or decline each, high-risk confirmation) | requirement screen |
| `openGuardianSettings()` (I2) | the native screen where a proposed guardian is confirmed or a guardian grant switched off; shows delegations | guardian screen |
| `getRequestLog()` | the device log for the status list (requests, reports, server-side rows merged from the heartbeat) | none (read) |
| `registerPush()` / `unregisterPush()` | UnifiedPush registration | opt-in screen |
| `attachSession(keyId)` | tag a web session with this device | none (no grant or origin change) |
| `getPresenceStatus()` / `openPresenceKeySettings()` (I2) | whether a presence key exists; the native screen that creates (or removes) it and calls `PUT`/`DELETE /self/presence-key` | presence-key screen |
| `confirmPresence(challengeId)` (I6b) | opens the native approval screen for a challenge; returns `{challenge_id, decision, signature}` or `cancelled` to the page, which posts it with its device-tagged session to the owning plugin | approval screen |
| `getSpeechOptions()` / `openSpeechSettings()` (I6) | on-device recognition and synthesis availability per language, the device's voices and the chosen `stt`, `tts`, `voice_id`; the native speech settings screen | speech screen |
| `startRecognition(lang)` / `stopRecognition()` / `speak(text, voiceId)` / `stopSpeaking()` (I6) | on-device speech for the voice screen; text results go to the page; no audio leaves the device | none (operated by push-to-talk in the voice screen, foreground only) |
| `getLockedVoice()` / `openLockedVoiceSettings()` (I7) | the `voice_when_locked` switch; switching it on needs device credential or biometric | locked-voice screen |
| `openAssistantSettings()` | hint + deep link (11.3) | system screen |

**No method switches a grant on, changes an answer mode or a report interval, confirms or declines a requirement or
a guardian, sets the origin, creates, replaces or removes a presence key, or produces an approval decision without a
native screen the user operates.** A page can open such a screen; the decision is made on it. `confirmPresence`
returns a signature only after the user chose on the native screen and passed the system's user authentication.

**Native requirement screen (I2).** Lists each open requirement with "required by your administrator", actor id
and label, mode, interval, enforcement ("app locked" or "sign-in blocked" until confirmed), reason and creator.
Confirm or decline per requirement; confirming is a high-risk action (device credential or biometric), switches the
grant on with the required mode and interval, requests the needed OS permissions in order, and sends a heartbeat at
once so a lock lifts without waiting.

**Presence key creation (I2, [ADR-0014](adr/0014-user-presence-confirmation.md)).** The presence-key screen
explains the purpose ("confirm approvals with your fingerprint or screen lock"), then creates an EC P-256 signing key
in the Android Keystore with `KeyGenParameterSpec` `setUserAuthenticationRequired(true)` and
`setUserAuthenticationParameters(0, KeyProperties.AUTH_BIOMETRIC_STRONG | KeyProperties.AUTH_DEVICE_CREDENTIAL)`
(every use needs an authentication; API 30 and later), StrongBox when the device offers it, and an attestation
challenge from the server when the platform supports attestation. It signs the registration proof after a
`BiometricPrompt` with a `CryptoObject` and calls `PUT /self/presence-key`. Replacing a key notifies the user's other
devices and the bell, like an enrollment, and ends open challenges. The key is invalidated by the platform when the
secure lock screen is removed; whether adding a fingerprint invalidates it, and how the prompt behaves with device
credential as an allowed authenticator, are G0-13 checks. An invalidated key → the app shows "set up confirmation
again"; the server sees signatures fail (`presence_invalid`) and the plugin falls back as its policy says.

**Native approval screen (I6b).**

1. The assistant plugin creates a challenge for an approver's device: `presence_challenge(device_id, "approval",
   SHA-256(JCS{approval_id, approval_hash}), display)`; `display` is the plugin's server-side preview bound to
   `approval_hash` (tool, risk, argument summary, profile, on behalf of, references by name; scrubbed).
2. A push notification ("approval waiting: <tool>") opens the native approval activity directly from its
   `PendingIntent` (no trampoline through a receiver or service).
3. The activity fetches `GET /self/presence-challenges/{id}` with the device key and renders tool, argument preview
   and risk **natively** from `display`; the WebView is not involved in what is shown.
4. The user chooses approve or deny; the system `BiometricPrompt` with the presence key's `Signature` as
   `CryptoObject` asks for fingerprint or screen lock; the key signs `JCS{purpose, challenge_id, nonce, payload_hash,
   decision}`.
5. The activity hands `{challenge_id, decision, signature}` to the page (the `confirmPresence` result), which posts it
   with its device-tagged web session to the plugin's approval route. If the app's page is not running, the activity
   opens it with the approval deep link and passes the result once loaded.
6. The plugin accepts the decision only when (a) the presenting device-tagged session belongs to an allowed approver
   and (b) `verify_presence` returns the same user (and consumes the challenge). The plugin's rules (approvers,
   `destructive_requires_presence`, fallbacks) are in [assistant-platform.md](assistant-platform.md) and ADR-0014.

Revision 2.2 stated that the native layer cannot approve and that approval by the device credential would not be
added. That statement was about the **device credential**, which the app uses in the background without the user;
it stays true for it. The presence key is a different key that works only after a user authentication on the
native screen, and is the only native approval path.

**Version negotiation.** The UI gates a feature on `Capacitor.isPluginAvailable('DeviceBridge')`, the plugin being
active in the capability index, and `bridge_api >= min_bridge_api`. The heartbeat reports the same set, so the server
status list and `unsupported` replies are accurate. **Storage** as in section 6.

| Capability | Android permission(s) | Requested |
|---|---|---|
| push | `POST_NOTIFICATIONS` (API 33) | on the opt-in screen, never at startup |
| location | `ACCESS_FINE_LOCATION`/`ACCESS_COARSE_LOCATION`; for `auto` and reports: `ACCESS_BACKGROUND_LOCATION` (the user enables "allow all the time" in system settings), and for on-demand `auto` with a foreground service `FOREGROUND_SERVICE`, `FOREGROUND_SERVICE_LOCATION` | when the user switches the grant on; background only when choosing `auto` or setting an interval |
| wifi_name | location permission + location switched on, background location for `auto` and reports (SSID can read `<unknown ssid>`; exact set per API level is G0-6) | with the grant |
| activity, steps | `ACTIVITY_RECOGNITION` | with the grant |
| battery, network | none (network state permission as needed) | install time |
| voice | `RECORD_AUDIO`, `MODIFY_AUDIO_SETTINGS` | install time declared; runtime on first use |

**Background answers and periodic reports: OS prerequisites per capability.** Periodic reports use the platform's
periodic background work (WorkManager `PeriodicWorkRequest`, whose minimum interval is 15 minutes, hence the floor);
they do not start a foreground service. On-demand `auto` answers run from the wake. What the platform allows from
the background is stated per capability and verified in G0-11 on the reference phone, not assumed:

| Capability | Prerequisites for `auto` and reports | Open points (G0-11) |
|---|---|---|
| `location` | background location granted; battery-optimisation exemption recommended | whether a fresh fix is obtainable within a background work run, how often the platform throttles background fixes, behaviour in Doze and idle maintenance windows |
| `wifi_name` | location permission, location on, background location | whether the SSID is readable from background work |
| `activity`, `steps` | activity recognition; a step source without Play Services | which step and activity sources deliver in the background |
| `battery`, `network` | none | delivery latency under Doze only |

A capability whose G0-11 result fails keeps `ask` and on-demand only; the native screen then does not offer `auto`
or an interval for it.

**PR CI for the app repo** (unit tests including Robolectric for receiver, grant store, report worker, requirement
screen state, presence-key store and component enabling; lint; debug build) is a G0 deliverable **before** native
work; today only the tag-triggered release workflow exists.

## 11. Voice on the phone and the Android assistant role

### 11.1 Voice, client side

Owner decisions D-28, D-24 and D-19 replace the revision 2.2 design of I6. Server side: assistant-platform.md and
ADR-0013; [ADR-0010](adr/0010-voice-home.md) is amended, not replaced. Phone side:

* **Principal.** A voice turn on a phone runs **on behalf of the signed-in user** from the first version, as the
  user's **voice sub-profile** (an assistant profile of kind `voice` with its own agent account, a small fast model,
  a subset of the user's tool groups and its own spend cap; runtime `direct`). The revision 2.2 rule that a phone is
  a house-level client like a wall tablet is withdrawn.
* **Entry.** The voice entry shows only while the capability `voice_assistant` is active for the enrolled origin
  (the capability flag table ships with A2, so I6 needs I2).
* **Turn API (client contract).** `POST /api/plugins/lyndrix.plugin.ai_assistant/voice/turns`
  `{conversation_id?, text, locked?}` with the **device-tagged web session** only; the answer is an SSE text stream.
  Without `conversation_id` the plugin starts a voice conversation owned by the user; the client keeps the id for
  follow-up turns. Push-to-talk, foreground: the voice screen in the unlocked app, or the native locked-voice screen
  (11.3). The client renders and speaks the streamed text; a stream that is cut is not retried automatically (a turn
  may have started tools), the user repeats. The event format is the plugin's contract.
* **Speech settings (per device, in the app).** `stt` = `device` | `server`, `tts` = `device` | `server`, `voice_id`.
  Default: `device` for both when the phone reports the language as available on the device (`features.stt_on_device`,
  `features.tts_on_device`), else `server`. `device` STT uses only an on-device recognizer (API 31 and later offer
  `SpeechRecognizer.createOnDeviceSpeechRecognizer`); a recognizer that may send audio to a third-party service is
  never used for `device`. `device` TTS uses only voices that do not require a network connection
  (`Voice.isNetworkConnectionRequired()`). Language support, model download, quality, latency and offline behaviour
  are G0-12.
* **Server speech** is the assistant plugin's speech connector: `POST …/voice/stt` (audio in, text out),
  `POST …/voice/tts` (text and `voice` in, audio out), `GET …/voice/voices`, all with the device-tagged session and
  the plugin's quotas. The house voice is one entry of `voices`. Audio for `stt = server` is captured in the voice
  screen (G0-5) or by the native locked-voice screen; the app keeps no audio.
* **No ticket path for phones.** Phones need no voice ticket, no voice-server instance and no audio WebSocket. The
  ticket broker stays as designed for streaming-audio clients (11.2).
* **Risk on voice.** `read` tools run. A `write` or `destructive` call creates an approval that the same phone shows:
  the native approval screen once I6b is present, before that the app's approval view. **No approval is ever given
  by voice**, and no PIN is spoken or typed by voice.
* **Stated limit.** Until the connector for home automation exists (I4b), phone voice has Lyndrix tools and
  conversation only.
* **Latency.** Target: first streamed token below 1.5 s after the end of speech on the reference setup, measured in
  I6 for both speech paths.
* `RECORD_AUDIO` and `MODIFY_AUDIO_SETTINGS` are declared; the audio capture module moves into a shared client
  package; foreground only. AudioWorklet and audio focus behaviour is G0-5; audio focus for on-device speech is
  G0-12.

**Residual risk (stated).** A phone voice turn now carries the user's rights (through the voice sub-profile's tool
groups, never more than the user) instead of the narrower rights of a wall tablet, and its results are attributed to
the user. Whoever holds the unlocked phone with a live session can talk to the assistant as the user, as they could
type in the chat. Writes still need an approval on the screen, never by voice. Over the keyguard see 11.3.

### 11.2 What this part does not own

Turn API server, voice sub-profiles, direct runtime, speech connector, approvals and the ticket broker: part 2
([assistant-platform.md](assistant-platform.md), ADR-0013, [ADR-0010](adr/0010-voice-home.md)). This document fixes
only the phone contract above.

#### Streaming-audio clients (I11)

The ticket broker (`voice/tickets`, `voice/sessions`, `voice/jwks`, the tables `ai_voice_ticket_jti` and
`ai_voice_sessions`) stays as designed but moves to **I11**: it serves clients that stream audio to a voice server,
starting with the wall tablets at the switch (H4), which then run the house profile through a device account
(section 6). Phones do not use it. Contract and gate: [assistant-platform.md](assistant-platform.md) and
[ADR-0010](adr/0010-voice-home.md).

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
* **Keyguard and the locked-phone switch (owner decisions D-19, D-33).** A device-local switch `voice_when_locked`
  (default off; switched on only on the native locked-voice screen with device credential or biometric).
  * **Off:** over the keyguard the assist entry shows a native "unlock to use the assistant" screen. It never starts
    `MainActivity` and never shows the WebView, which holds a live web session. After unlocking, the normal voice
    screen is used.
  * **On:** the assist entry works over the keyguard in a **native** locked-voice screen (no WebView): push-to-talk,
    speech per the speech settings, the answer spoken. Every turn carries `locked: true`; the app derives it from
    `KeyguardManager.isDeviceLocked()` at the start of the turn. The native screen uses the device-tagged session of
    the app for the turn and speech routes only, with its own HTTP client, to the enrolled origin only; the session
    copy it needs is held in the app's keystore-protected storage, like the device key. No session → "unlock to use".
  * **Server caps for locked turns** (enforced by the assistant plugin): risk capped at `read`; tools tagged
    `personal` and device capabilities of medium or high risk refused; no approvals created or shown; no secret
    popups. App versions that support the switch always send the flag (true or false), and the plugin refuses a
    turn without it from such a device (fail closed); older versions, whose assist entry stays disabled over the
    keyguard, send none and are treated as unlocked (assistant-platform.md section 10.5).
  * **On the lock screen** no transcript and no answer text are shown; the screen shows a speaking indicator and
    plays the answer. Text is visible in the conversation after unlocking.
  * "Full access while locked" is later (D-33).
  * **Residual risk (stated):** `locked` is asserted by the app. It protects against a person holding the locked
    phone, not against a modified app (which, holding the session, has full access anyway). With the switch on, anyone
    holding the locked phone can ask read-level, non-personal questions as the user; the user accepted this by
    switching it on natively.
  * G0 keeps the observation item G0-4f (which activity shows over the keyguard) and adds G0-14 (the assist entry
    over the keyguard with the switch on and off).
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
screen, locked-phone switch) are unchanged.

## 12. Agent-neutral use

A user, a plugin and an agent call the same API. A user calls it over HTTP with a session; a plugin through
`ctx.devices`, which stamps `plugin:<own id>`; an agent through the core tools `device_request`,
`device_request_status` and `device_latest`, which the tool broker runs as a delegated identity (actor `agent:<id>`,
`on_behalf_of` = the human's bare username or `none`). The delegated credential is an in-process act-as handle that
never leaves the process ([ADR-0004](adr/0004-principal-model.md)). The consent allow-list names actors, never
asserted strings, and an agent can never exceed the user it acts for: a grant to an agent serves only requests and
subscriptions on behalf of the device's owner, an active guardian or a shown delegated reader (section 7.2). With
`on_behalf_of = none`, `medium` and `high` capabilities are refused (section 5.3). Presence verification is
agent-neutral in the other direction: an agent can cause a challenge (through an approval), never answer one. Agent
accounts: [ADR-0005](adr/0005-agent-identity.md); one audit envelope across devices, tools, secrets and approvals.

## 13. Privacy and security summary

Finding ids: security review C*/H*/M*/L*; architecture review A-B*/A-M*/A-m*; second round S2-*/A2-*. The third
round (S3-*, A3-*) is mapped in [security-model.md, Appendix C](security-model.md#appendix-c-review-3-finding-map);
the rows below that carry third-round ids name the sections of this part. Owner decisions applied in revision 3 are
in the second table.

| Finding | Addressed in |
|---|---|
| C3 values on the bus | 5.4, 8 (no values on the bus, sealed responses and reports, content-free events, sensitive topics) |
| C4 server decides consent | 7.2, 7.4 (device-local authority, server only off, required grants confirmed natively, explicit lists, keyed by origin and device) |
| S2-C1 grants not bound to origin | 6, 7.2, 10 (keyed by `(origin, device_id)`, native confirmations, native origin check) |
| S2-M5 `none` device requests | 5.3, 7.2 (refused for medium/high, also for subscriptions) |
| S2-M6 server-supplied labels | 7.2 (label captured at grant time, "reason (from server)") |
| H1 SSRF via push endpoint | 9.2 |
| H2 stolen session enrolls a device | 6 (fresh web-session, pairing code, native confirmation, notification, cap, expiry) |
| S2-M1, A2-M4 device-key expiry and disabled accounts | 5.7, 6 (`expires_at` and `users.disabled_at` in A1) |
| S2-L1 pairing denial of service | 5.2, 6 (per-source pools, global cap, 8 digits, failure counters) |
| S2-M2 recipients | 5.6, 9.4 (core visibility decision, re-check at send) |
| S2-M3, A2-m4 ntfy publish rights, wake encryption | 9.1, 9.3, ADR-0003 (G0-9) |
| S2-M4 deeplinks, key material | 5.1, 9.2, 9.5 |
| S2-L2 notification exposure | 9.5 (`sensitive` flag, listener statement, no secret values) |
| S2-M10, A2-m6 framework version | 10 (exact pin, G0-10, native origin check) |
| S2-M14, S2-L3, S2-L5 voice ticket, identity, keyguard | 11.1 (no ticket for phones; turn API with device-tagged session), 11.3 (locked-phone switch, native only) |
| A2-M1 `ask` and synchronous requests | 5.2, 5.3, 8 (asynchronous requests) |
| A2-M3 mixed-version fence | 5.7 (cluster version gate, also for the A2 additions) |
| A2-M5, A2-m11 capability index, assistant gate | 5.5, 11.3 (flag table, hysteresis, opt-out only) |
| A2-M7 voice external gate | 11.1, 14 (no external gate for phone voice; speech connector configured by the operator) |
| A2-m9 device keys in the users API | 5.2 |
| S2-L4, A2-m7 audit chain | 5.1, 7.2 (per device, anchors, server-side rows merged into the device log) |
| H3 self-asserted requester | 5.3, 12 (ctx-bound facade, derived actor) |
| H4 scheduled location | 1, 7.2, 8 (periodic reports opt-in per sensor on the device, 15-minute floor, one latest sealed value, operator switch off by default; owner decision D-4) |
| H5 voice ticket and PIN on phones | 11.1 (no ticket for phones, no PIN by voice), 5.3 (PIN prepared) |
| H9 values into transcripts and memory | 8 (tag, `location_to_model`, placeholder rule; part 2 rules) |
| H12 origin binding, assist data | 6 (origin binding), 11.3 (no assist context, keyguard) |
| sec-M1 audit tamper | 5.1, 7.2 (hash chain per device, device log) |
| sec-M2 push hygiene | 9.2, 9.3, 9.6 |
| sec-M3 cluster races | 8 (conditional updates, revoke wins, P7, P9), 5.3 (challenge consumption) |
| sec-M4 fail-closed | 7.4 (unknown requirement state is unmet once due), 8 and security-model section 5 |
| sec-M5 values are claims | 1 (non-goal), 7.4 ("claimed, not delivering") |
| L1 push metadata | 9 and ADR-0003 (accepted) |
| L3 audit visibility | 7.2, 7.5, 5.2 (owner and admin see metadata, never values; owner decision D-1) |
| A-B3 principal model | 5.3, 12 |
| A-B4 reply path | 8 |
| A-M1 reuse `UserApiKey` | 6, ADR-0002 |
| A-M2 core size | 5.1 (one sentence per addition), 5.6, ADR-0001 |
| A-M3 static capabilities | 5.5 |
| A-M4 push content | 9.1, ADR-0003 |
| A-M5 audience and preferences | 9.4 |
| A-M6 multi-device, offline | 8 |
| A-M7 versions, CI | 10 |
| A-m1 MariaDB specifics | 5.1, 8 |
| A-m2 allow-list `null` | 5.1, 7.2 |
| A-m3 timing budget | 8 |
| A-m4 gates | 11.1, 14 |
| A-m8 scheduled mode | 8, 14 (I2c), 15 |
| A-m10 `ctx.requester()` | 5.3 |
| A-m11 wake word narrowing | 1, 2 |
| A-M8 voice homes | 4, 11.1, 11.2 |
| S3-H2 device-owner predicate | 7.2, 7.5, 8 step 2 and P2/P5, 12 |
| S3-M2 request ownership, reply key | 5.2, 5.3, 8 |
| S3-M5, A3-m6 rollback, late join, disabled accounts | 5.7 (also rollback below A2) |
| S3-H3, A3-M6, S3-M6 phone voice in I6 | 11.1, 14 (user principal through the voice sub-profile; owner decision D-28) |
| S3-L7 plugin actor grants | 7.2 |
| S3-L9 long-poll waits | 5.2 |
| A3-M1 A1 as its own release | 5, 5.7, 14 |
| A3-m1, A3-m2, A3-m15, A3-m16 noise list, heartbeat index, visibility predicate, `devices.username` | 5.4, 5.2, 5.6, 5.1 |
| A3-m7, A3-m8, A3-m19 D-12 timing, G0 gates, dispatch | 16, 14, 11.2 |

| Owner decision (revision 3) | Applied in | New control and where it is enforced |
|---|---|---|
| D-1 visibility | 7.2, 7.5, 8 step 2 | values only through a grant confirmed on the device (device and core request check); guardians activated on the child's device; delegations shown on the device before they work |
| D-2, D-2b push scope | 9, ADR-0003 | private network in the proof of concept; Matrix not a device-request transport |
| D-3 required grants | 7.4, 5.2 | `authenticate_request` and the device-key fence refuse with `requirements_unmet`; fail closed once due; audited exemptions |
| D-4, D-5 background answers, periodic reports | 7.1, 7.2, 8 P1–P10, 10 | `auto` for every capability; interval floor; operator switch; one latest sealed report; daily summary on the device |
| D-6, D-27, D-31 approvals on the phone | 5.3, 10, ADR-0014 | presence key with per-use user authentication; single-use challenges; plugin checks session and verified user |
| D-13 location to the model provider | 8 | `location_to_model` (`off` default) in the assistant plugin |
| D-19, D-33 locked phone | 11.3 | native locked-voice screen; server caps for `locked: true` |
| D-24, D-28 phone voice | 11.1 | turn API with device-tagged session; voice sub-profile; on-device speech only with on-device engines |
| D-30 notification content | 9.5 | content shown, secret values never, scrubber, references by name |

Controls added in revision 3 are listed for the security model (enforcement point, fail-closed rule, cluster-safe
transition, quota, test) as follows; security-model.md takes them over:

| Control | Enforcement point | Fail closed | Cluster-safe transition | Quota | Test |
|---|---|---|---|---|---|
| Required grants | `authenticate_request` (device-tagged sessions), device-key fence, `POST /self/sessions` | unknown state once due = unmet | state rows insert-ignore, heartbeat update forward-only in `reported_at`; revoke and exemption by conditional update | requirement creation rate per admin | locked session refused on every route but logout; `sign_in_blocked` issues no session; grace; exemption; grant switched off locks at the next heartbeat; mixed-version gate |
| Guardians, delegations | core request and subscription check (device-owner predicate); device serves only confirmed and shown rows | no active row = no exception | `proposed → active` by conditional update on the device's confirmation; `revoked` wins | proposals per admin, delegations per guardian | adult value refused to an admin without a grant; delegation works only after `shown_on_device_at` |
| Subscriptions and reports | core subscription insert (P2), report write (P7), `latest` ownership (P8) | switch off = no reports; vault unreachable = `unavailable`; expired = no value | P7 conditional update plus upsert with `seq`; P9 cancel in the grant-cache transaction | `DEVICE_MAX_SUBSCRIPTIONS_PER_DEVICE`, creation rate, `min_interval_minutes` | no history kept; overwrite; expiry; revoke in flight discards the report; 404 for other identities; replayed older ciphertext detected |
| Presence key and challenges | `PUT /self/presence-key` (device key + proof), `verify_presence` | missing facade, revoked device, disabled user, invalid signature = not verified | challenge `open → used` by one conditional update | `DEVICE_MAX_OPEN_PRESENCE_CHALLENGES`, TTL | replay refused; expired refused; signature of another device refused; key replacement notifies other devices |

## 14. Increments for this part

Integrated plan, dependencies and verification: [index.md](index.md). Core releases for this part: **A1** (a
release of its own, released when merged; first used by I1) and **A2** (with I2; I2c and I6b use parts of it);
`min_core_version` of the `device-bridge` plugin is A1 for I1 and A2 for I2, I2b and I2c. Every increment:
own branch per repo, tests, CI green, CodeQL before the PR, independent review, release per Lyndrix rules, one
merge = one deploy and a check; core changes reach production only after sign-off.

**Edges for this part.** A1 → I1; G0 push items → I1; I1 → I2 → I2b (also G0-6); I2 → I2c (also G0-11); I1, I2,
I3b → I6; I1, I2, I3b → I6b (G0-13 for the device check); I2, I6, G0-4 and G0-14 → I7. The proof of concept that the
owner accepts (D-32) includes I1, I6 and I6b from this part.

**G0 spikes (reference phone, owner-run, written checklist).**

* **Entry item (owner decision D-15):** the reference phone is a current flagship phone on a current Android
  release, named by the owner, who runs the tests.
* **Trial counts:** percentiles need at least 30 wakes over two nights per condition.
* **Who builds:** the implementation team builds the spike app and the RFC 8291 encryption harness in a `test/`
  branch of the app repository; the owner installs and runs them.
* **Failure path:** if the push spike (G0-1 or G0-3) fails and FCM is unacceptable, the owner decides through D-2 and
  the ADR-0003 revisit.
* **Not in G0's exit:** push-server hardening is deployment work, due before the I1 production rollout (9.7).

| Id | Spike | Pass | Fail consequence |
|---|---|---|---|
| G0-1 | UnifiedPush/ntfy wake under Doze (screen off, 30+ min; with and without battery exemption; >= 30 wakes over two nights per condition) | p95 wake-to-fetch <= 15 s with exemption | revisit FCM (ADR-0003) |
| G0-2 | Does a UnifiedPush message let a `location` foreground service start from the background; tap-to-share and background location | `auto` possible, or `ask` works every time | on-demand `auto` for location dropped, `ask` only |
| G0-3 | Encrypted messages end to end, notifications **and wakes**: server-side RFC 8291 encryption, ntfy relay of a binary body, connector 3.x decryption and display; an undecryptable message is dropped | notification shows decrypted text; wake triggers a fetch; garbage is dropped | fall back to wake-then-fetch for notifications; revisit ADR-0003 |
| G0-4 | Assistant list behaviour (11.3, items a to f) | per table | fallback variant B |
| G0-5 | `getUserMedia` with manifest permissions; AudioWorklet and audio focus in the remote-loaded page | capture and playback work | server speech only from the native screen; voice screen without web capture |
| G0-6 | Wi-Fi name permission set on Android 13 and 14; activity and step APIs without Play Services | values returned | capability not offered |
| G0-7 | Crypto: P-256 ECDH, HKDF, AES-GCM and ECDSA P-256 verification with the core's declared dependencies (`pycryptodome`; `cryptography` is not declared in the core requirements) and RFC 8291 in the plugin | round trip with a reference implementation, also for sealed reports and presence signatures | add a declared dependency (release A2) |
| G0-8 | Credential backup/restore on a new phone | decrypt fails, re-enroll works; no presence key survives | adjust backup rules |
| G0-9 | ntfy publish rights: the core publishes with its own token, anonymous publishing is denied, UnifiedPush delivery still works. Test server: a throwaway push server with authentication on a development host, defined in the spike branch by the implementation team; never the production server | delivery works | accept anonymous publishing to push topics and state it (9.3) |
| G0-10 | Framework version decision: stay on 7.x with a written risk note, or move to a patched release and configure the trusted origin | decision recorded; native origin check works either way | n/a (a move goes only to a patched release) |
| G0-11 | Background answer and periodic report per capability with the app not in the foreground: idle mode and Doze, the 15-minute floor of periodic work and its real spread, throttling of fresh location fixes in the background, Wi-Fi name from the background, step and activity sources | per capability: reports arrive within 2 × the interval over a night; on-demand `auto` answers within the timing budget | that capability keeps `ask` and on-demand only; no interval offered |
| G0-12 | On-device speech recognition and synthesis in the target language: availability of an on-device recognizer and of offline voices, model download, quality, latency, offline behaviour, audio focus | usable quality, latency within the I6 budget, works offline | default `server` for that direction |
| G0-13 | Keystore key with per-use user authentication (biometric or device credential), signing through `BiometricPrompt` with a `CryptoObject`, the prompt opened from a notification action, behaviour when a fingerprint is added or the screen lock removed, StrongBox, key attestation chain | a signature only after an authentication each time; prompt works from the notification; invalidation behaviour recorded; attestation chain recorded | device-confirmed approvals not offered on that phone (web flow with fresh re-authentication) |
| G0-14 | The assist entry over the keyguard with `voice_when_locked` off (native unlock screen) and on (native locked-voice screen, `KeyguardManager.isDeviceLocked()` true, no WebView, no text on the lock screen) | as described, on the reference phone | locked voice not offered; switch hidden |

Also in G0: app PR CI, tag app 0.3.0 after an SSO test, ADR-0001 to 0003 and ADR-0014 confirmed against the results.

| Increment | Scope and repos | Entry gate | Exit criteria | Tests |
|---|---|---|---|---|
| **I1** push to phone | uses **core release A1** (section 5.7; released on its own when merged); `device-bridge` 0.1 (`min_core_version` = A1; ntfy transport, `app_push`, encrypted payloads and wakes); app `DeviceBridge` (`getCapabilities`, Keystore storage, `PushService`, enrollment, native confirmations for `setServerUrl` and enrollment, native main-frame and origin check); UI device list, per-endpoint push mute; `notification:routed` on the sensitive list; static capability `push` only | for the device-bridge plugin, the app and turning on enrollment: G0 push items (G0-1, G0-3, G0-8, G0-9) passed, G0-10 decided; push-server hardening done before the production rollout (private network only, D-2) | a real encrypted notification on the reference phone, read state synced, enrollment and revoke work; device keys expire; **mixed-version test on the HA bench: enrollment refused until every instance runs A1** | server simulator, Robolectric (receiver, key store), device checklist (Doze, offline, ntfy down), mixed-version test |
| **I2** consent, location, required grants, presence key | **core release A2**: grants with off/`ask`/`auto` for every capability, asynchronous request queue with long-poll, sealed response, audit with one chain per device and anchors, `device_admin_audit`, `ctx.devices`, `device_capability_flags`; required grants with both enforcement levels, grace and exemptions; guardians and delegations; presence key registration and challenges (core and facades); per-device push preferences and quiet hours; app: status list, native grant screen (three choices), native requirement screen, guardian screen, presence-key screen | I1 | revoke/offline/denied/rate-limit matrix green on simulator and device; **an `ask` request answered after 2 min succeeds**; origin switch plus re-enroll carries no grant and no presence key; `none` requests for medium/high refused; an admin without a grant gets `no_consent` for an adult's location; guardian works only after confirmation on the child's device, a delegation only after it was shown; requirement matrix (`app_locked`, `sign_in_blocked`, grace, unknown state once due, exemption, grant switched off later) green; presence challenge single use, expiry, revoked device and wrong device refused; **mixed-version test: requirement creation refused until every instance runs A2**; no value in logs, bus table or backups | simulator (races, revoke in flight), security tests of security-model section 11, device checklist |
| **I2b** more sensors | battery, network, Wi-Fi name, activity, steps, each with `ask` and `auto` including background answers; typed schemas in `device-bridge` | I2, G0-6 (G0-11 for background) | each sensor with its permission flow; `auto` offered only where G0-11 passed | as I2 |
| **I2c** periodic reports and subscriptions | core (A2 subscription part active), `device-bridge` (typed latest-report facade), app (report worker, interval field, daily summary), UI (subscriptions in the status list); the operator switch `DEVICE_PERIODIC_REPORTS_ENABLED` | I2, G0-11 | sequence P1–P10 green on the simulator: overwrite, no history row anywhere, expiry, cancel on grant off (revoke wins), report refused below the interval, 404 for other identities, replayed older ciphertext detected; on the reference phone one capability reports at its interval over a night with the app in the background; daily summary shows the count | simulator, Robolectric (worker, sealing), device checklist |
| **I6** voice on phone (phone side) | app: voice screen with push-to-talk, turn API client (SSE), speech settings, on-device recognition and synthesis through the bridge, server speech through the speech connector; shared audio package. Server side (turn API, voice sub-profile, direct runtime, speech connector) in the assistant plugin ([assistant-platform.md](assistant-platform.md)) | I1, I2, I3b (no external gate; the speech connector needs the operator's configuration) | a voice turn on an enrolled, unlocked phone runs as the signed-in user through the voice sub-profile, with on-device speech where G0-12 passed and server speech otherwise; first-token latency measured against the 1.5 s target; a write call creates an approval shown in the app, none by voice; an untagged session is refused by the turn API; phones use no ticket; the voice entry is not reachable over the keyguard (the assist components stay disabled until I7) | contract test of the turn client against the plugin, device checklist |
| **I6b** approvals on the phone (phone side) | app: native approval screen opened from the push, `confirmPresence`, presence-key prompts; core presence facades from A2 in use by the assistant plugin | I1, I2 (A2), I3b; G0-13 passed on the reference phone | a destructive approval confirmed with fingerprint or screen lock on the reference phone; the signature replayed, sent for another approval, from another device or after expiry is refused; an approver without a presence key uses the web flow with fresh re-authentication; the notification shows tool and argument summary and no secret value | simulator (verify, consume, races), Robolectric (screen state), device checklist |
| **I7** assistant role and locked-phone switch | native assist components, capability-driven enabling with hysteresis and opt-out, native keyguard screen, native locked-voice screen and the `voice_when_locked` switch, hint and deep link; needs the flag table from A2 | G0-4 and G0-14 results, I2, I6 | variant A: listing appears and disappears with the capability; variant B: not-configured state; **switch off:** over the keyguard the native unlock screen shows and no WebView starts; **switch on:** a locked turn runs with `locked: true`, a read tool works, a `personal` tool and a medium/high device capability are refused, no approval is created, no text appears on the lock screen | Robolectric (component enabling, hysteresis, locked flag), device checklist |

## 15. Later, not designed further

* **Intervals below 15 minutes and continuous streams.** They would need a permanently visible foreground service;
  not in v1 and only with a new owner decision.
* **Enforcing key attestation** for presence keys (recorded from I2, not enforced).
* **Requirement enforcement for browser sessions** on other machines.
* **WebAuthn or passkeys** for approvals in a browser on another machine (ADR-0014 revisit trigger).
* PIN elevation on phones through `verify_presence` with purpose `elevation` (owner decision D-31, prepared).
* "Full access while locked" (owner decision D-33).
* A public push path (public ntfy endpoint) or Matrix as a notification provider (owner decision D-2, D-2b).
* FCM transport and the embedded FCM distributor (revisit triggers in ADR-0003), iOS.
* Subscriptions created by a model tool (v1: only on the user's action).

## 16. Open decisions for the owner (this part)

Numbers are stable; a decided row states the owner's answer in neutral words.

| Id | Decision | Status and default used |
|---|---|---|
| D-1 | May an admin or parent see another adult's or a child's location? | Decided: adults only through a grant that person confirmed on the device, admins included; admins see metadata and revoke. A child's values: the assigned guardian, confirmed once on the child's device and visible to the child; an admin who is not the guardian only with the guardian's delegation (7.5) |
| D-2 | Must push work outside a private network? | Decided: the proof of concept pushes only inside the private network; later a public ntfy path or Matrix (9) |
| D-2b | Is Matrix meant as a push path to the phone (transport of device requests)? | Open, default: no; Matrix is a notification provider or chat gateway candidate (I11) |
| D-3 | Device-local consent for medium/high capabilities; may the server require grants? | Decided: device-local consent stays; the server switches nothing on but may request and require a grant; the user confirms in the app; hard enforcement per requirement, "app locked" or "sign-in blocked" (7.4) |
| D-4 | Periodic (scheduled) sensor reports? | Decided: configurable, opt-in per sensor, interval in minutes set in the app, floor 15 minutes; operator switch default off (7.2, 8) |
| D-5 | Background `auto` or `ask`? | Decided: every capability may answer completely in the background (`auto`) when the person picks it; `ask` stays preselected for medium/high (7.2) |
| D-6 | PIN or approval on phones? | Decided: confirmation through the Android keystore with screen lock or fingerprint, bound to the account signed in on the device: the presence key (10, ADR-0014) |
| D-12 | Who runs ntfy and the other operated services? | Decided: the owner and the operator run every service |
| D-13 | Location data to the external model provider? | Decided: possible only after the user's explicit opt-in: per-user setting `location_to_model` (`off` default, `coarse`, `precise`) (8) |
| D-15 | Reference phone and who runs the on-device tests? | Decided: a current flagship phone on a current Android release, named by the owner; the owner tests |
| D-18 | Device identity for shared devices; phone voice principal | Decided: shared devices (wall tablets) get their own device account with a human owner (release B, section 6); phone voice runs as the signed-in user from the first version (11.1, D-28) |
| D-19 | Voice over the lock screen | Decided: configurable per user on the device (`voice_when_locked`, default off); when on, locked turns are capped (11.3, D-33) |
| D-24 | Speech on the phone | Decided: the phone's on-device speech where it can, a voice selector in the app, the speech connector to the operator's speech services otherwise; no per-phone voice instances (11.1) |
| D-27 | Where are approvals decided? | Decided: only in Lyndrix (web UI or app, device-confirmed on the phone with the presence key); never in chat gateways; approval notifications of non-human accounts reach their owner (release B) |
| D-28 | Phone voice in I6 | Decided: the app runs in the rights context of the signed-in user, with a voice sub-profile using a small fast model for quick answers (11.1) |
| D-30 | Notification content in pushes | Decided: content may be shown; secret values never (9.5); the `sensitive` flag stays for operators |
| D-31 | Critical actions on phones in v1 | Decided: approvals (device-confirmed where a presence key exists); PIN prepared, not wired (5.3) |
| D-32 | Scope of the proof of concept the owner accepts | Open, default: push on the phone (I1), chat in web and app (I9), phone voice as the user (I6), one approval confirmed on the phone (I6b), one home-automation tool through the connector (I4b) |
| D-33 | Locked phone | Open, default yes: capped at `read` without personal data; "full access while locked" later |
