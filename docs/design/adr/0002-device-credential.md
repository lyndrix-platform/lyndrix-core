# ADR-0002: The device credential is a `UserApiKey` of reserved kind `device`

> Revision 3 — owner decisions of the first decision round applied; under review.

* **Status:** accepted (supervisor decision within the design); amended in revision 3 (second key per device:
  the user-presence key; device accounts)
* **Date:** 2026-12-12

## Context

* A background service in the app must answer sensor requests without a web session. The session token lives in the
  WebView's `localStorage`; native code cannot read it, and sessions expire (`LYNDRIX_SESSION_MAX_AGE_HOURS`,
  `session_policy`).
* `UserApiKey` already provides: random token, SHA-256 hash only, revocation, 503 on a key
  store outage (`_try_user_api_key` in `app/core/api/security.py`), scopes applied before the superadmin bypass.
  It does **not** provide an owner-disabled state: `User` has no such column and `verify()` only checks that the
  owner exists. The
  `web-session` label prefix is a precedent for reserved key classes.
* The table has no kind and no expiry column (a session's lifetime comes from the label). Every plugin route carries `require_api_auth` and many check nothing
  beyond authentication, so any valid user-key credential, even a narrowly scoped one, passes them.
* Enrollment risk (security review H2): a stolen session could enroll a rogue device with a credential that never
  expires. Expiry therefore has to exist when device keys ship, not later. HTTP Basic is on by default (`LYNDRIX_API_BASIC_AUTH`).
* Origin risk (H12, S2-C1): the app can switch backend origin at runtime (`BackendSwitcherPlugin.setServerUrl` is
  callable from the loaded page), and a compromised page could then enroll the phone on another origin.
* Rolling upgrade: an instance still on the previous core ignores a new `kind` column, so a device key there would be
  an ordinary scoped key.

## Options considered

1. **Separate device-token store** (revision 1). Pro: no change to the key table. Con: a second token implementation
   (hashing, revocation, owner checks, outage semantics), a second revocation path, a second place to audit key use.
2. **Reuse `UserApiKey` with a reserved kind** (chosen). Pro: one store, one revocation path, one audit of key use,
   the same mechanism later serves agent keys. Con: needs a fence so a device key cannot reach other routes, and an
   additive schema change.

## Decision

Option 2.

* A device is a `UserApiKey` row with `kind = device`, scope `device:self`, no session max age, referenced by
  `devices.key_id`. Additive columns on `user_api_keys`: `kind` (NULL = ordinary key), `device_id` (tags web
  sessions created in the app) and **`expires_at`**. A reserved label prefix is the fallback for `kind` if a column
  is not wanted. `expires_at` and its check in `api_key_service.verify()` ship in **core release A1**, with the
  device keys (not later).
* **Account state:** `users.disabled_at` (A1; disable/enable API). A disabled account is refused at `verify()`,
  HTTP Basic (`verify_local_login`), external-directory login (LDAP/OIDC) and the UI storage session. Agent
  accounts use the same state.
* `authenticate_request` **refuses device-kind keys outside `/api/devices/self/*`** and those routes accept only
  device-kind keys. A device key never mints keys and never reaches plugin routes.
* **Cluster version gate:** enrollment and `kind=device` keys are refused until every live instance reports a core
  version >= A1 (device-bridge.md section 5.7); "live" = state not `dead`, a NULL `core_version` counts as below
  every release. Mixed-version test on the HA bench.
* Device keys are hidden from the users API key list; they are revoked through the devices API only, which also ends
  the tagged web sessions.
* Enrollment: only with a `web-session` identity of a human (not Basic, not a scoped or non-session key, not an
  agent or bot account) that logged in <= 10 min ago, confirmed by a one-time pairing code shown by the app's native
  layer ([device-bridge.md](../device-bridge.md) section 6). `beginEnrollment()` needs a native confirmation that
  shows the origin. The pairing code has 8 digits and is unique among open rows; open rows are capped per source
  (small pool per source) and globally; `confirm` failures are counted per user and globally. Every enrollment
  notifies the user's other devices and the bell. At most 5 devices per user (setting).
* Lifetime: `expires_at` is 90 days after the last heartbeat (each heartbeat moves it forward); the key also fails
  when the user's account is disabled. Rotation through `POST /api/devices/self/rotate` (also regenerates the push
  key material).
* App: key stored per backend origin and sent only to that origin. `setServerUrl` needs a native confirmation that
  shows the new origin; switching the origin suspends the bridge until re-enrollment. Device-local grants are keyed
  by `(origin, device_id)`, so a new enrollment starts with none. Storage is an Android Keystore AES-GCM key plus an own encrypted file, excluded from backup
  (`EncryptedSharedPreferences` is deprecated). Web sessions created inside the app are tagged with `device_id`, so
  revoking the device ends them.

## Amendment (revision 3): two keys per device

Owner decision D-6 asks for approvals on the phone through the Android keystore with screen lock or fingerprint,
bound to the account signed in on the device. From A2 a device can therefore hold **two keys with different jobs**:

| | Device credential (this ADR) | User-presence key ([ADR-0014](0014-user-presence-confirmation.md)) |
|---|---|---|
| Form | bearer token, a `UserApiKey` row of kind `device`; the server stores its hash | asymmetric key pair created in the Android Keystore; the server stores the public key (`devices.presence_pub`) |
| Use | authenticates HTTP requests to `/api/devices/self/*` | never authenticates a request; only signs statements for single-use challenges |
| User involvement | none: background work (heartbeat, wakes, `auto` answers, periodic reports) must run without the user | every use needs a user authentication (biometric or device credential), enforced by the keystore |
| Lifetime | `expires_at` 90 days after the last heartbeat; rotated by `/self/rotate` | until replaced, removed, the device revoked or the platform invalidates it (screen lock removed) |
| Proves | "this enrolled app instance" | "the person who can unlock this device confirmed this statement now" |

**Why separate.** One key cannot have both properties: a credential that requires a user authentication for every
use cannot serve background work, and a credential that works without the user proves nothing about the user. A
bearer token compared by hash also cannot produce a signature over a specific approval. Keeping them apart also
limits damage: whoever extracts the device credential (for example from a rooted phone's storage) can call the
device routes but cannot approve anything, and the presence key's private part does not leave the keystore. Both
keys belong to `(origin, device_id)` and to the account the device is enrolled for; revoking the device removes both;
rotating the device credential leaves the presence key unchanged. Registering or replacing a presence key needs the
device credential, a native confirmation screen and a proof signed with the new key after a user authentication, and
it notifies the user's other devices and the bell, like an enrollment.

**Device accounts (release B, owner decision D-18).** `users.kind = device` names the account a shared device is
enrolled for, with a human owner. Such a device is enrolled by its owner (`enroll/confirm` with `for_account`), holds a
device credential like any device, and registers no presence key (device-bridge.md section 6).

## Consequences

* Positive: no second credential system; revocation of a user, a session or a device uses the same code; the fence
  is one check in one function.
* Negative: a change in `authenticate_request` and the key service (high-impact code, needs focused tests); schema
  migration on `user_api_keys` and `users`.
* The mixed-version gap is closed by the cluster version gate for the rollout. It is not closed for a later rollback
  or for an instance that (re)joins on an old image: below A1 an instance ignores `kind`, `expires_at` and
  `disabled_at`, so device keys are ordinary scoped keys, expired keys work again and disabled accounts can log in.
  The rollback procedure therefore suspends device keys and revokes the sessions and keys of every disabled account
  and every expired key before any instance runs below A1 (device-bridge.md section 5.7). During a forward rollout,
  a disable takes full effect once every instance runs A1.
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
* Key attestation for presence keys becomes enforceable on every supported phone (then enforce it, and consider
  moving the device credential into a hardware-bound key as well).

## Links

[device-bridge.md](../device-bridge.md) · [ADR-0001](0001-device-registry-and-consent-in-core.md) ·
[ADR-0005](0005-agent-identity.md) · [security-model.md](../security-model.md)
