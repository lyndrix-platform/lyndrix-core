# ADR-0014: User-presence confirmation for approvals (device key with per-use user authentication)

> Revision 3 — owner decisions of the first decision round applied; under review.

* **Status:** Proposed
* **Date:** 2026-12-12

## Context

* Assistant runs create approvals for `write` and `destructive` tool calls; an approval is bound to the call by
  `approval_hash` and decided once ([assistant-platform.md](../assistant-platform.md), approval binding). Until
  revision 2.2 an approval could be decided in the web UI (also inside the app's web view) with a human web session;
  the native layer could not approve, because the only native credential, the device credential
  ([ADR-0002](0002-device-credential.md)), is used by background work without the user and proves nothing about a
  person.
* Owner decision D-6: approval on the phone through the Android keystore with screen lock or fingerprint, bound to
  the account signed in on the device. Owner decision D-27: approvals are decided only in Lyndrix (web UI or app),
  never in chat gateways. Owner decision D-31: PIN prepared, v1 uses approvals.
* A web session in the app's web view is a bearer token in the page's storage. Whoever controls the page (a script
  injected into the remote-loaded UI, an embedded frame that reaches the bridge, a person with the unlocked phone in
  hand for a moment) can post a decision with it. The web view also decides what the user sees before tapping.
* Android Keystore can create a signing key that requires a user authentication for every use
  (`setUserAuthenticationRequired(true)` with `setUserAuthenticationParameters(0, AUTH_BIOMETRIC_STRONG |
  AUTH_DEVICE_CREDENTIAL)`, API 30 and later); the key is used through `BiometricPrompt` with a `CryptoObject`, its
  private part does not leave the keystore, and the platform invalidates it when the secure lock screen is removed.
  Key attestation can produce a certificate chain that describes the key's properties. How this behaves on the
  reference phone (prompt from a notification action, invalidation when a fingerprint is added, StrongBox, the
  attestation chain) is verification item G0-13, not assumed here.
* The core already owns the device registry, the device-owner predicate and the request channel
  ([ADR-0001](0001-device-registry-and-consent-in-core.md)); single-use state transitions follow the conditional
  update rule of [security-model.md](../security-model.md) section 6.

## Options considered

1. **Typed PIN on the phone.** The user types a PIN into the app; the server or the PIN plugin checks it. Pro: no
   new key material, works on any phone. Con: the PIN is typed into the web view, the same surface the confirmation
   is meant to protect; a PIN is a shared secret the server must store (hashed) and rate-limit, and a short PIN is
   guessable online within any useful lockout budget; it proves knowledge, not possession of this device; it can be
   shoulder-surfed or phished by a page that looks like the app; and a spoken or voice-typed PIN is excluded anyway.
   Rejected for approvals; the PIN plugin can later accept the presence verdict as a factor instead (D-31).
2. **Approval by the device credential, without user presence.** The native layer posts the decision with the device
   key after a tap. Pro: simple, no second key. Con: the device credential is used silently by background work, so
   a valid request with it says nothing about a person; anyone who extracts it from the app's storage, or code that
   can drive the native layer, could approve; it would turn a background credential into an approval credential.
   This is the path revision 2.2 excluded, and the exclusion stays.
3. **WebAuthn or a passkey in the web view.** The page calls `navigator.credentials.get` and the platform
   authenticator signs. Pro: a standard; the same mechanism would also work in browsers on other machines. Con, stated
   honestly: support for WebAuthn inside an Android `WebView` is recent and depends on the WebView and system versions
   and on an opt-in in the embedding app (not verified here; it would be a G0 item if pursued); passkeys normally go
   through the system credential manager and a credential provider, and a synced passkey proves presence on *some*
   device of the account, not on this phone; the relying-party binding needs a domain the authenticator accepts for
   the origin (an association for the app), which a private-network origin may not have; and the platform dialog
   shows the relying party, not the transaction, while the page chooses the challenge, so a compromised page can show
   one action and obtain a signature for another. Rejected for v1; it remains the candidate for approvals in a browser
   on another machine (revisit trigger).
4. **A device-bound presence key in the Android Keystore with per-use user authentication, used from a native
   screen** (chosen).

## Decision

Option 4. Core parts in release **A2** ([device-bridge.md](../device-bridge.md) sections 5.1 to 5.3 and 10):

* **Registration.** An enrolled device may register one presence key: `PUT /api/devices/self/presence-key`
  `{presence_pub, alg, attestation?, proof}` with the device credential, only from the native presence-key screen.
  `proof` is a signature with the new key over `JCS{purpose:"presence_key_registration", device_id, presence_pub}`
  made after a user authentication. Stored in `devices.presence_pub` (P-256, `presence_alg = "ES256"` in v1),
  `devices.presence_registered_at` and `devices.presence_attestation` (recorded when the platform offers it; **not
  enforced in v1**). The key belongs to `(origin, device_id)` and to the account the device is enrolled for; a new
  enrollment starts without one; revoking the device removes it; `DELETE /api/devices/self/presence-key` and
  `DELETE /api/devices/{id}/presence-key` (owner, admin) remove it. Registering or replacing notifies the user's other
  devices and the bell and ends open challenges. Device accounts register no presence key.
* **Challenges.** `device_presence_challenges` (`id`, `device_id`, `purpose`, `payload_hash`, `nonce` of 256 random
  bits, `display` rendered by the requesting plugin, `created_by`, `created_at`, `expires_at`, `state`
  `open`/`used`); TTL `DEVICE_PRESENCE_CHALLENGE_TTL_SECONDS` (default 300); at most
  `DEVICE_MAX_OPEN_PRESENCE_CHALLENGES` (default 5) open per device. The device reads a challenge with
  `GET /api/devices/self/presence-challenges/{id}` (device credential, own device only).
* **Statement.** The device signs `JCS{purpose, challenge_id, nonce, payload_hash, decision}`, `decision` in
  `approve`, `deny`, `confirm`. For approvals the assistant plugin sets `payload_hash = SHA-256(JCS{approval_id,
  approval_hash})`, so the signature binds the approval statement `{purpose: "approval", approval_id, approval_hash,
  decision, nonce}`.
* **Facades.** `ctx.devices.presence_challenge(device_id, purpose, payload_hash, display)` and
  `ctx.devices.verify_presence(challenge_id, signature, decision) -> {device_id, username, decision}`. Verification
  rebuilds the statement from the challenge row, checks the signature with the current `presence_pub`, checks that the
  device is not revoked and its user not disabled, and consumes the challenge with one conditional
  `UPDATE … SET state='used' WHERE id=? AND state='open' AND expires_at > now` (rowcount 1, cluster-safe). The core
  answers only "this enrolled device's presence key signed this statement after a user authentication"; whether that
  user may approve is the plugin's decision.
* **Native approval screen (app).** The push opens a native activity directly; it fetches the challenge with the
  device credential and renders tool, argument preview and risk natively from `display` (the plugin's server-side
  preview bound to `approval_hash`); the user chooses, the system prompt asks for fingerprint or screen lock, the key
  signs; the result goes to the page, which posts it with its device-tagged web session.
* **Plugin rule (summary; normative in the assistant documents).** A device-confirmed decision is accepted when
  (a) the presenting device-tagged web session belongs to an allowed approver and (b) `verify_presence` returns the
  same user. Per-profile policy `destructive_requires_presence` (default `true`): a `destructive` approval needs a
  device-confirmed decision if the approver has a device with a presence key; otherwise the web flow with fresh
  re-authentication stays the only way. Chat gateways never decide.
* **PIN (D-31).** Prepared, not wired: the PIN plugin can later accept `verify_presence` with purpose `elevation`.

## Consequences

* Positive: an approval decided on the phone proves that the person who can unlock that device confirmed exactly
  this approval now, on a screen the web view does not draw. A stolen device credential, a hijacked web session or a
  compromised page alone cannot approve where a presence key is required. The core stays generic: one verdict facade,
  usable later by the PIN plugin and for guardian delegations (purpose `guardian_delegation`).
* Negative: one more key per device and a native screen to build and test; behaviour differs across phones (G0-13);
  a person without a screen lock cannot register a key; removing the screen lock or (depending on G0-13) adding a
  fingerprint invalidates the key and needs a new registration; approvals on a desktop browser keep the web flow.
* A device-confirmed approval needs the app's device-tagged session in addition to the signature, so the phone must
  be signed in; that is intended (two factors: session and presence).

## Security notes

* **What it does not protect against.** A backend compromised as a whole can render a misleading `display` and
  obtain a signature for the approval it chose; the native screen protects against a compromised web view, not a
  compromised server. A person who knows the phone's screen lock (device credential) can confirm; biometric-only
  would exclude device credential, at the cost of phones without strong biometrics (not chosen).
* **Replay and binding.** Challenges are single use, expire, are bound to one device and one purpose; the signature
  covers the nonce, the challenge id, the payload hash and the decision. A signature from another device, for another
  approval, after expiry or a second time is refused.
* **Fail closed.** A missing facade (older core), a revoked device, a disabled user, an invalidated key or an invalid
  signature is "not verified"; the plugin never downgrades a `destructive` approval that needs presence to a plain
  tap.
* **Quotas.** Open challenges per device and the TTL bound what a plugin bug or a hostile page (through the plugin's
  approval flow) can create; each challenge is audited in the device chain.
* **Attestation** is recorded, not enforced in v1: a modified app on a rooted phone could register a software key
  that does not require authentication. Enforcement is a revisit trigger.
* **Test rows** (for [security-model.md](../security-model.md) section 11): replay refused; wrong device refused;
  expired refused; signature over a different decision refused; key replacement notifies the other devices and ends
  open challenges; `destructive_requires_presence` with and without a registered key; revoke during an open
  challenge.

## Verification

* **G0-13** (reference phone, owner-run): a keystore key with per-use user authentication signs only after an
  authentication each time; `BiometricPrompt` with a `CryptoObject` opens from a notification action (activity started
  directly by the notification's `PendingIntent`); behaviour with device credential as an allowed authenticator;
  invalidation when the screen lock is removed and when a fingerprint is added; StrongBox availability; the key
  attestation chain is recorded. Fail: device-confirmed approvals are not offered on that phone; the web flow with
  fresh re-authentication applies.

## Revisit triggers

* G0-13 fails on the reference phone or on a phone family in use.
* Approvals from a browser on another machine need the same assurance (then weigh WebAuthn with a device-bound
  authenticator, with a transaction display the page cannot forge).
* Key attestation becomes reliable enough on the phones in use to enforce it.
* The PIN plugin is wired to the presence verdict (D-31).

## Links

[device-bridge.md](../device-bridge.md) sections 5.3, 6, 10 · [assistant-platform.md](../assistant-platform.md) ·
[security-model.md](../security-model.md) · [ADR-0001](0001-device-registry-and-consent-in-core.md) ·
[ADR-0002](0002-device-credential.md) · [ADR-0011](0011-tool-registry.md) · [index.md](../index.md)
