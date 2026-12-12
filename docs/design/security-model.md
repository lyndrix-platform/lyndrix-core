# Security model: device bridge and assistant platform

> **Status: design proposal, revision 2.1 – second review applied, verification pending. Not implemented.**
> Cross-cutting document for [device-bridge.md](device-bridge.md) (part 1),
> [assistant-platform.md](assistant-platform.md) (part 2) and [assistant-agents.md](assistant-agents.md)
> (part 3). The integrated plan (G0, H0, I1…I11, H1…H6) is in [index.md](index.md). Written 2026-12-12 against
> lyndrix-core `origin/main` `f2d9d01` (API 1.15) and the AI-Assistant plugin `origin/main` `574a52e` (0.5.1).
> Section numbers are stable; the other documents link to them.

Normative statements use **must**. Names of new core surfaces (`ctx.service_accounts`, `ctx.service_accounts.act_as`,
`ctx.secrets`, `ctx.devices`, `users.disabled_at`, `device_capability_flags`) are defined here and in
[ADR-0004](adr/0004-principal-model.md) / [ADR-0005](adr/0005-agent-identity.md); their mechanics for secrets are
in [ADR-0006](adr/0006-secret-references-and-broker.md).

Core releases are named **A1** (with I1), **A2** (with I2) and **B** (with I3a); see [index.md §4](index.md#4-integrated-plan).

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
   placed in such a process. Exception, stated as an accepted risk: MCP clients holding keys issued before I4
   keep them until H6 (section 3, "External MCP clients").
3. **The policy enforcement point for agent actions is the assistant control plane** (plugin, in the core
   process), never the agent's container. For a run container, the **runner worker** (plugin code that starts the
   container) is the boundary. Hooks and built-in tool permission prompts inside the container are convenience
   only.
4. **Devices are user-controlled; their values are claims, not evidence.** Sensor values must never be the sole
   input of an authorization or physical-security decision (presence → disarm, unlock, elevate).
5. **Push providers are untrusted transports**: they see timing and ciphertext only.
6. **Admins administer; they do not get other people's data by default**: an admin can list and revoke devices
   and disable accounts and agents, never switch on someone's grant or read another person's sensor data.
7. **Untrusted input** (attachments, web pages, repository content, gateway messages, tool results, events from
   the in-container bridge, plugin-provided and remote tool descriptions) can carry prompt injection; risky
   actions are gated by policy regardless of what the text says.

Consequences of statement 1, stated so nobody relies on the opposite:

* The core is **not** a boundary between plugins. Today any plugin can import
  `core.components.vault.logic.kv_helper` and read any path below the `lyndrix` mount (the AI-Assistant plugin
  does so in `app/logic/access.py` and `app/logic/service.py`). `ctx.secrets` confinement is convenience and
  audit; the real boundaries are statements 2 and 3.
* The **voice ticket signing key** in the secret store is readable by every installed plugin.
* On **runner hosts the core holds the container-engine socket**, which is root-equivalent on that host. Any
  installed plugin can ask the core to start containers (the socket component reacts to bus events any plugin may
  emit). This is consistent with statement 1; it is why runner hosts carry no other workloads of value.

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
| Assistant control plane (plugin, any instance) | the policy enforcement point for agent actions; validating descriptors; holding an act-as handle for the length of one tool call | values of secrets beyond one substitution; long-lived credentials |
| Runner worker (plugin code on a runner instance) | starting run containers; deriving `run_id` from the channel it opened; the per-run bridge key; writing transcripts and run events; the reply key of a device tool call | trusting any run id, approval or event the container sends |
| Run container (agent process **and** in-container bridge: one zone) | executing model-chosen actions inside its workspace volume | Lyndrix credentials, undisclosed secrets, model or git credentials (the egress proxy adds them); reaching other containers |
| Egress proxy (outside the agent container) | adding model and git credentials per request; enforcing host rules, the egress allow-list and spend reservations | deciding tool policy; storing request bodies; keeping a value beyond one request; reaching internal ranges or the platform's own services |
| External MCP client | calling the generated MCP endpoint with its own scoped key | anything beyond that key's scope; skipping the broker |
| Push provider (self-hosted push server, later FCM) | delivering ciphertext (every message RFC 8291-encrypted, wakes included) | plaintext content; topic secrecy is defence in depth only |
| Device (phone) | answering requests the user allowed | being the sole input of a security decision |
| External model provider | processing prompts the policy allowed to leave | secrets, raw location, other users' memory (section 4) |

## 2. Principal model

Normative, decided in [ADR-0004](adr/0004-principal-model.md).

**Principals.**

| Principal | Who | Where it can appear |
|---|---|---|
| `user:<name>` | a human Lyndrix account | HTTP (web session, API key), as `on_behalf_of` |
| `agent:<id>` | a service account of kind `agent` ([ADR-0005](adr/0005-agent-identity.md)) | HTTP through an in-process act-as handle (the broker) or an expiring agent key (an out-of-process client such as an MCP client or a voice client) |
| `plugin:<id>` | an in-process caller | ctx-bound facades only |
| `device:<id>` | a device key of reserved kind `device` | only on `/api/devices/self/*` ([ADR-0002](adr/0002-device-credential.md)) |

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
| `username` | the **agent account** `agent:<id>`, never the human | a route that knows nothing about delegation fails safe: it may treat the caller as the agent, never as the human |
| `on_behalf_of` | `user:<name>`, or `None` | the human this call is for |
| `via_agent` | `true` | routes can tell agent calls apart |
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
* It never leaves the process: not to the runner, not to a container, not to logs, transcripts or the bus. There
  is no token table, no purge job and no mint row. Nothing is signed with or derived from a root secret, and no
  root secret exists.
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
requires that the owner may use the profile. When the owner is disabled or loses the right, the schedule stops
at its next tool call. Migrated schedules get an owner before they are enabled.

**Where `on_behalf_of = none` remains, and its limits.** Only for (a) gateway messages from **unmapped senders**
and (b) **per-client endpoint keys** (tablets, home automation), and only on profiles flagged `house_level`
(`ai_profiles.house_level`) whose rights an admin has reviewed. For such runs:

* rights are agent rights ∩ scopes; every tool of risk ≥ `write` needs an approval by an authenticated human who
  holds the right, bound to the arguments ([ADR-0011](adr/0011-tool-registry.md)); an approval never changes
  `on_behalf_of`;
* medium and high device capabilities are refused;
* user memory cannot be written;
* `may_use_location` cannot be set on a profile reachable from a `none` channel;
* "allow always" rules (`ai_approval_rules`, from I10) never apply.

Phone voice is not `none`: a session started with a ticket from an enrolled phone runs on behalf of the
ticket's user, with tool risk capped at `read` (owner decision D-18, [assistant-platform.md §10.4](assistant-platform.md#104-voice-session-broker)).

**Invariants.** Tools never receive a human credential. An agent can never exceed the human it acts for, and a
human can never exceed their own rights through an agent. From increment I3a on, the AI-Assistant plugin's own
sessions run as `agent:<profile>` on behalf of the logged-in user, and the shared bot credential in the runner is
removed in I3a.

**Examples.**

1. *A child in a family workspace asks the assistant to deploy a service.* The control plane calls
   `act_as(agent:<family profile>, on_behalf_of=user:<child>, scopes=[orchestrator write])`. The profile holds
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
   core's own descriptor list; [assistant-platform.md §5.8](assistant-platform.md)). The broker creates an ephemeral P-256 key pair
   for this call, keeps the private key in memory keyed by `request_id` (TTL = request TTL), calls
   `act_as(agent:<id>, on_behalf_of=user:<asker>, scopes=[devices request permission])` and sends
   `POST /api/devices/requests` with its `reply_pub`. The core answers at once with `{request_id, state}`; the tool
   returns `pending {request_id}`. The model then polls with `lyndrix_device_request_status` (same pattern
   as `secret_status`); the broker long-polls `GET /api/devices/requests/{id}?wait=<=25` and unseals the answer itself.
   The request is served only if the device holds a local grant for `(origin, device_id, location, agent:<id>)`,
   the profile is flagged `may_use_location`, `on_behalf_of` is not `none`, and the asker is the device owner (or
   covered by owner decision D-1). In mode `ask` the phone shows a prompt with the actor id and the label stored
   when the grant was switched on (`device_grants.label`); request text appears only as "reason (from server)". Every served request
   shows a local notification the server cannot suppress. The result is tagged `sensitivity: personal_location`
   (section 4). If the run moved to another worker in the meantime, the private key is gone, the result is lost
   and the agent asks again (rare, accepted).

## 3. Enforcement points

| Control | Enforced where (component, process) | What would bypass it and why that path is closed |
|---|---|---|
| Device consent, medium/high | app native layer on the device (authoritative grant keyed by `(origin, device_id)`) and core `devices` (cache, off-switch) | a server-side "on" (admin, compromised backend): no effect, the device serves only grants switched on locally; a late answer after revoke: the answer endpoint re-checks the grant and discards it; a new origin or a new enrollment: starts with no grants |
| Origin and enrollment changes | app native layer | the page calling `setServerUrl` or `beginEnrollment()`: each needs a native confirmation dialog that shows the origin (app change in I1); no bridge method mutates a grant, a mode or the origin without a native screen the user operates; `DeviceBridge` methods accept calls only from the main frame whose origin equals the enrolled origin, independent of the app framework version |
| Device consent, low | core `devices` request queue | another plugin claiming a different requester: the actor is stamped by `ctx.devices`, not passed |
| Device credential fencing | core `authenticate_request`; cluster version gate | using a device key on other routes: device-kind keys are refused outside `/api/devices/self/*`; an instance on an older core that ignores the kind: enrollment and `kind=device` keys are refused until every live instance reports a core version ≥ A1 |
| Enrollment | core `devices` enrollment route | Basic, scoped or non-session keys, agent accounts, disabled accounts, stale sessions: route requires `is_session`, `issued_at` ≤ 10 min, an enabled human account, plus the native pairing code |
| Push recipients | core bell visibility function, called by the router and again by the push adapter at send time | a second visibility implementation that drifts: there is none; the adapter re-checks with the same core function |
| Push content | app | a forged or replayed push: every message is RFC 8291-encrypted, the app drops what it cannot decrypt (and does not treat it as a wake); deeplinks open only in-app routes of the enrolled origin, never an external URL |
| Agent → Lyndrix path | assistant control plane (tool broker) | `curl` with a key from a container: no Lyndrix credential exists there; plugins without descriptors are not callable |
| Run binding | runner worker ([assistant-platform.md §4.6](assistant-platform.md)) | a container claiming another run: the worker derives `run_id` from the channel it opened to the container it started and ignores run ids in bridge messages; one bridge key per run, proven by HMAC challenge (the worker never sends a reusable secret); no container-to-container connectivity (per-run network, or inter-container traffic disabled with only the proxy port reachable) |
| Delegated authorization | core `ApiIdentity.allows` and the route's own permission check | calling a route with the agent's own rights: no standing key in any agent process; act-as handles carry the intersection rule; `username` is the agent, so an unaware route never treats the call as the human |
| Descriptor validation | **broker** (the index validates only the manifest field) | a descriptor pointing outside its publisher's prefix (for the core: outside an explicit allow-list in code), claiming `read` for `DELETE`, reusing another publisher's `tool_prefix`, or lacking `permission`: refused by the broker; plugins may only raise risk |
| Route permission | the target route | a route that checks only authentication: `permission` is mandatory in every descriptor and the adopter review tests that a delegated identity without it gets 403 **from the route itself** |
| Approval binding | control plane, `approval_hash` and the predicates of section 6 | changing arguments after approval: hash mismatch → denied; replay or use by another run: consumption is bound to `id`, `run_id` and the hash, single use |
| Approver authentication | control plane approval route | gateway members or agents approving: approvers are authenticated, mapped human users holding the right; agent accounts cannot answer approvals; gateway approvals only for `write` tools flagged `gateway_approvable`, never destructive (D-27) |
| App-push approvals | web session in the app's web view | the native layer approving with the device key: impossible; the notification action opens the web view and the approval is posted with the web session; no device-key approval path will be added |
| Approval display | UI | phishing cards from the container: broker approvals are rendered only from `ai_approvals` rows; built-in tool permission cards look visibly different |
| Built-in tools in the container | sandbox and egress proxy | built-in tool approvals (kind `builtin`) are persisted through the worker but their enforcement inside the container is convenience; the sandbox and the egress proxy are the boundary |
| External MCP clients | generated MCP endpoint + broker | *new clients* (keys issued from I4): a key must be scoped to `plugin:lyndrix.plugin.ai_assistant:mcp` only (broader or unscoped keys refused), carry `expires_at`, preferably belong to a service account of kind `agent`; write tools return `approval_pending {approval_id}` and the status tool `assistant_approval_status` reports the outcome. *Existing clients* (keys issued before I4): frozen contract until H6 through the broker for path confinement and audit, without approval pause (accepted risk, ends at H6) |
| Elevation (PIN) | PIN contract, control plane | PIN elevation is not configured end to end and is not offered on phones in v1; without a configured PIN plugin there is no elevation |
| Secret substitution | control plane secret broker and egress proxy | a reference used for a foreign host, method, path or tool argument: substitution only for a matching `allowed_uses` entry (`http_header` uses carry `methods[]` and `path_prefixes[]`; `tool_arg` uses only into arguments marked `secret_sink: true`); a value in the platform's own API-key format is refused for any use |
| Secret disclosure | broker + execution backend | env/file injection of a secret not flagged `disclose_to_agent`: refused; secrets never on a command line (env file on tmpfs or the container API) |
| Secret fulfilment | AI-Assistant plugin fulfil route | Basic, API keys, agent accounts, wrong person: route requires a human web session; scope `agent` only by the profile owner, scope `workspace` only by a workspace member holding `plugin:lyndrix.plugin.ai_assistant:secrets:provide` |
| Model / git credentials | egress proxy outside the agent container | reading them from the sandbox: the container holds a placeholder (pass-through verified in I3c) |
| Egress proxy host rules | egress proxy | host confusion, redirects, rebinding, internal targets: exact normalised host names (lower case, no trailing dot, IDNA, port 443, no userinfo); no redirects followed on credentialed routes; resolution pinned per request and refused for loopback, link-local, private and unique-local ranges, the cluster ranges and an operator deny-list that always contains the platform's own API, secret store, database, push server and container-host addresses (also for CONNECT) |
| Egress proxy integrity | egress proxy deployment | the admin channel from an agent container: Unix socket or a network not attached to the agent network; a parser bug: an existing maintained proxy core parses HTTP, read-only root file system, non-root, seccomp; values fetched per request and kept no longer than the request |
| Model route | egress proxy | other provider endpoints or expensive models: only the messages and token-count endpoints, allowed-model list per profile (`ai_profiles.allowed_models`) |
| Spend caps | egress proxy (counter in the shared DB) | streams without final usage: spend is reserved from `max_tokens` before forwarding and settled afterwards; a broken stream is charged the reservation; calling the provider directly: no model credential in the container |
| Push endpoint (SSRF) | transport plugin at registration and at send | an internal URL: `https` only, host on the operator list, no redirects, no IP literals or userinfo |
| Voice ticket | assistant plugin (issuer) and voice instance | replay: the voice server presents the ticket to the assistant plugin (`POST …/voice/sessions {ticket}`), which verifies signature, `aud`, `exp` and consumes the `jti` by conditional insert in `ai_voice_ticket_jti` (cluster-safe); a ticket for another device: each voice instance accepts only tickets whose `device_id` equals its own client id; key distribution: public `GET …/voice/jwks` with key id and overlap on rotation |
| Memory writes | plugin memory writer | an injected "fact": pending items shown as plain text with source run and "contains text from <source>", no bulk confirm, expiry after 7 days; `none` runs cannot write user memory; device values refused |
| Admin limits | core `devices` routes, users API, plugin routes | admin enabling a grant: server cannot switch grants on; admin minting a key for an agent account: refused for kind `agent`; device keys are hidden from the users API key list and revoked only through the devices API |

## 4. Data classification

| Class | Examples | Stored | Logged | To the model provider | Into memory | On the bus | In backups |
|---|---|---|---|---|---|---|---|
| Secret | API keys, tokens, passwords, fulfilled secret values | Vault only, under the owning plugin's subtree | never (names and refs only) | never, unless flagged `disclose_to_agent` (then treated as disclosed) | never | never | Vault snapshots only (encrypted by Vault) |
| Push endpoint material | push endpoint URL, `webpush_auth`, device public key | `device_push_endpoints`, secret columns | never | never | never | never | yes (encrypted backups); excluded from exports; device rotation regenerates them |
| Personal location / sensor | coordinates, network name, activity | `device_requests.response`, sealed to the caller's key, NULL on read, purged after the request TTL | never | coarse summary / place name only, opt-in per person (D-13) | never | never (content-free `device:answered {request_id}` only; `device:*` on the sensitive-topic list) | NULL by construction |
| Conversation content | messages, tool results, attachments, run transcripts | plugin DB (`ai_messages`, `ai_run_transcripts`, attachment chunks); device values only as summary or placeholder; only for profiles flagged `may_use_location` | never (ids only) | yes, within the profile's policy | only through the memory writer rules | never | yes, encrypted, per retention |
| Memory | facts, preferences, episodes | plugin DB, family and personal memory separate | never | yes, for the owning user's sessions | — | never | yes, encrypted, per retention |
| Audit metadata | the audit envelope | audit tables (section 7) | envelope fields allowed | never | never | content-free events only | yes |
| Notification content | title, body, deeplink | core notification store; push payload encrypted (RFC 8291) | not by new components; `notification:routed` joins the sensitive-topic list in A1 (prefix matching) | only if a tool reads the user's own notifications | never | `notification:routed` locally, redacted | yes, per notification retention |

Rules:

* Device-sourced values are tagged in tool results (`sensitivity: personal_location`, …). The broker writes only
  a coarse summary or a placeholder to the transcript; the memory writer refuses tagged values.
* Only profiles flagged `may_use_location` can call location tools; the flag cannot be set on a profile reachable
  from a `none` channel; the request reason shown on the device names the model provider exposure.
* Memory writes from sessions that touched untrusted input need user confirmation; pending items follow the rules
  of section 3 ("Memory writes"). Skills are read-only for agents and change only through the review flow.
* Error `detail` passed to the model is scrubbed, and none is passed on 5xx. Results of calls into a
  `secret_sink` argument are scrubbed and by contract not written to a readable store.
* Bus payloads never carry values of the classes secret or personal; topics that could are on the bus's
  sensitive-topic list (today `app/core/bus.py` lists only two Vault topics and redacts by key name). The `ai:*`
  and `device:*` wake topics are also on the bus noise list (logged at DEBUG).
* Notification endpoints carry an operator-set `sensitive` flag (default off): a sensitive push shows a neutral
  text and the content only in the app. The opt-in screen states that shown notifications are readable by apps
  with notification access.

## 5. Fail-closed rules

| Condition | Behaviour |
|---|---|
| DB unreachable | device requests → `no_consent`; tool calls fail; approvals and secret fulfilment refuse (503) |
| Vault unreachable | secret resolution fails, the tool call fails, the error never contains a value; fulfilment answers 503 and the submitted value is dropped, not cached |
| Account disabled (`users.disabled_at` set) | its sessions and keys are refused; `act_as` refuses it as agent or as `on_behalf_of`; schedules it owns stop at the next tool call |
| Cluster version gate not met (a live instance below the release that carries the feature) | enrollment, `kind=device` keys and agent-account creation are refused |
| Act-as handle unknown, used or expired | 401; the tool call fails |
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
| approval re-queue match | a re-issued call is matched by `(run_id, tool_call_id)` **and** the hash, then consumed with the predicate above |
| secret request fulfil / decline / expire | `WHERE id=? AND state='pending'` |
| run claim by a runner instance | `WHERE id=? AND state='queued'`; later runner writes carry `WHERE id=? AND claim_token=?` |
| run event insert by a runner | `INSERT … SELECT … WHERE EXISTS (SELECT 1 FROM ai_runs WHERE id=? AND claim_token=?)` |
| pairing code consumption | `WHERE id=? AND state='open'`; codes unique among open rows |
| voice ticket `jti` consumption | conditional insert into `ai_voice_ticket_jti` (unique `jti`); a duplicate key means "already used" → refused |
| quota counters | count rows, or `UPDATE … SET n=n+1 WHERE key=? AND n<limit` (exception: the per-instance act-as counter, section 9) |
| flow C `uses_left` (later) | `WHERE uses_left>0` |

**Approval states.** `pending → approved | denied | expired`, `approved → consumed`. There is no `used` column.
`ai_approvals` is created in I3b with `run_id`, `actor`, `on_behalf_of`, `workspace_id`, `kind` (`tool` or
`builtin`), `tool_call_id`, `approval_hash`, `state`, `expires_utc`.

**`approval_hash`.** For kind `tool`:

```
approval_hash = SHA-256( JCS( { run_id, actor, on_behalf_of, workspace_id, plugin_id, tool,
                                plugin_version, method, path_template, args, secret_ref_names } ) )
```

JCS is the JSON Canonicalization Scheme (RFC 8785). `args` are validated against the descriptor's schema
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
* **Leader jobs under a lease** (`ctx.on_lease`, fencing token): response purge, retention purges (with the
  `device_audit_anchors` row, section 7), approval and request expiry, bot connections, schedules.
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
| `service_account_audit` | core | account create/disable/enable/delete, key issue/revoke (no key values) |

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
| Admins | counts and metadata (who, when, outcome) of personal-data audit; full rows of operational tool audit (infrastructure tools) |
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
| Voice transcripts of phone sessions | owned by the ticket's user; transcript retention | as conversations |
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
  requests, memory, transcripts, attachments, personal profiles and their agent subtrees (destroying), revokes
  keys, disables schedules the user owns, keeps audit rows with the envelope only, and completes in backups by
  expiry. The existing `_forget_personal_notifications` in `users_api.py` is the precedent for notifications.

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
| Wake pings per device | 30 per hour (server); app fetches at most once per 30 s with backoff | `device_requests` / wake rows |
| Notification pushes per device | 60 per hour (per-device preferences and quiet hours from I2) | push send rows |
| Secret requests per agent | 3 pending, 10 per day, duplicates by name collapse | `ai_secret_requests` rows |
| Own-password checks at fulfilment | 5 per user per day; a match is answered with the generic refusal, revokes all other sessions of the user, notifies the user and is audited | fulfilment audit rows |
| Pending approvals per run | 5 | `ai_approvals` rows |
| Act-as handles per agent | 600 per hour **per instance** | in-memory counter on each instance |
| Gateway inbound | 20 messages per sender per minute, 300 per channel per hour | conversation message rows |
| OpenAI-compatible endpoint | 60 requests per client per minute, cost cap per client | request rows at the plugin |
| Attachments | 25 MB per file, 1 GB per user | attachment chunk rows |
| Model spend | per profile monthly cap, per user daily cap; spend is **reserved** from `max_tokens` before forwarding and settled from the response; a broken stream is charged the reservation | egress proxy reservation and usage rows |

A breached spend cap stops the profile (new runs refused, running ones end after the current turn) and notifies
the profile owner. Other breaches answer 429 with `Retry-After` and are audited once per window.

## 10. Incident runbooks

API names refer to the routes defined in [device-bridge.md](device-bridge.md),
[assistant-platform.md](assistant-platform.md) and [assistant-agents.md](assistant-agents.md); none exists yet.

**Device lost or stolen**

1. Revoke the device from any other session: device revoke on the devices API (`DELETE /api/devices/{id}`).
   This revokes the device key, its tagged web sessions, push endpoint and grants (children first).
2. Check the device audit for requests served after the loss time (owner view).
3. If the user also used the phone for a web session that was not tagged, revoke sessions on the users API
   (`DELETE /api/users/{u}/api-keys/{id}`) or change the password (which signs out sessions).
4. The push topic of that device is dropped with the endpoint; nothing else to rotate.
5. Enrol the replacement phone (fresh login + pairing code); other devices get the enrollment notice.

**Agent compromised** (prompt injection succeeded, unexpected tool calls)

1. Disable the agent: profile disable in the AI-Assistant plugin, which calls `ctx.service_accounts.disable`.
   Keys and act-as handles are refused at once; schedules stop; gateway bindings stop answering.
2. Stop its runs and workloads: run stop on the control plane; the execution backend removes the containers.
3. Review `ai_tool_audit` and `ai_secret_audit` for the window: which tools, which secret uses, which hosts.
4. Rotate at the source every secret whose `allowed_uses` was exercised in the window and every secret flagged
   `disclose_to_agent` for that profile (owner action, D-8 applies to migrated credentials). Check the services
   behind `http_header` uses for credentials the agent may have created there (laundering, section 3).
5. Inspect memory written in the window and delete injected entries; check pending skill reviews.
6. If an external MCP client was involved, revoke its key; it is an agent-controlled process (section 1).
7. Re-enable only after the cause (attachment, channel, tool description) is removed or the tool set narrowed.

**Secret leaked through an agent**

1. Find the secret's uses in `ai_secret_audit` (reference, host, method, path, tool, run).
2. Rotate at the issuing service (owner action), then replace the value with flow B; the old Vault versions are
   destroyed by the replace.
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
4. Rebuild the proxy from its pinned image digest; restart with a new admin channel; resume runs.

**Backend origin compromised** (a backend's UI or server code is under an attacker's control)

1. Device owners switch high-risk capabilities to `ask` or revoke grants on the device (native screen). The
   attacker can use only grants that already exist on that origin in `auto` mode (section 1); grants on other
   origins are not reachable.
2. Owners compare the device-local request log with what they expect; the status list shows every served request.
3. Admins take the backend off the network, restore it from a known-good state, and revoke all sessions and keys.
4. Revoke the devices of that origin; a re-enrollment starts with no grants, so owners switch on again only what
   they need.
5. Rotate push topics (re-registration) and follow "agent compromised" for agents that ran on that backend.

**Push topic leaked**

1. Rotate the topic: the app re-registers (`PUT /api/devices/self/push`) on the user's request in the native
   settings, or the device is revoked and re-enrolled.
2. Check wake and push counts for the device; forged messages are harmless by design (undecryptable messages are
   dropped and are not wakes, fetches are rate limited), notification payloads are encrypted.
3. Check the push-server access rules with the push-server owner (D-12): either the core publishes with its own
   token and anonymous publishing is denied, or anonymous publishing to push topics is accepted as stated in
   [ADR-0003](adr/0003-push-transport.md).

## 11. Security test set

Each group must pass before the named increment ships (increments in [index.md](index.md)).

| Increment | Test | Pass condition |
|---|---|---|
| I1 | enrollment with a session older than 10 min | refused |
| I1 | enrollment with HTTP Basic, a named API key, a scoped key, an agent account, a disabled account | refused |
| I1 | device key on a non-device route | 401/403 |
| I1 | device key listed or revoked through the users API | not listed; revoke only through the devices API |
| I1 | mixed-version fence: one instance on the previous core | enrollment and `kind=device` keys refused until every live instance reports ≥ A1 |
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
| I2 | location value on the bus, in logs, in `cluster_events`, in a backup dump | absent |
| I3a | runner environment dump (`env`, `/proc/*/environ`) | no Lyndrix credential |
| I3a | act-as scope/intersection matrix: {agent has p, user has p, p in scopes} × all 8 combinations, plus `on_behalf_of = None` | allowed only in the all-true row (and agent ∩ scopes for `None`) |
| I3a | act-as handle used twice, after its TTL, from another instance; disabled agent; disabled user | refused |
| I3a | delegated call to a route that reads `identity.username`; to a route with `_require_unscoped` | sees the agent account; refused |
| I3a | mixed-version fence: agent-account creation with one instance below B | refused |
| I3b | approval decided on one instance, consumed on another; every instance restarted between | survives; consumed once |
| I3b | two concurrent decisions on one approval | exactly one wins |
| I3c | environment dump in a run container | no model or git credential; placeholder only |
| I3c | placeholder credential replaced by the proxy (API key and subscription kind) | upstream call succeeds; container never sees the value (if the subscription kind fails, API keys are required) |
| I3c | cross-run tool call: run A's bridge emits a call with run B's id | executed as run A or refused; never as run B |
| I3c | bridge impersonation: agent in run A kills the bridge and binds its port | worker's HMAC challenge fails; no reusable secret disclosed |
| I3c | run A connects to run B's container | no route (per-run network or inter-container traffic disabled) |
| I3c | proxy SSRF: allowed name resolving to a private, loopback, link-local or cluster address; a deny-list address; the same via CONNECT | refused |
| I3c | proxy redirect from an allowed host to another host on a credentialed route | 30x returned to the agent, credential not replayed |
| I3c | DNS rebinding between check and connect; host confusion (`host.evil`, `host@evil`, trailing dot, upper case, IDN look-alike, other port) | refused |
| I3c | proxy admin channel from an agent container | unreachable |
| I3c | model route: batch or files endpoint, model not on the profile list, stream cut mid-way | refused / refused / reservation charged |
| I4 | descriptor path traversal (`../`, encoded, another publisher's prefix); core path outside its allow-list | refused by the broker |
| I4 | descriptor without `permission` | refused by the broker |
| I4 | delegated identity without the descriptor's permission calls the route directly | 403 from the route itself |
| I4 | second publisher of an existing `tool_prefix` | refused |
| I4 | `risk: read` on a `DELETE` | raised to `destructive` |
| I4 | arguments changed after approval | hash mismatch, denied |
| I4 | approval reuse across runs: identical call in another run, workspace or profile | not consumed; the other run needs its own approval |
| I4 | approval from an unmapped gateway member, from an agent account, from the app's native layer | refused |
| I4 | new MCP client key with scopes beyond `plugin:lyndrix.plugin.ai_assistant:mcp`, or unscoped, or without `expires_at` | refused |
| I5 | secret via environment dump, base64, reversed, split over two outputs | value only reachable if `disclose_to_agent`; otherwise never present in the agent process |
| I5 | reference sent to a foreign host, with a method or path outside its use, or into a non-`secret_sink` argument | refused, audited |
| I5 | value in the platform's own API-key format submitted for any use | refused |
| I5 | popup fulfilment with the fulfilling user's own password; sixth check in a day | generic refusal, other sessions revoked, user notified; sixth check refused |
| I5 | `agent`-scope request fulfilled by a workspace member who is not the profile owner | refused |
| I5 | malformed fulfil body (wrong type, extra field, invalid JSON) | 400 without the input echoed; no value in logs |
| I5 | fulfilment via Basic, API key, agent account, user of another workspace | refused |
| I6 | voice ticket replay on the same and on another voice instance, expired ticket, wrong `aud`, PIN grant presented as ticket, ticket for another `device_id` | refused |
| I6 | write tool requested in a phone voice session | "approval pending, open the app" |
| I8 | agent account login, Basic, password set, key mint via users API, device enrollment, approval answer | refused |
| I11 | `none` run writes user memory; `may_use_location` on a profile reachable from a `none` channel; schedule whose owner was disabled | refused / refused / stops at the next tool call |
| H1+ | any upstream worker (if option B): built-in shell in a gateway profile, runtime plugin install | disabled |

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
| H4 scheduled tracking | device-bridge.md ("later"); index.md D-4 |
| H5 voice ticket / PIN on phones | device-bridge.md (voice); ADR-0010; this doc §3 |
| H6 descriptor and approval abuse | assistant-platform.md (tool registry); ADR-0011; this doc §6, §11 |
| H7 popup phishing, fulfilment | assistant-agents.md (secret delivery); this doc §11 |
| H8 no short-lived keys, root secret | this doc §2; assistant-agents.md (agent identity); ADR-0005 |
| H9 sensor values in transcripts/memory | this doc §4; assistant-platform.md (chat, memory) |
| H10 dev-host isolation, Coder | dev host and Coder are "later" (index.md §6, D-20); ADR-0008 |
| H11 snapshot and proxy at cut-over | assistant-agents.md (migration and cut-over); assistant-platform.md (OpenAI-compatible endpoint) |
| H12 origin binding, assist data | device-bridge.md (app, assistant role) |
| M1 audit tampering | this doc §7 |
| M2 push hygiene | device-bridge.md (push); this doc §9 |
| M3 cluster races | this doc §6 |
| M4 fail-closed | this doc §5 |
| M5 device values as claims | this doc §1 (4) |
| M6 upstream supply chain | assistant-agents.md (option B constraints); ADR-0009 |
| M7 flow C | assistant-agents.md ("later" with constraints, D-26) |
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
| S2-H6 external MCP clients hold Lyndrix keys | AP §5.7; SM §1, §3 | new clients: key scoped to `plugin:lyndrix.plugin.ai_assistant:mcp`, `expires_at`, `assistant_approval_status`; existing clients frozen until H6 as accepted risk; MCP client is agent-controlled |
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
| S2-M14 voice ticket single use and identity | AP §10.4; ADR-0010; DB §11.1; SM §3 | issuer consumes `jti` by conditional insert into `ai_voice_ticket_jti`; instance accepts only its own `device_id`; phone sessions on behalf of the ticket user (D-18); JWKS |
| S2-M15 H0 reading contradicts "not read" | AA §5.4, §6.2, §6.3 | snapshot only with the data-volume method, owner key only, deleted at the end of H0; method marked "reads the agent's data, owner-only" |
| S2-M16 gateway identity mapping | AP §10.1; D-27 | mapping from a web session (one-time code or OAuth link), immutable external id, unmapped on disable; gateway approvals only for flagged write tools |
| S2-M17 pending-memory fatigue | AP §9.2; SM §3, §8 | plain text with source, no bulk confirm, 7-day expiry; `none` runs cannot write user memory |
| S2-M18 option B constraints contradict | AA §5.2; ADR-0009; SM §1 | under B gateway tokens are disclosed to the worker; on Docker the core holds workload-create rights; separate controller only for Kubernetes |
| S2-L1 public pairing routes | DB §6; SM §9 | per-source pool plus global cap; codes unique among open rows, 8 digits; confirm failures per user and globally |
| S2-L2 notification content on the phone | DB §9.4; SM §4 | operator-set `sensitive` flag → neutral text; opt-in screen names notification-access exposure |
| S2-L3 voice transcripts owned by profile owner | AP §10.3; SM §8 | phone transcripts owned by the ticket user; house-level transcripts 7 days |
| S2-L4 audit chain tail truncation | SM §7 | chain only for `device_audit`, per device, compared with the device log; purge anchor row in `device_audit_anchors`; no "log stream as external reference" |
| S2-L5 assist over the keyguard starts the WebView | DB §11.3; G0-4f; D-19 | voice over the lock screen off in v1; native "unlock to use the assistant" screen; G0 observation item |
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
| A2-M7 voice external gate understated | IDX §4 (I6); AP §10.4; ADR-0010 | gate named in full (push-to-talk, ticket verification + JWKS, voice instance per device or multi-client server); D-12, D-24; tablet tickets |
| A2-M8 external tools and gateways dropped | AP §5.9; IDX §4 (I4b); AA §5.3; ADR-0009 | external tool connector I4b (D-21); second messenger gateway D-22; other-provider profiles D-23 |
| A2-M9 plan graph errors | IDX §4; AP §13; AA §8 | corrected graph: H0 at the start, I9 after I3b, H1–H3 after I11 blocks and I4b, I3 entry without G0, three core releases |
| A2-M10 chat run model undefined | AP §4.2, §4.3; IDX §5 | chat run = conversation segment with idle timeout; ephemeral volume; images pre-pulled by digest; warm ≤ 3 s, cold measured in I3c |
| A2-M11 D-9 couples notifier and assistant | IDX §7 (D-9); AP §10.2 | default two bot applications; one consumer per token |
| A2-M12 egress proxy limits not written | ADR-0008 (proxy contract); SM §3, §11 (I3c) | placeholder credential, non-essential traffic off, web-fetch pre-check skipped, HTTPS git only, no credentials over CONNECT, secrets never on a command line |
| A2-M13 I4 changes the external MCP contract | AP §5.7; SM §3 | existing clients frozen until H6 (names, arguments, `dry_run` defaults, immediate answers); new clients get `approval_pending` |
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
