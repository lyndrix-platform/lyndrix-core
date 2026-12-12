# ADR-0004: Principal model – core-derived actor and in-process act-as handles

* **Status:** accepted (supervisor decision within the design, revision 2.2; session marker in core release A1,
  delegated identity and act-as handles in core release B); amended in revision 3 (voice turns, device accounts,
  agent-to-agent, shares, guardians; owner decisions D-1, D-18, D-26, D-27, D-28)
* **Date:** 2026-12-12

## Context

* Three parts of the design need to know *who* asks for something and *for whom*: device requests (part 1),
  tool calls of the assistant (part 2), secret and identity handling (part 3).
* Revision 1 used a requester string passed by the caller (`requester=ctx.requester()`). That method does not
  exist in `ModuleContext` (`app/core/components/plugins/logic/context.py`), and any plugin could pass any
  string.
* `ApiIdentity` (`app/core/api/security.py`) knows `method`, `username`, roles, `key_scopes`, `key_id`. It has
  no acting-user concept. `allows()` applies key scopes, then the superadmin bypass, then the owner's
  permissions. `username` is what plugin routes use for ownership, filters and authorship; `_require_unscoped` in
  `users_api.py` keys on `is_scoped`.
* Per-user API keys (`app/core/components/auth/logic/api_key_service.py`) are random tokens stored as SHA-256
  hashes; non-session keys have no expiry; empty scopes inherit the owner's full rights; scoped keys cannot mint
  keys (`_require_unscoped` in `users_api.py`). There is no account state for a disabled user today; `verify()`
  only checks that the owner exists.
* The AI-Assistant plugin's agent reaches Lyndrix with a shared bot account key placed in the runner
  environment (`app/logic/service.py` `_agent_access_env`). Any route then checks the *bot's* rights, not the
  rights of the person chatting (security review C1).
* The installed-plugin trust model ([security-model.md §1](../security-model.md#1-trust-model)) means in-process
  callers cannot be authenticated against each other; the core can only stamp *which plugin* calls through a
  ctx-bound facade.
* The broker calls tool routes in process (ASGI) for one call at a time; a delegated credential never needs to
  cross a process boundary.

## Options considered

1. **Caller-passed requester strings (rev 1).** `plugin:`, `user:`, `agent:` strings in the call.
   * \+ No core change.
   * − Spoofable by any plugin; rate limits per requester can be evaded by rotating strings.
   * − Says nothing about authorization: a route still checks the credential's owner.
2. **Hand the human's credential to tools.** The agent calls routes with the chatting user's key or session.
   * \+ The route's check is the user's check.
   * − A human credential sits in an agent-controlled process (trust model statement 2); prompt injection gets
     the user's full power, including key minting.
   * − Schedules and gateway messages have no human credential at all.
3. **Core-derived actor plus delegated tokens stored as rows (revision 2).** Opaque tokens hashed in a
   `delegated_tokens` table, verified by lookup.
   * \+ Revocation visible on every instance.
   * − One insert and one lookup per tool call, a purge job and a row-based quota, for a credential that lives for
     one in-process call on one instance; cross-instance revocation is moot.
4. **Core-derived actor plus an in-process act-as handle (chosen).** Same claims and the same `allows` rule as
   option 3, but the credential is a single-use value in a process-local map.
   * \+ An agent can never exceed the human it acts for; no human credential reaches tools.
   * \+ No table, no purge job; the record of use is the tool-audit row the broker writes anyway.
   * − The broker must run in the same process as the target route (a plugin pinned elsewhere is "unavailable
     here").

For the meaning of `username` in a delegated call the two second-round reviews disagreed (the agent account vs
the human). Decided: the **agent account**, because a route that knows nothing about delegation must fail safe;
human-ness is opt-in per route.

## Decision

Option 4, exactly as normative in [security-model.md §2](../security-model.md#2-principal-model):

* Principals `user:<name>`, `agent:<id>`, `plugin:<id>`, `device:<id>` (the last only on
  `/api/devices/self/*`). This prefixed notation is used only in audit rows and grant actor ids. Agent accounts
  have the username `agent-<profile-id>`; from release B human usernames may not contain `:` or start with
  `agent-` (existing accounts checked at the migration).
* The actor is derived by the core: ctx-bound facades (`ctx.devices`, `ctx.secrets`, `ctx.service_accounts`)
  stamp `plugin:<own id>`; HTTP uses the authenticated `ApiIdentity`. No module-level facades for these surfaces.
* `ApiIdentity` gains `is_session` and `issued_at` (release A1) and `on_behalf_of`, `via_agent` and the helper
  `subject = on_behalf_of or username` (release B).
* For a delegated call: `username` = the agent account; `on_behalf_of` = the human's bare username or `None`;
  `method = "act_as"`;
  `via_agent = true`; `key_scopes` always non-empty (so `is_scoped` is true); `is_superadmin` false. Accounts of
  kind `agent` never carry the superadmin flag.
* The delegated credential is an **act-as handle**: an opaque random value in a process-local map, single use,
  TTL ≤ the call timeout, resolved by `authenticate_request`. Single use means one HTTP request: the core resolves
  it once and caches the identity on `request.state`, so a route that authenticates twice in one request works; a
  tool with several requests mints one handle per request. The handle is accepted only from the in-process ASGI
  client (a scope marker a network request cannot set) and is never logged, the header included. It is minted only through
  `ctx.service_accounts.act_as(agent, on_behalf_of, scopes)` by the plugin that owns the account; it never
  leaves the process. No token table, no purge job, no mint row; no root secret; nothing is derived.
* `allows(p)` = `p ∈ scopes ∧ agent has p ∧ (on_behalf_of is None ∨ user has p)`; no superadmin bypass.
* Tool descriptors declare `subject: "agent" | "on_behalf_of"` (default `agent`); a route that acts for the human
  reads `identity.subject`, and the adopter review checks it. Authorship written by a tool call records the agent
  and, where the plugin has a field for it, the human.
* Schedules run on behalf of their owner. `on_behalf_of = None` only for unmapped gateway senders and per-client
  endpoint keys on `house_level` profiles: agent rights ∩ scopes; approval for risk ≥ `write`; no medium/high
  device capability; no user memory writes.
* One audit envelope `{ts, actor, on_behalf_of, channel, workspace, action, target, outcome, request_id}` for
  device, tool, secret, approval and sandbox audit. The `ai_tool_audit` row (actor, `on_behalf_of`, scopes,
  outcome) is the record of each act-as use.
* From I3a, the AI-Assistant plugin's own sessions run as `agent:<profile>` on behalf of the logged-in user, and
  the shared bot credential leaves the runner in I3a. I3a includes an audit of `identity.username` consumers in
  the plugins that get tools (orchestrator, monitoring, ITSM, entity registry, ai-assistant).

### Amendment (revision 3)

The model is unchanged; revision 3 places four new callers in it
([security-model.md §2](../security-model.md#2-principal-model)):

* **Voice turns** (owner decision D-28, [ADR-0013](0013-voice-on-the-phone.md)). A phone voice turn runs as the
  user's voice sub-profile: actor `agent:<voice profile>`, `on_behalf_of` = the user of the presenting
  device-tagged web session, channel `voice`. Phones never run at house level or as a device account. A locked turn
  (`ai_runs.locked`) keeps the same principal with risk capped at `read` and no personal data (D-19, D-33).
* **Device accounts** (owner decision D-18, release B). A shared device's house-profile run carries
  `on_behalf_of = None` and `via_device` = the device account, recorded in `ai_runs.via_device` and the audit
  envelope; the `None` limits above apply. A device account never approves and never holds grants.
* **Agent-to-agent** (I10). A message from one profile to another starts a run of the target under its own
  identity, on behalf of the **same** human principal (`None` only between two `house_level` profiles); peers only
  (`ai_profile_peers`), depth 2, no cycles (`parent_run_id`, `chain`, `from_profile`).
* **Shares** (owner decision D-26). A shared secret is usable only in runs on behalf of the grantee profile's
  owner; a share never changes the principal and never permits disclosure.
* **Approvers and guardians.** Approvers are the run's human principal plus the profile's listed approvers
  (`ai_profile_approvers`, D-27); an approval never changes `on_behalf_of`. A delegated device request passes the
  device-owner predicate only for the device's owner, a guardian confirmed on that device, or a delegated reader
  already shown there (D-1); admins have no exception.

## Consequences

* Positive: one model for all three parts; consent allow-lists name real actors; audit answers "who did what
  for whom"; rate limits per actor are meaningful.
* Positive: removing the runner's key closes the `curl` bypass of the broker.
* Positive: an unaware route sees the agent, never the human; it cannot hand the human's "my" data to an agent
  by accident.
* Negative: routes that should act for the human must opt in (`identity.subject`, descriptor `subject`); the
  I3a consumer audit lists them.
* Negative: routes that only check authentication (`require_api_auth` without `allows`) gain nothing from
  scopes, so every descriptor must carry a `permission` and the route must enforce it
  ([ADR-0011](0011-tool-registry.md)).
* Negative: the broker runs in the target route's process; a target plugin answering 503 `remote` is "tool
  unavailable on this instance" (fail closed).
* The act-as quota is a per-instance in-memory counter, the one stated exception to "counters in the shared DB".

## Security notes

* Act-as handles exist only in the core process's memory for one HTTP request; they are never written to the
  runner, a container, logs, transcripts or the bus.
* Disabling an account (`users.disabled_at`, release A1) or removing a right takes effect on the next call,
  because `act_as` and `allows` check the account state and rights at request time.
* Plugins remain trusted code: a malicious plugin could call `act_as` paths or the DB directly. The model protects
  against agents, users and over-asking plugins, not against malicious plugins.

## Revisit triggers

* A second plugin needs to own agent accounts (then review ownership and mint rights).
* A delegated credential must cross a process boundary (then a stored, revocable token is needed again).
* Out-of-process plugins or per-plugin Vault/DB credentials appear (then the actor could be authenticated, not
  only stamped).

## Links

* [security-model.md](../security-model.md) §2, §3, §5, §6, §7
* [ADR-0005 agent identity](0005-agent-identity.md), [ADR-0011 tool registry](0011-tool-registry.md),
  [ADR-0002 device credential](0002-device-credential.md)
* Security review 1 findings C1, H3, H8, W3, W4, W10; architecture review 1 B3, M10
* Security review 2 S2-H3, S2-H5, S2-M5; architecture review 2 A2-M2, A2-m12
