# Security model: device bridge and assistant platform

> **Status: Revision 3 — owner decisions of the first decision round applied; under review. Not implemented.**
> Revision 2.2 applied three review rounds. Revision 3 applies the owner's answers (cited as "owner decision D-n";
> the full list is [index.md §7](index.md#7-decisions-for-the-owner), the map to the sections that apply each one is
> [Appendix D](#appendix-d-owner-decision-map)).
> Cross-cutting document for [device-bridge.md](device-bridge.md) (part 1),
> [assistant-platform.md](assistant-platform.md) (part 2) and [assistant-agents.md](assistant-agents.md)
> (part 3). The integrated plan (G0, H0, I1…I11, the PoC milestone, H1…H6) is in [index.md](index.md). Written 2026-12-12 against
> lyndrix-core `origin/main` `f2d9d01` (API 1.15) and the AI-Assistant plugin `origin/main` `574a52e` (0.5.1).
> Section numbers are stable; the other documents link to them.

Normative statements use **must**. Names of new core surfaces (`ctx.service_accounts`, `ctx.service_accounts.act_as`,
`ctx.secrets`, `ctx.devices`, `users.disabled_at`, `device_capability_flags`) are defined here and in
[ADR-0004](adr/0004-principal-model.md) / [ADR-0005](adr/0005-agent-identity.md); their mechanics for secrets are
in [ADR-0006](adr/0006-secret-references-and-broker.md).

Core releases are named **A1** (a core release of its own, first used by I1 and required by I3a), **A2** (with
I2) and **B** (with I3a); see [index.md §4](index.md#4-integrated-plan).

## 1. Trust model

Normative:

1. **Installed plugins are trusted code.** Plugins run in the core process and can reach the DB, the Vault
   helpers and the bus. Consent, grants and audit protect users against *legitimate plugins over-asking*,
   against *other users* and against *agents*; they do not protect against a malicious plugin. Installing a
   plugin is the trust decision (admin only, pinned tags).
2. **Agent-controlled processes are untrusted**: the runner container, every per-run container **including the
   in-container bridge**, sandboxes, any upstream worker, every **MCP client** (an MCP client is an
   agent-controlled process, whoever runs it), and everything the model can instruct (shell, files, HTTP). No
   credential that authorizes Lyndrix API calls and no secret that is not flagged `disclose_to_agent` is ever
   placed in such a process. Two stated exceptions: (a) a new MCP client holds a **path-fenced endpoint key** of
   an account of kind `agent` (section 3, "External MCP clients"); the key is refused on every path except the
   MCP endpoint, where the broker applies policy, approvals and audit. (b) Accepted risk: **existing MCP
   clients** keep their keys unchanged until the owner accepts the proof of concept (owner decision D-29) and,
   after that, until the cut-over date. "Existing" has one definition: keys created before the I4 deployment and
   registered once at the I4 migration; no key can be added to that list later (section 3).
3. **The policy enforcement point for agent actions is the assistant control plane** (plugin, in the core
   process), never the agent's container. For a run container, the **runner worker** (plugin code that starts the
   container) is the boundary. Hooks and built-in tool permission prompts inside the container are convenience
   only.
4. **Devices are user-controlled; their values are claims, not evidence.** Sensor values must never be the sole
   input of an authorization or physical-security decision (presence → disarm, unlock, elevate).
5. **Push providers are untrusted transports**: they see timing and ciphertext only.
6. **Admins administer; they do not get other people's data by default** (owner decisions D-1, D-3, D-17): an admin
   can list and revoke devices, require grants, exempt from requirements, and disable accounts and agents; an admin
   sees device audit **metadata** of every user (who asked what, when, outcome), never values; an admin never
   switches on someone's grant, and sees an adult's sensor values only through a grant that person confirmed on the
   device, a child's values only as the guardian or through the guardian's delegation. Conversation content is
   visible to an admin only while the user's setting `share_content_with_admins` is on, every read audited.
7. **Untrusted input** (attachments, web pages, repository content, gateway messages, tool results, events from
   the in-container bridge, plugin-provided and remote tool descriptions, messages from another profile, recognised
   speech) can carry prompt injection; risky actions are gated by policy regardless of what the text says.
8. **The direct runtime is part of the control plane** ([ADR-0013](adr/0013-voice-on-the-phone.md),
   [ADR-0007](adr/0007-assistant-placement.md)): plugin code on any instance that drives a model loop for voice
   turns. It runs no code, no shell and no files; the model's output is untrusted input to it, and every tool call
   it makes goes through the same broker with the same policy as a container run. It holds the model credential
   for one request, like the egress proxy.
9. **User-attached MCP servers are untrusted; catalog connectors are trusted only after activation** (owner
   decision D-21). A per-profile MCP server (`ai_profile_mcp_servers`) is a third party: its descriptions and
   results are untrusted input, its tools start at risk floor `write`, and the broker is the MCP client (no
   credential reaches a run). A connector definition from the connector catalog repository becomes usable only when
   an admin activates a version bound to its content hash; an agent can propose a change on a `proposal/*` branch,
   never merge or activate it (owner decision D-34).
10. **The speech connector is a client of operator-run services** (owner decisions D-12, D-24): the speech services
    see audio and text of server-speech turns and nothing else; endpoint and credential are plugin settings; they
    are trusted for transcription and synthesis only, never for identity or policy.
11. **Device accounts are not people** (owner decision D-18): an account of kind `device` names a shared device
    (wall tablet, kiosk). It cannot log in, approve, hold grants or be a requirement's audience; every device account
    has a human `owner`, who enrolls its devices and receives its notifications (owner routing).

Consequences of statement 1, stated so nobody relies on the opposite:

* The core is **not** a boundary between plugins. Today any plugin can import
  `core.components.vault.logic.kv_helper` and read any path below the `lyndrix` mount (the AI-Assistant plugin
  does so in `app/logic/access.py` and `app/logic/service.py`). `ctx.secrets` confinement is convenience and
  audit; the real boundaries are statements 2 and 3.
* The **voice ticket signing key** (from I11) in the secret store is readable by every installed plugin.
* On **runner hosts the core holds the container-engine socket**, which is root-equivalent on that host. Any
  installed plugin can ask the core to start containers (the socket component reacts to bus events any plugin may
  emit). This is consistent with statement 1; it is why runner hosts carry no other workloads of value.

The stated risk of revision 2.2, "a phone has the rights of a wall tablet until the voice switch", is withdrawn:
phone voice runs as the signed-in user from I6 (owner decision D-28,
[assistant-platform.md §10.5](assistant-platform.md#105-phone-voice-turn-api-i6)).

Consequence of the device-local grant design (residual, also in [device-bridge.md §7.2](device-bridge.md#72-rules)):
a backend that is compromised **as a whole** can use the grants that already exist **on its own origin** in `auto`
mode, because actor ids are server-side claims. It **cannot create or widen** a grant, and it cannot reach grants
given on another origin or in an earlier enrollment (grants are keyed by `(origin, device_id)`). Mitigations: the
device-local request log, `ask` as the default for high-risk capabilities, revoke on the device, and the runbook
"backend origin compromised" (section 10).

| Trust zone | Trusted for | Never trusted with |
|---|---|---|
| Browser / app WebView (remote-loaded UI) | presenting the user's own session; showing popups rendered from server records; posting approvals with the web session | another user's data; deciding medium/high device grants; changing the origin, enrollment, a grant or a mode without a native screen |
| App native layer (device) | device-local grants keyed by `(origin, device_id)` (authoritative for medium/high), local request log, Keystore-held device key; checking that bridge calls come from the main frame of the enrolled origin | being evidence for authorization decisions (statement 4); the credential or grants of another origin or enrollment; approving tool calls |
| Core process incl. plugins | policy, consent bookkeeping, audit, Vault access, minting act-as handles; on runner hosts the container-engine socket | nothing is hidden from it; it is the platform (statement 1) |
| Assistant control plane (plugin, any instance) | the policy enforcement point for agent actions; validating descriptors; holding an act-as handle for the length of one HTTP request of a tool call | values of secrets beyond one substitution; long-lived credentials |
| Runner worker (plugin code on a runner instance) | starting run containers; deriving `run_id` from the channel it opened (engine attach/exec stream or a Unix socket on a per-run tmpfs mount, never a network connection); the per-run bridge key; writing transcripts and run events; the reply key of a device tool call | trusting any run id, approval or event the container sends; joining an agent network |
| Run container (agent process **and** in-container bridge: one zone) | executing model-chosen actions inside its workspace volume | Lyndrix credentials, undisclosed secrets, model or git credentials (the egress proxy adds them); reaching other containers |
| Egress proxy (outside the agent container) | adding model and git credentials per request; enforcing host rules, the egress allow-list and spend reservations | deciding tool policy; storing request bodies; keeping a value beyond one request; reaching internal ranges or the platform's own services; reaching a run's bridge (the bridge listens on no network interface) |
| External MCP client | calling the generated MCP endpoint with its own path-fenced endpoint key | any other path; anything beyond that key's scope; skipping the broker; device tools (not offered to external MCP clients in v1) |
| Direct runtime (plugin, any instance) | driving the model loop of a voice turn within its limits; holding the model credential for one request | running code, shell or files; deciding policy (the broker does); trusting model output |
| Per-profile MCP server (user-attached) | answering calls the broker makes to it within the owner's tool pick | credentials of Lyndrix or of other services; being trusted for its descriptions or results; reaching runs |
| Connector catalog repository (git server) | holding connector definitions; proposals on `proposal/*` branches | activating anything (an admin activates a hash-bound version); merging an agent's proposal (a human merges) |
| Speech services (through the speech connector) | transcribing and synthesising the audio and text of server-speech turns | identity, policy, approvals; anything beyond the turn's audio or text |
| Device account (shared device) | acting as the house profile's `via_device` on its own device; receiving nothing itself (owner routing) | logging in, approving, holding grants, being treated as a person |
| Push provider (self-hosted push server, later FCM) | delivering ciphertext (every message RFC 8291-encrypted, wakes included) | plaintext content; topic secrecy is defence in depth only |
| Device (phone) | answering requests the user allowed | being the sole input of a security decision |
| External model provider | processing prompts the policy allowed to leave | secrets, raw location, other users' memory (section 4) |

### 1.1 Residual risks accepted by owner decisions

Each residual risk that an owner decision of revision 3 introduces or keeps is stated here, once; the part documents
describe the mechanism and link here.

1. **Background answers and periodic reports** (owner decisions D-4, D-5). With `auto` a device answers without a
   tap, and a subscription delivers a sealed value at its interval until revoked. A compromised backend can use the
   `auto` grants and active subscriptions that exist on its own origin (see "Consequence of the device-local grant
   design" above); a legitimate consumer can build a location history from periodic reports outside Lyndrix.
   Bounds: opt-in per sensor on the device, interval floor 15 minutes, operator switch off by default, one latest
   report per subscription in the core, the daily summary and the local log on the device, revoke on the device.
2. **Hard enforcement on device-reported state** (owner decision D-3). Requirement state is a claim of the app; a
   modified app can report `met` and deliver nothing, which the requirement view shows as "claimed, not
   delivering". A person locked out of the app can still use a browser on another machine in v1. An admin can make
   app use conditional on sharing a sensor with the admin; the person sees that and may decline.
3. **No rotation at the move** (owner decision D-8). Credentials moved by intake grants stay valid, so every
   plaintext copy that existed before the move (files of the external agent, its backups, shell histories) remains
   a working credential until the old copies are removed at H6 on the owner's order. The intake key is a bearer
   credential for writes of the expected names into one profile until the intake closes.
4. **Existing tool clients unrestricted until the proof of concept** (owner decision D-29). Keys of existing MCP
   clients and the external agent's own access keep working unchanged, with no expiry and no forced `dry_run`,
   until the owner accepts the proof of concept; plugin upgrades through the REST API by the external agent remain
   possible in that time. Bounds: the broker's confinement and audit for calls through the generated endpoint;
   after acceptance, the revision 2.2 mechanism (expiry at the cut-over date, audited extension) and one endpoint
   key per client before H5.
5. **Admin metadata visibility** (owner decision D-1). Admins see the device audit metadata of every user (who
   asked, when, outcome; never values). Metadata can itself be revealing, for example how often a person's location
   was asked for. It is shown only to holders of `devices:admin`; reading it is not logged per view in v1.
6. **User-attached MCP servers** (owner decision D-21). A per-profile MCP server is a third party that sees the
   arguments of every call made to it and can return injected text. Bounds: remote HTTP only, the admin's feature
   switch and host allow-list, the owner's tool pick, risk floor `write` until classified `read` (bound to a hash),
   results untrusted and size-capped, admin review for `house_level` profiles.
7. **Cross-user shares** (owner decision D-26). A share to another user's profile lets that user's agent act with
   the owner's credential within the shared uses, steered by whatever that user and the content their runs read put
   into the model. Bounds: the owner picks the uses, the share is usable only on behalf of the grantee profile's
   owner, the grantee's own rights in the `allows` rule, approvals for write tools, audit naming both people, revoke
   at once; nothing bounds what the credential's own system allows inside those uses.
8. **Voice on a locked phone** (owner decisions D-19, D-33). With `voice_when_locked` on, anyone holding the phone
   gets read-level, non-personal answers on behalf of its owner; `locked` is asserted by the app, so a modified app
   can claim an unlocked turn. Bounds: off by default, switched on natively, the server caps (no `write`, no
   `sensitivity ≠ none`, no medium/high device capability, no approvals, no secret requests) do not depend on the
   flag for anything above `read`.

## 2. Principal model

Normative, decided in [ADR-0004](adr/0004-principal-model.md).

**Principals.**

| Principal | Who | Where it can appear |
|---|---|---|
| `user:<name>` | a human Lyndrix account | HTTP (web session, API key); its bare username as `on_behalf_of` |
| `agent:<id>` | a service account of kind `agent` ([ADR-0005](adr/0005-agent-identity.md)), username `agent-<profile-id>` | HTTP through an in-process act-as handle (the broker) or an expiring, path-fenced endpoint key (an out-of-process client such as an MCP client, the voice server or an OpenAI-compatible client) |
| `plugin:<id>` | an in-process caller | ctx-bound facades only |
| `device:<id>` | a device key of reserved kind `device` | only on `/api/devices/self/*` ([ADR-0002](adr/0002-device-credential.md)) |
| device account | an account of kind `device` (core release B; owner decision D-18) naming a shared device, with a human `owner` | never as a caller of its own; only as `via_device` on house-profile runs from its device (below) |

**Notation and usernames (release B).** `user:` and `agent:` are notation for audit rows and grant actor ids only.
Identity fields carry bare usernames: `identity.username` and `identity.on_behalf_of` never carry a prefix, so
`identity.subject` has one format. Agent account usernames have the fixed format `agent-<profile-id>` (no colon).
From release B a human username may not contain `:` and may not start with `agent-`; existing accounts are checked
at the release B migration.

**The actor is derived by the core, never passed by the caller.**

* In-process: a ctx-bound facade (`ctx.devices`, `ctx.secrets`, `ctx.service_accounts`, …) stamps
  `plugin:<own id>`. Module-level facades for these surfaces must not exist.
* HTTP: the actor is the authenticated `ApiIdentity`, i.e. `identity.username`. Today `ApiIdentity`
  (`app/core/api/security.py`) carries `method`, `username`, roles, `key_scopes` and `key_id` and has no
  acting-user concept. This design adds `on_behalf_of`, `via_agent`, `is_session`, `issued_at` and the helper
  `identity.subject`.
* `is_session` and `issued_at` say whether the credential is a login session and when it was issued. The key store
  already knows `is_session` (`ResolvedApiKey.is_session` in `api_key_service.py`) but does not hand it to the
  identity. Enrollment, secret fulfilment and approvals need this marker (release A1).

**Delegated identity (release B).** What a route sees when the broker calls it for an agent:

| Field | Value for a delegated call | Why |
|---|---|---|
| `username` | the **agent account** (`agent-<profile-id>`), never the human | a route that knows nothing about delegation fails safe: it may treat the caller as the agent, never as the human |
| `on_behalf_of` | the human's **bare username**, or `None` | the human this call is for |
| `via_agent` | `true` | routes can tell agent calls apart |
| `method` | `"act_as"` | routes that branch on `method` behave predictably |
| `key_scopes` | always a non-empty list (so `is_scoped` is true and `_require_unscoped` refuses) | scoped by construction |
| `is_superadmin` | `false`; accounts of kind `agent` never carry the flag | no bypass |
| `identity.subject` | `on_behalf_of or username` | for routes that deliberately act on "the human this is for" |

Human-ness is **opt-in per route**. A tool descriptor declares `subject: "agent" | "on_behalf_of"` (default
`agent`). `on_behalf_of` means the route reads `identity.subject` for ownership and authorship; the adopter review
checks this per descriptor. Authorship written by a tool call records the agent and, where the plugin has a field
for it, the human. Increment I3a includes an audit of `identity.username` consumers in the plugins that get tools
(orchestrator, monitoring, ITSM, entity registry, ai-assistant).

**The act-as handle (release B).** The delegated credential is an **in-process act-as handle**, not a token row:

* Minted only through `ctx.service_accounts.act_as(agent, on_behalf_of, scopes)` by the plugin that owns the
  agent account. The core creates an opaque random value and keeps it in a **process-local map**: single use,
  TTL ≤ the call timeout. `authenticate_request` resolves it on the same instance.
* **Single use means one HTTP request.** Plugin routes authenticate more than once per request (the router
  dependency and the permission check). `authenticate_request` therefore resolves the handle once, marks it used
  and caches the identity on `request.state`; further resolutions in the same request return the cached identity.
  `ApiIdentity.method = "act_as"`. A tool that makes several requests mints one handle per request; each handle
  counts against the quota (section 9).
* The handle is accepted only on requests from the in-process ASGI client: the client sets a marker in the ASGI
  scope that a network request cannot set. A handle presented over the network is refused.
* It never leaves the process: not to the runner, not to a container, not to logs (also not as a header),
  transcripts or the bus. There is no token table, no purge job and no mint row. Nothing is signed with or
  derived from a root secret, and no root secret exists.
* The record of use is the `ai_tool_audit` row (actor, `on_behalf_of`, scopes, outcome) (section 7).
* Quota: an in-memory counter per agent on each instance (section 9).
* `act_as` refuses when the account is not owned by the calling plugin or is disabled (`users.disabled_at`), the
  scopes are empty or not held by the account, or `on_behalf_of` names a disabled account or an account of kind
  `agent` (no chains). The plugin decides *whether* the user may use that profile (owner or workspace member);
  the core decides *what* the call can do. There is no HTTP route that mints act-as handles.
* Consequence: the broker runs in the same process as the target route. A target plugin pinned to another
  instance answers 503 with `X-Plugin-Runtime: {"phase":"remote"}`; the broker reports "tool unavailable on this
  instance" and fails closed.

**The `allows` rule.** For a delegated identity, `ApiIdentity.allows(p)` is true only if

```
p ∈ scopes  AND  agent account has p  AND  (on_behalf_of is None  OR  user(on_behalf_of) has p)
```

evaluated at request time (a right removed from the user or the agent takes effect immediately). The rule is
unchanged from revision 2; only the credential that carries it changed.

**Schedules run on behalf of their owner.** A schedule runs `on_behalf_of = <schedule owner>`. Creating one
requires that the owner may use the profile, and each fire re-checks it (removal from the workspace or profile is
not a permission change). When the owner is disabled or loses the right, the schedule stops at its next tool call.
Migrated schedules get an owner before they are enabled.

**Where `on_behalf_of = none` remains, and its limits.** Only for (a) gateway messages from **unmapped senders**,
(b) **per-client endpoint keys** (home automation; wall tablets, which from H4 run with `via_device` = their device
account) and (c) agent-to-agent messages between two `house_level` profiles, and only on profiles flagged `house_level`
(`ai_profiles.house_level`) whose rights an admin has reviewed. For such runs:

* rights are agent rights ∩ scopes; every tool of risk ≥ `write` needs an approval by an authenticated human who
  holds the right, bound to the arguments ([ADR-0011](adr/0011-tool-registry.md)); an approval never changes
  `on_behalf_of`;
* medium and high device capabilities are refused;
* user memory cannot be written;
* `may_use_location` cannot be set on a profile reachable from a `none` channel;
* "allow always" rules (`ai_approval_rules`, from I10) never apply.

**Sub-profiles** (owner decisions D-18, D-28). A profile may have sub-profiles (`ai_profiles.parent_profile_id`,
`kind` = `standard` or `voice`). Each sub-profile is its own agent account (`agent:<sub-profile>`) with its own
rights; it never inherits its parent's rights or secrets. It reaches its owner's secrets only through shares
(below). Runs on a sub-profile are on behalf of the human principal like any run.

**Voice turns** (owner decision D-28, [ADR-0013](adr/0013-voice-on-the-phone.md),
[assistant-platform.md §10.5](assistant-platform.md#105-phone-voice-turn-api-i6)). A phone voice turn runs as the user's
voice sub-profile: actor `agent:<voice profile>`, `on_behalf_of` = the user of the presenting device-tagged web
session, channel `voice`; the request body cannot name another user or profile. Phones never run as a device
account or at house level. `read` tools run; a `write` or `destructive` call creates an approval that is decided
in the app, never by voice. A **locked turn** (`locked: true`, owner decisions D-19, D-33) is capped at `read`
without personal data: tools with `sensitivity ≠ none`, medium and high device capabilities, approvals and secret
requests are refused.

**Device accounts** (owner decision D-18, from release B). A shared device (wall tablet, kiosk) is enrolled for an
account of kind `device` that a human owns. From H4 its house-profile runs carry `on_behalf_of = none` and
`via_device` = the device account (`ai_runs.via_device`, in the audit envelope); all `none` limits above apply, and a
device account never approves, never holds a grant and is never in a requirement's audience. Room and client
context come from the device account's attributes set by an admin, not from the device.

**Owner routing** (core release B). Every non-human account (`agent`, `device`) has a human `users.owner`. A
notification addressed to such an account is delivered to its owner by one rule in the notification router,
audited as a routing decision (original addressee, resolved owner). Owner routing delivers notifications; it never
makes the owner an approver of anything the owner could not approve anyway.

**Approvers** (owner decision D-27). The allowed approvers of an approval are the run's human principal
(`on_behalf_of`) and the humans listed for the profile in `ai_profile_approvers`, each holding the tool's right.
For `none` runs only the listed approvers decide. Agent accounts, device accounts, HTTP Basic and non-session keys
never approve, and an approval never changes `on_behalf_of`. Approvals are decided only in Lyndrix (web UI or app).

**Agent-to-agent** (owner decision D-18, I10). A message from one profile to another starts a run of the target
under its own identity (`agent:<target>`), **on behalf of the same human principal** as the source run, who must be
allowed to use the target profile. Only peers listed in `ai_profile_peers` can be messaged (both owners consent);
depth is limited to 2 and cycles are refused (`ai_runs.parent_run_id`, `ai_runs.chain`, `from_profile`). The target
treats the text as untrusted input, and an approval in the target run is decided by the target's approvers.

**Shares** (owner decision D-26). A secret share (`ai_secret_shares`) lets a grantee profile use a secret by
reference, never as a copy. A shared secret is usable only in runs **on behalf of the grantee profile's owner**;
runs on behalf of anyone else and `none` runs cannot use it, a share cannot be shared on, and a share never
permits disclosure into a run.

**Guardians, delegations and the device-owner predicate** (owner decision D-1). A delegated device request or
subscription is served only when `on_behalf_of` is (a) the device's owner, (b) the child's guardian with an
`active` row in `device_guardians` confirmed on that child's device, or (c) a reader of an active
`device_guardian_delegations` row whose `shown_on_device_at` is set. This **device-owner predicate** is one of the
core's request checks; an admin has no exception of their own.

**Invariants.** Tools never receive a human credential. An agent can never exceed the human it acts for, and a
human can never exceed their own rights through an agent. From increment I3a on, the AI-Assistant plugin's own
sessions run as `agent:<profile>` on behalf of the logged-in user, and the shared bot credential in the runner is
removed in I3a. The run binding that makes this hold for every session is complete only from I3c.

**Residual until I3c (stated).** I3a pulls in two bridge controls: the HMAC challenge (the worker never sends the
bridge token) and "a tool call is accepted only for a session whose turn the worker is currently driving". Until
I3c all sessions still share one runner container, so an agent that kills and replaces the shared bridge can act
for **another session that is active at the same moment**. Per-run containers (I3c) close this. Because the tool
registry I4 may ship before I3c, **tools newly offered through the registry to runs on the shared runner are capped
at `read` until I3c is deployed**, so the residual does not grow with I4; direct-runtime turns and new MCP clients
do not use the shared runner and are not capped. Red-team rows in section 11 (I3a, I4).

**Examples.**

1. *A child in a family workspace asks the assistant to deploy a service.* The control plane calls
   `act_as(agent-<family profile>, on_behalf_of=<child>, scopes=[orchestrator write])`. The profile holds
   the right, the child does not, so `allows` is false and the route answers 403. The broker reports "not
   permitted for the person you act for". No approval can lift this; a parent who wants the deploy runs it in
   their own session.
2. *A schedule runs at night.* It runs on behalf of its owner. Read tools within agent ∩ owner ∩ scopes run. A
   write tool creates an approval request for the owner; unanswered after 10 min it expires, the tool call fails
   closed and the schedule records `approval_expired`. If the owner was disabled since the last run, the first tool
   call fails and the schedule stops.
3. *A gateway message from an unmapped sender.* The channel is bound to a `house_level` profile;
   `on_behalf_of = none`. Only tools in agent rights ∩ scopes are offered; write tools need an approval from an
   authenticated, mapped user who holds the right; members of the channel cannot approve; device capabilities of
   medium or high risk are refused.
4. *An agent asks for a person's location.* The model calls the core tool `lyndrix_device_request` (from the
   core's own descriptor list; [assistant-platform.md §5.8](assistant-platform.md#58-device-requests-from-agents)). The broker creates an ephemeral P-256 key pair
   for this call, keeps the private key in memory keyed by `(conversation_id, on_behalf_of, request_id)` (TTL =
   request TTL), calls `act_as(agent-<id>, on_behalf_of=<asker>, scopes=[devices request permission])` and sends
   `POST /api/devices/requests` with its `reply_pub`. The core answers at once with `{request_id, state}`; the tool
   returns `pending {request_id}`. The model then polls with `lyndrix_device_request_status` (same pattern
   as `assistant_secret_status`); the broker long-polls `GET /api/devices/requests/{id}?wait=<=25` and unseals the
   answer itself. The core answers the GET only to the identity whose `(actor, on_behalf_of)` equals the
   request's (404 for anyone else), and the status tool answers `not_found` for any other run.
   The request is served only if the device holds a local grant for `(origin, device_id, location, agent:<id>)`,
   the profile is flagged `may_use_location`, `on_behalf_of` is not `none`, and `on_behalf_of` is the device's
   owner, or a guardian confirmed on that device, or a reader of a delegation already shown on it (owner decision
   D-1, the device-owner predicate above). This predicate is
   one of the core's request checks ([device-bridge.md §8](device-bridge.md#8-request-and-response-path)): a grant
   to an `agent:` actor means "this agent may read the value **for me**" and never serves another person.
   Device tools are not offered to external MCP clients in v1. In mode `ask` the phone shows a prompt with the actor id and the label stored
   when the grant was switched on (`device_grants.label`); request text appears only as "reason (from server)". Every served request
   shows a local notification the server cannot suppress. The result is tagged `sensitivity: personal_location`
   (section 4). If the run moved to another worker in the meantime, the private key is gone, the result is lost
   and the agent asks again (rare, accepted).

## 3. Enforcement points

| Control | Enforced where (component, process) | What would bypass it and why that path is closed |
|---|---|---|
| Device consent, medium/high | app native layer on the device (authoritative grant keyed by `(origin, device_id)`) and core `devices` (cache, off-switch, request checks) | a server-side "on" (admin, compromised backend): no effect, the device serves only grants switched on locally; a late answer after revoke: the answer endpoint re-checks the grant and discards it; a new origin or a new enrollment: starts with no grants; another person using a shared agent profile: a delegated request whose `on_behalf_of` is not the device's owner is `no_consent` (only exceptions: the device-owner predicate of section 2 for a confirmed guardian or a shown delegation; none for admins); the native grant screen for an `agent:` actor states "only for requests you make yourself" |
| Origin and enrollment changes | app native layer | the page calling `setServerUrl` or `beginEnrollment()`: each needs a native confirmation dialog that shows the origin (app change in I1); no bridge method mutates a grant, a mode or the origin without a native screen the user operates; `DeviceBridge` methods accept calls only from the main frame whose origin equals the enrolled origin, independent of the app framework version |
| Device consent, low | core `devices` request queue | another plugin claiming a different requester: the actor is stamped by `ctx.devices`, not passed |
| Device credential fencing | core `authenticate_request`; cluster version gate | using a device key on other routes: device-kind keys are refused outside `/api/devices/self/*`; an instance on an older core that ignores the kind: enrollment and `kind=device` keys are refused until every live instance (state not `dead`) reports a core version ≥ A1; an instance with a NULL `core_version` counts as below every release; a later rollback below A1: the rollback procedure suspends device keys and revokes the sessions and keys of disabled accounts and expired keys first ([device-bridge.md §5.7](device-bridge.md#57-core-releases-and-the-version-gate)) |
| Endpoint key fencing (release B) | core `authenticate_request` (same code path as the device fence) | a key issued by `ctx.service_accounts.issue_key` used on a route that only authenticates: such keys are of reserved kind `endpoint` and carry an allow-list of one or two exact route prefixes of the issuing plugin, never a plugin-wide prefix (the MCP endpoint; `…/v1/chat/completions`; for the voice server `…/voice/sessions` and `…/v1/chat/completions`; for a kiosk `…/voice/tickets`); `authenticate_request` refuses them on any other path |
| Enrollment | core `devices` enrollment route | Basic, scoped or non-session keys, agent accounts, disabled accounts, stale sessions: route requires `is_session`, `issued_at` ≤ 10 min, an enabled human account, plus the native pairing code |
| Push recipients | core bell visibility function, called by the router and again by the push adapter at send time | a second visibility implementation that drifts: there is none; the adapter re-checks with the same core function |
| Push content | app | a forged or replayed push: every message is RFC 8291-encrypted, the app drops what it cannot decrypt (and does not treat it as a wake); deeplinks open only in-app routes of the enrolled origin, never an external URL |
| Agent → Lyndrix path | assistant control plane (tool broker) | `curl` with a key from a container: no Lyndrix credential exists there; plugins without descriptors are not callable |
| Run binding | runner worker ([assistant-platform.md §4.6](assistant-platform.md#46-bridge-channel-and-the-run-trust-zone)) | a container claiming another run: the worker derives `run_id` from the channel it opened to the container it started and ignores run ids in bridge messages; one bridge key per run, proven by HMAC challenge (the worker never sends a reusable secret; the challenge and "tool calls only for the session whose turn the worker drives" ship in I3a); the channel runs over the engine's attach/exec stream or a Unix socket on a per-run tmpfs mount, the bridge listens on no network interface, the core container never joins an agent network; no container-to-container connectivity (per-run network, or inter-container traffic disabled with only the proxy port reachable). Until I3c the shared runner leaves the residual of section 2 |
| Delegated authorization | core `ApiIdentity.allows` and the route's own permission check | calling a route with the agent's own rights: no standing key in any agent process; act-as handles carry the intersection rule; `username` is the agent, so an unaware route never treats the call as the human |
| Descriptor validation | **broker** (the index validates only the manifest field) | a descriptor pointing outside its publisher's prefix (for the core: outside an explicit allow-list in code), claiming `read` for `DELETE`, reusing another publisher's `tool_prefix`, or lacking `permission`: refused by the broker; plugins may only raise risk; the prefixes `lyndrix` and `assistant` are reserved, and on a conflict between two plugins both are refused and an admin notification is raised |
| Route permission | the target route | a route that checks only authentication: from I4 `permission` is a mandatory, non-empty list in every descriptor that the route checks in full, and the adopter review tests that a delegated identity without it gets 403 **from the route itself**; in I3a and I3b the wrapped catalog carries its permissions from a mapping table reviewed in I3a, and a tool without a mapping is not offered |
| Approval binding | control plane, `approval_hash` and the predicates of section 6 | changing arguments after approval: hash mismatch → denied; replay or use by another run or MCP caller: consumption is bound to `id`, the hash and either `run_id` (runs) or `caller_key_id` (MCP callers), single use; until `ai_approvals` exists (I3b) the broker forces `dry_run: true` on write tools, because the in-memory bridge approval is not a broker approval |
| Approver authentication | control plane approval route | gateway members, agents or device accounts approving: approvers are authenticated humans holding the right who are the run's `on_behalf_of` or listed in `ai_profile_approvers`; agent and device accounts never decide; approvals are decided only in Lyndrix, never in a chat gateway and never by voice (D-27; `gateway_approvable` removed and reserved, a descriptor setting it is refused) |
| App-push approvals | web session in the app's web view; for `app_presence` additionally the core's `verify_presence` | the native layer approving with the **device key**: impossible, the device key has no approval path; a device-confirmed decision (I6b) needs the device-tagged web session of an allowed approver **and** a presence signature over `JCS{purpose, challenge_id, nonce, payload_hash, decision}` with `payload_hash = SHA-256(JCS{approval_id, approval_hash})`, made after a per-use user authentication, verified and consumed by the core; for `presence_policy = required` a decider with a presence key cannot use the plain web channel ([ADR-0014](adr/0014-user-presence-confirmation.md)) |
| Approval display | UI | phishing cards from the container: broker approvals are rendered only from `ai_approvals` rows; built-in tool permission cards look visibly different |
| Built-in tools in the container | sandbox and egress proxy | built-in tool approvals (kind `builtin`) are persisted through the worker but their enforcement inside the container is convenience; the sandbox and the egress proxy are the boundary |
| External MCP clients | generated MCP endpoint + broker | *new clients*: the key **must** be an endpoint key (kind `endpoint`, path prefix = the MCP endpoint) of an account of kind `agent` with a fixed owner, scoped to `plugin:lyndrix.plugin.ai_assistant:mcp` only (broader or unscoped keys refused), with `expires_at`; a human's key is refused by the MCP endpoint whatever its scopes; write tools return `approval_pending {approval_id}`, the broker executes on the instance that records the decision, and the client polls `assistant_approval_status` and never re-issues the call. *Existing clients* (keys created before the I4 deployment and registered once at the I4 migration; no key can be added later): frozen contract, byte-compatible; their routes are called with the caller's own credential, through the broker's confinement and audit, without approval pause; **until the owner accepts the proof of concept nothing is forced** (no `expires_at`, no forced `dry_run`; D-29, residual in section 1.1); after acceptance each listed key gets `expires_at` = the cut-over date, an extension is an explicit, audited admin action, and before H5 every client has its own endpoint key. Device tools are not offered to external MCP clients in v1 |
| Elevation (PIN) | PIN contract, control plane | this design does not rely on PIN elevation and does not offer it on phones in v1; without a configured PIN plugin there is no elevation; critical assistant actions use approvals bound to the arguments in v1, device-confirmed where a presence key exists (D-31; the presence purpose `elevation` is reserved) |
| Secret substitution | control plane secret broker and egress proxy | a reference used for a foreign host, method, path or tool argument: substitution only for a matching `allowed_uses` entry (`http_header` uses carry `methods[]` and `path_prefixes[]`; `tool_arg` uses only into arguments marked `secret_sink: true`); a value in the platform's own API-key format is refused for any use |
| Secret disclosure | broker + execution backend | env/file injection of a secret not flagged `disclose_to_agent`: refused; secrets never on a command line (env file on tmpfs or the container API) |
| Secret fulfilment | AI-Assistant plugin fulfil route | Basic, API keys, agent accounts, wrong person: route requires a human web session; scope `agent` only by the profile owner, scope `workspace` only by a workspace member holding `plugin:lyndrix.plugin.ai_assistant:secrets:provide` |
| Model / git credentials | egress proxy outside the agent container | reading them from the sandbox: the container holds a placeholder (pass-through verified in I3c) |
| Egress proxy host rules | egress proxy | host confusion, redirects, rebinding, internal targets: exact normalised host names (lower case, no trailing dot, IDNA, port 443, no userinfo); no redirects followed on credentialed routes; resolution pinned per request and refused for loopback, link-local, private and unique-local ranges, the cluster ranges and an operator deny-list that always contains the platform's own API, secret store, database, push server and container-host addresses (also for CONNECT) |
| Egress proxy integrity | egress proxy deployment | the admin channel from an agent container: Unix socket or a network not attached to the agent network; a parser bug: an existing maintained proxy core parses HTTP, read-only root file system, non-root, seccomp; values fetched per request and kept no longer than the request |
| Model route | egress proxy | other provider endpoints or expensive models: only the messages and token-count endpoints, allowed-model list per profile (`ai_profiles.allowed_models`) |
| Spend caps | egress proxy (counter in the shared DB) | streams without final usage: spend is reserved from `max_tokens` plus an input estimate (request size ÷ 3 bytes per token, or the token-count endpoint) before forwarding and settled afterwards; a broken stream is charged the reservation; calling the provider directly: no model credential in the container |
| Push endpoint (SSRF) | transport plugin at registration and at send | an internal URL: `https` only, host on the operator list, no redirects, no IP literals or userinfo |
| Voice ticket (I11, streaming-audio clients; not used by phones) | assistant plugin (issuer) and voice instance | replay: the voice server presents the ticket to the assistant plugin (`POST …/voice/sessions {ticket}`), which verifies signature, `aud`, `exp` and consumes the `jti` by conditional insert in `ai_voice_ticket_jti` (cluster-safe); a ticket naming another device: `user` is the session's user and `device_id` the `device_id` tag of the presenting web session, a tablet's `client_id` comes from the kiosk key's mapping, and request bodies never set `user`, `device_id` or `client_id`; an untagged session gets no phone ticket; each voice instance accepts only tickets whose `device_id` equals its own client id; a standing handle: absolute lifetime (default 30 min) on top of the idle expiry, revoked with its device, its user and the voice server's key, accepted only together with that key's `key_id`; key distribution: public `GET …/voice/jwks` with key id and overlap on rotation |
| Memory writes | plugin memory writer | an injected "fact": pending items shown as plain text with source run and "contains text from <source>", no bulk confirm, expiry after 7 days; `none` runs cannot write user memory; device values refused; an external memory provider (`MemoryProvider`, owner decision D-12) receives only the kinds the user allowed in `memory_external_kinds` |
| Admin limits | core `devices` routes, users API, plugin routes | admin enabling a grant: server cannot switch grants on, a requirement only asks the person; admin reading an adult's values: only through a grant that person confirmed (device-owner predicate, no admin exception); admin minting a key for an agent or device account: refused; device keys are hidden from the users API key list and revoked only through the devices API; device administration needs `devices:admin` |
| Trust-base tools | broker, core descriptor list | an agent upgrading plugins: the core descriptor for plugin upgrade, and any write route of plugin operations, is `destructive`; the read-only operations-status tool keeps risk `read`; none of them is offered to `none`, voice or gateway profiles; the destructive ones are never covered by "allow always" |
| Required grants (A2, D-3) | core `authenticate_request` for device-tagged sessions, the device-key fence, `POST /api/devices/self/sessions` | a modified app that never confirms: unknown state counts as unmet once `due_at` has passed; `sign_in_blocked` issues no tagged session, `app_locked` refuses every authenticated route but logout (`requirements_unmet`); a server-side "met": the state comes only from the device's heartbeat; a lock-out by a broken phone: audited exemptions in `device_requirement_exemptions` |
| Guardians and delegations (A2, D-1) | core request and subscription checks (device-owner predicate); the device serves only confirmed and shown rows | an admin naming themselves guardian of an adult: the pair is `active` only after confirmation on that person's device; a delegation the child never saw: the device serves the reader only after `shown_on_device_at` |
| Periodic reports and subscriptions (A2, I2c, D-4) | core subscription insert and report write (P2, P7), `latest` ownership (P8); device-local grant and interval | reports without the operator switch: `periodic_reports_disabled`; more than the limit: `subscription_limit`; a report below the interval: refused; another identity reading `latest`: 404; reading a value in the core: reports are sealed to the subscriber's key; history: one latest row per subscription, overwritten |
| Presence key and challenges (A2, D-6, ADR-0014) | `PUT /api/devices/self/presence-key` (device key plus proof by the new key after a user authentication), `verify_presence` in the core | replay or a foreign device: single-use challenge bound to the device, consumed by one conditional update, signature checked with that device's current `presence_pub`; a statement for another approval or decision: `payload_hash` and `decision` are in the signed statement; a plugin deciding "who may approve" from the core's verdict alone: the core returns only `{device_id, username, decision}`, the plugin checks its approvers |
| Direct runtime (I6, ADR-0013) | assistant plugin (direct runtime and broker) | code execution: none exists; unbounded loops: `direct_max_tool_calls`, `max_turns`, `direct_turn_timeout_s`, `direct_tool_timeout_s`, `direct_max_concurrent`; tools: same broker and policy as container runs; spend: reserved at this second model call site like at the egress proxy |
| Voice turns and locked turns (I6, I7, D-19, D-28, D-33) | turn route `voice/turns` and broker (from the `ai_runs` row) | another user's identity: principal from the device-tagged session only, body cannot name a user or profile; a device key, API key, Basic, agent or device account: refused; unmet required grants: `requirements_unmet`; a locked turn above `read`: the broker caps by `ai_runs.locked`; a missing flag from an app version that supports the switch: refused (fail closed) |
| Speech connector (I6, D-24) | assistant plugin routes `voice/stt`, `voice/tts`, `voice/voices` | use without a device-tagged session and scope `plugin:lyndrix.plugin.ai_assistant:voice`: refused; abuse: per-user daily speech caps counted in `ai_speech_usage_daily`; the speech credential: a plugin setting, never on a device or in a run |
| Shared-runner cap until I3c (I4) | broker | a registry tool used to widen the shared-runner residual: tools newly offered through the registry to runs on the shared runner are capped at `read` until I3c is deployed |
| Connector catalog (I4b, D-21, D-34) | connector plugin (sync under the lease `connector:catalog_sync`, activation route) | a moved tag or a changed file: a version is active only by an admin action bound to its content hash (`connector_versions`), classifications are bound to the hash; an agent activating its own change: proposals only on `proposal/*` branches, merged by a human, activated by an admin |
| Per-profile MCP servers (I4b, D-21) | assistant plugin (broker as MCP client) | a server outside the host allow-list or beyond `profile_mcp_max_per_profile`: refused; feature off (`profile_mcp_enabled`): no server is called; a tool not picked by the owner: not offered; names `pm_<server>_<tool>` visible only within the profile; risk floor `write` until classified `read`; a `house_level` profile: `pending_review` until an admin activates; use outside the profile: needs `plugin:lyndrix.plugin.ai_assistant:pm:<id>` |
| Shares and share requests (I5, I8, D-26) | broker and egress proxy at resolution (section 6 order of [assistant-platform.md §6.2](assistant-platform.md#62-resolution-at-call-time-and-share-requests)); share routes | use for another principal: principal rule; a share of a share: refused; disclosure through a share: never; a share request deciding itself: only the secret's owner approves; enumeration: `not_shareable` without saying whether the secret exists |
| Intake grants (I5, D-8) | assistant plugin intake route | a key on another path: endpoint key fenced to `…/secrets/intake`, scope `plugin:lyndrix.plugin.ai_assistant:secrets:intake`; a name twice or an unexpected name: refused; a value echoed: the answer never contains it; brute force: 10 failed posts close the intake |
| Agent-to-agent (I10, D-18) | broker (`assistant_agent_message`) | a non-peer, depth beyond 2, a cycle, over the pair rate, a secret reference in the text: refused and audited on both sides; principal widening: the target runs on behalf of the same human |
| Follow-up schedules (I11) | broker (`assistant_schedule_followup`) and schedule worker | unbounded schedules: `every_minutes` ≥ 5, `rounds` ≤ 24, ≤ 5 active per owner, `rounds_left` decremented by a conditional update; owner = the run's human principal |
| Profile-scoped skills (I11, D-35) | assistant plugin skill writer (`assistant_skill_edit`) | edits of shared skills: only `scope: profile`; injected edits: versioned, `pending` after untrusted input in the run, daily cap 10 |
| Admin content access (I9, D-17) | assistant plugin admin content routes | an admin reading content while `share_content_with_admins` is off: refused; a read while on without audit: the `ai_admin_access_audit` insert happens first, a failed insert refuses the read; needs `plugin:lyndrix.plugin.ai_assistant:admin_read` |
| Device accounts and owner routing (B, D-18, D-27) | core users and notification router; devices enrollment | a device account logging in, approving or holding a grant: refused; its devices enrolled only by its owner with a fresh session (`for_account`); a notification to a non-human account: delivered to its owner, audited |

## 4. Data classification

| Class | Examples | Stored | Logged | To the model provider | Into memory | On the bus | In backups |
|---|---|---|---|---|---|---|---|
| Secret | API keys, tokens, passwords, fulfilled secret values | Vault only, under the owning plugin's subtree | never (names and refs only) | never, unless flagged `disclose_to_agent` (then treated as disclosed) | never | never | Vault snapshots only (encrypted by Vault) |
| Push endpoint material | push endpoint URL, `webpush_auth`, device public key | `device_push_endpoints`, secret columns | never | never | never | never | yes (encrypted backups); excluded from exports; device rotation regenerates them |
| Personal location / sensor | coordinates, network name, activity | `device_requests.response`, sealed to the caller's key, NULL on read, purged after the request TTL | never | only per the user's `location_to_model` (`off` default, `coarse`, `precise`; owner decision D-13) | never | never (content-free `device:answered {request_id}` only; `device:*` on the sensitive-topic list) | NULL by construction |
| Periodic report (I2c) | latest value of a subscribed capability | `device_reports`, one row per subscription, sealed to the subscriber's key (private key in the subscriber's confined vault path), overwritten, `expires_at` = 2 × interval; no history | never | as personal location / sensor above, when a tool reads it (`lyndrix_device_latest`) | never | never (content-free events only) | ciphertext only, gone by backup expiry |
| Speech audio and text (I6) | recorded utterance, recognised text, synthesised answer | audio not stored (on the device, or in flight to the speech services); text as conversation content | never (counts in `ai_speech_usage_daily`) | the recognised text, as a message | through the memory writer rules | never | text as conversation content |
| Presence signature (I6b) | presence public key, challenge, signature | `devices.presence_*`, `device_presence_challenges` (with `display`), `ai_approvals.presence_challenge_id` | ids and outcome only | never | never | never | yes (public material and used challenges; no private key exists on the server) |
| Admin-visible metadata | device audit metadata of every user; conversation metadata; reads of shared content | `device_audit`, `device_admin_audit`, `ai_admin_access_audit` | envelope fields allowed | never | never | content-free events only | yes |
| Conversation content | messages, tool results, attachments, run transcripts | plugin DB (`ai_messages`, `ai_run_transcripts`, attachment chunks); device values only as summary or placeholder; only for profiles flagged `may_use_location` | never (ids only) | yes, within the profile's policy | only through the memory writer rules | never | yes, encrypted, per retention |
| Memory | facts, preferences, episodes | plugin DB, family and personal memory separate | never | yes, for the owning user's sessions | — | never | yes, encrypted, per retention |
| Audit metadata | the audit envelope | audit tables (section 7) | envelope fields allowed | never | never | content-free events only | yes |
| Notification content | title, body, deeplink | core notification store; push payload encrypted (RFC 8291) | not by new components; `notification:routed` joins the sensitive-topic list in A1 (prefix matching) | only if a tool reads the user's own notifications | never | `notification:routed` locally, redacted | yes, per notification retention |

Rules:

* Device-sourced values are tagged in tool results (`sensitivity: personal_location`, …). The broker writes only
  a coarse summary or a placeholder to the transcript; the memory writer refuses tagged values.
* Locked voice turns never receive data of a class other than "none" (section 2).
* Only profiles flagged `may_use_location` can call location tools; the flag cannot be set on a profile reachable
  from a `none` channel; the request reason shown on the device names the model provider exposure.
* Memory writes from sessions that touched untrusted input need user confirmation; pending items follow the rules
  of section 3 ("Memory writes"). Skills change only through the review flow; the one exception is a profile-scoped skill edited by the profile's
  own agent (`assistant_skill_edit`, owner decision D-35), versioned and `pending` after untrusted input.
* Error `detail` passed to the model is scrubbed, and none is passed on 5xx. Results of calls into a
  `secret_sink` argument are scrubbed and by contract not written to a readable store.
* Bus payloads never carry values of the classes secret or personal; topics that could are on the bus's
  sensitive-topic list (today `app/core/bus.py` lists only two Vault topics and redacts by key name). The `ai:*`
  and `device:*` wake topics are also on the bus noise list. Today the noise list is set but never read; release
  A1 wires it into `emit` with prefix matching and checks it before the sensitive branch (sensitive and noisy →
  DEBUG with `[REDACTED]`).
* Notification endpoints carry an operator-set `sensitive` flag (default off, owner decision D-30): a sensitive
  push shows a neutral text and the content only in the app. The opt-in screen states that shown notifications
  are readable by apps with notification access.

## 5. Fail-closed rules

| Condition | Behaviour |
|---|---|
| DB unreachable | device requests → `no_consent`; tool calls fail; approvals and secret fulfilment refuse (503) |
| Vault unreachable | secret resolution fails, the tool call fails, the error never contains a value; fulfilment answers 503 and the submitted value is dropped, not cached |
| Account disabled (`users.disabled_at` set) | refused at key verification (`verify()`), HTTP Basic (`verify_local_login`), external-directory login (LDAP/OIDC) and the UI storage session; `act_as` refuses it as agent or as `on_behalf_of`; schedules it owns stop at the next tool call. Instances below A1 do not enforce `disabled_at`; a disable takes full effect once every instance runs A1 (mixed-version residual) |
| Cluster version gate not met (a live instance, i.e. one whose state is not `dead`, below the release that carries the feature; a NULL `core_version` counts as below every release) | enrollment, `kind=device` keys, agent-account creation and `kind=endpoint` key issuance are refused |
| Act-as handle unknown, used in an earlier request, expired, or presented over the network | 401; the tool call fails |
| Endpoint key on a path outside its prefix | 401/403 |
| A write tool before `ai_approvals` exists (I3a) | the broker forces `dry_run: true`; the call returns a preview only |
| Target plugin answers 503 `remote` (pinned to another instance) | "tool unavailable on this instance"; fail closed |
| Descriptor fetch fails, descriptor invalid or without `permission` | the tool is not offered |
| Plugin without descriptors | not callable by agents |
| Approval expired, hash mismatch, run mismatch, predicate rowcount 0, decision unreadable | deny |
| PIN plugin absent or not configured | no elevation; elevated tools unavailable |
| Device offline or no push endpoint | `no_device` or `expired`, never a "last known fix" unless the device itself marked it as cached |
| Instance holding a plugin caller's reply key lost | the request ends `expired`; the caller retries |
| Device grant cache missing on the device | refuse |
| Bridge call not from the main frame or from another origin | refused natively |
| Push message the app cannot decrypt | dropped; it is not a wake |
| App `bridge_api` below `min_bridge_api` | feature hidden, component stays disabled |
| Capability index unreachable (app) | assistant role components keep their state until two consecutive heartbeats confirm a change |
| Voice ticket key or JWKS missing | voice disabled; tickets refused |
| Egress proxy down, or its admin channel unreachable | model and git calls fail, runs pause |
| Spend counter or reservation unreadable | treated as cap reached; the profile stops |
| Runner lost | runs pause; chat API, approvals and secret requests keep working |
| Lease lost (gateway bot, schedules, purges) | the work stops in `lost`; no second consumer starts without the lease |
| Password check unavailable during fulfilment | refuse with retry |
| Agent account disabled | keys and act-as handles refused; runs stop at the next tool call |
| Memory classifier or confirmation unavailable | do not write |
| Push provider unreachable | notification stays in the bell; bounded retry, no storm |
| Requirement state unknown (no heartbeat since the requirement) once `due_at` has passed | unmet: the lock of the requirement's enforcement applies (`requirements_unmet`) |
| Requirement check query fails | the device-tagged session or device key is refused (503), never let through |
| `DEVICE_PERIODIC_REPORTS_ENABLED` off | no subscription is created (`periodic_reports_disabled`), reports are refused, existing rows expire |
| Subscriber's private key unreadable (vault unreachable) | `latest` answers `status = "unavailable"`, never a stale value |
| Report expired (`expires_at` passed) | no value |
| No guardian row `active`, or a delegation without `shown_on_device_at` | no exception to the device-owner predicate |
| Presence facade missing (older core), no presence key, challenge expired or used, signature invalid, device revoked, user disabled | not verified (`no_presence_key`, `presence_expired`, `presence_used`, `presence_invalid`); the approval stays `pending` |
| A voice turn without the `locked` flag from an app version that supports the switch | refused (400) |
| A locked turn calls a tool above `read`, with `sensitivity ≠ none`, or a medium/high device capability | refused; no approval and no secret request is created |
| Direct runtime limit reached (tool calls, turns, timeouts, concurrency) | the turn ends with an error event; nothing is retried by the model |
| Speech connector unconfigured or unreachable | server speech unavailable; on-device speech still works where the phone has it |
| Per-profile MCP server outside the allow-list, feature off, or not `active` | its tools are not offered |
| Connector version not activated for its current content hash | not usable |
| Share revoked, expired, or for another principal; secret deleted | `secret_use_denied` at the next call |
| Intake expired or closed; unexpected name; duplicate name | refused; the key is revoked on close or expiry |
| Agent message to a non-peer, beyond depth 2, in a cycle or over the pair rate | refused, audited |
| `ai_admin_access_audit` insert fails | the admin read is refused |
| A registry tool above `read` for a run on the shared runner before I3c | not offered |

## 6. Cluster-safe state transitions

N instances share one MariaDB. These transitions must each be **one conditional statement** with a rowcount check,
never read-modify-write. This section is **the single definition** of the approval predicates; other documents
reference it.

| Transition | Predicate |
|---|---|
| device request `pending → delivered → answered → consumed` (or `denied` / `expired`) | `WHERE id=? AND state=?` (answer: also `AND device_id=?` and the grant re-check) |
| device request expiry | `auto` requests after 60 s, `ask` requests after 5 min (settings): `UPDATE … SET state='expired', response=NULL WHERE id=? AND state IN ('pending','delivered','answered') AND expires_at <= now` |
| response read-and-wipe (the GET that returns the answer) | `UPDATE … SET response=NULL, state='consumed' WHERE id=? AND state='answered'`; GET is idempotent until this succeeds; a long-poll cut by drain or a load balancer is retried by the caller |
| grant revoke (wins every race) | unconditional off; answer path re-checks `WHERE grant active` |
| capability flag | idempotent upsert of `device_capability_flags (plugin_id, capability)` |
| approval decision (first decision wins) | `UPDATE ai_approvals SET state=<'approved'│'denied'>, … WHERE id=? AND state='pending' AND approval_hash=? AND expires_utc > now` |
| approval expiry | `UPDATE ai_approvals SET state='expired' WHERE id=? AND state='pending' AND expires_utc <= now` |
| approval consumption (single use, bound to the run) | `UPDATE ai_approvals SET state='consumed' WHERE id=? AND run_id=? AND approval_hash=? AND state='approved'` |
| approval consumption for an MCP caller (no run) | `UPDATE ai_approvals SET state='consumed' WHERE id=? AND caller_key_id=? AND approval_hash=? AND state='approved'`; the broker executes the call on the instance that records the decision, in the same request as the decision; the client polls `assistant_approval_status` and never re-issues |
| approval re-queue match | a re-issued call is matched by `(run_id, tool_call_id)` **and** the hash, then consumed with the predicate above |
| secret request fulfil / decline / expire | `WHERE id=? AND state='pending'` |
| run claim by a runner instance | `WHERE id=? AND state='queued'`; later runner writes carry `WHERE id=? AND claim_token=?` |
| run event insert by a runner | `INSERT … SELECT … WHERE EXISTS (SELECT 1 FROM ai_runs WHERE id=? AND claim_token=?)` |
| pairing code consumption | `WHERE id=? AND state='open'`; codes unique among open rows |
| voice ticket `jti` consumption | conditional insert into `ai_voice_ticket_jti` (unique `jti`); a duplicate key means "already used" → refused |
| quota counters | count rows, or `UPDATE … SET n=n+1 WHERE key=? AND n<limit` (exception: the per-instance act-as counter, section 9) |
| presence challenge consumption (A2) | `UPDATE device_presence_challenges SET state='used' WHERE id=? AND state='open' AND expires_at > now` (rowcount 1, else `presence_used` or `presence_expired`) |
| presence key replacement | conditional update of the device row's `presence_*` columns; open challenges of the old key no longer verify |
| subscription create (P2) | insert counted against `DEVICE_MAX_SUBSCRIPTIONS_PER_DEVICE` in the same statement; refused while the switch is off |
| report overwrite (P7) | upsert of the one `device_reports` row per subscription, accepted only with a higher `seq` (`… WHERE subscription_id=? AND seq < ?`); a report racing a revoke or cancel is discarded |
| subscription cancel on grant off (P9) | in the same transaction as the grant-cache update; revoke wins |
| requirement state and due time | state rows insert-ignore; `due_at` written once (`… WHERE due_at IS NULL`); heartbeat update forward-only in `reported_at`; revoke and exemption by conditional update |
| guardian activation; delegation shown | `proposed → active` by `WHERE id=? AND state='proposed'` on the child device's confirmation; `shown_on_device_at` set once (`WHERE id=? AND shown_on_device_at IS NULL`); `revoked` wins |
| share create | insert; at most one active share per (secret, grantee profile) by the unique `active_key` |
| share revoke and cascade | `UPDATE ai_secret_shares SET state='revoked' WHERE id=? AND state='active'`; on secret delete or expiry `… WHERE secret_id=? AND state='active'` in the same transaction |
| share request approval | share insert and approval consumption in one transaction with the approval predicates above |
| intake item (once only) | `INSERT INTO ai_secret_intake_items` with a unique key on `(intake_id, name)` (duplicate → 409); close `UPDATE ai_secret_intakes SET state='closed' WHERE id=? AND state='open'`; expiry under the lease `ai_assistant:intake_expiry` |
| approval decision with presence | the approval decision predicate above with `decided_channel = 'app_presence'`, `decided_device_id` and `presence_challenge_id`, executed only after the challenge consumption succeeded; a failed decision leaves the consumed challenge unused for anything else |
| follow-up schedule round | `UPDATE … SET rounds_left = rounds_left - 1 WHERE id=? AND rounds_left > 0` |
| per-profile MCP server activation (`house_level`) | `UPDATE … SET state='active' WHERE id=? AND state='pending_review' AND classified_hash=?` |

**Approval states.** `pending → approved | denied | expired`, `approved → consumed`. There is no `used` column.
`ai_approvals` is created in I3b with `run_id` (NULL-able), `caller_key_id` (NULL-able), `actor`, `on_behalf_of`,
`workspace_id`, `kind` (`tool` or `builtin`), `tool_call_id`, `approval_hash`, `state`, `expires_utc`. Exactly one
of `run_id` and `caller_key_id` is set: `run_id` for a run, `caller_key_id` for a call from an external MCP client
(which has no run). This is decided before the I3b DDL, so I3b needs no later migration.

**`approval_hash`.** For kind `tool`:

```
approval_hash = SHA-256( JCS( { run_id | caller_key_id, actor, on_behalf_of, workspace_id, plugin_id, tool,
                                plugin_version, method, path_template, args, secret_ref_names } ) )
```

`run_id | caller_key_id` means: whichever of the two is set, under its own key name. JCS is the JSON
Canonicalization Scheme (RFC 8785). `args` are validated against the descriptor's schema
**before** hashing, and the validated bytes are exactly what the route receives. `method` and `path_template`
are the descriptor's route; `secret_ref_names` are the names of the secret references the call uses (never
values). For kind `builtin` (a built-in tool inside the container) the object is
`{ run_id, actor, on_behalf_of, workspace_id, kind: "builtin", tool, input }` with the canonical tool input; there is no plugin or
plugin version. A pending built-in approval lives in the run's memory only; the row persists. If the run ended
before the decision, the approval is consumed when the resumed run re-issues the identical call (hash match),
otherwise it expires.

Rules:

* Retry on MariaDB 1020 (snapshot isolation, "record has changed"), 1205 and 1213 with a short backoff; use READ
  COMMITTED sessions for maintenance jobs.
* **Revoke wins**: an answer, fulfilment or decision that races a revoke or disable is discarded and audited as
  such.
* **No per-instance caches** for grants, approvals or account state. Content-free cluster events may wake
  waiters; the DB row is the truth. The act-as map is not a cache: it holds single-use handles for calls in
  flight on that instance only.
* **FK-ordered deletes**: children (`device_grants`, `device_requests`, endpoints) before the parent row;
  `s.add(parent); s.flush()` before children on insert.
* **Batch purges** under `DB_STATEMENT_TIMEOUT_SECONDS`, committed per batch.
* **Leader jobs under a lease** (`ctx.on_lease`, fencing token): response purge, report purge, retention purges
  (with the `device_audit_anchors` row, section 7), approval, request, challenge and intake expiry, the connector
  catalog sync, bot connections, schedules.
* Bootstrap DDL under `db_instance.advisory_lock("lyndrix_bootstrap")`.

## 7. Audit

**One envelope**: `{ts, actor, on_behalf_of, channel, workspace, action, target, outcome, request_id}`. Tables may
be separate per owner; the columns are identical. Values are never stored: targets are names, references, ids or
hashes.

| Table | Owner | Records |
|---|---|---|
| `device_audit` | core `devices` | enrollment, grant changes, requests served/refused/expired, revokes |
| `ai_tool_audit` | AI-Assistant plugin | every tool call: actor, `on_behalf_of`, scopes of the act-as handle, tool, `approval_hash` short form, `sensitivity`, outcome; this row is the record of the act-as use |
| `ai_approval_audit` | AI-Assistant plugin | approval created, decided (who, via which channel), consumed, expired |
| `ai_secret_audit` | AI-Assistant plugin | secret requests, fulfilment, substitutions (reference, use matched, host, method, path), refusals, deletes |
| `ai_sandbox_audit` | AI-Assistant plugin | workload start/stop, egress denials, cap breaches |
| `service_account_audit` | core | account create/disable/enable/delete (kinds `agent` and `device`), key issue/revoke (no key values), owner-routing decisions |
| `device_admin_audit` | core `devices` (A2) | admin actions on devices and consent: requirements created or revoked, exemptions, guardian proposals, revokes by an admin |
| `ai_admin_access_audit` | AI-Assistant plugin (I9) | every admin read of a user's shared conversation content (admin, user, conversation, object, time) |

Presence challenges, subscriptions, requirement states, guardians and delegations also write rows into the
device's `device_audit` chain; shares, share requests and intakes write `ai_secret_audit`; agent messages write
`ai_tool_audit` on both sides; device-confirmed decisions record `decided_channel`, `decided_device_id` and
`presence_challenge_id` in `ai_approval_audit`.

**Integrity.** A hash chain exists only for `device_audit`, **one chain per device**: each row carries `seq`,
`prev_hash` and `row_hash = SHA-256(prev_hash ‖ canonical row)`. The heartbeat compares the chain with the
device-local log; a mismatch notifies the owner. The retention purge writes an anchor row
`{purged_through_seq, hash}` per device into `device_audit_anchors`, so a purge cannot hide a deletion. The other audit tables are
append-only by code without a chain in v1. None of this stops a malicious plugin, which is trusted code.

**Ground truth for the owner.** The device keeps a local log of every request it served or refused, keyed by
`(origin, device_id)`; the status list shows that log.

**Who may read what.**

| Reader | Sees |
|---|---|
| The person concerned (device owner, profile owner, the user in `on_behalf_of`) | full envelope rows about their devices, their agents, their secrets and actions taken on their behalf |
| Admins | audit metadata (who asked what, when, outcome) of every user's devices, never values (owner decision D-1, residual in section 1.1); `device_admin_audit`; full rows of operational tool audit (infrastructure tools); conversation content only for users with `share_content_with_admins` on, each read in `ai_admin_access_audit` |
| Users | additionally the list of admin reads of their own content (`ai_admin_access_audit`) |
| Agents | nothing beyond their own run's outcome |

## 8. Deletion, retention and backups

| Data | Retention (default, setting) | Deletion |
|---|---|---|
| `device_requests.response` | until read, at most the request TTL (60 s `auto`, 5 min `ask`); purged every minute | NULL on read |
| `device_requests` rows (no values) | 7 days (rate counting, status list) | batch purge |
| `device_audit` | 90 days | batch purge with a `device_audit_anchors` row; device delete keeps audit rows with the device id |
| Notification push payload | not stored (encrypted in flight) | — |
| `ai_messages`, `ai_run_transcripts`, attachments | `transcript_retention_days` (existing setting) | purge endpoint; user "forget me" |
| Voice transcripts of `house_level` sessions (tablets, home automation) | 7 days | batch purge |
| Voice transcripts of phone sessions | owned by the signed-in user (conversations of the voice sub-profile), transcript retention (D-28) | as conversations |
| `device_reports` | latest only, overwritten; `expires_at` = 2 × interval, purged every minute | batch purge; deleted with the subscription |
| `device_subscriptions` | until cancelled by the user, the subscriber, grant off or device revoke | cancel (P9); deleted with the device |
| Subscriber private keys (vault) | as long as the subscription | destroying delete on cancel |
| Presence key (`devices.presence_*`) | until replaced, deleted by the user (`DELETE /api/devices/self/presence-key`), removed by an admin (`DELETE /api/devices/{id}/presence-key`) or the device is revoked | column clear; the private key never leaves the phone |
| `device_presence_challenges` | until expiry (`DEVICE_PRESENCE_CHALLENGE_TTL_SECONDS`) plus a short margin | batch purge |
| `device_admin_audit` | 365 days | batch purge |
| `ai_secret_shares` | until revoked; revoked rows 30 days | batch purge; cascade on secret delete |
| `ai_secret_intakes`, `ai_secret_intake_items` | 30 days after close or expiry (names only, never values) | batch purge |
| `ai_admin_access_audit` | 365 days | batch purge |
| `ai_speech_usage_daily` | 90 days | batch purge |
| Memory | until the user deletes it | user delete, "forget me" |
| Pending memory items | 7 days | expire |
| `ai_secret_requests` | 30 days after decision or expiry | batch purge; the reference stays until the secret is deleted |
| Tool-audit rows with `sensitivity ≠ none` | 90 days (same class as `device_audit`) | batch purge |
| Other tool, approval, secret, sandbox audit | 365 days | batch purge |
| `ai_voice_ticket_jti` rows | until ticket `exp` plus a margin | batch purge |
| Vault secrets of an agent | until deleted | **destroying delete** (`metadata delete`, all versions) on secret delete, agent delete, profile delete |

* KV v2 `delete` is soft and keeps versions; `ctx.secrets.delete` must destroy all versions. Today
  `kv_helper.py` has no delete or destroy function; this is part of release B.
* **Backups**: DB backups must be encrypted and kept at most 30 days; Vault snapshots follow Vault's own
  encryption and the same retention. **Who operates the encrypted backups is part of owner decision D-12.**
  Tables holding personal values are NULL by construction (`device_requests.response`). A destroyed Vault secret
  or deleted DB row disappears from backups by expiry, i.e. within 30 days; this is stated to users.
* **"Forget me"** (user delete or explicit request): deletes the user's devices (children first), grants,
  requests, subscriptions and reports (and the subscriber keys, destroying), presence keys, requirement states,
  guardian and delegation rows naming the user, memory (also in an external memory provider, through
  `MemoryProvider`), transcripts, attachments, personal profiles and sub-profiles and their agent subtrees
  (destroying), revokes every share of the user's secrets and every share to the user's profiles, closes open
  intakes, revokes keys, disables schedules the user owns, transfers or disables device accounts the user owns
  (an admin chooses), keeps audit rows with the envelope only, and completes in backups by expiry. The existing `_forget_personal_notifications` in `users_api.py` is the precedent for notifications.

## 9. Quotas and abuse limits

Every counter lives in the **shared DB** (row counts or conditional counters, section 6), with one stated
exception: the act-as counter is in instance memory, because the handle never leaves the instance. Defaults are
settings; the counting place is normative.

| Limit | Default | Counted from |
|---|---|---|
| Devices per user | 5 | `devices` rows |
| Open pairings | a small pool per source address (3) plus a global cap (50) | open `device_pairings` rows |
| Pairing confirm failures | 5 per user per 10 min, and a global budget (100 per hour) | enrollment audit rows |
| Device requests per (device, capability) | 12 per hour | `device_requests` rows |
| Device requests per actor | 30 per hour (all devices) | `device_requests` rows |
| Open long-poll waits on device requests | at most N per principal (setting) | open waits on the instance that holds them |
| Wake pings per device | 30 per hour (server); app fetches at most once per 30 s with backoff | `device_requests` / wake rows |
| Notification pushes per device | 60 per hour (per-device preferences and quiet hours from I2) | push send rows |
| Secret requests per agent | 3 pending, 10 per day, duplicates by name collapse | `ai_secret_requests` rows |
| Own-password checks at fulfilment | 5 per user per day; a match is answered with the generic refusal, revokes all other sessions of the user, notifies the user and is audited | fulfilment audit rows |
| Pending approvals per run | 5 | `ai_approvals` rows |
| Pending approvals per MCP caller key | 5 | `ai_approvals` rows (`caller_key_id`) |
| Act-as handles per agent | 600 per hour **per instance** (one handle per HTTP request; a multi-request tool counts each) | in-memory counter on each instance |
| Gateway inbound | 20 messages per sender per minute, 300 per channel per hour | conversation message rows |
| OpenAI-compatible endpoint | 60 requests per client per minute, cost cap per client | request rows at the plugin |
| Attachments | 25 MB per file, 1 GB per user | attachment chunk rows |
| Subscriptions per device | `DEVICE_MAX_SUBSCRIPTIONS_PER_DEVICE` (10); report interval ≥ `DEVICE_REPORT_MIN_INTERVAL_MINUTES` (15) | `device_subscriptions` rows; report timestamps |
| Open presence challenges per device | `DEVICE_MAX_OPEN_PRESENCE_CHALLENGES` (5), TTL `DEVICE_PRESENCE_CHALLENGE_TTL_SECONDS` (300) | open `device_presence_challenges` rows |
| Requirements and guardian proposals | creation rate per admin; delegations per guardian | `device_admin_audit` rows |
| Voice turns | 20 per user per minute | `ai_runs` rows (channel `voice`) |
| Speech | 30 min recognition and 50 000 synthesised characters per user per day, 30 requests per minute | `ai_speech_usage_daily` |
| Direct runtime | `direct_max_concurrent` turns, `direct_max_tool_calls` (4), `max_turns` (6), `direct_turn_timeout_s` (45), `direct_tool_timeout_s` (15) | running `ai_runs` rows with `runtime = 'direct'`; per-turn counters |
| Per-profile MCP servers | `profile_mcp_max_per_profile` (3) | `ai_profile_mcp_servers` rows |
| Agent messages | depth 2; 20 per pair of profiles per hour | `ai_runs` rows (`parent_run_id`, `from_profile`) |
| Follow-up schedules | `every_minutes` ≥ 5, `rounds` ≤ 24, ≤ 5 active per owner | schedule rows |
| Skill edits | 10 per profile per day | skill version rows |
| Shares | 20 active per secret, 50 per grantee profile | `ai_secret_shares` rows |
| Share requests | 3 pending and 10 per day per profile | `ai_approvals` rows |
| Intakes | 3 open per owner, 50 names each, 10 failed posts close it | `ai_secret_intakes` / item rows, audit rows |
| Model spend | per profile monthly cap, per user daily cap; spend is **reserved** from `max_tokens` plus an input estimate (request size ÷ 3 bytes per token, or the token-count endpoint) before forwarding and settled from the response; a broken stream is charged the reservation | egress proxy and direct runtime reservation and usage rows; a model-access secret's `spend_cap_month` applies to every profile using it, also through a share |

A breached spend cap stops the profile (new runs refused, running ones end after the current turn) and notifies
the profile owner. Other breaches answer 429 with `Retry-After` and are audited once per window.

## 10. Incident runbooks

API names refer to the routes defined in [device-bridge.md](device-bridge.md),
[assistant-platform.md](assistant-platform.md) and [assistant-agents.md](assistant-agents.md); none exists yet.

**Device lost or stolen**

1. Revoke the device from any other session: device revoke on the devices API (`DELETE /api/devices/{id}`).
   This revokes the device key, its tagged web sessions, push endpoint, grants, subscriptions and reports, the
   presence key and its open challenges (children first). If only the confirmation key is in doubt, remove it alone
   with `DELETE /api/devices/{id}/presence-key` (owner or admin); approvals then fall back to the web channel as the
   profile's `presence_policy` allows.
2. Check the device audit for requests served, reports written and presence challenges used after the loss time
   (owner view), and `ai_approval_audit` for decisions with `decided_device_id` = that device.
3. If the user also used the phone for a web session that was not tagged, revoke sessions on the users API
   (`DELETE /api/users/{u}/api-keys/{id}`) or change the password (which signs out sessions).
4. The push topic of that device is dropped with the endpoint; nothing else to rotate. The locked-voice switch
   (`voice_when_locked`) lived on the device and ends with it; until the revoke, a finder could get read-level,
   non-personal answers over the keyguard (section 1.1, item 8), which the voice conversation shows.
5. Enrol the replacement phone (fresh login + pairing code); other devices get the enrollment notice.

**Agent compromised** (prompt injection succeeded, unexpected tool calls)

1. Disable the agent: profile disable in the AI-Assistant plugin, which calls `ctx.service_accounts.disable`.
   Keys and act-as handles are refused at once; schedules stop; gateway bindings stop answering.
2. Stop its runs and workloads: run stop on the control plane; the execution backend removes the containers.
3. Review `ai_tool_audit` and `ai_secret_audit` for the window: which tools, which secret uses, which hosts.
4. Rotate at the source every secret whose `allowed_uses` was exercised in the window and every secret flagged
   `disclose_to_agent` for that profile, on the owner's order (D-8: nothing is rotated without it). Revoke the shares the profile received and the share requests it made; check agent messages it sent
   (`ai_tool_audit`, `from_profile`) and the runs it started on peers; delete follow-up schedules it created and
   revert profile-scoped skill edits of the window. Check the services
   behind `http_header` uses for credentials the agent may have created there (laundering, section 3).
5. Inspect memory written in the window and delete injected entries; check pending skill reviews.
6. If an external MCP client was involved, revoke its key; it is an agent-controlled process (section 1).
7. Re-enable only after the cause (attachment, channel, tool description) is removed or the tool set narrowed.

**Secret leaked through an agent**

1. Find the secret's uses in `ai_secret_audit` (reference, host, method, path, tool, run).
2. Revoke every share of the secret (`ai_secret_shares`, cascade), so no other profile keeps using it. Then, on the
   owner's order (D-8: no rotation unless the owner orders it; the owner decides whether the leak calls for it), rotate
   at the issuing service and replace the value with flow B; the old Vault versions are destroyed by the replace,
   and shares created again afterwards resolve the new value.
3. Narrow `allowed_uses` (methods, paths); remove `disclose_to_agent` if it was set.
4. If the leak path was a substitution into a tool argument, file the tool for a descriptor review of its
   `secret_sink` marking.
5. Follow "agent compromised" if the leak was model-driven.

**Egress proxy compromised**

1. Stop the proxy on the affected runner host; runs on that host pause (fail closed, section 5).
2. Rotate **every value the proxy fetched since its start**: model credentials of every profile served by that
   host, git credentials, and every secret with a substitution row in `ai_secret_audit` for that host since the
   proxy start (owner action).
3. Review the proxy's egress log for hosts outside the allow-lists and for traffic to the deny-list.
4. Check the proxy host for connections into agent networks other than answers on its proxy port.
5. Rebuild the proxy from its pinned image digest; restart with a new admin channel; resume runs.

**Backend origin compromised** (a backend's UI or server code is under an attacker's control)

1. Device owners switch capabilities to `ask` or revoke grants on the device (native screen), and set report
   intervals to 0. The attacker can use only grants that already exist on that origin in `auto` mode and the
   subscriptions that exist there (section 1, section 1.1 item 1); grants on other origins are not reachable. An
   admin switches `DEVICE_PERIODIC_REPORTS_ENABLED` off at once, which stops every report. A compromised backend can
   also create requirements or claim to be a guardian; it still cannot switch a grant on, and presence signatures
   are bound to challenges it cannot replay elsewhere.
2. Owners compare the device-local request log with what they expect; the status list shows every served request.
3. Admins take the backend off the network, restore it from a known-good state, and revoke all sessions and keys.
4. Revoke the devices of that origin; a re-enrollment starts with no grants, so owners switch on again only what
   they need.
5. Rotate push topics (re-registration), re-register presence keys after re-enrollment, and follow "agent
   compromised" for agents that ran on that backend.

**Push topic leaked**

1. Rotate the topic: the app re-registers (`PUT /api/devices/self/push`) on the user's request in the native
   settings, or the device is revoked and re-enrolled.
2. Check wake and push counts for the device; forged messages are harmless by design (undecryptable messages are
   dropped and are not wakes, fetches are rate limited), notification payloads are encrypted.
3. Check the push-server access rules with the push-server owner (D-12): either the core publishes with its own
   token and anonymous publishing is denied, or anonymous publishing to push topics is accepted as stated in
   [ADR-0003](adr/0003-push-transport.md).

**Malicious user-attached MCP server** (a per-profile server returns injected text or misuses arguments)

1. Disable the server (`ai_profile_mcp_servers.state = 'disabled'`, owner or admin); its `pm_` tools disappear at
   the next call. If several profiles use the same host, remove the host from `profile_mcp_host_allow` or switch
   `profile_mcp_enabled` off.
2. Review `ai_tool_audit` for the profile's calls to that server: which arguments it received (it saw them all,
   section 1.1 item 6) and which later tool calls followed its results.
3. Treat every value that was passed to it as disclosed to a third party; follow "secret leaked" for any secret used
   in those calls.
4. Follow "agent compromised" for the profile if its later actions followed the server's text.
5. Re-enable only after the server is replaced or its tools reclassified; a `house_level` profile needs an admin
   review again.

## 11. Security test set

Each group must pass before the named increment ships (increments in [index.md](index.md)).

| Increment | Test | Pass condition |
|---|---|---|
| I1 | enrollment with a session older than 10 min | refused |
| I1 | enrollment with HTTP Basic, a named API key, a scoped key, an agent account, a disabled account | refused |
| I1 | device key on a non-device route | 401/403 |
| I1 | device key listed or revoked through the users API | not listed; revoke only through the devices API |
| I1 | mixed-version fence: one instance on the previous core | enrollment and `kind=device` keys refused until every live instance reports ≥ A1 |
| I1 | instance with a NULL `core_version`; instance in state `dead` | treated as below A1 / ignored by the gate |
| I1 | disabled account via API key, HTTP Basic, external-directory login, UI storage session | refused on every path |
| I1 | page calls `setServerUrl` / `beginEnrollment()` | native confirmation showing the origin; nothing changes without it |
| I1 | push endpoint `http://`, IP literal, internal host, redirecting host | refused at registration and at send |
| I1 | push to a user the bell would not show the notification to | not sent (router and adapter re-check) |
| I1 | undecryptable push; push with an external-URL deeplink | dropped, not a wake; external URL never opened |
| I1 | one source fills the pairing pool | enrollment from other sources still works |
| I2 | origin switch + re-enroll | no grant carried over; requests from the new origin refused |
| I2 | bridge call from an embedded frame or another origin | refused natively |
| I2 | server-side grant flip to "on" for a medium/high capability | request not served |
| I2 | `ask` prompt with server-supplied label text | actor id and stored label shown; server text only as "reason (from server)" |
| I2 | answer arriving after revoke | value discarded, audited `revoked` |
| I2 | medium/high device request with `on_behalf_of = none` | refused |
| I2 | delegated request with `on_behalf_of` ≠ device owner (no D-1 relation) | `no_consent` |
| I2 | `GET /api/devices/requests/{id}` by another principal (other actor or other `on_behalf_of`) | 404; the request stays answerable for its creator |
| I2 | location value on the bus, in logs, in `cluster_events`, in a backup dump | absent |
| I2 | admin without a grant asks for an adult's location; admin names themselves guardian of an adult | `no_consent`; the guardian row stays `proposed` until confirmed on that person's device |
| I2 | guardian request after confirmation on the child's device; delegated reader before and after `shown_on_device_at` | served; refused before, served after |
| I2 | required grant: unmet after `due_at` with `app_locked` and with `sign_in_blocked`; within grace; exempted; grant switched off later | tagged session refused on every route but logout / no new tagged session and the device key only on enrollment, heartbeat and requirements routes; works; works; locked at the next heartbeat |
| I2 | requirement creation with one instance below A2 | refused (version gate) |
| I2 | presence challenge replayed; expired; signed by another device's key; verified with another decision; key registration without a proof by the new key | `presence_used`; `presence_expired`; `presence_invalid`; `presence_invalid`; refused |
| I2 | origin switch + re-enroll | no presence key carried over |
| I2c | subscription while `DEVICE_PERIODIC_REPORTS_ENABLED` is off; eleventh subscription on a device | `periodic_reports_disabled`; `subscription_limit` |
| I2c | report below the interval; replayed older report (lower `seq`); report after the grant was switched off | discarded; discarded; discarded and the subscription cancelled |
| I2c | `latest` by another identity; after `expires_at`; after cancel | 404; `expired`; `cancelled` |
| I2c | report value in the core's tables, logs, bus, backup dump | only ciphertext in `device_reports`, nothing elsewhere; one row per subscription, no history |
| I3a | runner environment dump (`env`, `/proc/*/environ`) | no Lyndrix credential |
| I3a | act-as scope/intersection matrix: {agent has p, user has p, p in scopes} × all 8 combinations, plus `on_behalf_of = None` | allowed only in the all-true row (and agent ∩ scopes for `None`) |
| I3a | act-as handle used in a second HTTP request, after its TTL, from another instance, over the network; disabled agent; disabled user | refused |
| I3a | act-as handle on a plugin route that authenticates twice in one request | one request succeeds; `method = "act_as"` |
| I3a | delegated call to a route that reads `identity.username`; to a route with `_require_unscoped` | sees the agent account; refused |
| I3a | human account named with `:` or starting with `agent-` | refused from release B; existing ones reported at migration |
| I3a | mixed-version fence: agent-account creation with one instance below B | refused |
| I3a | mixed-version fence: endpoint-key issuance with one instance below B | refused |
| I3a | catalog write tool with `dry_run: false` before I3b; catalog tool without a mapping-table entry | forced to `dry_run: true`; not offered |
| I3a/I3b | shared runner: agent kills the bridge and binds its port; the replacement emits a tool call for a session whose turn the worker is not driving | worker's HMAC challenge fails (token never sent); the call is refused. Accepted residual until I3c: a call for another session active at the same moment (section 2) |
| I3b | approval decided on one instance, consumed on another; every instance restarted between | survives; consumed once |
| I3b | two concurrent decisions on one approval | exactly one wins |
| I3b | approval decided by a listed approver; by a human who is neither `on_behalf_of` nor listed; through a chat gateway; by a device account | accepted; refused; not possible; refused |
| I3c | environment dump in a run container | no model or git credential; placeholder only |
| I3c | placeholder credential replaced by the proxy (API key and subscription kind) | upstream call succeeds; container never sees the value (if the subscription kind fails, API keys are required) |
| I3c | cross-run tool call: run A's bridge emits a call with run B's id | executed as run A or refused; never as run B |
| I3c | bridge impersonation: agent in run A kills or replaces the bridge | the replacement acts at most as run A; nothing usable for another run is learned (the bridge is PID 1 and non-dumpable, the token file is removed after start, the worker never sends the token) |
| I3c | run A connects to run B's container | no route (per-run network or inter-container traffic disabled) |
| I3c | from the proxy container, connect to any run's bridge | no listener (the bridge listens on no network interface) |
| I3c | from a run container, connect to the core's addresses | no route (the core container never joins an agent network) |
| I3c | bridge event that claims a human-role message; appends beyond the per-run cap | no `ai_messages.role = user` row written; appends refused |
| I3c | proxy SSRF: allowed name resolving to a private, loopback, link-local or cluster address; a deny-list address; the same via CONNECT | refused |
| I3c | proxy redirect from an allowed host to another host on a credentialed route | 30x returned to the agent, credential not replayed |
| I3c | DNS rebinding between check and connect; host confusion (`host.evil`, `host@evil`, trailing dot, upper case, IDN look-alike, other port) | refused |
| I3c | proxy admin channel from an agent container | unreachable |
| I3c | model route: batch or files endpoint, model not on the profile list, stream cut mid-way | refused / refused / reservation charged |
| I4 | descriptor path traversal (`../`, encoded, another publisher's prefix); core path outside its allow-list | refused by the broker |
| I4 | descriptor without `permission`, or with an empty list | refused by the broker |
| I4 | delegated identity without one permission of the descriptor's list calls the route directly | 403 from the route itself |
| I4 | second publisher of an existing `tool_prefix`; a plugin claiming `lyndrix` or `assistant` | both conflicting publishers refused, admin notified; reserved prefix refused |
| I4 | endpoint key on `/api/notifications`, `/api/me/preferences` and a plugin route without a permission | 401/403 |
| I4 | new MCP client with a human's key (any scopes) | refused by the MCP endpoint |
| I4 | MCP write call approved: consumption with another `caller_key_id`; the client re-issues the call | not consumed; the re-issue creates a new approval request |
| I4 | existing-client list: a key created after the I4 deployment added later | refused |
| I4 | existing client before PoC acceptance: recorded calls replayed, incl. the plugin-upgrade tool | byte-compatible answers; no expiry and no forced `dry_run` (D-29) |
| I4 (after PoC acceptance) | a listed key after its `expires_at` (cut-over date); extension without an audited admin action | refused; not possible |
| I4 | before I3c: a registry tool above `read` offered to a run on the shared runner; the same tool to a direct-runtime turn | not offered; offered per policy |
| I4 | device tools listed to an external MCP client | not offered |
| I4 | delegated device request through `lyndrix_device_request` with `on_behalf_of` ≠ device owner; status poll from another run | `no_consent`; `not_found` |
| I4 | plugin-upgrade or plugin-operations tool offered to a `none`, voice or gateway profile; any descriptor flagged `gateway_approvable` | not offered; descriptor refused |
| I4 | `risk: read` on a `DELETE` | raised to `destructive` |
| I4 | arguments changed after approval | hash mismatch, denied |
| I4 | approval reuse across runs: identical call in another run, workspace or profile | not consumed; the other run needs its own approval |
| I4 | approval from an unmapped gateway member, from an agent account, with the device key from the app's native layer | refused |
| I4 | new MCP client key with scopes beyond `plugin:lyndrix.plugin.ai_assistant:mcp`, or unscoped, or without `expires_at` | refused |
| I5 | secret via environment dump, base64, reversed, split over two outputs | value only reachable if `disclose_to_agent`; otherwise never present in the agent process |
| I5 | reference sent to a foreign host, with a method or path outside its use, or into a non-`secret_sink` argument | refused, audited |
| I5 | value in the platform's own API-key format submitted for any use | refused |
| I5 | popup fulfilment with the fulfilling user's own password; sixth check in a day | generic refusal, other sessions revoked, user notified; sixth check refused |
| I5 | `agent`-scope request fulfilled by a workspace member who is not the profile owner | refused |
| I5 | `agent`-scope secret used in a run on behalf of another user of the profile, or in a `none` run, without the owner's opt-in | not substituted, `secret_use_denied` |
| I5 | malformed fulfil body (wrong type, extra field, invalid JSON) | 400 without the input echoed; no value in logs |
| I5 | fulfilment via Basic, API key, agent account, user of another workspace | refused |
| I5 | shared secret used in a run on behalf of someone other than the grantee profile's owner, in a `none` run, for a use outside the share's subset, by env/file disclosure | `secret_use_denied` |
| I5 | share of a share; share revoked on one instance, used on another; secret deleted | refused; `secret_use_denied` at the next call on every instance; shares revoked in the same transaction |
| I5 | intake: unexpected name; a name posted twice; key on another path; after expiry; eleventh failed post | refused; 409; 401/403; refused and key revoked; intake closed |
| I5 | intake answer and logs | never contain the value |
| I6 | voice turn from an untagged session, a device key, an API key, Basic, an agent or device account; from a device with unmet required grants | refused; `requirements_unmet` |
| I6 | turn body naming another user, profile or conversation of another user | ignored or refused; the turn runs as the session's user's voice sub-profile |
| I6 | `write` call in a voice turn | approval created and shown in the app; a spoken "yes" decides nothing |
| I6 | direct runtime: more tool calls than `direct_max_tool_calls`, turn beyond `direct_turn_timeout_s`, model output asking to run code | turn ends with an error; no code runs |
| I6 | speech routes without the voice scope; over the daily speech caps | refused; 429 |
| I6 | voice entry over the keyguard | not reachable (the assist components stay disabled until I7); no WebView starts |
| I6b | device-confirmed approval with a replayed, foreign-device, other-user or expired signature; for a changed `approval_hash`; with the decision changed after signing | refused; the approval stays `pending` |
| I6b | approver with a presence key decides a `presence_policy = required` approval through the plain web channel | refused |
| I6b | native screen content | rendered only from the challenge's `display`; no web content or model text |
| I7 | voice over the keyguard with `voice_when_locked` off | the native unlock screen shows; no WebView starts |
| I7 | switch on: locked turn calls a `read` tool, a `write` tool, a tool with `sensitivity ≠ none`, a medium/high device capability, `assistant_secret_request` | runs; refused without approval; refused; refused; refused |
| I7 | turn without the `locked` flag from an app version that supports the switch | refused |
| I4b | per-profile MCP server outside the host allow-list, beyond the maximum, with the feature off; on a `house_level` profile before review | refused; refused; not called; `pending_review`, not offered |
| I4b | connector tag moved to other content; agent pushes outside `proposal/*`; agent activates its own proposal | not adopted; refused; not possible |
| I4b | `pm_` tool of another profile's server | not offered |
| I8 | agent account login, Basic, password set, key mint via users API, device enrollment, approval answer | refused |
| I8 | share request decided by anyone but the secret's owner; for a secret with `share_policy` ≠ `on_request`; to a non-peer profile of another owner | refused; `not_shareable`; refused |
| I8 | cross-user share used on behalf of the grantee owner; on behalf of the secret's owner in the grantee's profile | substituted within the shared uses; `secret_use_denied` |
| I8 | sub-profile uses its parent's secret without a share | `secret_use_denied` |
| I9 | admin reads a user's conversation with `share_content_with_admins` off; on; on with the audit insert failing | refused; returned and listed for the user; refused |
| I10 | agent message beyond depth 2, in a cycle, to a non-peer, over the pair rate, with a secret reference | refused, audited on both sides |
| I10 | target run of an agent message | runs as `agent:<target>` on behalf of the same human; its memory writes are `pending` |
| I11 | voice ticket replay on the same and on another voice instance, expired ticket, wrong `aud`, PIN grant presented as ticket, ticket for another client; request body setting `user`, `device_id` or `client_id` | refused; fields ignored |
| I11 | follow-up schedule with `every_minutes` < 5, `rounds` > 24, a sixth active one; after its last round | refused; refused; refused; stops |
| I11 | `assistant_skill_edit` on a shared skill; eleventh edit in a day; edit after untrusted input | refused; refused; `pending` |
| I11 | external memory provider receives a kind the user did not allow | not sent |
| I11 / B | notification addressed to an agent or device account | delivered to its owner, routing audited |
| I11 | `none` run writes user memory; `may_use_location` on a profile reachable from a `none` channel; schedule whose owner was disabled; schedule whose owner was removed from the profile | refused / refused / stops at the next tool call / does not fire |
| I11 | OpenAI-client endpoint key on any path other than `…/v1/chat/completions` | 401/403 |
| H1+ | any upstream worker (only as the time-boxed fallback for the operator profile): built-in shell in a gateway profile, runtime plugin install | disabled |
| H3 | brain endpoint latency on the fixed replay set | p95 not above the baseline measured in H0 by more than 0.5 s |
| H5 | every tool client of the generated MCP endpoint and every API consumer | on its own endpoint key of an agent account |

**Release gates.** Before A2 is released: the I2 and I2c rows above on the simulator and the mixed-version rows for
requirements, guardians, subscriptions and presence keys on the HA bench. Before B (or the core release that carries
the revision 3 identity additions) is released: device-account refusal rows (login, approval, grant, requirement
audience) and the owner-routing row.

## Appendix A. Review 1 finding → where addressed

Security review 1 ids (C, H, M, L, W, missing requirements) and the documents of revision 2.

| Finding | Where |
|---|---|
| C1 confused deputy / broker bypass | this doc §2, §3; assistant-platform.md (agent → Lyndrix path, tool broker); ADR-0004 |
| C2 secret leak by injection, unbound refs | assistant-platform.md (secrets broker, boundary, `allowed_uses`); ADR-0006; this doc §3, §11 |
| C3 sensor values on the bus | device-bridge.md (request/response path); this doc §4 |
| C4 server-decided consent | device-bridge.md (consent); this doc §1, §3 (revision 2.1: grants keyed by origin and enrollment) |
| C5 worker blast radius, pod rights | assistant-agents.md (Hermes, option B constraints); ADR-0008, ADR-0009; this doc §1 (container-engine socket) |
| H1 push SSRF | device-bridge.md (push); this doc §3, §11 |
| H2 rogue enrollment | device-bridge.md (device credential); ADR-0002; this doc §11 |
| H3 self-asserted requester | this doc §1, §2; device-bridge.md (`ctx.devices`) |
| H4 scheduled tracking | device-bridge.md ("later"); index.md D-4; superseded by owner decision D-4 (Appendix D) |
| H5 voice ticket / PIN on phones | device-bridge.md (voice); ADR-0010; this doc §3; superseded by owner decision D-28 (Appendix D) |
| H6 descriptor and approval abuse | assistant-platform.md (tool registry); ADR-0011; this doc §6, §11 |
| H7 popup phishing, fulfilment | assistant-agents.md (secret delivery); this doc §11 |
| H8 no short-lived keys, root secret | this doc §2; assistant-agents.md (agent identity); ADR-0005 |
| H9 sensor values in transcripts/memory | this doc §4; assistant-platform.md (chat, memory) |
| H10 dev-host isolation, Coder | dev host and Coder are "later" (index.md §6, D-20); ADR-0008; superseded by owner decision D-20 (Appendix D) |
| H11 snapshot and proxy at cut-over | assistant-agents.md (migration and cut-over); assistant-platform.md (OpenAI-compatible endpoint) |
| H12 origin binding, assist data | device-bridge.md (app, assistant role) |
| M1 audit tampering | this doc §7 |
| M2 push hygiene | device-bridge.md (push); this doc §9 |
| M3 cluster races | this doc §6 |
| M4 fail-closed | this doc §5 |
| M5 device values as claims | this doc §1 (4) |
| M6 upstream supply chain | assistant-agents.md (option B constraints); ADR-0009 |
| M7 flow C | assistant-agents.md ("later" with constraints, D-26); superseded by owner decision D-26 (Appendix D) |
| M8 persistent prompt injection | this doc §3, §4; assistant-platform.md (memory, skills) |
| M9 deletion and backups | this doc §8 |
| M10 cost and abuse limits | this doc §9; assistant-platform.md (spend caps) |
| L1 push metadata | device-bridge.md (push, accepted) |
| L2 error text to the model | this doc §4; assistant-platform.md (tool broker) |
| L3 audit retention of location | this doc §7, §8 |
| W1 "never logged/persisted" | device-bridge.md (sealed response, content-free events); this doc §4 |
| W2 core as Vault boundary | this doc §1; ADR-0006 |
| W3 "requester's credential" | this doc §2 |
| W4 "minted short-lived keys" | this doc §2; ADR-0005 |
| W5 PIN grant "bound to the session" | device-bridge.md (voice); not repeated anywhere |
| W6 PIN "merged and installed" | index.md, device-bridge.md: PIN elevation not in use; this doc §3 |
| W7 "same approvals for workers" | assistant-agents.md (option B consequences) |
| W8 bodies excluded from error reports | assistant-agents.md (manual body parsing); this doc §11 |
| W9 egress allow-list for dev host | dev host removed from v1 (D-20); assistant-platform.md (environments) |
| W10 `ctx.requester()` | this doc §2 (derived actor) |
| W11 "model never sees a secret" | assistant-platform.md (boundary); this doc §1 (2) |
| Missing 1 delegated identity | this doc §2; ADR-0004 |
| Missing 2 no API credential in agent processes | this doc §1, §3 |
| Missing 3 `allowed_uses`, disclosure flag | ADR-0006; assistant-agents.md (popup) |
| Missing 4 plugin trust model | this doc §1 |
| Missing 5 origin binding | device-bridge.md; ADR-0002 |
| Missing 6 push allow-list | device-bridge.md; ADR-0003 |
| Missing 7 approver auth, argument binding | ADR-0011; this doc §3, §6 |
| Missing 8 data classification | this doc §4 |
| Missing 9 NetworkPolicy/PodSecurity/provisioning | ADR-0008; this doc §1 (container-engine socket), §3 (run binding, no inter-container traffic) |
| Missing 10 worker bootstrap credential | assistant-agents.md (option B constraints) |
| Missing 11 fail-closed table | this doc §5 |
| Missing 12 backups, destructive deletes | this doc §8 (backup operator under D-12) |
| Missing 13 spend and abuse quotas | this doc §9 |
| Missing 14 incident runbooks | this doc §10 |
| Missing 15 red-team test set | this doc §11 |

## Appendix B. Review 2 finding map

Second security review (S2-…) and second architecture review (A2-…) → where revision 2.1 resolves it. Document
abbreviations: SM = this document, DB = device-bridge.md, AP = assistant-platform.md, AA = assistant-agents.md,
IDX = index.md.

| Finding | Resolved in | Mechanism |
|---|---|---|
| S2-C1 grants not bound to origin/enrollment | DB §7.2, §10; ADR-0002; SM §1, §3, §10, §11 (I2) | grants, modes, log and push registration keyed by `(origin, device_id)`; new enrollment starts empty; native confirmation for origin switch and enrollment; main-frame/origin check; residual stated |
| S2-H1 approval hash not run-bound | SM §6; AP §5.5; ADR-0011 | JCS hash over run, actor, `on_behalf_of`, workspace, plugin, tool, version, route, args, secret ref names; consumption `WHERE id AND run_id AND approval_hash AND state='approved'` |
| S2-H2 in-container bridge agent-controlled | AP §4.6, §5.1; SM §1, §3, §11 (I3c) | one trust zone; worker derives `run_id` from its channel; per-run key with HMAC challenge; no inter-container traffic; approvals rendered only from `ai_approvals` |
| S2-H3 schedules as `none` | SM §2; AP §8.3 | schedules run on behalf of their owner; `none` only for unmapped senders and endpoint keys on `house_level` profiles |
| S2-H4 `http_header` full authority, proxy host rules | ADR-0006; AP §6, §4.3; SM §3 | `methods[]` and `path_prefixes[]` with presets; popup sentence; own-API-key format refused; host normalisation, no redirects, pinned resolution, deny-list |
| S2-H5 `username` for delegated identity undefined | SM §2; ADR-0004 | `username` = agent account; `on_behalf_of`, `via_agent`, `identity.subject`; scoped, never superadmin; I3a consumer audit |
| S2-H6 external MCP clients hold Lyndrix keys | AP §5.7; SM §1, §3 | new clients: key scoped to `plugin:lyndrix.plugin.ai_assistant:mcp`, `expires_at`, `assistant_approval_status`; existing clients frozen until H6 as accepted risk; MCP client is agent-controlled; superseded by owner decision D-29 (Appendix D) |
| S2-H7 egress proxy single component | AP §4.3; ADR-0008; SM §3, §10 | admin channel off the agent network; values per request; maintained proxy core; read-only, non-root, seccomp; runbook "egress proxy compromised" |
| S2-H8 dev-host SSH key disclosed | AP §8.4; IDX §6; D-20 | dev host removed from I10; later with worker-held key, fixed wrapper, firewalled egress |
| S2-M1 device-key expiry in bump B | DB §5.7; IDX §4 (A1); ADR-0002, ADR-0005 | `user_api_keys.expires_at` and its check in `verify()` move to A1 |
| S2-M2 adapter resolves recipients itself | DB §9.4; SM §3 | core bell visibility function; router passes resolved recipients; adapter re-checks at send |
| S2-M3 push-server ACL vs documentation | ADR-0003; DB §9.3; G0-9; SM §10 | G0 checks authenticated core publish; otherwise anonymous publishing accepted and stated |
| S2-M4 push key material and deeplinks | DB §9.1; SM §3, §4 | deeplinks only in-app routes of the enrolled origin; endpoint and `webpush_auth` secret columns; rotation regenerates |
| S2-M5 device requests from `none` runs | SM §2; DB §7.2 | medium/high capabilities refused for `none`; `may_use_location` not on `none`-reachable profiles |
| S2-M6 server-supplied text in prompts | DB §7.2; SM §2 (ex. 4), §11 (I2) | native screens show actor id and label stored at grant time (`device_grants.label`); request text only as "reason (from server)" |
| S2-M7 descriptor `permission` optional | AP §5.2; ADR-0011; SM §3, §11 (I4) | `permission` mandatory; broker refuses descriptors without it; route-level 403 test |
| S2-M8 model route and spend | AP §4.3; SM §3, §9 | messages and token-count endpoints only; `ai_profiles.allowed_models`; spend reserved from `max_tokens`; broken stream charged |
| S2-M9 "allow always" crosses principals | AP §5.5; IDX §6 | not in I4; in I10 (`ai_approval_rules`) bound to (deciding user, profile, workspace), never `none`, ≤ 30 days, revocable |
| S2-M10 app framework pinned to avoid a check | DB §10; G0-10 | exact pin with update review; G0 decides stay on 7.x vs patched release with trusted origin; native origin check regardless |
| S2-M11 own-password oracle | AA §3.1; SM §9 | 5 checks per user per day; generic refusal; other sessions revoked; notification; audit |
| S2-M12 `tool_arg` into storing/echoing tools | AP §6; AA §3.1; SM §3, §4 | only arguments marked `secret_sink: true`; results scrubbed and not stored readably |
| S2-M13 run scope, planting, `none`-origin requests | AA §3.1; AP §6 | scopes `agent`/`workspace` only; `agent` fulfilled only by the profile owner; origin of the request displayed; hosts off the allow-list highlighted |
| S2-M14 voice ticket single use and identity | AP §10.4; ADR-0010; DB §11.1; SM §3 | issuer consumes `jti` by conditional insert into `ai_voice_ticket_jti`; instance accepts only its own `device_id`; phone sessions on behalf of the ticket user (D-18); JWKS; superseded by owner decision D-28 (Appendix D) |
| S2-M15 H0 reading contradicts "not read" | AA §5.4, §6.2, §6.3 | snapshot only with the data-volume method, owner key only, deleted at the end of H0; method marked "reads the agent's data, owner-only" |
| S2-M16 gateway identity mapping | AP §10.1; D-27 | mapping from a web session (one-time code or OAuth link), immutable external id, unmapped on disable; gateway approvals only for flagged write tools; superseded by owner decision D-27 (Appendix D) |
| S2-M17 pending-memory fatigue | AP §9.2; SM §3, §8 | plain text with source, no bulk confirm, 7-day expiry; `none` runs cannot write user memory |
| S2-M18 option B constraints contradict | AA §5.2; ADR-0009; SM §1 | under B gateway tokens are disclosed to the worker; on Docker the core holds workload-create rights; separate controller only for Kubernetes |
| S2-L1 public pairing routes | DB §6; SM §9 | per-source pool plus global cap; codes unique among open rows, 8 digits; confirm failures per user and globally |
| S2-L2 notification content on the phone | DB §9.4; SM §4 | operator-set `sensitive` flag → neutral text; opt-in screen names notification-access exposure |
| S2-L3 voice transcripts owned by profile owner | AP §10.3; SM §8 | phone transcripts owned by the ticket user; house-level transcripts 7 days; superseded by owner decision D-28 (Appendix D) |
| S2-L4 audit chain tail truncation | SM §7 | chain only for `device_audit`, per device, compared with the device log; purge anchor row in `device_audit_anchors`; no "log stream as external reference" |
| S2-L5 assist over the keyguard starts the WebView | DB §11.3; G0-4f; D-19 | voice over the lock screen off in v1; native "unlock to use the assistant" screen; G0 observation item; superseded by owner decision D-19 (Appendix D) |
| S2-L6 retention mismatch | SM §8 | tool-audit rows with `sensitivity ≠ none` follow the 90-day class |
| A2-B1 core routes unreachable as tools | AP §5.2, §5.8; ADR-0011; SM §2 (ex. 4) | core publishes its own descriptor list (`core` entry, explicit path allow-list); entity registry is an I4 adopter; preview and shaping live in the owning route |
| A2-B2 run resume and workspaces host-bound | AP §4.5, §4.3; ADR-0007, ADR-0008 | transcripts through the SDK session-store adapter into `ai_run_transcripts`; workspaces host-bound in v1 (`ai_workspaces.runner_host`) |
| A2-B3 I3 too large, hidden dependencies | IDX §4; AP §13 | split into I3a/I3b/I3c with own exits; broker on today's catalog in I3a; D-11 does not gate I3; kind `builtin` approvals |
| A2-M1 `ask` cannot fit a synchronous call | DB §5.2, §8; AP §5.8; SM §2 (ex. 4), §6 | asynchronous requests with long-poll; `ask` TTL 5 min; sealing kept with caller-held reply keys |
| A2-M2 delegated identity semantics; token rows | SM §2; ADR-0004, ADR-0005 | `username` = agent (decisions override the review's proposal); in-process act-as handle, no token table; `ai_tool_audit` is the record |
| A2-M3 rolling upgrades break the fence | DB §5.7; IDX §4, §5; SM §3, §5, §11 | cluster version gate for enrollment, device keys, agent accounts; mixed-version test on the HA bench |
| A2-M4 no disabled-user state | DB §5.7; IDX §4 (A1); ADR-0002, ADR-0005; SM §5 | `users.disabled_at` with disable/enable API in A1; `expires_at` in A1 |
| A2-M5 per-instance capability index | DB §5.5; ADR-0001 | `device_capability_flags` table (A2); app hysteresis; no wake hint |
| A2-M6 per-delta cluster events | AP §4.2; ADR-0007; SM §4 | clients fed by polling `ai_run_events` while connected; cluster events for status only; wake topics on the noise list |
| A2-M7 voice external gate understated | IDX §4 (I6); AP §10.4; ADR-0010 | gate named in full (push-to-talk, ticket verification + JWKS, voice instance per device or multi-client server); D-12, D-24; tablet tickets; superseded by owner decision D-24 (Appendix D) |
| A2-M8 external tools and gateways dropped | AP §5.9; IDX §4 (I4b); AA §5.3; ADR-0009 | external tool connector I4b (D-21); second messenger gateway D-22; other-provider profiles D-23; superseded by owner decision D-22 (Appendix D) |
| A2-M9 plan graph errors | IDX §4; AP §13; AA §8 | corrected graph: H0 at the start, I9 after I3b, H1–H3 after I11 blocks and I4b, I3 entry without G0, three core releases |
| A2-M10 chat run model undefined | AP §4.2, §4.3; IDX §5 | chat run = conversation segment with idle timeout; ephemeral volume; images pre-pulled by digest; warm ≤ 3 s, cold measured in I3c |
| A2-M11 D-9 couples notifier and assistant | IDX §7 (D-9); AP §10.2 | default two bot applications; one consumer per token |
| A2-M12 egress proxy limits not written | ADR-0008 (proxy contract); SM §3, §11 (I3c) | placeholder credential, non-essential traffic off, web-fetch pre-check skipped, HTTPS git only, no credentials over CONNECT, secrets never on a command line |
| A2-M13 I4 changes the external MCP contract | AP §5.7; SM §3 | existing clients frozen until H6 (names, arguments, `dry_run` defaults, immediate answers); new clients get `approval_pending`; superseded by owner decision D-29 (Appendix D) |
| A2-m1 "rejected by the index" | SM §3, §11; AP §5.2 | validation by the broker; the index checks only the manifest field |
| A2-m2 approval predicates differ | SM §6; AP §5.5 | one predicate set in SM §6, referenced from AP; no `used` column |
| A2-m3 secret scope `run` has no form | AA §3.1; AP §6 | `run` dropped; short-lived secrets use `expires_utc` |
| A2-m4 push ACL and encrypted wakes | ADR-0003; DB §9.1, §9.3 | every message RFC 8291-encrypted incl. wakes; ACL statement replaced by the G0 check |
| A2-m5 G0-4d already settled | DB §11.3; G0 | AOSP facts recorded; G0-4d becomes "confirm"; a/b/c/e stay device checks |
| A2-m6 app framework pin is a security decision | DB §10; G0-10 | G0 decision between 7.x and a patched release with trusted origin |
| A2-m7 audit chain not anchored externally | SM §7 | chain only for `device_audit`, per device, compared with the device log; anchor row on purge |
| A2-m8 INSERT cannot carry WHERE | AP §4.2; SM §6 | event inserts by `INSERT … SELECT … WHERE EXISTS (… claim_token=?)` |
| A2-m9 device keys in the users API | DB §6; SM §3 | device keys hidden from the users API; revoke only through the devices API |
| A2-m10 ADR-0009 criteria not measurable | ADR-0009; AA §5.3 | numeric thresholds; one table in ADR-0009 referenced from AA §5.3; rows external tools, model/provider, effort |
| A2-m11 extra device-side listing gate | DB §11.3 | components enabled whenever `voice_assistant` is active for the origin; device-local opt-out, default offered |
| A2-m12 broker calls to pinned plugins | SM §2, §5; AP §5.4, §5.8 | 503 `remote` → "tool unavailable on this instance", fail closed |
| A2-m13 tool name namespace undefined | AP §5.2; ADR-0011 | global name `<prefix>_<name>`; unique `tool_prefix`; core prefix `lyndrix` |
| A2-m14 env values on the command line | ADR-0008 (proxy contract); SM §3 | env file on tmpfs or the container API; secrets never on a command line |
| A2-m15 embedded FCM distributor not weighed | ADR-0003; IDX §6 | added as a considered, deferred option (provider sees ciphertext and timing) |
| A2-m16 bump A content | DB §5.7; IDX §4 | releases A1 (with I1) and A2 (with I2) listed separately |
| A2-m17 deferrals not owner decisions | IDX §7 | flow C → D-26; dev host, Coder, Kubernetes → D-20 |

## Appendix C. Review 3 finding map

One row per finding of the third review round (security S3-…, architecture A3-…). Abbreviations: SM = this
document, DB = device-bridge.md, AP = assistant-platform.md, AA = assistant-agents.md, IDX = index.md.

| Finding | Where | Mechanism |
|---|---|---|
| S3-H1 endpoint keys not fenced | SM §1, §3, §11 (I4, I11); AP §5.7, §10.3, §10.4, §11; ADR-0005; AA §4.2 | `issue_key` issues reserved kind `endpoint` with an allow-list of one or two exact route prefixes; `authenticate_request` refuses it elsewhere, like the device fence; new MCP clients must use an agent account's endpoint key, a human key is refused |
| S3-H2 device requests not bound to the owner | SM §2 example 4, §11 (I2, I4); DB §5.3, §8 step 2 | a delegated request is served only when `on_behalf_of` is the device owner or a D-1 parent confirmed on that device; superseded by owner decision D-1 (Appendix D) |
| S3-H3 I6 promises phone identity the I6 brain cannot apply | SM §1, §2, §11 (I6, I11); DB §11.1, §14; AP §10.4, §13; ADR-0010; IDX §4 | D-28: in I6 the phone is a house-level client of the existing pipeline (stated risk); handle issued in I6, used from I11 / H4; D-18 from the switch; new I6 exit; superseded by owner decision D-28 (Appendix D) |
| S3-M1 approval binding for MCP callers | SM §6, §3; AP §5.5, §5.7; ADR-0011 | `ai_approvals.caller_key_id` (exactly one of `run_id`/`caller_key_id`); hash and consumption use it; executed on the deciding instance; client polls `assistant_approval_status` |
| S3-M2 device results not bound to run or person | SM §2 example 4, §11 (I2); DB §5.2, §8 step 6; AP §5.8 | GET answered only to the same `(actor, on_behalf_of)` (404 otherwise); reply key keyed `(conversation_id, on_behalf_of, request_id)`; other runs get `not_found` |
| S3-M3 bridge channel transport | SM §1, §11 (I3c); AP §4.3, §4.6, §13 red-team 12; ADR-0008 | attach/exec stream or per-run Unix socket; bridge listens on no network interface; core never joins an agent network; proxy is the only peer |
| S3-M4 I3a broker on today's catalog | SM §3, §5, §11 (I3a); AP §5.1, §13; ADR-0011; AA §4.5 | catalog `Tool` classes run as code with a permission mapping table reviewed in I3a; unmapped tool not offered; write tools forced to `dry_run: true` until I3b |
| S3-M5 rollback limit incomplete | DB §5.7; ADR-0002; ADR-0005; IDX §4, §5; SM §5, §11 (I1) | rollback revokes keys/sessions of disabled accounts and expired keys besides suspending device keys; "live" = not `dead`; NULL version = below every release; late join stated |
| S3-M6 voice ticket claims, handle, identities | SM §3, §11 (I6); AP §10.3, §10.4; ADR-0010 | claims from the presenting session (`device_id` tag) or kiosk key mapping; bodies never set them; handle bound to `key_id`, absolute 30 min, revoked with device/user/key; voice server one endpoint key with two scopes |
| S3-M7 connector descriptor fields | AP §5.9, §13; IDX §4 | only name, description and schema from the remote side; operator allow-list; `read` classification bound to a hash; per-tool permission; host rules |
| S3-M8 `agent`-scope secrets usable by all profile users | AP §6, §13; AA §3.1; SM §11 (I5) | usable only on behalf of the profile owner unless the owner opts in through the popup, which states it |
| S3-M9 legacy MCP class | SM §1, §3, §11 (I4); AP §5.7; ADR-0011; AA §6.2 | one definition (keys before I4 deployment, registered once); `expires_at` = planned H6 date, extension audited; plugin upgrade forced `dry_run` (D-29); superseded by owner decision D-29 (Appendix D) |
| S3-L1 impersonation test vs one trust zone | SM §11 (I3c); AP §13 red-team 9 | pass condition: a replacement bridge acts at most as its own run; nothing usable for another run is learned |
| S3-L2 act-as handle on any transport | SM §2; ADR-0004; AP §5.4, §11 | accepted only with the in-process ASGI scope marker; never logged |
| S3-L3 spend reservation output only | SM §3, §9; AP §4.3; ADR-0008 | reservation adds an input estimate (request size ÷ 3, or the token-count endpoint) |
| S3-L4 trust-base core tools | SM §3; AP §5.2; ADR-0011 | plugin upgrade and operations descriptors `destructive`, never offered to `none`, voice or gateway profiles |
| S3-L5 bridge events: authorship and size | SM §11 (I3c); AP §4.5, §13 red-team 12 | worker stamps conversation and session ids, caps sizes, never writes a human-role message from a bridge event |
| S3-L6 prefix conflicts order-dependent | SM §3, §11 (I4); AP §5.2; ADR-0011 | `lyndrix` and `assistant` reserved; on a conflict both publishers refused and an alert raised |
| S3-L7 grant to a `plugin:` actor | DB §7.2 | for a `plugin:` actor the grant screen states "this plugin decides who sees the value"; for an `agent:` actor "only for requests you make yourself" |
| S3-L8 schedules check rights, not profile access | AP §8.3, §13; SM §2, §11 (I11) | each fire re-checks that the owner may still use the profile |
| S3-L9 long-poll and version-gate details | DB §5.2, §5.7; SM §9 | concurrent long-polls capped per principal (setting); NULL `core_version` below every release |
| S3-L10 voice `read` cap vs "approval pending" | SM §2, §11 (I6, I11); AP §5.4, §5.6, §10.4; DB §11.1; ADR-0010 | a voice write call creates no approval; the answer says "open the app"; superseded by owner decision D-28 (Appendix D) |
| A3-M1 B depends on A1, A1 gated by G0 | DB §5.7, §14; IDX §4; AP §11, §13; ADR-0001; ADR-0005; AA §4.2, §8 | A1 is a core release of its own, released when merged; I3a entry gate requires A1 released; G0 gates only the plugin, app and enrollment |
| A3-M2 single-use handle vs double authentication | SM §2, §11 (I3a); ADR-0004; AP §5.4, §11 | single use = one HTTP request, identity cached on `request.state`; `method = "act_as"`; one handle per request |
| A3-M3 two formats of `subject` | SM §2, examples; ADR-0004; ADR-0005; AA §3.1, §4.1; AP §4.2, §11 | `on_behalf_of` is a bare username; prefixed notation only in audit rows and grant actor ids; agent username `agent-<profile-id>`; human username rules at the B migration |
| A3-M4 I4 rules applied to I3a | AP §5.1, §5.2, §5.3; ADR-0011; IDX §4 | per-increment tool source; seven tools not one route listed; `permission` a non-empty list checked in full from I4 |
| A3-M5 run binding absent before I3c | SM §2 (residual), §11 (I3a); AP §4.6, §13 | HMAC challenge and per-turn session binding pulled into I3a; residual for a concurrently active session until I3c stated |
| A3-M6 I6 exit depends on the I11 brain | IDX §4; DB §14; AP §13; ADR-0010 | same as S3-H3 (D-28); I2 added to the I6 and I7 entry gates; superseded by owner decision D-28 (Appendix D) |
| A3-m1 bus noise list dead code | DB §5.4, §5.7; IDX §4; ADR-0001; SM §4 | noise list wired into `emit` in A1 with prefix matching, checked before the sensitive branch |
| A3-m2 native layer cannot read the capability index | DB §5.2, §5.5 | the heartbeat response carries the capability index |
| A3-m3 service-account schema unspecified | AP §11; ADR-0005; AA §4.1; IDX §4 | `users.kind`, `users.owner`, `users.owning_plugin` in release B |
| A3-m4 MCP device tools lose the reply key | AP §5.7, §5.8; ADR-0011; SM §2 example 4, §11 (I4) | device tools not offered to external MCP clients in v1 |
| A3-m5 existing MCP clients defined two ways | SM §1, §3; AP §5.7; ADR-0011; AA §6.2 | one definition; called with the caller's own credential through broker confinement and audit |
| A3-m6 disabled accounts and version gate incomplete | DB §5.7; ADR-0002; IDX §4; SM §5, §11 (I1) | disabled account refused at `verify()`, HTTP Basic, LDAP/OIDC and UI storage session; "live" = not `dead` |
| A3-m7 D-12 timing for voice instances | DB §16; AP §15; AA §9; IDX §7 | voice instances before I6; runtime, proxy and backups before I3c rollout; superseded by owner decision D-24 (Appendix D) |
| A3-m8 G0 and I1/I2b gates differ | IDX §4; DB §14 | G0 lists G0-6, G0-7, G0-8; I1 gate G0-1, G0-3, G0-8, G0-9 passed and G0-10 decided; I2b gate I2, G0-6 |
| A3-m9 repos and dependency of I9/I11 | IDX §4; AP §13 | I9 repos include the app; I11 depends on I9 |
| A3-m10 AP header points to the wrong appendix | AP banner, §12 | links to Appendix B (review 2) and Appendix C (review 3) |
| A3-m11 own tools named inconsistently | AP §5.2; AA §3.1, §3.4; SM §2 example 4 | global names `assistant_secret_request`, `assistant_secret_status`, `assistant_approval_status` |
| A3-m12 kiosk binding to a tablet `client_id` | AP §10.4; ADR-0010 | kiosk identity = endpoint key mapped to one `client_id`; mapping owned by the assistant plugin |
| A3-m13 what B carries; does I4 touch the core | IDX §4; AP §11, §13; ADR-0011 | B ships the tool surface unused until I4; the core-owned tools are decided in I3a and their routes ship in B, so I4 needs no further core release; device tools on the first core with A2 and that surface |
| A3-m14 "each tool calls one REST route" | ADR-0011 | sentence removed from the context |
| A3-m15 visibility function named as if it existed | DB §5.6, §5.7; ADR-0001; IDX §4 | predicate incl. mute and recipient enumeration extracted in A1 (precedent: the toast broadcast's resolver) |
| A3-m16 key type of the device user column | DB §5.1, §12 | `devices.username VARCHAR(50)`, matching the users table |
| A3-m17 I3a migration has no rollback | IDX §5; AA §4.5 | re-enable the bot account and re-issue its key; the previous plugin version restores the key variable |
| A3-m18 PIN replaced without an owner decision | SM §3; AP §5.4, §15; IDX §7 | D-31: approvals bound to the arguments in v1; PIN elevation later |
| A3-m19 dispatch not placed | DB §2, §11.1; AP §10.4 | dispatch stays inside the external voice pipeline, unchanged |

## Appendix D. Owner decision map

Every owner decision of the first decision round → its status → where revision 3 applies it. The wording of each
decision is in [index.md §7](index.md#7-decisions-for-the-owner), which is authoritative; the part documents'
decision tables agree with it. Abbreviations: SM = this document, DB = device-bridge.md, AP = assistant-platform.md,
AA = assistant-agents.md, IDX = index.md. Numbers are stable and never reused.

| Decision | Status | Applied in |
|---|---|---|
| D-1 visibility of sensor values; guardians and delegations | decided | SM §1 (6), §1.1 (5), §2 (device-owner predicate), §3, §7, §11 (I2); DB §7.2, §7.5, §8; ADR-0001 |
| D-2 push outside the private network | decided | DB §9; ADR-0003; IDX §5 |
| D-2b Matrix as a push path to the phone | open (default: no) | DB §9, §16; ADR-0003; IDX §6 |
| D-3 required grants with hard enforcement | decided | SM §1.1 (2), §3, §5, §6, §11 (I2); DB §5.2, §7.4; ADR-0001 |
| D-4 periodic reports | decided | SM §1.1 (1), §3, §4, §5, §6, §8, §9, §11 (I2c); DB §7.2, §8 (P1–P10); IDX §4 (I2c) |
| D-5 `auto` for every capability | decided | SM §1.1 (1), §10; DB §7.1, §7.2 |
| D-6 keystore confirmation on the phone (presence key) | decided | SM §3, §4, §5, §6, §11 (I2, I6b); DB §5.3, §10; ADR-0002, ADR-0014; AP §5.6 |
| D-7 the external agent moves into the plugin | decided | AA §5, §6; ADR-0009; IDX §1.1 |
| D-7b option of ADR-0009 | open (default: staged rebuild, fallback for the operator profile) | AA §5.5, §6; ADR-0009; IDX §4 |
| D-8 move credentials without rotation | decided | SM §1.1 (3), §3, §6, §10; AP §6.4; AA §3, §6; ADR-0006 |
| D-9 tokens per profile, two bot applications | decided | AP §6.1, §10.2; AA §6 |
| D-10 HTTP Basic off | decided | SM §3; AP §5.6; IDX §4 (I5) |
| D-11 model access as a shareable secret | decided | SM §9; AP §6.3; ADR-0006 |
| D-12 who runs the operated services | decided | SM §8; IDX §5; AP §4.3, §9.2; DB §9 |
| D-13 location to the model provider | decided | SM §4; DB §8; AP §9.3 |
| D-14 storage of transcripts, memory and skills | open (see ADR-0012) | ADR-0012; AP §4.5, §7; IDX §3 |
| D-15 reference phone, owner tests | decided | IDX §4 (G0), §5; DB §14 |
| D-16 read access for the inventory | decided | AA §5.4; IDX §4 (H0) |
| D-17 admin access to conversation content | decided | SM §1 (6), §3, §5, §7, §11 (I9); AP §7 |
| D-18 device accounts for shared devices; agent-to-agent; identity editor | decided | SM §1 (11), §2, §3, §11 (I10, B); DB §6; AP §9.1, §10.7, §10.8; AA §4; ADR-0004, ADR-0005 |
| D-19 voice over the lock screen | decided | SM §1.1 (8), §3, §5, §11 (I7); DB §11.3; AP §10.5 |
| D-20 code environments | decided | AP §4.3, §8.4; ADR-0008; IDX §4 (I10b), §6 |
| D-21 connector catalog and per-profile MCP servers | decided | SM §1 (9), §1.1 (6), §3, §10, §11 (I4b); AP §5.9; ADR-0011 |
| D-22 WhatsApp dropped | decided | AP §10; AA §5; IDX §4 (I11) |
| D-23 supported model family first, `ModelProvider` | decided | AP §4.8; ADR-0008; IDX §6 |
| D-24 on-device speech, voice selector, speech connector | decided | SM §1 (10), §3, §4, §9; DB §11.1; AP §10.6; ADR-0013 |
| D-25 run the inventory now | decided (done) | AA §5.4; IDX §4 (H0) |
| D-26 shares | decided | SM §1.1 (7), §2, §3, §6, §8, §11 (I5, I8); AP §6.1, §6.2; AA §3.3; ADR-0006 |
| D-27 approvals only in Lyndrix; approvers; owner routing | decided | SM §2, §3, §11 (I3b, I4); AP §5.6, §11; ADR-0011 |
| D-28 phone voice as the signed-in user | decided | SM §1, §2, §3, §8, §11 (I6); DB §11.1; AP §10.5; ADR-0013, ADR-0010 |
| D-29 nothing changes for existing clients until the PoC | decided | SM §1 (2), §1.1 (4), §3, §11 (I4); AP §5.7; AA §6; ADR-0009, ADR-0011 |
| D-30 notification content in pushes | decided | SM §4; DB §9 |
| D-31 approvals in v1, PIN prepared | decided | SM §3; DB §5.3; AP §5.6; ADR-0014 |
| D-32 scope of the proof of concept | open (default: I1, I9, I6, I6b, I4b) | IDX §4 (PoC); AP §13; DB §14 |
| D-33 locked phone capped at `read` | open (default: yes) | SM §1.1 (8), §2, §5, §11 (I7); DB §11.3; AP §10.5 |
| D-34 agent connector proposals | open (default: merged by a human, activated by an admin) | SM §1 (9), §3, §11 (I4b); AP §5.9 |
| D-35 profile-scoped skills edited by the profile's agent | open (default: yes) | SM §3, §4, §11 (I11); AP §9.4 |
| D-36 what is not moved | open (default: retire) | AA §6 |
