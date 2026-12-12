# ADR-0003: Push through UnifiedPush and a self-hosted ntfy server, with encrypted notification payloads

> Revision 3 — owner decisions of the first decision round applied; under review.

* **Status:** accepted (supervisor decision within the design); parts depend on spike G0-3; amended in revision 3
  (scope, notification content, operators)
* **Date:** 2026-12-12

## Context

* No push code exists. The app declares only `INTERNET`; FCM Gradle wiring exists but there is no Firebase project or
  `google-services.json` (two flavors would need two client entries).
* A self-hosted ntfy server is the intended push server; it must be hardened for this use (authentication, access
  rules, pinned version, a named owner) before the I1 production rollout. That is deployment work with its own owner,
  outside G0's exit. A deployment may expose backend and UI only on a private network; then, with content-free
  wakes, the phone cannot fetch content off network with either provider, and FCM's "works anywhere" advantage does
  not apply to a content-free design.
* UnifiedPush (spec AND_3.1.0): distributor app required on the phone; message 1 to 4096 bytes; the spec requires an
  RFC 8291 encrypted body (a MUST, so a "content-free" wake is still an encrypted message, only without request
  content); connector 3.x delivers through a `PushService` subclass and rejects a message it cannot decrypt. A UnifiedPush broadcast is not
  on the platform's list of exemptions for starting a foreground service from the background.
* ntfy documentation: with the UnifiedPush flag, a binary body is base64-encoded; instant delivery uses a foreground
  service with a permanent notification and "works even in Doze"; the documented UnifiedPush setup gives the
  application server anonymous write on `up*` topics (for a private server too); a body above the size limit or non-UTF-8 content is handled as an attachment on the general publish path.
* FCM would deprioritise silent high-priority messages that produce no visible notification (documented).

## Options considered

1. **FCM.** Works anywhere, best Doze behaviour. Con: payload passes Google, Firebase project and service account
   needed, Play Services needed, silent wakes are downgraded, no project exists.
2. **UnifiedPush, content-free wake plus HTTPS fetch.** Provider sees nothing. Con: notifications cannot be shown
   off network, a fetch is best effort under Doze, and a mandatory distributor app.
3. **UnifiedPush with an RFC 8291 encrypted payload** (chosen for notifications). Provider sees ciphertext and
   timing only; the phone displays without a fetch; works off network when ntfy is reachable. Con: server-side
   RFC 8291 encryption, key management per device, 4096-byte cap.
4. **UnifiedPush with the embedded FCM distributor** (considered, deferred). UnifiedPush offers an embedded
   distributor that delivers through FCM when no distributor app is installed. Pro: removes the mandatory
   distributor app, the main support cost of option 3. Con: the delivery path passes Google, which sees ciphertext
   and timing; it needs a Firebase project, Play Services and the FCM wiring the app does not have today. It stays
   a later add-on to the same payload format, not a v1 dependency.

## Decision

* UnifiedPush with a self-hosted ntfy server; **FCM deferred**.
* **Every message is an RFC 8291 payload to the public key the device registered, wakes included.**
  *Notifications* (`{notification_id, title, body (truncated), deeplink, importance}`, <= 4096 bytes) carry content.
  A *sensor wake* is an encrypted message without request content; the request is fetched over HTTPS. The app drops
  a message it cannot decrypt; such a message is not a wake.
* **Recipients** are decided by the core's visibility decision for the bell; the router passes the resolved set and
  the adapter re-checks with the same core function at send time. There is no second implementation.
* Endpoint validation against SSRF: `https` only, host on the operator-configured push-server list, no redirects,
  no userinfo or IP literals, body ignored, 2 s timeout, at registration and at send.
* Rate limits server-side and in the app; the app ignores wake content, fetches at most once per 30 s. Topics >=
  128 random bits; devices only read; endpoints never logged.
* **Who can publish** is a G0 check (G0-9): does delivery work when the core publishes with its own ntfy token and
  anonymous publishing is denied? If not, anonymous publishing to push topics is accepted and stated: anyone who
  learns a topic can publish, which is harmless because undecryptable messages are dropped and rate-limited.
* **Deeplinks** only to in-app routes of the enrolled origin; no external URL is ever opened from a push. The
  endpoint and `webpush_auth` are secret columns (never logged or exported); device key rotation regenerates them.
* Lock screen default `VISIBILITY_PRIVATE`. Notification endpoints carry an operator-set `sensitive` flag (default
  off): a sensitive endpoint pushes a neutral text and the content only in the app. The opt-in screen states that
  shown notifications are readable by apps with notification-listener access.
* `auto` sensor answers after a wake need background-location permission, a battery-optimisation exemption and
  `FOREGROUND_SERVICE_LOCATION` (Android 14); otherwise `ask` applies.

**Off-network analysis.** Encrypted payloads work wherever the phone can reach ntfy (and the distributor holds a
connection), regardless of the Lyndrix backend. Sensor requests and any fetch need the backend, so they work only
where the app can reach it. Decided: private network only in the proof of concept, stated in the app (owner decision
D-2); exposing ntfy later is safe for content because payloads are encrypted.

**Distributor-app cost.** Each phone needs a distributor (the ntfy app, which is also the delivery connection with a
permanent notification). This is a one-time install per family phone and a support cost; it is the price of no
third-party provider.

**Doze.** ntfy's instant mode keeps a foreground connection and is documented to work in Doze; delivery to a
force-stopped app is not possible; OEM task killers are untested. Wake-then-fetch is best effort, which is why
notifications carry their content and sensor `auto` is opt-in.

**Server crypto.** The core declares `pycryptodome` (AES, ECC, HKDF available) and not `cryptography`
(`app/requirements.txt`); RFC 8291 lives in the `device-bridge` plugin, which may vendor its own requirement. The
connector documentation describes decryption in the connector and a rejected undecryptable message, so G0-3 is mainly
a check of the relay: how the ntfy Android app hands a base64-encoded binary body to the connector, for
notifications and for wakes. If G0-3 fails, notifications fall back to wake-then-fetch (wakes would then be
unencrypted wake-then-fetch pings, which contradicts the spec's MUST, so a failure also triggers the revisit of this
ADR). If the push spike fails and FCM is unacceptable, the owner decides through D-2 and the revisit.

## Amendment (revision 3)

* **Scope (owner decision D-2).** The proof of concept pushes **only inside the private network**: ntfy, the backend
  and the phone's distributor connection are reachable there only, and the app states it. Later the push path may
  move to a public ntfy endpoint (content stays safe because every message is encrypted; topic secrecy, the G0-9
  publish-rights result and rate limits then face the internet; fetches still need the backend), or **Matrix** may
  serve as a notification provider or chat gateway through the notification router (I11). Matrix is not the
  transport of device requests or wakes (owner decision D-2b, open, default: no).
* **Notification content (owner decision D-30).** Notifications show their content. **Secret values never appear in
  a notification**; payloads from the assistant pass its scrubber; approval notifications show the tool, the risk and
  the argument summary rendered by the owning plugin, with secrets referenced by name. The operator-set `sensitive`
  flag stays for endpoints that should push a neutral text. Deeplinks may also open a native screen of the app
  (requirement screen, approval screen); still no external URL.
* **Operators (owner decision D-12).** The owner and the operator run the ntfy service, which exists; the
  "ntfy owner cannot be named" trigger is resolved. Hardening before the I1 production rollout stays.
* Periodic sensor reports need no push: the device wakes itself (device-bridge.md section 8).

## Consequences

* Positive: no third-party provider sees content; no Firebase dependency; same payload format for any
  UnifiedPush distributor; wakes meet the spec.
* Negative: distributor app and ntfy operations (run by the owner and the operator, hardened before the I1
  production rollout, D-12); native
  connector code (no maintained Capacitor plugin known); key material per device (secret columns); 4096-byte cap.
* **Who can publish:** depending on G0-9, either only the core (token) or anyone who learns a topic. In the second
  case the exposure is spoofed, undecryptable messages that the app drops and rate-limits; they cannot carry content
  or trigger more than the wake limit.
* **Embedded FCM distributor:** deferred. If adopted later, the provider sees ciphertext and timing.

## Security notes

* The provider sees timing; a wake correlates with a sensor request (accepted, L1).
* A topic is a secret; if anonymous publishing has to stay on, anyone who learns it can publish: the app drops what it
  cannot decrypt, ignores wake content and rate-limits.
* A UnifiedPush endpoint and the Web Push auth secret are secrets; anyone who reads both from the database or a
  backup could forge decryptable notifications. They are secret columns, excluded from logs and exports, and
  regenerated on device rotation. Deeplinks are confined to in-app routes, so a forged message cannot open an
  external page. Validation prevents the core being used for SSRF.

## Revisit triggers

* G0-1 (Doze wake) or G0-3 (encrypted payload, wakes included) fails on the reference phone.
* G0-9 shows that delivery needs anonymous publishing and the exposure above becomes unacceptable.
* The mandatory distributor app proves too costly (then weigh the embedded FCM distributor).
* Delivery without a distributor app is required.
* Off-network delivery is required and ntfy cannot be exposed.
* The push path has to leave the private network (public ntfy endpoint): re-check publish rights (G0-9), topic
  secrecy and rate limits against internet exposure.
* The owner decides that Matrix should carry device requests or wakes (D-2b).

## Sources

* "Android specification (AND_3.1.0)", UnifiedPush developer documentation (unifiedpush.org/developers/spec/android).
* "UnifiedPush connector library API reference (KDoc)", unifiedpush.org/kdoc/connector.
* "Sending messages: UnifiedPush" in "Publishing", ntfy documentation (docs.ntfy.sh/publish).
* "Configuring the ntfy server: UnifiedPush" and message size, ntfy documentation (docs.ntfy.sh/config).
* "Subscribing from the phone", ntfy documentation (docs.ntfy.sh/subscribe/phone).
* "Message Encryption for Web Push", RFC 8291.
* "Message priority", Firebase Cloud Messaging documentation; "Doze and App Standby", Android developer documentation.

## Links

[device-bridge.md](../device-bridge.md) section 9 · [ADR-0001](0001-device-registry-and-consent-in-core.md) ·
[ADR-0002](0002-device-credential.md) · [index.md](../index.md)
