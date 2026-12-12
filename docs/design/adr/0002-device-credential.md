# ADR-0002: The device credential is a `UserApiKey` of reserved kind `device`

* **Status:** accepted (supervisor decision within the design)
* **Date:** 2026-12-12

## Context

* A background service in the app must answer sensor requests without a web session. The session token lives in the
  WebView's `localStorage`; native code cannot read it, and sessions expire (`LYNDRIX_SESSION_MAX_AGE_HOURS`,
  `session_policy`).
* `UserApiKey` already provides: random token, SHA-256 hash only, revocation, owner-disabled handling, 503 on a key
  store outage (`_try_user_api_key` in `app/core/api/security.py`), scopes applied before the superadmin bypass. The
  `web-session` label prefix is a precedent for reserved key classes.
* The table has no kind and no expiry column. Every plugin route carries `require_api_auth` and many check nothing
  beyond authentication, so any valid user-key credential, even a narrowly scoped one, passes them.
* Enrollment risk (security review H2): a stolen session could enroll a rogue device with a credential that never
  expires. HTTP Basic is on by default (`LYNDRIX_API_BASIC_AUTH`).
* Origin risk (H12): the app can switch backend origin at runtime (`BackendSwitcherPlugin`).

## Options considered

1. **Separate device-token store** (revision 1). Pro: no change to the key table. Con: a second token implementation
   (hashing, revocation, owner checks, outage semantics), a second revocation path, a second place to audit key use.
2. **Reuse `UserApiKey` with a reserved kind** (chosen). Pro: one store, one revocation path, one audit of key use,
   the same mechanism later serves agent keys. Con: needs a fence so a device key cannot reach other routes, and an
   additive schema change.

## Decision

Option 2.

* A device is a `UserApiKey` row with `kind = device`, scope `device:self`, no session max age, referenced by
  `devices.key_id`. Additive columns on `user_api_keys`: `kind` (NULL = ordinary key) and `device_id` (tags web
  sessions created in the app). A reserved label prefix is the fallback if a column is not wanted.
* `authenticate_request` **refuses device-kind keys outside `/api/devices/self/*`** and those routes accept only
  device-kind keys. A device key never mints keys and never reaches plugin routes.
* Enrollment: only with a `web-session` identity of a human (not Basic, not a scoped or non-session key, not an
  agent or bot account) that logged in <= 10 min ago, confirmed by a one-time pairing code shown by the app's native
  layer ([device-bridge.md](../device-bridge.md) section 6). Every enrollment notifies the user's other devices and
  the bell. At most 5 devices per user (setting).
* Lifetime: expires 90 days after the last heartbeat and when the user is disabled; rotation through
  `POST /api/devices/self/rotate`.
* App: key stored per backend origin and sent only to that origin; switching the origin suspends the bridge until
  re-enrollment. Storage is an Android Keystore AES-GCM key plus an own encrypted file, excluded from backup
  (`EncryptedSharedPreferences` is deprecated). Web sessions created inside the app are tagged with `device_id`, so
  revoking the device ends them.

## Consequences

* Positive: no second credential system; revocation of a user, a session or a device uses the same code; the fence
  is one check in one function.
* Negative: a change in `authenticate_request` and the key service (high-impact code, needs focused tests); schema
  migration on `user_api_keys`.
* The pairing code does not stop an attacker who holds a fresh session and runs their own client; compensating
  controls are named in device-bridge.md section 6.

## Security notes

* Test set: a device key against any non-device route must return 401/403; a non-device key against `/self/*` must
  be refused; Basic and scoped keys cannot enroll ([security-model.md](../security-model.md) section 11).
* Key and endpoint values are never logged or audited.
* Disabling HTTP Basic is owner decision D-10; until then it is excluded from enrollment routes.

## Revisit triggers

* Agent keys need a different fence than the device fence.
* The key table grows hot enough to separate device keys physically.
* The platform adds mutual-TLS or hardware-attested keys.

## Links

[device-bridge.md](../device-bridge.md) · [ADR-0001](0001-device-registry-and-consent-in-core.md) ·
[ADR-0005](0005-agent-identity.md) · [security-model.md](../security-model.md)
