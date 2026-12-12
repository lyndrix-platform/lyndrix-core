# ADR-0012: Storage of transcripts, memory, skills and agent files – one source of truth per data class

> Design proposal, part of revision 3 — under review; the owner decides (D-14). Not implemented.

**Status:** Proposed — owner decision D-14 pending
**Date:** 2026-12-12

## Context

* D-14 asks where conversation transcripts, memory and skills live; the design default is "everything in the
  Lyndrix database" ([index.md §7](../index.md#7-decisions-for-the-owner)). Candidate stores are the shared MariaDB, an
  S3-compatible object store and repositories on a git server kept in sync by the backend.
* Owner constraints: no vendor lock-in and an easy exit from Lyndrix; the memory provider is selectable per user
  (an external memory service is an optional add-on); skills and connector definitions are versioned in
  repositories and an agent may extend them only through reviewable changes; several agents and profiles work in
  parallel; administrators do not read content by default.
* Platform facts: runs, events, approvals, ACLs and the claim/fencing protocol live in the shared DB
  ([assistant-platform.md §4.2](../assistant-platform.md#42-run-queue)); instances are stateless; workspaces are
  host-bound volumes in v1 and the backend must stay switchable to Kubernetes pods or Coder workspaces
  ([ADR-0008](0008-execution-backend.md)). The core already has a git component that serializes operations per
  repository, and an `s3` storage driver is on the HA roadmap, not built (core docs, *Git component*,
  *Building block: shared storage*).
* The external agent that will move in keeps memory as small Markdown files and skills as folders in the Agent
  Skills format, with a pluggable memory-provider interface ([ADR-0009](0009-hermes-integration.md)).

**Current practice (checked 2026-12-12; sources at the end).**

| System | Transcripts / events | Memory | Skills |
|---|---|---|---|
| Claude Agent SDK / Claude Code | local JSONL per session; pluggable `SessionStore` (`append`, `load` required), mirror is best-effort, dedupe by `entry.uuid` | `CLAUDE.md` files and a Markdown memory folder (`MEMORY.md` index + topic files) | folders with `SKILL.md` |
| Claude memory tool | — | client-side: the `/memories` prefix is mapped by the application "onto real storage, such as a per-user directory or keys in a database"; file commands `view`, `create`, `str_replace`, `insert`, `delete`, `rename` | — |
| Claude Managed Agents | server-side event log per session | memory stores of small text documents mounted as files; every change is an immutable version; API edits can carry a `content_sha256` precondition | versioned skill objects |
| Agent Skills (open format) | — | — | folder, `SKILL.md` with YAML front matter (`name`, `description`), optional `scripts/`, `references/`, `assets/` |
| OpenAI Agents SDK | `Session` protocol; SQLite, SQLAlchemy, Redis, others | — | — |
| LangGraph | checkpointer per thread (SQLite, Postgres) | separate key-value `Store` with namespaces, optional semantic search | — |
| Letta | Postgres for agent state | MemFS: Markdown files with front matter in a git repository per agent, every edit committed | — |
| OpenHands SDK | state file plus one JSON file per event in a persistence directory | — | — |
| Honcho | — | external service: workspaces, peers, sessions, messages; PostgreSQL + pgvector; AGPL-3.0 | — |

Reading: transcripts go to a database or an append-only file behind a narrow store interface; memory converges on
**small Markdown documents with versions and an optimistic-concurrency token**, whatever the backing store;
skills converge on **the folder format**, versioned. Git as primary memory store exists (Letta) for one agent per
repository, not for many users sharing one store.

**Facts that decide the trade-offs (checked 2026-12-12).**

* *S3:* strong read-after-write consistency since 2020-12; conditional `If-None-Match: *` (2024-08) and
  `If-Match` (2024-11) on PUT return 412 on a lost race; conditional deletes since 2025-09. Support differs per
  product: SeaweedFS documents both headers and versioning; Garage documents no object versioning; Ceph RGW has
  conditional PUT only in recent downstream builds; RustFS reached 1.0 in 2026-09. The MinIO community
  repository has been **archived since 2026-04** and points users to a separately licensed edition.
* *Git:* a push that is not a fast-forward is rejected; overlapping edits of one file need a human merge; read
  access is granted per repository, not per path; hosted guidance names about 6 pushes per minute per repository
  and files ideally under 1 MB; large binaries need LFS, which counts against repository size.
* *MariaDB:* TEXT/BLOB columns are stored off-page and do not count against the 65,535-byte row limit;
  `max_allowed_packet` defaults to 16 MiB; `JSON` is `LONGTEXT` with a validity check; expired data can be removed
  with `DROP PARTITION` instead of large deletes; Galera limits a transaction to 128K rows / 2 GB by default.

## Options considered

1. **Everything in the database, opaque rows (current default).** Consistent with runs and approvals, one backup,
   cluster-safe. *Consequences:* skills in rows contradict "versioned in repositories, extended by reviewable
   changes"; large artifacts inflate the DB and its backups; exit depends on a schema only Lyndrix knows.
2. **Git for everything.** Readable, diffable, history for free. *Consequences:* concurrent agents collide on
   non-fast-forward pushes and same-file merges; push rate guidance is far below run-event rates; per-repository
   read ACL means one repository per user and scope, readable in plain text by git-server administrators;
   "forget me" needs a history rewrite; no link to the run fencing in the DB.
3. **Object store for everything.** Scales, cheap for binaries, conditional writes allow optimistic concurrency.
   *Consequences:* consistency with DB state needs two-phase writes; listing and search need an index anyway;
   semantics differ between S3-compatible products (versioning, conditional headers); a store outage stops runs.
4. **Hybrid: one source of truth per data class, open formats, the other stores as mirror, cache or archive
   (chosen).**

## Decision

Option 4. Every data class has exactly one source of truth; every other copy is derived and rebuildable.

| Data class | Source of truth | Format | Other stores |
|---|---|---|---|
| (a) Run transcripts and run events | DB: `ai_run_transcripts`, `ai_run_events` (unchanged) | one SDK entry per row, exported as JSONL per session | later: closed conversations archived to the object store as compressed JSONL, DB row keeps a pointer |
| (b) Curated memory | memory provider; built-in provider = DB documents | Markdown with YAML front matter, addressed by path, exported as a folder | external provider per user (e.g. Honcho); optional export to a user's own repository |
| (c) Skills and connector definitions | git repositories, reviewed default branch | Agent Skills folder format; connector definitions as YAML files in the same layout | DB cache pinned to a commit |
| (d) Workspace files and artifacts | code: git; artifacts, attachments, large tool outputs: blob store | plain files; blobs content-addressed by SHA-256 with a JSON manifest | workspace volume = cache; DB driver as default blob backend |
| (e) Indexes (full text, later embeddings) | none, derived | — | DB full-text index; vector index later behind an interface |

**(a) Transcripts.** Stay in the DB as in [assistant-platform.md §4.5](../assistant-platform.md#45-transcript-store):
appends are fenced by the run's claim token, streaming polls the DB, approvals and audit reference rows in the
same transaction scope. The SDK store interface is append/load only, which a table serves directly. Change:
`ai_run_transcripts` gets `entry_uuid` with a unique key, because the SDK documents retried batches and asks
stores to deduplicate by `entry.uuid`. Entries larger than a cap (setting, default 256 KiB) store their payload in
the blob store and keep a reference. `ai_run_events` deltas keep their current pruning; if volume demands it, both
tables are partitioned by month so retention is a `DROP PARTITION`.

**(b) Memory.** A `MemoryProvider` interface per user, selected in the user's settings:

```python
class MemoryProvider(Protocol):
    def info(self) -> ProviderInfo                                   # id, capabilities: documents, search, derived insights
    async def list(self, scope: MemoryScope, prefix: str = "") -> list[DocMeta]
    async def read(self, scope: MemoryScope, path: str) -> MemoryDoc  # body, front matter, version token
    async def write(self, scope: MemoryScope, path: str, body: str, *, if_version: str | None) -> DocMeta
    async def delete(self, scope: MemoryScope, path: str, *, if_version: str | None) -> None
    async def search(self, scope: MemoryScope, query: str, limit: int) -> list[Hit]
    async def export(self, scope: MemoryScope) -> AsyncIterator[ExportFile]   # Markdown tree
```

* The agent sees the memory-tool file commands (`view`, `create`, `str_replace`, `insert`, `delete`, `rename`);
  the plugin maps them to the provider, so the agent contract does not depend on the backend.
* Built-in provider: `ai_memory_docs (id, scope: user|profile|workspace, owner, profile_id, workspace_id, path,
  front_matter JSON, body, sha256, version, state: active|pending|deleted, source_run, sensitivity, updated_by,
  updated_utc)` with a unique key on `(scope, owner/workspace, path)`, plus `ai_memory_versions` (previous bodies,
  retention setting). Documents are small (cap 100 kB, as in Managed Agents memory stores).
* **Concurrency:** the plugin is the only writer. Every write is `UPDATE … WHERE id=? AND version=?`; zero rows is
  a conflict that returns the current text to the agent or the UI (HTTP 409 / `If-Match` on the REST route).
  `create` relies on the unique key; `insert` at the end of a document is retried once by the server because it
  commutes. Several agents therefore write in parallel without locks; a lost update is impossible.
* An external provider (e.g. Honcho) implements the same interface where it can; capabilities it lacks
  (documents, export) are reported in `info` and the UI says so. The §9.2 rules (pending items from untrusted
  input, no secrets, no device values, family and personal memory separate) are enforced by the plugin
  **before** calling any provider.

**(c) Skills and connectors.** A skill source is a git repository (one per scope: platform, family, a user's
own); the reviewed default branch is the truth.

* The plugin syncs through the core git component and caches each skill in `ai_skills` with `source_id`, `path`,
  `commit_sha`, `tree_sha`, `name`, `description`, `body` and a file manifest; scripts and assets go to the blob
  store by hash. Activation pins a commit; runs read only the cache, so a git outage does not stop runs.
* An agent extends skills by proposing a change: the plugin writes a branch and opens a merge request through the
  code-hosting tool ([assistant-platform.md §5.9](../assistant-platform.md#59-external-tool-connector-i4b)). Nothing
  changes until a human merges and a person with the right activates the new commit. The agent never pushes to the
  default branch (the egress proxy's git route refuses it for skill sources).
* Without a configured git server, a skill can be uploaded as a folder archive; it is stored in the cache with
  `source_id = upload` and can be exported back as a folder.

**(d) Workspace files and artifacts.** Code lives in git and leaves a run as a pushed branch (§8.4). A
`BlobStore` interface (`put` by hash, `get`, `delete`, `exists`) has two drivers: `db` (today's `ai_blobs` /
`ai_blob_chunks`, default) and `s3` (any S3-compatible API). Objects are **immutable and content-addressed**
(`blobs/<sha256>`); all mutable state (which run produced it, references, ACL) stays in DB rows. The design
therefore needs no conditional write and no object versioning from the product; `If-None-Match: *` is used where
supported to skip duplicate uploads. Parallel agents never write the same mutable object. Large binaries and
attachments go to `s3` when configured. Later, a run end can snapshot uncommitted workspace files to the blob
store; that removes the host binding of §4.3 and is a precondition for a Kubernetes or Coder backend.

**(e) Indexes** are derived: MariaDB full-text over memory documents and conversation titles and summaries; a
vector index only when embeddings are designed. An index can be dropped and rebuilt from (a)–(d).

**Exit and export.** `POST /export` (per user, per profile, per workspace; admin export only of metadata)
produces one archive: `transcripts/<conversation>/<session>.jsonl`, `memory/<scope>/<path>.md`,
`artifacts/<sha256>` with `manifest.json`, `skills/` as the source repositories' URLs and pinned commits (the
repositories are already outside Lyndrix). The same layout is the import format for the external agent's memory
files and skill folders. "Leaving Lyndrix" is therefore one export into formats other tools read.

**Confidentiality.** Phase 1: the API and UI rule of §7 (administrators see metadata only), DB and object-store
backups encrypted, per-user prefixes, skill repositories without personal data. Phase 2: envelope encryption of
transcript entries, memory bodies and blobs with a per-user data key wrapped by a Vault transit key; DB and
object-store administrators then see ciphertext. Cost, stated: server-side full-text search over encrypted bodies
is lost; search then decrypts per request for the owner, which is acceptable at the expected sizes.

**Build order.** I3c: `entry_uuid` and the JSONL export of transcripts. I9/I10: `BlobStore` with the `db`
driver, the `s3` driver with a start-up check (put, get, delete, `If-None-Match` behaviour recorded). I11: memory
documents, the provider interface, Markdown export and import; skill sources with git sync, pinned activation
and merge-request proposals. Later: envelope encryption, transcript archive, workspace snapshots, external
memory providers per user (after the per-domain isolation of [assistant-agents.md](../assistant-agents.md)),
vector index.

**Changes to the design when accepted.** [index.md §7](../index.md#7-decisions-for-the-owner) D-14 default →
this ADR. [assistant-platform.md](../assistant-platform.md): §4.5 `entry_uuid` and blob references; §7
`ai_blobs` gains `driver` and `object_key`; §8.1 artifacts in the blob store; §9.2 `ai_memory` →
`ai_memory_docs` + `ai_memory_versions` + `MemoryProvider`; §9.4 `ai_skills` becomes a cache of skill sources
with `ai_skill_sources`, states `proposed` (open merge request), `active` (pinned commit). [security-model.md](../security-model.md)
§4 and §8: memory versions and blobs in the classification and retention tables; "forget me" also deletes the
user's objects (all versions where the store versions them) and memory versions.

## Consequences

* Positive: each store does what it is good at — the DB keeps run consistency, git gives review and history to
  the data humans curate, the object store holds bulk bytes; formats (JSONL, Markdown, the skills folder) are
  open and match what agent tooling uses today.
* Positive: the dependency is on the S3 API with immutable objects only, so the object-store product can be
  exchanged; the archived MinIO community edition is a reason to plan that exchange, not a blocker.
* Positive: the agent-facing memory and session contracts are the vendor ones, so the external agent and later
  runtimes plug in without a format change.
* Negative: three stores to operate instead of one; a skill change needs a merge request and an activation;
  export and import are code to maintain and test.
* Risk: cache drift between a skill repository and `ai_skills` — mitigated by pinning commits and showing the
  pinned commit in the UI. Risk: blob references orphaned by a crash between upload and DB commit — a leader
  job deletes unreferenced objects older than a day.

**Failure modes.** DB down: the platform is down, as today. Git server down: runs continue with cached skills;
syncs, proposals and branch pushes wait. Object store down: runs continue; new large artifacts fall back to the
`db` driver up to the attachment limit or fail with a retry; older artifacts are unreadable until it returns.
External memory provider down: runs start without that memory and the conversation shows it.

## Security notes

* Memory and skill content are prompt-injection carriers: pending memory items and skill review stay mandatory;
  imported memory and skills are reviewed by their owner first.
* Skill repositories hold no secrets and no personal data; scripts in skills run only inside the run container.
* Object keys carry no personal data (hashes only); bucket credentials stay with the plugin, never in a
  container; runners fetch blobs through the plugin API.

## Revisit triggers

* Transcript volume makes DB backups or polling too expensive → archive to the object store earlier.
* A second consumer needs memory outside the plugin → serve the provider interface over the API.
* An external memory service becomes the default for most users → reconsider the built-in provider's scope.
* The execution backend moves to Kubernetes or Coder → workspace snapshots become mandatory.

## Links

* [assistant-platform.md, sections 4.2, 4.5, 7, 8, 9](../assistant-platform.md) · [ADR-0007](0007-assistant-placement.md)
  · [ADR-0008](0008-execution-backend.md) · [ADR-0009](0009-hermes-integration.md) · [security-model.md](../security-model.md) (sections 4, 8)

**Sources** (public documentation, checked 2026-12-12):

* Claude Agent SDK, session storage: <https://code.claude.com/docs/en/agent-sdk/session-storage>
* Claude Code memory and sessions: <https://code.claude.com/docs/en/memory>, <https://code.claude.com/docs/en/sessions>
* Claude memory tool: <https://platform.claude.com/docs/en/agents-and-tools/tool-use/memory-tool>
* Claude Managed Agents memory: <https://platform.claude.com/docs/en/managed-agents/memory>
* Agent Skills specification: <https://agentskills.io/specification>
* OpenAI Agents SDK sessions: <https://openai.github.io/openai-agents-python/sessions/>
* LangGraph persistence and stores: <https://docs.langchain.com/oss/python/langgraph/persistence>, <https://docs.langchain.com/oss/python/langgraph/stores>
* Letta MemFS: <https://docs.letta.com/letta-code/memfs> · OpenHands persistence: <https://docs.openhands.dev/sdk/guides/convo-persistence.md>
* Honcho: <https://github.com/plastic-labs/honcho>
* Amazon S3 conditional writes and consistency: <https://docs.aws.amazon.com/AmazonS3/latest/userguide/conditional-writes.html>, <https://aws.amazon.com/about-aws/whats-new/2020/12/amazon-s3-now-delivers-strong-read-after-write-consistency-automatically-for-all-applications>
* MinIO community repository (archived): <https://github.com/minio/minio> · SeaweedFS conditional operations: <https://github.com/seaweedfs/seaweedfs/wiki/S3-Conditional-Operations> · Garage S3 compatibility: <https://garagehq.deuxfleurs.fr/documentation/reference-manual/s3-compatibility/>
* Git push: <https://git-scm.com/docs/git-push> · GitHub repository limits: <https://docs.github.com/en/repositories/creating-and-managing-repositories/repository-limits>
* MariaDB row formats and partition maintenance: <https://mariadb.com/docs/server/server-usage/storage-engines/innodb/innodb-row-formats/innodb-row-formats-overview>, <https://mariadb.com/docs/server/server-usage/partitioning-tables/partition-maintenance>
