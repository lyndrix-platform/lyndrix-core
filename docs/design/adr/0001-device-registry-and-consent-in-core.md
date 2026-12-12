# ADR-0001: Device registry and consent live in the core, minimal

> Revision 3 — owner decisions of the first decision round applied; under review.

* **Status:** accepted (supervisor decision within the design); amended in revision 3 (required grants, periodic
  reports, guardians, presence keys)
* **Date:** 2026-12-12

## Context

* The assignment allows the core "at most a generic device registry plus capability and consent API (register a
  device, push token, list of shared sensors, request/response channel)". Sensor logic, voice and push providers
  belong in plugins.
* There is no device concept today. A login is a `UserApiKey` labelled `web-session ·`; native code cannot read it
  (`api_key_service.py`).
* Revision 1 put an inbox, a `PushTransport` ABC, rate limiting and a scheduled mode into the core. The architecture
  review called this wider than the allowance: the inbox duplicates the notification store
  (`NotificationRow.user_id`, `notification_user_states`); the ABC is an abstraction before a second transport exists.
* Consent is the most trust-relevant state of the feature. The app's settings screen needs an API that does not
  depend on a plugin's version or presence.
* Capability declaration precedents: `panels`, `ai_instructions_route`, `register_nav_entries` (per instance).
  Per-instance runtime state is the wrong basis for a toggle that changes what the phone's operating system lists:
  during a rollout or a failed plugin load, instances would disagree and the app would flap in the system list.
* In-process plugins are trusted code; consent protects against legitimate over-asking, other users and agents
  (see [security-model.md](../security-model.md) section 1).

## Options considered

1. **Everything in the core, as in revision 1** (registry, inbox, transport ABC, rate limits, schedules).
   Pro: one place. Con: the core carries product logic and speculative interfaces; more API surface to keep stable.
2. **Everything in a `device-bridge` plugin**; the core adds only the device key kind, the capability index and
   router metadata. Pro: thinnest core; other plugins degrade through `ctx.request` when it is absent. Con: consent
   state sits in a plugin that can be disabled or replaced; the app's settings need an API independent of plugin
   versions; revoke must work with the plugin gone.
3. **Minimal core** (chosen): registry, device key kind, push endpoint record, grants, request queue, audit,
   capability index, ctx-bound facade and an HTTP facade, router audience metadata, one local wake event.
   Transports, sensor schemas, the gateway adapter and voice are plugins.

## Decision

Option 3, delivered in **two core releases** ([device-bridge.md](../device-bridge.md) section 5.7):

* **A1 (a core release of its own, released when merged; first used by I1, required by I3a):** registry, pairing
  and push endpoint tables, device key kind with `expires_at` and the fence, account state `users.disabled_at`
  (refused on every login path), session marker, router audience metadata including the resolved recipients, the
  notification visibility predicate and recipient enumeration extracted into one function, sensitive-topic prefix
  matching, the bus noise list wired into `emit` with prefix matching (checked before the sensitive branch), the
  cluster version gate. The capability index is static (`push`).
* **A2 (with I2):** grants, the **asynchronous** request queue (`POST /api/devices/requests` returns at once, results
  by long-poll), audit with one hash chain per device, `ctx.devices`, and the table `device_capability_flags
  (plugin_id, capability, active, updated_at)`. The index is declared **and** flag row active **and** plugin enabled
  (cluster state), so every instance answers the same. Flags are not per-instance runtime state and there is no wake
  hint to devices when they change.

The tables are in section 5.1 (**no inbox table**), the REST API in section 5.2, `ctx.devices` is ctx-bound (no
module-level facade). Events: the local `device:wake_needed {device_id, hint}`, the cluster event
`device:answered {request_id}`; `device:*` is on the sensitive-topic list and the bus noise list.
`ctx.register_push_provider(provider_id)` only tells the core that a provider exists.

Not in the core: inbox (push content refers to the notification store), `PushTransport` ABC (the plugin handles the
local event), scheduling of reports, sensor schemas, voice, approval logic, value cache (see the amendment for the one
sealed latest report per subscription).

## Amendment (revision 3)

The owner's answers D-1, D-3, D-4, D-5 and D-6 add four kinds of state to the same component, all in **A2**
([device-bridge.md](../device-bridge.md) sections 5, 7 and 8). Each is consent state, registry state or the
request/response channel; none is product logic:

* **Required grants (D-3).** `device_grant_requirements` (admin-created: capability, actor, mode, optional interval,
  audience, enforcement `app_locked` or `sign_in_blocked`, grace, reason), `device_requirement_states`
  (device-reported `open`/`met`/`declined` with a server-written `due_at`) and `device_requirement_exemptions`
  (audited). The server still switches nothing on: the person confirms each requirement on a native screen. The core
  owns this because enforcement sits in `authenticate_request` (device-tagged sessions) and in the device-key fence,
  which only the core controls. Unknown state counts as unmet once due (fail closed).
* **Visibility (D-1).** `device_guardians` and `device_guardian_delegations` feed the device-owner predicate: values
  of an adult flow only through a grant that person confirmed on the device, admins included; a child's guardian is
  activated on the child's device; a delegated reader is served only after the child's device has shown the
  delegation.
* **Periodic reports (D-4, D-5).** `auto` is allowed for every capability. A consumer with an `auto` grant holds a
  subscription (`device_subscriptions`); the device learns its subscriptions from the heartbeat answer, checks each
  against its local grant and seals one report per subscription to the subscriber's durable public key. **What the
  core stores: one latest sealed value per subscription (`device_reports`), overwritten by the next report and
  deleted at `expires_at` (2 × the interval); no history.** The core cannot read it and does no scheduling: the
  device wakes itself. Interval floor `DEVICE_REPORT_MIN_INTERVAL_MINUTES` (15, the platform's periodic-work floor)
  and the operator switch `DEVICE_PERIODIC_REPORTS_ENABLED` (default off) are core settings. A consumer that keeps
  history declares it (`retention` in its capability declaration).
* **Presence keys (D-6).** `devices.presence_*` and `device_presence_challenges`, with the facades
  `presence_challenge` and `verify_presence` ([ADR-0014](0014-user-presence-confirmation.md)). Key material a device
  registers for its account belongs to the registry; plugins consume only a verdict.

The capability declaration gains `retention` and `required_for`. Admin actions not tied to one device are recorded
in `device_admin_audit`. The cluster version gate also covers the A2 additions, and the rollback procedure gains a
step for rollbacks below A2 (device-bridge.md section 5.7).

## Consequences

* Positive: consent and revoke work without any plugin; the core API surface is small and additive; the app's
  settings use a stable API; one request path for users, plugins and agents.
* Negative: the core grows a component with tables and a leader purge job; one more cluster-safe state machine to
  test; bus gets prefix matching for sensitive topics. The component ships in two core releases, so the `device-bridge`
  plugin declares `min_core_version` per increment (A1 for I1, A2 for I2).
* The capability flag table is one more core table, in exchange for a consistent index across instances.
* Revision 3: nine more A2 tables and a few columns and settings; one more check in `authenticate_request`; one
  more leader purge (expired reports). The core still holds no readable sensor value.
* Transports can change without a core release (FCM later is a plugin).

## Security notes

* Actor is derived (ctx-bound facade, authenticated identity), never passed ([ADR-0004](0004-principal-model.md)).
* Values never travel on the bus; responses are sealed to a key the caller holds, and no private reply key is
  stored (device-bridge.md section 8).
* Consent for medium/high capabilities is device-local and keyed by `(origin, device_id)`; the core can only switch
  off. A backend that is compromised as a whole can still use grants that exist on its own origin in `auto` mode
  (device-bridge.md section 7.2, stated residual).
* Medium and high capabilities are refused for `on_behalf_of = none`, for requests and subscriptions.
* Revision 3 residuals (device-bridge.md section 7): with `auto` allowed for every capability, a compromised backend
  can also create subscriptions on its own origin and receive reports at the interval the person set; required-grant
  state is reported by the app and can be claimed by a modified app ("claimed, not delivering" in the requirement
  view); requirement enforcement does not cover browser sessions on other machines in v1.

## Revisit triggers

* A second consumer needs a core-level transport abstraction.
* Plugin versioning makes a plugin-owned consent state clearly safer than a core-owned one.
* The core table count or purge load becomes a problem in cluster mode.
* A consumer needs report history in the core (today: not allowed; the consumer keeps and declares it).

## Links

[device-bridge.md](../device-bridge.md) · [security-model.md](../security-model.md) ·
[ADR-0002](0002-device-credential.md) · [ADR-0003](0003-push-transport.md) · [ADR-0004](0004-principal-model.md) ·
[index.md](../index.md)
