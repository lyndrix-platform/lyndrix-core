# Device Bridge: push, on-demand device sensors, voice assistant

> **Status: design proposal, nothing of this is implemented.** Written 2026-12-12 against core 1.13.2 (API 1.15),
> `lyndrix-app` 0.3.0, `lyndrix-ui` 1.12.x. Anything marked **(to verify)** is Android/ecosystem knowledge that
> must be tested on a real device before the design is frozen.

## 1. Goals

1. **Push notifications** from Lyndrix to the phone through the Lyndrix app.
2. **Device sensors on demand** (location first; then battery, network/Wi-Fi name, activity, steps). Never
   continuous tracking: a sensor is read only when the backend asks for it (or when the user configured a
   schedule explicitly), and the app shows a **status list**: which sensor is shared, since when, who asked last.
3. **Voice assistant on the phone**: talk to the house assistant from the app like on the wall tablets
   (push-to-talk, STT, assistant, TTS, PIN elevation as on the tablets).
4. **Android system assistant**: the app can be chosen as the device's default assistant, but is offered
   only while a plugin asks for it.

North star (drives the shape of every API below): the **AI-Assistant plugin is to be developed into the
complete assistant**, and today's external agent (Hermes) will move into it later. So every API here is
**agent-neutral**: a plugin, a user, or an agent identity is a *requester*; nothing is Hermes-specific.
See sections 9 and 10.

### Non-goals

* No always-on microphone, no hotword in the background, no continuous location history.
* No iOS in this design (no iOS app exists; see open decisions).
* No change to Hermes, its container or its configuration.

## 2. What exists today (facts that shape the design)

| Area | Fact |
|---|---|
| Notifications | `ctx.notify` → router → per-provider fan-out (done) → `GatewayAdapter.send`. `OutboundMessage` carries a target *provider/channel*, **no recipient**; the router does not hand `required_permission`/audience to the adapter. No push code of any kind exists. |
| Devices | No device concept. A login is a `UserApiKey` labelled `web-session ·`; its token lives in the WebView's `localStorage` and is not readable by native code. Sessions expire. |
| Live channel | SSE with a closed topic set per account, alive only while the WebView is alive. |
| App | Capacitor 7, remote UI, `BackendSwitcherPlugin` as the native bridge. Only the `INTERNET` permission, no push/location/audio permissions, no services. FCM Gradle hook exists but there is no Firebase project or `google-services.json`. 0.3.0 is not tagged yet. |
| Voice | Tablet clients are server-side instances per `client_id` (one WebSocket each, wake word on the server, per-client static token). Audio is PCM16/16 kHz over WebSocket; STT/TTS are Wyoming services reachable only from the voice host. There is **no push-to-talk message** in protocol v0. PIN elevation (Ed25519 grant, extra WS messages) is merged on the voice side and the PIN plugin is installed, but its keys are not yet configured on every instance, so it is not in use yet. |
| AI-Assistant plugin | Claude Code in a sandboxed runner, text chat. It has **no voice and is not Jarvis**; "voice capability" cannot be derived from "AI-Assistant plugin installed". |
| Manifest | No `capabilities` field. Precedent for "plugin declares X, core indexes it without plugin knowledge": `panels`, `ai_instructions_route`, `register_nav_entries`. Unknown manifest fields are silently dropped by an older core, so plugins must `getattr`-guard. |

## 3. Architecture overview

```
 consumers (plugins, users, agents)                      phone (lyndrix-app)
 ──────────────────────────────────                      ────────────────────────────────────────
 devices.request("location", ...)  ──┐                    native DeviceBridge  (token in Keystore)
 ctx.notify(endpoint, ...)         ──┤                      ├─ PushReceiver  (UnifiedPush; wake only)
                                     ▼                      ├─ RequestWorker (fetch → check → read → answer)
   ┌───────────────────────── core: `devices` component ─────────────────┐
   │ registry · consent grants · request queue · inbox · audit · capability index │◄── HTTPS (device token)
   └───────┬──────────────────────────────────────────────────────────────┘      ▲
           │ PushTransport interface (core.api)                                      │ wake ping (content-free)
           ▼                                                                         │
   plugin `device-bridge`: push transports (ntfy/UnifiedPush; FCM optional),  ───────┘
   `app_push` gateway adapter (audience resolution), sensor facade (REST + schemas)
   plugin `voice-bridge`: voice session broker for the assistant (capability `voice_assistant`)
```

Split of responsibility ("core stays thin"):

* **Core** gets one generic component, `devices`: device registry, per-capability consent, request/response
  queue, inbox, audit, capability index, and the `PushTransport` interface. It contains **no** sensor logic,
  **no** push provider, **no** voice.
* **Plugin `device-bridge`** (new): push transports, the `app_push` gateway adapter, the sensor facade for other
  plugins (typed schemas, rate limits, permission `plugin:device_bridge:sensors:read`).
* **Plugin `voice-bridge`** (new, or a mode of the AI-Assistant plugin later): mints voice sessions for the app.
* **App/UI**: native `DeviceBridge` plugin, device & privacy settings with the status list, voice screen.

## 4. Core `devices` component (API 1.16)

Placement per the canonical anatomy: `app/core/components/devices/{model,logic,api}`, one service singleton,
router registered in `main.py`, tables created with `ensure_table_once` under
`db_instance.advisory_lock("lyndrix_bootstrap")`, cluster-safe (shared DB, `cluster=True` bus events).

### 4.1 Data model

| Table | Purpose / key columns |
|---|---|
| `devices` | `id` (uuid), `user_id`, `name`, `platform`, `app_version`, `flavor`, `token_hash` (SHA-256 of the device token), `created_at`, `last_seen_at`, `revoked_at` |
| `device_push_endpoints` | `device_id`, `provider` (`unifiedpush`, `fcm`, …), `endpoint` (opaque string; treated as a secret, never logged), `updated_at` |
| `device_grants` | `device_id`, `capability`, `state` (`off` / `on_demand` / `scheduled`), `schedule` (json, optional), `allowed_requesters` (null = every requester that declared the capability, else list), `updated_at` |
| `device_requests` | `id`, `device_id`, `capability`, `params` (json), `requester` (`plugin:<id>` / `user:<name>` / `agent:<id>`), `state` (`pending` → `delivered` → `answered` / `denied` / `expired`), `created_at`, `expires_at` (default 60 s), `response` (json, **purged after delivery to the requester, hard cap 5 min**) |
| `device_inbox` | `id`, `device_id`, `kind` (`notification` / `wake`), `payload` (json), `expires_at`; the content of pushes is fetched from here, not sent through the push provider |
| `device_audit` | `ts`, `device_id`, `capability`, `requester`, `outcome` (`served` / `no_consent` / `no_device` / `denied_by_device` / `timeout` / `rate_limited`). **Never contains sensor values.** Retention 90 days (setting). |

### 4.2 Device credential

* A device is enrolled by a **logged-in user** from the app: `POST /api/devices` (normal session auth).
  The reply contains the **device token once**. The app hands it to the native `DeviceBridge`
  immediately, which stores it in Android Keystore-backed storage (EncryptedSharedPreferences); the WebView
  never keeps it.
* The device token is **not** a web session: it only authenticates the `/api/devices/self/*` endpoints (scope
  `device:self`), does not expire with the web session, is revocable per device, and dies when the user is
  disabled or deletes the device. Rotation: `POST /api/devices/self/rotate`.
* Rate limits per device and per requester; failed-auth backoff like the login guard.

### 4.3 HTTP API

User (session auth, own devices only; admins can list/revoke all with `admin:write`):

| Method and path | Purpose |
|---|---|
| `POST /api/devices` | enroll → `{device_id, device_token}` |
| `GET /api/devices` / `PATCH /api/devices/{id}` / `DELETE /api/devices/{id}` | list, rename, revoke (revoke wipes endpoints, grants, pending requests) |
| `GET /api/devices/capabilities` | **capability index**: for every capability (core vocabulary + declared by active plugins): label, risk class, modes, and `requested_by[]` (plugin ids with their `reason`) |
| `GET/PUT /api/devices/{id}/grants` | the consent state per capability; instant effect |
| `GET /api/devices/{id}/audit` | the status list's history: who asked what, when, outcome |

Device (device token):

| Method and path | Purpose |
|---|---|
| `PUT /api/devices/self/push` | register/replace the push endpoint |
| `POST /api/devices/self/heartbeat` | app version, OS permission state per capability (so the status list can show "granted in Lyndrix but denied by Android") |
| `GET /api/devices/self/pending` | pending requests + inbox items + current grants (one round trip after a wake ping) |
| `POST /api/devices/self/requests/{id}/response` | answer a request (value, or `denied`) |
| `POST /api/devices/self/inbox/{id}/ack` | confirm display of an inbox item |

### 4.4 Python API for consumers (`core.api`)

```python
from core.api import devices            # read/request facade, no persistence access

reply = await devices.request(
    user="alice",                       # or device_id=...
    capability="location",
    params={"max_age_s": 300, "accuracy": "coarse"},
    requester=ctx.requester(),          # plugin:<id> now; agent:<id> / user:<name> later
    timeout=45,
)                                       # DeviceReply(status="ok"|"no_device"|"no_consent"|"denied"|"timeout", value=...)

await devices.notify_user("alice", title=..., body=..., deeplink=..., endpoint=...)   # inbox + wake
devices.list_for_user("alice")          # [DeviceInfo(id, name, last_seen, capabilities=[...])]
```

* No requester may bypass consent: `request()` consults `device_grants` **and** the requester allow-list before
  anything is queued, and the **device checks again** before reading a sensor (defense in depth; the device is
  the final authority).
* A reply is delivered to the waiting coroutine through a cluster bus event (`device:response`, `cluster=True`);
  the DB row is the fallback when the waiting instance changed. No answer = `timeout`, never an exception.
* `PushTransport` (ABC in `core.api`): `async send_wake(endpoint, *, hint: str) -> bool`. Registered by plugins
  with `ctx.register_push_transport(provider, transport)` (`getattr`-guarded on older cores).

### 4.5 Manifest extension

```python
manifest = ModuleManifest(
    ...,
    device_capabilities=[
        {"id": "location", "reason": "Show where the vehicle owner is on the map", "modes": ["on_demand"]},
        {"id": "push", "reason": "Notify you about incidents"},
    ],
)
```

The core indexes the field exactly like `panels`/`ai_instructions` (zero plugin knowledge, no stored bodies)
and serves it through `GET /api/devices/capabilities`. A plugin that is disabled disappears from `requested_by`.
`voice_assistant` and `push` are core vocabulary; others are open strings (like maintenance kinds).

### 4.6 Notification routing change (small, needed for push)

Today the router calls adapters without audience. Change: pass `required_permission`, `endpoint_name` and the
targeted `user_id` (if any) in `OutboundMessage.metadata` (additive, API-compatible). The `app_push` adapter then
resolves **recipients** itself: users with the permission, minus the personal mute list
(`notifications.muted_endpoints` in `/api/me/preferences`), who have a device with the `push` grant.

## 5. Capabilities and consent

| Capability | Risk | Modes | Notes |
|---|---|---|---|
| `push` | low | always | needed for everything else that wakes the device |
| `location` | **high** | `on_demand` (default), `scheduled` (explicit) | single fix; coarse or fine by param; coordinates are never logged |
| `battery` | low | `on_demand` | level, charging |
| `network` | medium | `on_demand` | connection type; Wi-Fi name needs the location permission on Android **(to verify)** |
| `activity` / `steps` | medium | `on_demand` | activity recognition permission; steps since a timestamp |
| `voice_assistant` | medium | foreground use; system role (section 8) | enabled only if an active plugin declares it |

Rules:

* **Opt-in per capability and per device**, default `off`. When a plugin newly declares a capability the user
  sees it as *requested*, nothing is shared until the user switches it on.
* **Two layers**: the Lyndrix grant (server, per requester allow-list) and the Android runtime permission. The
  app asks for the OS permission only when the user turns the grant on, and shows the combined state.
* **Revocable at any time**: switching off applies at once on the server; the device mirrors grants in its
  local store and refuses requests when the grant is off, even if the server is wrong or stale.
* **No background tracking**: a read happens only for a pending request, or a configured schedule (minimum
  interval 15 min, via WorkManager), which is displayed as such in the status list.
* **Audit**: every request (served or refused) lands in `device_audit` without values and is visible to the
  owner in the app; per-requester rate limit (default 6 requests/hour/capability) protects the user.
* **Privacy of values**: a location reply goes to the requester only. Whether a plugin stores it is that
  plugin's business and must be stated in its `reason`. Core stores no sensor values.

### Status list in the app (Settings → "Device & privacy")

One card per capability: name, on/off (grant), Android permission state, mode, *last request* (time, requester,
outcome) and the plugins that request it with their reasons. Below: device list (rename, revoke), audit history,
and a "disable everything" switch. It is a section of the existing `NativeSettingsSection` area; the device list
and audit are also reachable in the browser UI (shared component), only the OS permission part is native.

## 6. Push

### 6.1 Provider decision

| | UnifiedPush (self-hosted ntfy) | FCM |
|---|---|---|
| Data path | stays inside the infrastructure | payload passes Google |
| Needs | distributor app on the phone (ntfy app); a reachable server | Firebase project, Play Services, service account on the server |
| Reachability | server must be reachable from the phone's network (home Wi-Fi, VPN/overlay) | works anywhere |
| Wake while Doze | depends on the distributor's connection **(to verify on the target phone)** | high-priority data messages, most reliable |
| Effort in the app | native connector code (no maintained Capacitor plugin known) | `@capacitor/push-notifications` + `google-services.json` for two flavors |

**Decision (default, reversible): UnifiedPush first, FCM as an optional second transport.** Reasons: the project
is self-hosting oriented, an ntfy service definition already exists, and no Firebase project or credential exists
today. The design makes this a plug-in detail:

* A push endpoint is `{provider, opaque endpoint}`; transports are plugins behind `PushTransport`.
* **Pushes carry no content.** They are a *wake ping* with a short hint (`pending` / `inbox`). The device then
  fetches the content over HTTPS from `/api/devices/self/pending`. So the provider (ntfy server, Google) never
  sees notification text or sensor requests, and switching provider changes no payload formats.
* The ntfy topic URL is a secret (long random topic, access control on the server), registered per device.

Hardening needed on the ntfy service (separate AaC change, not part of this repo): pin the image version, enable
auth/ACLs, set the real base URL. Off-network phones need a route to it (VPN/overlay) or FCM.

### 6.2 Notification flow

`ctx.notify(endpoint)` → router (permission + mutes) → `app_push` adapter → for each recipient device with the
`push` grant: write `device_inbox` row → `PushTransport.send_wake` → app `PushReceiver` → `GET /self/pending` →
Android notification (channel per Lyndrix endpoint importance) → tap opens the deep link in the app.
Retry: the gateway's per-adapter retry worker; inbox items expire (default 24 h).

## 7. Sensors on demand: flow (location)

1. A consumer calls `devices.request(user, "location", ...)`.
2. Core checks device, grant, requester allow-list, rate limit. Refusals return immediately and are audited.
3. Row `pending` (TTL 60 s); `device:request_pending` (cluster) → transport sends a wake ping.
4. App `RequestWorker` (started from the receiver) calls `/self/pending`, re-checks its **local grant mirror**
   and the OS permission, takes one fix (platform `LocationManager`; no Play Services dependency), answers
   within 30 s or answers `denied`.
5. Core hands the value to the waiting requester through the cluster bus, wipes the stored response, writes the
   audit row.

Android constraints **(to verify on a device before P2 is frozen)**: reading location while the app is not in
the foreground normally needs `ACCESS_BACKGROUND_LOCATION` ("Allow all the time") and, on current Android
versions, a foreground service of type `location` started from the wake receiver. That is a visible,
deliberate user decision; the app explains it on the opt-in screen and the grant stays off if the user declines.
Fallback that needs no background permission: answer with the last known fix and its age, marked as such.

## 8. Voice assistant and Android assistant role

### 8.1 Voice in the app (P3)

* **Capability** `voice_assistant` is declared by a plugin that can serve voice (`voice-bridge` now; the
  AI-Assistant plugin later through the same contract). The app shows the voice entry only while an active plugin
  declares it **and** the user enabled it.
* **Agent voice contract v1** (agent-neutral): `POST /api/plugins/<plugin>/voice/session {device_id}` →
  `{ws_url, protocol, session_ticket, expires_at, features[], elevation: {...}}`. The app never learns static
  secrets: the ticket is short-lived. For the Jarvis stack the ticket is an Ed25519-signed claim
  (`client_id`, `device_id`, `exp`) like the PIN grant, verified by the voice instances with the plugin's public
  key.
* **Protocol**: reuse the tablet WebSocket protocol v0 (PCM16 16 kHz, `state`/`turn`/`play_*`). Phones need
  **push-to-talk**, which v0 lacks (wake word is server-side on a continuous stream): propose an *additive* v1
  message set (`hello.mode = "ptt"`, `ptt{on}`; server skips wake-word detection and uses the held-button
  window). This needs a change in the voice client and is coordinated with the voice stack owners; fallback is
  server-side wake word on a foreground stream.
* **Server side**: the voice server holds one pipeline per `client_id`. MVP: one configured phone instance;
  later a session pool validated by tickets (no per-device AaC secrets).
* **Dispatch level / profile**: default for a phone is the same as a tablet (house profile, read level); the
  logged-in user is known, so a "personal" profile is possible but is a policy decision (open decision). PIN
  elevation reuses the existing contract: the app hosts the shared `PinDialog`, the grant is bound to the
  session.
* **App**: `RECORD_AUDIO` + `MODIFY_AUDIO_SETTINGS` in the manifest (otherwise `getUserMedia` is auto-denied
  **(to verify)**); the AudioWorklet capture/playback module of the wall dashboard moves into a shared
  client package. P3 is foreground only: no background listening.

### 8.2 Android system assistant (P4)

* Native code in the existing Android project (hand-written code there is the established pattern):
  `VoiceInteractionService` + `VoiceInteractionSessionService`, both `BIND_VOICE_INTERACTION`, a
  `voice-interaction-service` XML, and an `android.intent.action.ASSIST` activity **(to verify the exact
  required set for the role on the target Android versions)**.
* **Disabled by default** in the manifest (`android:enabled="false"`). The `DeviceBridge` enables it with
  `PackageManager.setComponentEnabledSetting(..., ENABLED, DONT_KILL_APP)` only while (a) the backend's
  capability index lists an active `voice_assistant` and (b) the user switched it on; it disables it again when
  either stops being true, **unless the app is currently the selected assistant** (then it first guides the user
  to pick another one, to avoid leaving the system without an assistant).
* Selecting it stays a user action (system Settings → default digital assistant, or
  `RoleManager.createRequestRoleIntent(ROLE_ASSISTANT)` where available **(to verify)**).
* Invocation (long-press home/power) starts the app's voice screen via `startAssistantActivity`. No hotword:
  third-party apps cannot use the system hotword. Embedding the Capacitor WebView inside the assist session
  window is not a documented pattern, so the session launches `MainActivity` with an extra.

## 9. Agent identity and scoped credentials (concept only, not implemented here)

Why: today an external agent holds broad, partly plaintext credentials. When the agent lives in the
AI-Assistant plugin, its credentials must live in Vault, per capability and scope.

* **Requester model** (already used above): `plugin:<id>`, `user:<name>`, `agent:<id>`. Every API takes a
  requester and records it in the audit.
* **Agent = service account**: a non-interactive user kind (`agent`) without password or login; owned by an
  admin; disabled at once by flipping one flag.
* **Scoped credentials**: API keys carry permission scopes in the existing model, one per tool/capability, e.g.
  `device:request:location`, `device:notify`, `voice:session`, `plugin:<id>:api:read`. A tool call uses the
  narrowest key. Keys are minted on demand with short lifetime by the plugin from a Vault-held root secret
  (`agents/<agent-id>/<scope>`); nothing is stored in plain files; rotation without redeploy.
* **Delegation / consent**: an agent acts *for a user*. The user's device grants gain the agent as an allowed
  requester explicitly (`allowed_requesters`), plus an optional `agent_delegations(agent, user, capabilities,
  expires)` record. An agent can never reach a user's phone without that user's grant.
* **Elevation**: sensitive tool scopes stay behind the PIN approval ticket exactly as on the tablets
  (the ticket becomes a scope, not a special case).
* **Audit**: requester identity, scope used, outcome; no values.

## 10. Migration path: Hermes → AI-Assistant plugin

Principle: **parallel run, no big bang, Hermes stays untouched until cut-over** (this repo changes nothing there).

| Step | Content | Result |
|---|---|---|
| M0 Inventory | Read-only list of what the agent holds: profiles, skills/knowledge packs, memory stores, credentials (names + scopes only), gateways (chat, voice API), scheduled tasks, MCP tools | a checklist, per item "moves / re-implemented / dropped" |
| M1 Identity + credentials | Create `agent:` service accounts; move every credential into Vault per scope (section 9); the plugin hands scoped short-lived keys to tools; old plaintext files are removed only after the cut-over | no secret in plain files |
| M2 Skills / knowledge | Skill and knowledge packs become versioned plugin content (`ai/` guides per plugin, `ai_instructions` mechanism); platform knowledge stays one source of truth, cached per version | skills served by Lyndrix |
| M3 Memory | Export of the agent's long-term memory into a plugin-owned store (adapter per memory backend, per-user separation, retention, delete-on-request) | memory under Lyndrix control |
| M4 Gateways | Chat gateways become core messaging adapters; the voice path needs an OpenAI-compatible chat endpoint (what the voice clients call today) provided by the plugin | voice and chat talk to the plugin |
| M5 Profiles and policy | House vs personal profile, dispatch levels and PIN elevation expressed as plugin roles/permissions | policy in the permission model |
| M6 Cut-over | Shadow mode (plugin answers in parallel, compared), switch per channel, instant rollback = switch back | agent runs in Lyndrix |
| M7 Decommission | After a soak period remove the old stack and its credentials | done |

Requirements this puts on the plugin (gap list for later design): multiple concurrent profiles, long-running
runner with persistent memory, a voice-capable chat endpoint, gateway adapters, scheduled/proactive tasks,
approval flow per tool scope. Device/voice/push APIs in this document are already shaped for that client.

## 11. Security and privacy summary

* Device token: random 256-bit, hash stored, Keystore on the device, revocable, scope `device:self` only.
* Consent enforced twice (server and device); defaults off; instant revocation; every access audited without
  values; per-requester rate limits.
* Push providers see wake pings only. Push endpoints and device tokens are secrets: never logged, never in
  audit, never in error texts (CodeQL `clear-text-logging` / `stack-trace-exposure` patterns apply).
* Coordinates and sensor values are never logged and never persisted by core.
* Stolen/lost phone: revoke in the UI (or admin) → token dead, endpoints and pending requests wiped.
* Replay/abuse: request ids are single-use, short TTL; the response endpoint accepts only a pending request of
  that device.
* Cluster: all state in the shared DB; waiting uses `cluster=True` bus events; DDL under the bootstrap lock;
  tolerate lock errors 1020/1205/1213.

## 12. Phase plan

Each phase = own branch/PR per repo; merge only with green CI, CodeQL (0 new alerts), independent review,
release per Lyndrix rules, one merge = one deploy and a check. **Core changes are rolled to production only
after sign-off.**

| Phase | Deliverables | Repos / versions |
|---|---|---|
| **P0** | Tag app 0.3.0 after an SSO test on a device (prerequisite: new native code builds on a released base) | `lyndrix-app` |
| **P1** Registry, consent, push | core `devices` component + API 1.16 + router audience metadata + docs; `device-bridge` 0.1.0 (UnifiedPush transport, `app_push` adapter); UI "Device & privacy" with status list, enrollment; app native `DeviceBridge` (Keystore token, `POST_NOTIFICATIONS`, UnifiedPush receiver, notification display). ntfy hardening as a separate AaC change. | core 1.14.0, `device-bridge` 0.1.0, `lyndrix-ui` 1.13.0, `lyndrix-app` 0.4.0 |
| **P2** Sensors on demand | location (then battery, network, activity/steps): request worker, OS permission flow, typed schemas and rate limits in `device-bridge`, audit view; device simulator for tests | `device-bridge` 0.2.0, app 0.5.0, ui |
| **P3** Voice in the app | `voice-bridge` plugin (session tickets), additive push-to-talk protocol (voice stack change, coordinated), voice screen + shared audio client, manifest audio permissions, PIN dialog host | `voice-bridge` 0.1.0, app, ui, voice repos |
| **P4** Assistant role | native VoiceInteraction components (default disabled), capability-driven enabling, role guidance | app, `device-bridge`/`voice-bridge` capability |
| later | FCM transport, iOS, scheduled sensors beyond the minimum, agent identity implementation (section 9), Hermes migration (section 10) | |

Testing: core component tests (SQLite with `PRAGMA foreign_keys=ON`, plus the test bench for MariaDB/cluster),
a Python **device simulator** exercising the whole request/response and revocation path, plugin tests with a
mocked `ctx`, UI component tests, native unit tests for the grant mirror, and a **manual device checklist** per
phase (doze, background location, permission denial, revoke, offline, ntfy down).

## 13. Open decisions (with the default chosen so work is not blocked)

| Question | Default |
|---|---|
| FCM yes/no | not in v1; slot kept (`PushTransport`), decide later (needs a Firebase project) |
| iOS | out of scope |
| Where do devices/consent live | core `devices` component (generic), everything else in plugins |
| Background location | opt-in with the "all the time" permission, fallback last-known fix |
| Voice profile of a phone | same as a tablet (house, read level) until a policy decision |
| One phone instance vs pool | one configured instance first, ticket-validated pool later |
| Assistant role in P4 | implemented capability-gated; if real-device tests show the role cannot be offered reliably, ship a launcher shortcut instead |
| Retention of audit | 90 days, configurable |

## 14. Part 2

The AI-Assistant plugin as a full chat platform (workspaces, tool platform, secret references, code environments, migration content) continues in [Assistant Platform](assistant-platform.md).
