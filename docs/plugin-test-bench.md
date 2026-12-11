# Plugin test bench

`docker/bench/bench.sh` starts a complete, real Lyndrix core — MariaDB, Vault, the
core built from this checkout, optionally two cores in cluster mode behind a load
balancer — with plugin checkouts mounted, and brings it to a known state with one
command: Vault initialised and unsealed, `/api/ready` green, every mounted plugin
registered in `plugin_states` with the mounted version and active. It is meant for
plugin developers and for agents that verify plugin changes against a real core.

Host requirements: **bash 4.4 or newer** (the script checks this first and stops with a
message; on macOS `brew install bash` and run the script with that bash), Docker with the
compose plugin, curl, python3 (stdlib only).

## Quick start

```bash
docker/bench/bench.sh --plugin ~/src/lyndrix-plugin-foo up     # build, start, enable, summary
eval "$(docker/bench/bench.sh env)"                            # LYNDRIX_BENCH_URL + _TOKEN
curl -H "Authorization: Bearer $LYNDRIX_BENCH_TOKEN" "$LYNDRIX_BENCH_URL/api/plugins"
```

The first `up` builds the image `lyndrix-bench-core:<name>` (a few minutes); later runs
start in well under a minute. `up` ends with a summary like:

```
==> bench 'lxbench' is up — http://127.0.0.1:18600  (API docs: http://127.0.0.1:18600/docs)
  instance lxbench-a              http://127.0.0.1:18600     ready mode=single leader=True
    lyndrix.plugin.foo                           0.3.0            active
  token: docker/bench/bench.sh --name lxbench token   |   state: <repo>/.dev/bench/lxbench
```

## Commands

All commands accept the options below; options are stored per bench in
`.dev/bench/<name>/bench.conf`, so after the first `up` a plain `bench.sh up` (for
example after a reboot) brings the same bench back.

| Command | What it does |
|---|---|
| `up` | Generates credentials on first run, builds the image once, starts DB + Vault, rewrites `plugin_states` for the mounted plugins (see below), starts the core(s), waits for `/api/ready` on every instance, enables the plugins in dependency order, waits until each is `active` with the mounted version on every instance, prints the summary. On a running, unchanged bench it changes nothing and exits 0. |
| `down` | Removes containers and network. Volumes (DB, Vault, storage) and credentials stay; `up` resumes. |
| `reset [--purge] --yes` | The only destructive command: removes containers, network, **all volumes** and the generated credentials, and prints exactly what it deletes first. The bench's settings file (`.dev/bench/<name>/bench.conf`: name, ports, plugin list) and the image stay. `--purge` also removes the image and the state dir. Without `--yes` it asks for the bench name (and refuses when stdin is not a terminal). |
| `status` | Container states, readiness per instance, plugin id → loaded version → status. |
| `logs [service] [compose-args]` | `docker compose logs`; default `--tail 200` of every service. Services: `core`, `core-b`, `lb`, `db`, `vault`. |
| `token` (alias `login`) | Logs in as the bench admin and prints a fresh session token. |
| `env` | Prints `export LYNDRIX_BENCH_URL=… LYNDRIX_BENCH_TOKEN=…` for `eval`. |
| `api METHOD PATH [JSON]` | One authenticated call as the bench admin, prints the JSON answer (exit 1 on HTTP ≥ 400). `PATH` must start with a single `/` (`/api/plugins`); anything else is refused, so the admin token can never be sent to another host. |
| `sql [STATEMENT]` | Runs a statement in the bench DB (table output), or opens a `mariadb` shell. |
| `sync-plugins` | Re-reads the mounted manifests, fixes `plugin_states`, restarts the core(s), waits until every plugin is active. Run it after moving a checkout to another commit or version. |
| `test <plugin-dir> [pytest args]` | Runs the plugin's pytest suite in a one-off container from the bench's core image (see below). |
| `selftest [--ha]` | Brings up a throwaway bench (`<name>-selftest`, port 18650 unless `--port` is given) with the bundled probe plugin, checks readiness, activation, an authenticated call, idempotent `up`, a version bump through `sync-plugins`, `down`/`up` persistence, `up`/`status`/`sync-plugins` with `--no-plugins` (empty plugin list), the `--name` prefix rule, and `reset`. Exit 0 = the bench works. |

| Option | Meaning |
|---|---|
| `--name NAME` | Compose project name. Must start with `lxbench` (default `lxbench`, or `$LYNDRIX_BENCH_NAME`; e.g. `lxbench-foo`), anything else is refused. One bench per name. |
| `--port BASE` | Port base (default 18600). Single: core = BASE. `--ha`: load balancer = BASE, instance a = BASE+1, instance b = BASE+2. Always bound to 127.0.0.1. |
| `--plugin DIR` | Plugin checkout or worktree to mount (repeatable). Replaces the stored list; `--no-plugins` clears it. |
| `--ha` / `--single` | Two cores (`LYNDRIX_CLUSTER_MODE=cluster`, coordinator `db`) behind Traefik, or one core in single mode (default). |
| `--ui DIST` / `--no-ui` | Serve a built `lyndrix-ui` dist at `/app` (build it with `VITE_BASE=/app/`). |
| `--build` | Rebuild the core image from this checkout. Without it the image is built only once, so `up` stays a no-op. |
| `--timeout SEC` | Readiness/activation timeout (default 300). |
| `--yes`, `--purge` | Confirm `reset` without asking / also drop image and state dir. |
| `--` | End of bench options. Everything after it goes to the command untouched, see below. |

### Arguments for pytest, compose logs and friends

Bench options are recognised anywhere on the command line, also behind the command. That
is a problem for arguments of the same spelling that belong to the tool the bench calls
(`pytest --timeout`, `--build`/`--yes`/`-h` of something else). Put them **after `--`**:

```bash
docker/bench/bench.sh test ~/src/plugin-foo -- --timeout 30 -x -k "not slow"
docker/bench/bench.sh logs core -- --since 10m --no-log-prefix
```

Without the `--`, `--timeout 30` would be taken as the bench's readiness timeout and
`-h` would print the bench help.

## What the bench takes care of

- **Credentials.** `up` writes random values into `.dev/bench/<name>/core.env` and
  `db.env` (mode 600, gitignored, never printed): admin password, master key, system
  API key, storage secret, DB passwords. Scripts never parse them — they call
  `bench.sh token` or `bench.sh env`.
- **Vault.** The core initialises Vault on first boot and auto-unseals it on every
  later boot with `LYNDRIX_MASTER_KEY`; the key file lives in the `core_security`
  volume. Readiness is `GET /api/ready` (never `/api/health`).
- **Plugin mounts.** Each checkout is bind-mounted **read-only** at
  `/app/plugins/<folder>`, where `<folder>` is the name the core's installer would use
  (repo name from `repo_url`, `-` → `_`). A hyphenated mount folder would make the core
  try to rename it (EBUSY on a bind mount, boot fails); read-only keeps `__pycache__/`
  and `vendor/` out of your checkout.
- **`plugin_states`.** Before the cores start, every mounted plugin's row is set to
  `installed_version = desired_version = <mounted version>`, `is_active = 1`,
  `auto_update = 0`; rows of plugins that are no longer mounted are set inactive. A
  stale version makes a cluster-mode core "reconcile" (download the row's version from
  GitHub, minutes of not-ready when offline); an active row without a folder does the
  same. On the very first boot the table does not exist yet: the cores create the rows,
  then `up` enables the plugins through `POST /api/plugins/<id>/enable`.
- **Dependencies.** Plugins are enabled in dependency order (`manifest.dependencies`
  among the mounted plugins). A dependant that the core activates before its host is
  parked as `blocked` and starts once the host is active; `up` waits for that.
- **HA.** Instance a boots alone first (it initialises Vault and the schema), then
  instance b and the load balancer (`docker/bench/lb.yml`, the contract from
  [Load balancer](ha/building-blocks/load-balancer.md)). Both instances share DB, Vault
  and the storage/security volumes, as a shared-mount deployment does.
- **Reboots.** Containers use `restart: unless-stopped`, so a bench that was up comes
  back with the machine; `bench.sh up` afterwards re-checks everything and is a no-op
  when nothing changed.

## Writing a verification script

```bash
#!/usr/bin/env bash
set -euo pipefail
B=docker/bench/bench.sh
$B --plugin "$PLUGIN_DIR" up >/dev/null
eval "$($B env)"
auth=(-H "Authorization: Bearer $LYNDRIX_BENCH_TOKEN")
curl -fsS "${auth[@]}" "$LYNDRIX_BENCH_URL/api/plugins/lyndrix.plugin.foo/status"
```

Python works the same way: read `LYNDRIX_BENCH_URL` / `LYNDRIX_BENCH_TOKEN` from the
environment and send `Authorization: Bearer <token>`. Plugin routes live under
`/api/plugins/<plugin-id>/…`; the OpenAPI UI is at `/docs`. The bootstrap admin is in
`INT_ADMIN` but is not a superadmin. Each `token` call creates a new session row.

## Running plugin tests

```bash
docker/bench/bench.sh test ~/src/lyndrix-plugin-foo -q -k "not slow"
```

The `tester` container uses the bench's core image, so the suite runs against exactly
the core the bench runs: `PYTHONPATH=/app` (the core), `LYNDRIX_CLUSTER_MODE=single`,
`LYNDRIX_COORDINATOR=local`. The checkout is mounted read-only and copied to
`/work/plugin` (without `.git`, `vendor`, `node_modules`); pytest runs with
`-p no:cacheprovider`; `core.services` is imported before the suite is collected (the
required order before `core.api`), so a plugin's `conftest.py` does not need to. It installs `pytest`, `pytest-asyncio`, `httpx` and the
plugin's `requirements.txt` (pip cache in a bench volume); add more with
`BENCH_TEST_PIP="pkg1 pkg2"`. The bench does not have to be up; when it is, the
container sits in the bench network and `LYNDRIX_BENCH_URL=http://core:8081` points
at it.

## Two benches side by side

Give each its own name (it must start with `lxbench`) and port base:

```bash
docker/bench/bench.sh --name lxbench-foo --port 18600 --plugin ~/src/plugin-foo up
docker/bench/bench.sh --name lxbench-foo-ha --port 18610 --ha --plugin ~/src/plugin-foo up
docker/bench/bench.sh --name lxbench-foo-ha token
```

Each name is a separate compose project with its own volumes, network, credentials and
image tag (`lyndrix-bench-core:<name>`).

### What the bench may delete

`down`, `up` (`--remove-orphans`) and `reset` work on the compose project named by
`--name`. To keep them away from anything else on the Docker host, the name must start
with `lxbench`, and every container, volume and network the bench creates carries the
label `lyndrix.bench=<name>`. `reset` selects what it removes by that label, and every
command that removes something first checks that the project contains nothing without
the label; if it does (a foreign project that happens to use the name), the command
stops with the list of those resources and touches nothing — pick another `--name`.

## Limits

The bench is a throwaway development environment, not production-like:

- Vault runs with file storage, no TLS and no mlock; `ENV_TYPE=dev`. Credentials sit
  in plain files under `.dev/bench/` — fine on a developer machine, never on a shared host.
- The core code is baked into the image at build time (no `--reload`); use
  `up --build` after core changes and `sync-plugins` after plugin changes.
- Plugins are mounted read-only and nothing is installed into `vendor/`: a plugin
  whose `requirements.txt` needs packages the core image does not ship fails to import.
- No Docker socket in the core (runner spawn and self-restart do not work), no
  external auth provider, no TLS, no fake upstream services. The core may still reach
  the internet (marketplace, plugin update check).
- HA uses one Docker host, one DB node and one Vault; it tests the cluster protocol,
  not failure domains.

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `NOT READY after 300s … reasons ['vault']` | Vault sealed or not initialised. Look at `bench.sh logs core` for `UNSEAL`/`INIT`. If the Vault volume was removed by hand but not the security volume, the key file no longer matches: `reset --yes`. |
| `reasons ['plugins']`, minutes until ready, log `RECONCILE: installing …` | A `plugin_states` row points at a version or plugin that is not mounted. `sync-plugins` fixes it; never edit the row by hand. |
| Log line `LOAD_DEGRADED … Missing dependency: <host>` at boot | The core loads plugin folders in filesystem order; a dependant loaded before its host logs this once and is activated as soon as the host is. Harmless; `up` waits for it. |
| `plugins not active … status=blocked` | A dependency is missing, inactive or outside its `version_constraint`. Mount the host plugin too, in a compatible version. |
| `… not loaded (check the core log for an import error)` | `bench.sh logs core | grep -i error`; typical: a requirement missing from the core image, or the plugin imports core internals instead of `core.api`. |
| `login … failed: HTTP 401` | The credentials in `core.env` do not match the DB (e.g. the env file was deleted). `reset --yes`. |
| Port already in use | Choose another `--port` base; check `docker ps` for another bench. |
| `bench: bash >= 4.4 is required` | Old bash (macOS ships 3.2). Install a current bash and run the script with it. |
| `bench: compose project '…' already contains container(s) that are not bench resources` | A foreign compose project uses the bench's name. Choose another `--name`; the bench will not touch it. |
| `test` ignores or misreads `--timeout`, `--build`, `-h` | These are bench options unless they come after `--`: `bench.sh test <dir> -- --timeout 30`. |
| Plugin tests fail with circular-import errors | `bench.sh test` preloads `core.services` before pytest starts (a small pytest plugin in the tester container), so the order is right there. Running pytest some other way, import `core.services` before `core.api` in your `conftest.py`. |
