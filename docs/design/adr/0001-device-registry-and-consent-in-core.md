# ADR-0001: Device registry and consent live in the core, minimal

* **Status:** accepted (supervisor decision within the design)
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

Option 3. In the core (bump A): the tables of [device-bridge.md](../device-bridge.md) section 5.1 (**no inbox table**),
the REST API of section 5.2, `ctx.devices` (ctx-bound; no module-level facade), the capability index (manifest
field plus `ctx.set_device_capability`; declared and active and plugin enabled), the local event
`device:wake_needed {device_id, hint}`, the cluster event `device:answered {request_id}` and `device:*` on the
sensitive-topic list. `ctx.register_push_provider(provider_id)` only tells the core that a provider exists.

Not in the core: inbox (push content refers to the notification store), `PushTransport` ABC (the plugin handles the
local event), scheduled mode, sensor schemas, voice, value cache.

## Consequences

* Positive: consent and revoke work without any plugin; the core API surface is small and additive; the app's
  settings use a stable API; one request path for users, plugins and agents.
* Negative: the core grows a component with tables and a leader purge job; one more cluster-safe state machine to
  test; bus gets prefix matching for sensitive topics.
* Transports can change without a core release (FCM later is a plugin).

## Security notes

* Actor is derived (ctx-bound facade, authenticated identity), never passed ([ADR-0004](0004-principal-model.md)).
* Values never travel on the bus; responses are sealed (device-bridge.md section 8).
* Consent for medium/high capabilities is device-local; the core can only switch off.

## Revisit triggers

* A second consumer needs a core-level transport abstraction.
* Plugin versioning makes a plugin-owned consent state clearly safer than a core-owned one.
* The core table count or purge load becomes a problem in cluster mode.

## Links

[device-bridge.md](../device-bridge.md) · [security-model.md](../security-model.md) ·
[ADR-0002](0002-device-credential.md) · [ADR-0003](0003-push-transport.md) · [ADR-0004](0004-principal-model.md) ·
[index.md](../index.md)
