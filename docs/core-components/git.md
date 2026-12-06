# Git Component

## Purpose

The Git component executes repository synchronization and commit/push workflows as asynchronous event-driven operations.

## Main location

- `app/core/components/git/logic/git_service.py`

## Responsibilities

- clone and pull repositories used by Lyndrix workflows
- support authenticated HTTPS and SSH-based repository access
- stage, commit, and push changes when requested
- serialize per-repository operations to avoid concurrent corruption
- emit status updates back onto the event bus

## Events

### Subscribes

- `git:sync`
- `git:commit_push`
- `git:check_write` (core 1.13.0 / plugin API 1.15.0)

### Emits

- `git:status_update`

A plugin that emits these topics must list them in `permissions.emit` (and `git:status_update`
in `permissions.subscribe`). There is no central topic allowlist; only the manifest decides.

## Payloads

All fields beyond those listed are ignored. Every reply is a `git:status_update` carrying the
`repo_id` and `request_id` of the request. `secret_value` is never echoed or logged, and
credentials are scrubbed from error messages.

### `git:sync`

| Field | Description |
|---|---|
| `repo_id` | Directory name below the storage root (`[A-Za-z0-9._-]+`) |
| `url` | Remote URL; omit for a local-only repository |
| `auth_type` | `none` (default), `token` (HTTPS) or `ssh` |
| `secret_value` | Access token or SSH private key (PEM) |
| `branch` | Optional. Check out the local branch as an exact copy of `origin/<branch>` (a missing remote branch is an `error`). Requires `url`. |
| `request_id` | Echoed in the reply |

Without `branch` nothing changes: HTTPS sync hard-resets the checked-out branch to its
`origin/` counterpart, SSH sync pulls. With `branch`, both auth types fetch and reset
(`checkout -f -B <branch> origin/<branch>`), discarding local changes, as the HTTPS sync already did.

Reply: `{status: "synced"}` or `{status: "error", error}`.

### `git:commit_push`

| Field | Description |
|---|---|
| `repo_id`, `request_id`, `auth_type`, `secret_value` | As above (credentials are needed to push) |
| `message` | Commit message (default `Update via Lyndrix IaC GUI`) |
| `is_local` | `true` skips the push |
| `branch` | Optional. Push `HEAD` to this branch. It must be the checked-out branch (sync with the same `branch` first), otherwise `error`. |
| `author_name`, `author_email` | Optional, both or neither is expected. Commit author. |

The committer is always the service identity (`Lyndrix IaC`): the service creates the commit
on behalf of the user, and git's author/committer split records exactly that. Without the
author fields author and committer are both the service identity, as before.

Validation (violations reply `error` and create no commit): `author_name` is 1 to 100
characters without control characters (including newlines) or `<` `>`; `author_email` is at most
254 characters, of the shape `local@domain`, without whitespace, control characters or `<` `>`.
`branch` (also for `git:sync` and `git:check_write`) is at most 200 characters and must not start
with `-`, `/` or `.`, end with `/`, `.` or `.lock`, contain `..`, `//`, `@{`, whitespace,
control characters or any of `~ ^ : ? * [ \`, nor have a path component starting with `.` or
ending with `.lock`.

Reply: `{status: "pushed" | "committed_locally" | "no_changes" | "error"}`.

### `git:check_write`

| Field | Description |
|---|---|
| `repo_id`, `request_id`, `auth_type`, `secret_value` | As for `git:sync` |
| `branch` | Optional target branch (default: the checked-out branch) |

The repository must already be synced; the probe uses its `origin` remote (there is no `url`
field). Reply: `{repo_id, request_id, status: "write_checked", can_push: bool, error?: str}`.
A failing probe (unknown or unsynced repo, bad input, network, refused access) is always
`can_push: false` plus `error`, never an exception. The probe times out after 60 seconds.

## What the write check proves

The check runs `git push --dry-run origin +HEAD:refs/heads/<branch>` with the same credential
handling and per-repo lock as `git:sync`. A dry-run push authenticates and runs the full
`git-receive-pack` handshake, but sends no objects and updates no ref: the remote refs, the local
branches, the tracking refs and the working tree stay untouched (tests assert this). The `+`
makes the result independent of fast-forward state, and a branch that does not exist yet is
reported as creatable without being created.

It proves: the remote accepted authentication for `git-receive-pack` on this repository and
advertised its refs. A credential that is only allowed to fetch is refused at that point, so
`can_push` is `false`.

It does **not** prove that the real push will succeed. Not detected: branch protection rules,
pre-receive or update hooks, required reviews, required signatures, push rules, quotas and
anything else the server only evaluates once the pack arrives.

Per auth type:

- `none`: tested against local bare repositories, including a refused `receive-pack`
  (probe fails) and an accepted one (probe succeeds). No credential is involved.
- `token` (HTTPS): the token travels as an `Authorization` header exactly as in `git:sync`.
  Tested only for the credential plumbing and secret scrubbing. That a read-only token is
  rejected is reasoning based on how git hosts serve `info/refs?service=git-receive-pack`
  (they require write permission there); it was not verified against a real host.
- `ssh`: the key is written to a temporary file as in `git:sync`. Tested only that missing keys
  are rejected before running git. That a read-only deploy key is refused when the server starts
  `git-receive-pack` is reasoning, not verified against a real host.

## Integration notes

The Git component is a runtime utility used by other parts of the system. A key example is the plugin ecosystem, where plugin collection metadata can be synchronized through a Git-managed repository.
