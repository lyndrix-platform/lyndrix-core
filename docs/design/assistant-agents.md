# Assistant Platform, part 3: dynamic secrets, agent identity, Hermes inside the plugin

> **Status: design proposal (part 3 of the device bridge / assistant platform design), nothing of this is
> implemented.** Written 2026-12-12 against core 1.13.2 (API 1.15), AI-Assistant plugin 0.5.1, upstream
> `hermes-agent` v1.0.2 (stable, 2026-12-11). Parts: [Device Bridge](device-bridge.md) (part 1),
> [Assistant Platform](assistant-platform.md) (part 2). Items marked **(to verify)** were not checked on a running
> system.

## 1. Decisions that frame this part

1. **Base = the existing AI-Assistant plugin.** Everything below extends it; nothing parallel is invented.
2. **Everything through the backend API and the React frontend**, as in Lyndrix generally. Every capability is an
   API that a human UI, another plugin and an agent can call, with the same rights model.
3. **Secrets are delivered dynamically and safely**: an agent can ask, a human answers in the UI, the value goes
   straight into Vault and never through chat, context, logs or memory (section 2).
4. **Every assistant profile is its own identity** in Lyndrix with its own rights and its own credential path in
   Vault (section 3).
5. **The external agent (Hermes) moves into the plugin and its container is retired** (section 4). Until the
   cut-over the container stays live and untouched.

## 2. Dynamic, safe secret delivery

Builds on the secret references of part 2 (section 7): the model only ever holds `vault:<scope>/<name>`.

### 2.1 Flow A: an agent asks, a human answers

```
agent ──secret_request{name, purpose, fields, scope}──► plugin (secret_requests: pending)
plugin ──notify (bell, push via device bridge, SSE)──► authorized user(s)
user opens popup (web or app): "Agent X asks for key Y for purpose Z"
user types the value(s) ──HTTPS, user session──► POST /secret-requests/{id}/fulfill
plugin writes Vault: agents/<agent-id>/<name>  ──►  agent gets {ref, state: fulfilled, expires}
```

* **Who is asked**: the owner of the profile or workspace, or users holding the permission
  `agent_vault:grant`; the request shows who can fulfil it. Unfulfilled requests expire (default 24 h) and
  cannot be re-read by the agent.
* **The popup is rendered by the shell from the server's request record**, not from agent text: name, agent,
  workspace and requested fields come from the record; the agent's *purpose* is shown as a quoted claim ("the
  agent says: …"), length-limited, no markup. Fields: a single value or a key-value set (e.g. user + token),
  with masking and optional file upload for certificates.
* **Scope chosen by the human**: this task only, this workspace, or permanently for this profile; optional
  expiry and rotation reminder. Default is the narrowest.
* **No path through the context**: the fulfil request goes from the browser/app to the plugin API with the
  human's session. It is not sent through the chat endpoint, not written to the transcript, the agent proxy never
  sees the body, request bodies of this route are excluded from access logs and error reports. The server
  answers the agent with the reference only. A message that contains a resolved value is rejected and scrubbed
  (part 2, section 7).
* **Rights**: only a human with the permission can fulfil; a service account cannot fulfil requests (no
  self-approval, no agent-to-agent shortcut here).
* **Audit**: request, notification, fulfilment (who, when, device, scope), every later resolution (section 2.4).
  No values.

### 2.2 Flow B: a key-value field in the configuration

A new settings field kind `secret_map` (write-only key-value editor) in the plugin and in the profile
configuration: add, replace, delete entries, see "set / last changed / by whom", never read a value back.
Values are written to the profile's Vault path. This is the planned way to hand over long-lived keys without an
agent asking. The field kind belongs to the settings framework of the core (small API addition) so other plugins
can use it.

### 2.3 Flow C: agent-to-agent handover

An agent never passes a value to another agent. It passes a **grant**:

`secret_grants { ref, from_agent, to_agent, purpose, expires_at, uses_left, scope, state }`

* Created with `secret_delegate{ref, to_agent, purpose, ttl, uses}`; allowed only for refs flagged
  `delegable` by the human who provided them, and bounded by the policy of the receiving profile.
* The grant is short-lived (minutes to hours) and counted (default one use). The recipient receives an alias
  reference that resolves **only inside its own tool call**, in its own execution context; it cannot forward it
  (a grant is not delegable further unless the policy says so).
* Both sides are audited (`from`, `to`, purpose, expiry, each resolution). The owner can revoke at once.
* High-risk refs (class set at creation) need a human approval for the grant, same popup mechanism.

### 2.4 Runtime resolution

The secret broker (part 2, section 7) resolves a reference only during a tool call: the value exists in the
broker's memory for the duration of the call, is injected into the argument, environment or request header, and
is dropped afterwards; output is scrubbed against every value resolved in that call. A resolution is allowed
only if (1) the ref belongs to this agent's path or a valid grant exists, (2) the tool's policy allows secret
use, (3) the user on whose behalf the agent acts still has the right, and (4) the profile and workspace scopes
match. All four are audited.

### 2.5 Storage and policy

* Vault layout (KV v2, versioned): `lyndrix/agents/<agent-id>/<name>` plus metadata (purpose, provided_by,
  scope, delegable, risk, created, expires, rotation). Deleting an agent wipes its path.
* The core is the only Vault client, so **enforcement is in the core's scoped resolver** (`core.api.secrets`,
  part 2): a plugin gets only the paths its policy grants. Vault-side per-agent policies are optional
  defence in depth.
* Metadata and audit are queryable in the UI ("which keys does this agent have, when were they used, by which
  tool"); values never are.

### 2.6 API (usable by humans, plugins and agents)

| Endpoint (under the plugin API) | Purpose |
|---|---|
| `POST /secret-requests` | agent/plugin asks `{name, purpose, fields, scope, delegable}` |
| `GET /secret-requests?state=pending` | pending requests the caller may fulfil |
| `POST /secret-requests/{id}/fulfill` / `/decline` | human answers (session auth, body never logged) |
| `GET /secrets` | metadata of references (no values) for an agent/workspace |
| `PUT /secrets/{name}` / `DELETE` | write-only set/rotate/delete from the configuration UI |
| `POST /secret-grants` / `DELETE /secret-grants/{id}` | delegate / revoke |
| MCP tools `secret_request`, `secret_status`, `secret_delegate` | the same for agents (generated from the tool registry) |

## 3. Agent identity: one profile = one Lyndrix identity

Scope: this applies to **the household assistant profiles that today live in the external agent**
(house/guest voice, verified-speaker personal profiles, engineering, document management, per-person profiles).
The plugin's own Claude Code sessions keep acting as the human user until a later phase.

* **A profile is a service account**: a Lyndrix user of kind `agent`, no password, no interactive login, owned
  by a human, disabled with one flag. Creating a profile means: create the account, create its Vault path
  `lyndrix/agents/<agent-id>/`, assign roles, optionally bind gateways and a model credential. A new sub-profile
  for a new family member is exactly that and nothing else.
* **Rights** come from roles (`agent:<profile>` roles built from the tool groups of part 2): the account may call
  only what its roles allow; what it does *on behalf of a person* additionally needs that person's rights and
  grants (device consent from part 1, secrets, workspaces).
* **Credentials**: the agent's Lyndrix key is scoped and short-lived, minted per run from a Vault-held root
  secret; the model credential (API key per profile, so cost and revocation are per profile) lives in the
  profile's Vault path; nothing sits in plain files or in an environment shared by profiles.
* **Audit**: every record carries `actor = agent:<profile>`, `on_behalf_of = user:<name>` (or `none` for
  scheduled work), `workspace`, `channel`, `tool`, `outcome`. "Who did what" is answerable per agent and per
  person.
* **Lifecycle**: create, disable (immediate: keys die, schedules pause), rotate, delete (path wiped, audit
  kept).
* **Mapping of today's profile kinds** (names generic on purpose): house/guest voice (few tools, short turns, no
  infrastructure access), verified-speaker profile (infrastructure tools behind PIN elevation), full engineering
  profile (approvals per policy), document-management profile (one connector), personal per-person profiles
  (own memory, own keys).

## 4. Hermes inside the plugin: evaluation

Facts below were taken from the upstream repository and docs (commit of 2026-12-11) and from the infrastructure
notes of the operator; **(to verify)** where marked.

### 4.1 Upstream facts that decide the question

| Topic | Fact |
|---|---|
| License | **MIT** (one addendum: forks must not reuse the upstream Google OAuth client ID). No CLA, no trademark file found. Compatible with a public repository. |
| Packaging | An **application, not a library**: upstream states it publishes no supported wheel/sdist for `requirements.txt` installs and that internal import paths are not API. The only declared stable extension surface is its plugin API (tools, skills, memory providers, platform adapters, secret sources). A stale PyPI package exists and is not the supported path. |
| Runtime | Python `>=3.11,<3.15`; the core dependencies are pinned for 3.14. Exact pins collide with the core's own vendored dependencies. Agent loop is synchronous. |
| State | Per-profile home directory: `config.yaml`, `.env`, `SOUL.md`, session DB (SQLite), `memories/` (two small files), `skills/` (files), `cron/jobs.json`. Persistence has a repository-protocol seam but only a SQLite implementation. Single writer per home; SQLite on network file systems is warned against. |
| Extension points | Tools via plugin `ctx.register_tool()` or MCP servers; memory via a `MemoryProvider` interface; gateways via `BasePlatformAdapter` plugins; secrets via `secret_sources` plugins; API server with OpenAI-compatible chat, `/v1/runs` with SSE, approval/steer/stop endpoints. |
| Gateways | Discord, Telegram, Slack, WhatsApp (through a local Node bridge), Signal, Matrix, e-mail and more as bundled plugins; Home Assistant as a catalog plugin. |
| Memory service | Long-term memory integration uses **Honcho** (separate project, **AGPL-3.0**: API + deriver + PostgreSQL/pgvector + an embeddings provider). Run unmodified as its own service; no linking. |
| Cadence | Very high (daily canaries, frequent release candidates; stable 1.0 on 2026-12-08, 1.0.2 on 2026-12-11). The running container and the definition in the infrastructure repository are on different versions today (drift), and the definition pins an old major. |
| Resources | Docs: minimum about 1 GB and 1 core, 2–4 GB recommended, more with browser tools. No per-profile figures; measure before sizing. |

### 4.2 Options

| | **A. Embed as a library in the plugin process** | **B. Plugin-managed worker (own process/pod), configured and fed by the plugin** | **C. Rebuild the needed core functions in the plugin** |
|---|---|---|---|
| Upstream maintenance | worst: depends on non-API internals, weekly churn, our own patch stack for a database backend | low: pin one stable tag, upgrade deliberately; extend only through the documented plugin API | none, but every feature is ours |
| Dependency/runtime fit | conflicts with core pins and Python 3.11; sync loop must be threaded; process-global registry | none: separate image and environment | fits the existing stack, async possible |
| Security isolation | weakest: agents with shell/SSH access would live in the process that holds the core's DB and Vault credentials | good: per-profile credentials injected from Vault, one worker per security domain | good, we design it |
| Data in Lyndrix DB/Vault | would need a MariaDB persistence backend (about 22 protocols) | memory provider, secret source and tool plugins integrate; session/skill/memory files stay on a volume (exportable) | native |
| Cluster behaviour | single-writer: needs pinning anyway | single replica per profile on a block volume; fits the `pinned:runner` pattern already used | we design leases/queues |
| Feature coverage | everything, if it works | everything | large, open-ended (self-improving skills, compaction, 20+ adapters, cron, delegation) |
| Effort | highest | medium | high |

### 4.3 Recommendation

**Option B now, with Lyndrix as the control plane**, and **option C only as a scoped, later extraction** of the
parts Lyndrix wants to own natively (memory store, skills store, Discord/Home Assistant adapters through the core
messaging layer, the tool broker). Option A is rejected for the reasons in the table; it becomes interesting only
if upstream publishes a supported library with stable APIs and relaxed pins.

What "native" means with B (this is the answer to "not just through an API"):

* **The container is gone**: the plugin generates and runs the workers (one per security domain, e.g. house/guest
  voice, each personal profile that needs isolation, engineering) as managed pods; the hand-maintained container
  and its ad-hoc port forwarders are decommissioned.
* **Lyndrix owns configuration, identity, secrets and data**: `config.yaml`, `SOUL.md` and environment are
  rendered from the plugin database and Vault per profile; credentials per profile come through a `secret_sources`
  adapter at worker start and through the broker at tool-call time; the worker has no standing broad credentials.
* **Lyndrix owns the tools**: a small Hermes plugin exposes the Lyndrix tool registry (part 2, section 5) to the
  worker, so approvals, PIN elevation, risk classes, secret references and audit are the *same* for the plugin's
  own agent and for the workers.
* **Lyndrix owns the UI**: sessions, approvals, memory, skills and cron jobs are shown and edited in the plugin's
  React UI through the worker's documented API and exported files; approvals can be answered from the app.
* **Gateways**: Discord and Home Assistant move to core messaging adapters in the plugin (one bot connection,
  one owner), the voice path points at the OpenAI-compatible endpoint, which the plugin proxies in front of the
  worker (per-profile keys never leave the plugin).
* **Memory**: the Honcho stack stays a separate unmodified service (its license is AGPL) and keeps its data;
  its configuration drift between definition and running system is fixed *before* the migration.

Where this deviates from the wish for a fully in-process integration: the agent loop remains upstream code in a
separate worker. The reasons are isolation (the worker runs shell tools; the core process holds the platform's
database and Vault), upstream packaging, and maintenance cost. The owner decides whether that is acceptable; if
not, option C is the only path to "no upstream process at all", at a much larger cost.

### 4.4 Sizing and operations

* One StatefulSet replica per profile group, block-volume (not network file system) for the home directory,
  resource requests/limits from measurement (start from the upstream 1–2 GB guidance per worker; **(to verify)**
  on the live system), no host access, namespace-scoped RBAC for the plugin's service account, egress allow-list
  per profile.
* Upgrade policy: pin a stable tag, run a canary profile on the new tag, replay a fixed conversation set, then
  promote; never `latest`. Track upstream's plugin API manifest for breaking changes.
* The plugin must not block the core event loop: provisioning and API calls run in threads or through the
  cluster API client; status via the plugin runtime status API.

## 5. Data migration

| Data | Where it lives today | Target | Method |
|---|---|---|---|
| Memory files (two per profile) | profile home | plugin memory store (editable) and the worker's home | copy, review, import per user |
| Long-term memory | Honcho (pgvector) | unchanged service, referenced by the worker; later optional import into the plugin store | no move needed with B |
| Skills | `skills/` per profile | `ai_skills` (versioned packs) and the worker's skills directory | convert/copy; one source of truth in the plugin |
| Profiles | `config.yaml`, `.env`, `SOUL.md`, memory settings | `ai_profiles` + agent identities + Vault paths | render from the plugin; secrets moved into Vault, plain files removed after the cut-over |
| Sessions | session DB | worker home (kept) plus export for history browsing | export, import as read-only history |
| Cron jobs | `cron/jobs.json` | `ai_schedules` (plugin, under a lease) or the worker's cron | recreate; **one owner at a time** |
| Gateways | bot tokens, platform configs | core messaging adapters / worker plugins | move per channel at cut-over |
| Credentials | `.env` files | Vault per agent path | provide through flow B/A; rotate where the old file leaked |

Inventory comes from the **live profile directories** (the infrastructure definition does not describe them
completely), read-only.

## 6. Cut-over plan with parallel run and rollback

Rules for the parallel run: **only one live consumer per bot token** (a gateway cannot be connected twice), **only
one owner per cron job**, **never two processes on one home directory**, memory writes diverge (freeze or
dual-write window), voice clients switch by URL.

| Step | Content | Exit criterion |
|---|---|---|
| H0 Prepare | read-only inventory; snapshot of the data volume; fix configuration drift in the definition (pin vs running version, memory service settings); decide the worker version | snapshot restored once in a scratch environment |
| H1 Worker foundation | plugin provisions a worker for a **shadow profile** with copied data; identity + Vault path; tool bridge; no gateways | shadow answers a fixed test set equivalent to the live profile |
| H2 Secrets and identity | flows A/B/C, per-profile credentials, audit views; move credentials of the shadow into Vault | no plain secret file for the shadow |
| H3 Read-only channels | voice endpoint (OpenAI-compatible) on the shadow for one test client; compare answers in shadow mode | agreed quality and latency |
| H4 Channel switch (per channel) | move one gateway at a time (the chat gateway first, voice last): disconnect on the old side, connect on the plugin, move crons of that channel | each switch is reversible within minutes: reconnect the old side, switch the URL back |
| H5 Soak | two weeks with both available; old side read-only except as rollback | no open regressions |
| H6 Decommission | stop and remove the old container and its forwarders, remove broad host access, archive the snapshot, delete plain credential files | old definition removed from the infrastructure repository |

Rollback at any step before H6: switch the URL/gateway back, re-enable the old crons; data of the old side is
untouched until H6.

## 7. Phase plan (extends part 2)

| Phase | Content | Depends on |
|---|---|---|
| **S1** Secrets popup + key-value config | flows A and B, secret requests, `secret_map` field kind, audit, write-only UI; works for the plugin's own agent first | A0, device bridge push for notifications |
| **S2** Agent identities | service accounts for agents, Vault paths, scoped short-lived keys, audit fields | S1, core API bump (agent kind) |
| **S3** Grants and broker | flow C, runtime resolution with scrubbing | A1 tool registry, A4 secrets surface |
| **H0–H1** | inventory/prepare and worker foundation (shadow profile) | S2 |
| **H2–H3** | identity/secrets for workers, voice endpoint shadow | S3, device bridge P3 |
| **H4–H6** | channel switches, soak, decommission | all above, owner sign-off per step |

Each phase: own branch/PR per repo, green CI and CodeQL, independent review, release per Lyndrix rules, one
merge = one deploy and a check; core changes to production only after sign-off.

## 8. Risks

1. **Upstream churn** (new major, daily canaries): pin, canary, replay tests, no private patches.
2. **Credential isolation**: workers hold shell/SSH-capable tools; split by security domain, no shared home, no
   broad host access, per-profile keys.
3. **Single-writer constraint**: one replica per home, block volume, no network file system for the session DB.
4. **Memory service consistency**: its definition and the running system must agree before anything moves.
5. **Gateway uniqueness**: a bot token connects once; switch per channel, not "both at once".
6. **Phishing of the secret popup**: content comes from the server record, agent text is quoted and limited;
   only humans with the permission can fulfil.
7. **Model credential policy**: subscription logins versus API keys per profile has been a recurring problem;
   default is one API key per profile.

## 9. Open decisions (defaults chosen) and questions for the owner

| Question | Default |
|---|---|
| Option B (managed worker) acceptable as "native", or is a fully in-process agent (option C) required? | B now, C as a scoped later extraction |
| Which profiles and gateways must survive the migration (e.g. messenger, Telegram, Home Assistant, document management, the currently stopped profiles)? | all active profiles; stopped ones archived, not migrated |
| Per-person isolation: separate worker per person or one shared worker with per-profile secret scoping? | separate worker for personal profiles, shared worker for house/guest |
| Must sessions, memory and skills live in the Lyndrix database, or are volume + backup enough? | volume + backup first, plugin store as a view/export; DB backend only if later required |
| Keep the self-improving skill/memory behaviour or control skills/memory centrally? | central control: skills reviewed in the plugin before activation |
| Model credentials | one API key per profile; no subscription logins for workers |
| Runner node as a single point of failure | acceptable at first; workers are rescheduled by the cluster, the plugin is pinned |
| Cleaning up the infrastructure definition of the old container later (plain credential, host access) | yes, as part of H6 |
