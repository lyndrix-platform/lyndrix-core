# ADR-0003: Push through UnifiedPush and a self-hosted ntfy server, with encrypted notification payloads

* **Status:** accepted (supervisor decision within the design); parts depend on spike G0-3
* **Date:** 2026-12-12

## Context

* No push code exists. The app declares only `INTERNET`; FCM Gradle wiring exists but there is no Firebase project or
  `google-services.json` (two flavors would need two client entries).
* A self-hosted ntfy server is the intended push server; it must be hardened for this use (authentication, access
  rules, pinned version, a named owner) before I1. Backend and UI of the reference deployment are reachable only from
  a private network, so with content-free pushes the phone cannot fetch content off network with either provider. FCM's "works anywhere" advantage does not apply to a content-free design.
* UnifiedPush (spec AND_3.1.0): distributor app required on the phone; message 1 to 4096 bytes; the spec requires an
  RFC 8291 encrypted body; connector 3.x delivers through a `PushService` subclass. A UnifiedPush broadcast is not
  on the platform's list of exemptions for starting a foreground service from the background.
* ntfy documentation: with the UnifiedPush flag, a binary body is base64-encoded; instant delivery uses a foreground
  service with a permanent notification and "works even in Doze"; private servers need anonymous write on `up*`
  topics; a body above the size limit or non-UTF-8 content is handled as an attachment on the general publish path.
* FCM would deprioritise silent high-priority messages that produce no visible notification (documented).

## Options considered

1. **FCM.** Works anywhere, best Doze behaviour. Con: payload passes Google, Firebase project and service account
   needed, Play Services needed, silent wakes are downgraded, no project exists.
2. **UnifiedPush, content-free wake plus HTTPS fetch.** Provider sees nothing. Con: notifications cannot be shown
   off network, a fetch is best effort under Doze, and a mandatory distributor app.
3. **UnifiedPush with an RFC 8291 encrypted payload** (chosen for notifications). Provider sees ciphertext and
   timing only; the phone displays without a fetch; works off network when ntfy is reachable. Con: server-side
   RFC 8291 encryption, key management per device, 4096-byte cap.

## Decision

* UnifiedPush with a self-hosted ntfy server; **FCM deferred**.
* **Notifications** (`{notification_id, title, body (truncated), deeplink, importance}`, <= 4096 bytes) are sent as an
  RFC 8291 payload to the public key the device registered. **Sensor requests** stay content-free wake plus HTTPS
  fetch.
* Endpoint validation against SSRF: `https` only, host on the operator-configured push-server list, no redirects,
  no userinfo or IP literals, body ignored, 2 s timeout, at registration and at send.
* Rate limits server-side and in the app; the app ignores ping content for sensor wakes, fetches at most once per
  30 s. Topics >= 128 random bits; ntfy ACL: core write-only, device read-only; endpoints never logged.
* Lock screen default `VISIBILITY_PRIVATE`; sensitive endpoints show no content.
* `auto` sensor answers after a wake need background-location permission, a battery-optimisation exemption and
  `FOREGROUND_SERVICE_LOCATION` (Android 14); otherwise `ask` applies.

**Off-network analysis.** Encrypted payloads work wherever the phone can reach ntfy (and the distributor holds a
connection), regardless of the Lyndrix backend. Sensor requests and any fetch need the backend, so they work only
where the app can reach it. Default: internal only, stated in the app (owner decision D-2); exposing ntfy later is
safe for content because payloads are encrypted.

**Distributor-app cost.** Each phone needs a distributor (the ntfy app, which is also the delivery connection with a
permanent notification). This is a one-time install per family phone and a support cost; it is the price of no
third-party provider.

**Doze.** ntfy's instant mode keeps a foreground connection and is documented to work in Doze; delivery to a
force-stopped app is not possible; OEM task killers are untested. Wake-then-fetch is best effort, which is why
notifications carry their content and sensor `auto` is opt-in.

**Server crypto.** The core declares `pycryptodome` (AES, ECC, HKDF available) and not `cryptography`
(`app/requirements.txt`); RFC 8291 lives in the `device-bridge` plugin, which may vendor its own requirement. Whether
the connector 3.x performs the Web Push decryption itself (its package list shows a `keys` package and a Tink
dependency, but the documentation fetched does not say) and how the ntfy Android app hands a base64-encoded binary body
to the connector are **unverified: spike G0-3**. If G0-3 fails, notifications fall back to wake-then-fetch.

## Consequences

* Positive: no third-party provider sees content; no Firebase dependency; same payload format for any
  UnifiedPush distributor.
* Negative: distributor app and ntfy operations (owner required before I1, D-12); native connector code (no
  maintained Capacitor plugin known); key material per device; 4096-byte cap.

## Security notes

* The provider sees timing; a wake ping correlates with a sensor request (accepted, L1).
* Anyone who knows a topic can publish: ignore ping content, rate limit, ACL.
* A UnifiedPush endpoint is a secret; validation prevents the core being used for SSRF.

## Revisit triggers

* G0-1 (Doze wake) or G0-3 (encrypted payload) fails on the reference phone.
* Delivery without a distributor app is required.
* Off-network delivery is required and ntfy cannot be exposed.
* The ntfy owner cannot be named.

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
