#!/usr/bin/env bash
# Lyndrix plugin test bench — a real core (+ MariaDB + Vault, optionally two cores
# behind a load balancer) with plugin checkouts mounted, started with one command.
# Docs: docs/plugin-test-bench.md. Host needs: bash >= 4.4, docker compose, curl, python3.
# bash 4.4 is the first release where an empty array is safe under `set -u`; the
# script relies on that (and on mapfile), so check before anything else runs.
if ((BASH_VERSINFO[0] < 4 || (BASH_VERSINFO[0] == 4 && BASH_VERSINFO[1] < 4))); then
    echo "bench: bash >= 4.4 is required (this is bash ${BASH_VERSION}). On macOS: brew install bash and run it with that one." >&2
    exit 1
fi
set -euo pipefail

BENCH_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$BENCH_DIR/../.." && pwd)"
HELPER=(python3 "$BENCH_DIR/bench_helper.py")

usage() {
    cat <<'EOF'
Usage: docker/bench/bench.sh [options] <command> [args]

Commands
  up                 build (first time), start, wait for /api/ready, sync + enable plugins,
                     print a summary. Idempotent: on a running, unchanged bench it changes nothing.
  down               stop and remove the containers; data (volumes) and credentials stay
  reset [--purge] [--yes]
                     DESTRUCTIVE: remove containers, network, all volumes (DB, Vault, storage)
                     and the generated credentials. --purge also drops the bench image and the
                     bench's state dir (plugin list, ports).
  status             containers, readiness per instance, plugin id/version/status
  logs [svc] [args]  docker compose logs (default: --tail 200 of every service)
  token              print a fresh admin session token (for scripts: TOKEN=$(bench.sh token))
  env                print export lines: LYNDRIX_BENCH_URL, LYNDRIX_BENCH_TOKEN (eval "$(bench.sh env)")
  api METHOD PATH [JSON]
                     authenticated API call as the bench admin, prints the JSON answer
  sql [STATEMENT]    run a statement in the bench DB, or open a mariadb shell
  sync-plugins       re-read the mounted plugins' manifests, fix plugin_states (versions,
                     active), restart the cores, wait until every plugin is active
  test <plugin-dir> [pytest args]
                     run the plugin's pytest suite in the bench's core image (core on the
                     path, single mode); the checkout is copied, never written to
  selftest [--ha]    bring up a throwaway bench with the bundled probe plugin, check it,
                     tear it down (exit 0 = the bench works)

Options (stored per bench, so a later `up` without options reuses them)
  --name NAME        compose project name, must start with "lxbench" (default: lxbench, e.g.
                     lxbench-foo); several benches can run side by side. Every container, volume
                     and network of a bench carries the label lyndrix.bench=NAME and only those
                     are ever touched; a project of that name without the label is refused.
  --port BASE        first port (default 18600). single: core=BASE.
                     --ha: load balancer=BASE, instance a=BASE+1, instance b=BASE+2. 127.0.0.1 only.
  --plugin DIR       plugin checkout to mount (repeatable; replaces the stored list)
  --no-plugins       mount no plugin (clears the stored list)
  --ha / --single    two cores in cluster mode behind a load balancer / one core (default)
  --ui DIST          built lyndrix-ui dist directory, served at /app (--no-ui to remove)
  --build            rebuild the core image from this checkout (else built only once)
  --timeout SEC      readiness/activation timeout (default 300)
  --yes              confirm `reset` non-interactively
  --                 end of bench options: everything after it goes to the command untouched
                     (pytest/compose/mariadb arguments that look like bench options), e.g.
                       bench.sh test ~/src/plugin -- --timeout 30 -x
                       bench.sh logs core -- --since 10m
Requires bash >= 4.4.
EOF
}

# ---------------------------------------------------------------------------
# argument parsing: options may come before or after the command; for `test`,
# `sql`, `api` and `logs` everything that is not a bench option is passed on.
# Arguments that look like bench options but are meant for the command (pytest
# --timeout, logs --build ...) go after `--`.
# ---------------------------------------------------------------------------
say() { printf '\033[1m==> %s\033[0m\n' "$*"; }
die() { echo "bench: $*" >&2; exit 1; }
optarg() { (($# >= 2)) || die "option $1 needs a value"; }  # call as: optarg "$@"

NAME="${LYNDRIX_BENCH_NAME:-lxbench}"
OPT_PORT="" OPT_HA="" OPT_UI="" OPT_UI_SET=0 OPT_PLUGINS_SET=0 OPT_BUILD=0 OPT_YES=0 OPT_PURGE=0
TIMEOUT=300
PLUGINS_ARG=()
CMD=""
REST=()
while (($#)); do
    case "$1" in
        --name) optarg "$@"; NAME="$2"; shift 2 ;;
        --port) optarg "$@"; OPT_PORT="$2"; shift 2 ;;
        --plugin) optarg "$@"; PLUGINS_ARG+=("$2"); OPT_PLUGINS_SET=1; shift 2 ;;
        --no-plugins) PLUGINS_ARG=(); OPT_PLUGINS_SET=1; shift ;;
        --ha) OPT_HA=1; shift ;;
        --single) OPT_HA=0; shift ;;
        --ui) optarg "$@"; OPT_UI="$2"; OPT_UI_SET=1; shift 2 ;;
        --no-ui) OPT_UI=""; OPT_UI_SET=1; shift ;;
        --build) OPT_BUILD=1; shift ;;
        --timeout) optarg "$@"; TIMEOUT="$2"; shift 2 ;;
        --yes|-y) OPT_YES=1; shift ;;
        --purge) OPT_PURGE=1; shift ;;
        -h|--help) usage; exit 0 ;;
        --)
            shift
            if [[ -z "$CMD" && $# -gt 0 ]]; then CMD="$1"; shift; fi
            REST+=("$@")
            break ;;
        *)
            if [[ -z "$CMD" ]]; then CMD="$1"; else REST+=("$1"); fi
            shift ;;
    esac
done
[[ -n "$CMD" ]] || { usage; exit 1; }
# The name is the compose project; restricting it to the lxbench prefix keeps the bench
# away from foreign compose projects (it removes containers/volumes by project).
[[ "$NAME" =~ ^lxbench[a-z0-9_-]{0,32}$ ]] || die "--name must start with 'lxbench' and match lxbench[a-z0-9_-]* (e.g. lxbench-foo), got '$NAME'"
[[ "$TIMEOUT" =~ ^[0-9]+$ ]] || die "--timeout must be a number of seconds"

STATE="$REPO_ROOT/.dev/bench/$NAME"
CONF="$STATE/bench.conf"
OVERRIDE="$STATE/plugins.override.yml"

# ---------------------------------------------------------------------------
# per-bench configuration (non-secret): HA flag, port base, UI dir, plugin list
# ---------------------------------------------------------------------------
BENCH_HA=0 BENCH_PORT=18600 BENCH_UI="" BENCH_PLUGINS=()
load_conf() {
    if [[ -f "$CONF" ]]; then
        # shellcheck disable=SC1090
        source "$CONF"
    fi
    [[ -n "$OPT_HA" ]] && BENCH_HA="$OPT_HA"
    [[ -n "$OPT_PORT" ]] && BENCH_PORT="$OPT_PORT"
    if ((OPT_UI_SET)); then
        BENCH_UI=""
        [[ -n "$OPT_UI" ]] && BENCH_UI="$(cd "$OPT_UI" 2>/dev/null && pwd)" || true
        [[ -z "$OPT_UI" || -n "$BENCH_UI" ]] || die "--ui $OPT_UI: no such directory"
    fi
    if ((OPT_PLUGINS_SET)); then
        BENCH_PLUGINS=()
        local p abs
        for p in "${PLUGINS_ARG[@]+"${PLUGINS_ARG[@]}"}"; do
            abs="$(cd "$p" 2>/dev/null && pwd)" || die "--plugin $p: no such directory"
            [[ -f "$abs/entrypoint.py" ]] || die "--plugin $abs: no entrypoint.py (not a plugin checkout)"
            BENCH_PLUGINS+=("$abs")
        done
    fi
    [[ "$BENCH_PORT" =~ ^[0-9]+$ ]] && ((BENCH_PORT >= 1024 && BENCH_PORT <= 65000)) || die "--port must be 1024..65000"
    export BENCH_NAME="$NAME" BENCH_STATE_DIR="$STATE"
    if [[ "$BENCH_HA" == 1 ]]; then
        export BENCH_LB_PORT="$BENCH_PORT" BENCH_CORE_PORT=$((BENCH_PORT + 1)) BENCH_CORE_B_PORT=$((BENCH_PORT + 2))
        URL="http://127.0.0.1:$BENCH_LB_PORT"
        INSTANCE_URLS="http://127.0.0.1:$BENCH_CORE_PORT,http://127.0.0.1:$BENCH_CORE_B_PORT"
        CORES=(core core-b)
    else
        export BENCH_CORE_PORT="$BENCH_PORT" BENCH_LB_PORT="" BENCH_CORE_B_PORT=""
        URL="http://127.0.0.1:$BENCH_CORE_PORT"
        INSTANCE_URLS="$URL"
        CORES=(core)
    fi
    if [[ -n "$BENCH_UI" ]]; then export BENCH_UI_ENGINE="nicegui,react"; else export BENCH_UI_ENGINE="nicegui"; fi
}

save_conf() {
    mkdir -p "$STATE"
    chmod 700 "$STATE"
    {
        echo "# bench '$NAME' — written by bench.sh (non-secret settings; credentials are in core.env/db.env)"
        printf 'BENCH_HA=%q\nBENCH_PORT=%q\nBENCH_UI=%q\n' "$BENCH_HA" "$BENCH_PORT" "$BENCH_UI"
        # A loop, not `printf '%q '`: printf with no arguments still formats once, which
        # would store one empty plugin path for an empty list.
        printf 'BENCH_PLUGINS=('
        local p
        for p in "${BENCH_PLUGINS[@]+"${BENCH_PLUGINS[@]}"}"; do printf '%q ' "$p"; done
        printf ')\n'
    } >"$CONF.tmp"
    if ! cmp -s "$CONF.tmp" "$CONF" 2>/dev/null; then mv "$CONF.tmp" "$CONF"; else rm -f "$CONF.tmp"; fi
}

compose() {
    local files=(-f "$BENCH_DIR/compose.yml")
    [[ "$BENCH_HA" == 1 ]] && files+=(-f "$BENCH_DIR/compose.ha.yml")
    [[ -f "$OVERRIDE" ]] && files+=(-f "$OVERRIDE")
    docker compose -p "$NAME" --project-directory "$BENCH_DIR" "${files[@]}" "$@"
}

require_state() {
    [[ -f "$STATE/core.env" ]] || die "bench '$NAME' has no state in $STATE — run 'up' first"
}

# One plugin path per line; prints nothing at all for an empty list (a bare
# `printf '%s\n'` would emit an empty line that mapfile reads as a plugin "").
plugins() {
    local p
    for p in "${BENCH_PLUGINS[@]+"${BENCH_PLUGINS[@]}"}"; do printf '%s\n' "$p"; done
}

# ---------------------------------------------------------------------------
# ownership guard: every bench resource carries the label lyndrix.bench=<name>
# (compose.yml). The bench removes things by compose project (down/up
# --remove-orphans/reset); before it does, refuse when the project holds anything
# that is not labelled as this bench's own.
# ---------------------------------------------------------------------------
docker_ids() {  # $1 = container|volume|network, rest = docker --filter arguments
    local kind="$1"; shift
    case "$kind" in
        container) docker ps -aq "$@" ;;
        volume) docker volume ls -q "$@" ;;
        network) docker network ls -q "$@" ;;
    esac | sort
}
project_filter() { printf '%s\n' --filter "label=com.docker.compose.project=$NAME"; }
bench_filter() { project_filter; printf '%s\n' --filter "label=lyndrix.bench=$NAME"; }

guard_project() {
    local kind all own pf bf
    mapfile -t pf < <(project_filter)
    mapfile -t bf < <(bench_filter)
    for kind in container volume network; do
        all="$(docker_ids "$kind" "${pf[@]}")"
        own="$(docker_ids "$kind" "${bf[@]}")"
        [[ "$all" == "$own" ]] || die "compose project '$NAME' already contains $kind(s) that are not bench resources (label lyndrix.bench=$NAME missing): $(comm -23 <(printf '%s\n' "$all") <(printf '%s\n' "$own") | tr '\n' ' '). Refusing to touch it; pick another --name."
    done
}

db_sql() {  # stdin → mariadb in the db container (credentials from the container's own env)
    compose exec -T db sh -c 'MYSQL_PWD="$MARIADB_PASSWORD" exec mariadb -u"$MARIADB_USER" "$MARIADB_DATABASE" '"$*"
}

running() { [[ -n "$(compose ps --status running -q "$@" 2>/dev/null)" ]]; }

show_log_tail() {
    local log
    log="$(compose logs --no-color --tail 2000 "${CORES[@]}" 2>&1 || true)"
    echo "---- errors in the core log (${CORES[*]}, last 25) ----" >&2
    grep -E "ERROR|CRITICAL|Traceback|Error:" <<<"$log" | tail -25 >&2 || true
    echo "---- last log lines ----" >&2
    tail -25 <<<"$log" >&2
    echo "---- end of log; full log: docker/bench/bench.sh --name $NAME logs ----" >&2
}

# ---------------------------------------------------------------------------
# plugin_states sync: rows must carry the mounted version, be active, and rows of
# plugins that are no longer mounted must be inactive (else a cluster-mode core
# downloads them). Returns 0 when it changed something.
# ---------------------------------------------------------------------------
sync_plugin_states() {
    local exists="" rows sql
    for _ in $(seq 1 20); do
        exists="$(echo "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = DATABASE() AND table_name = 'plugin_states';" | db_sql -N -B 2>/dev/null)" && break
        exists=""
        sleep 2
    done
    [[ -n "$exists" ]] || die "the bench database does not answer (bench.sh logs db)"
    if [[ "$exists" != 1 ]]; then
        echo "  plugin_states: table not there yet (first boot) — plugins are enabled through the API after boot"
        return 1
    fi
    rows="$(echo "SELECT module_id, is_active, installed_version, desired_version, repo_url, auto_update FROM plugin_states;" | db_sql -N -B)"
    mapfile -t _plist < <(plugins)
    sql="$(printf '%s\n' "$rows" | "${HELPER[@]}" sync-sql "${_plist[@]+"${_plist[@]}"}")"
    if [[ -z "$sql" ]]; then
        echo "  plugin_states: in sync"
        return 1
    fi
    if running "${CORES[@]}"; then
        say "stopping the core(s) to rewrite plugin_states"
        compose stop "${CORES[@]}"
    fi
    printf '%s\n' "$sql" | db_sql
    return 0
}

wait_ready() {  # $@ = instance URLs
    if ! "${HELPER[@]}" wait-ready "$TIMEOUT" "$@"; then
        show_log_tail
        die "bench '$NAME' did not become ready (see above). Typical causes: docs/plugin-test-bench.md#troubleshooting"
    fi
}

# ---------------------------------------------------------------------------
# commands
# ---------------------------------------------------------------------------
cmd_up() {  # $1 = 1 → always restart the cores (sync-plugins)
    local force_restart="${1:-0}"
    load_conf
    guard_project
    save_conf
    "${HELPER[@]}" secrets "$STATE"
    mapfile -t _plist < <(plugins)
    say "bench '$NAME' ($([[ $BENCH_HA == 1 ]] && echo "HA: 2 cores + LB" || echo single)), ${#_plist[@]} plugin(s)"
    if ((${#_plist[@]})) || [[ -n "$BENCH_UI" ]]; then
        "${HELPER[@]}" override "$OVERRIDE" "$BENCH_HA" "$BENCH_UI" "${_plist[@]+"${_plist[@]}"}"
    else
        rm -f "$OVERRIDE"
    fi

    if ((OPT_BUILD)) || ! docker image inspect "lyndrix-bench-core:$NAME" >/dev/null 2>&1; then
        say "building core image lyndrix-bench-core:$NAME from $REPO_ROOT"
        compose build core
    fi

    say "database + vault"
    compose up -d --remove-orphans --wait db vault

    local changed=0
    if sync_plugin_states; then changed=1; fi

    local first_url="${INSTANCE_URLS%%,*}"
    if ((force_restart)) && ((changed == 0)) && running "${CORES[@]}"; then
        say "restarting the core(s)"
        compose restart "${CORES[@]}"
    fi
    say "core$([[ $BENCH_HA == 1 ]] && echo " a")"
    compose up -d core
    wait_ready "$first_url"
    if [[ "$BENCH_HA" == 1 ]]; then
        # Instance b starts after a is ready: a alone initialises Vault and the schema.
        say "core b + load balancer"
        compose up -d core-b lb
        wait_ready "${INSTANCE_URLS##*,}" "$URL"
    fi

    if ((${#_plist[@]})); then
        say "plugins"
        if ! "${HELPER[@]}" ensure "$STATE/core.env" "$TIMEOUT" "$INSTANCE_URLS" "${_plist[@]}"; then
            show_log_tail
            die "plugins did not become active (see above)"
        fi
    fi
    say "bench '$NAME' is up — $URL  (API docs: $URL/docs$([[ -n $BENCH_UI ]] && echo ", shell: $URL/app/"))"
    "${HELPER[@]}" summary "$STATE/core.env" "$INSTANCE_URLS" "${_plist[@]+"${_plist[@]}"}"
    echo "  token: docker/bench/bench.sh --name $NAME token   |   state: $STATE"
}

cmd_down() {
    load_conf
    require_state
    guard_project
    say "stopping bench '$NAME' (volumes and credentials are kept)"
    compose --profile test down --remove-orphans
}

cmd_reset() {
    load_conf
    guard_project
    local vols bf
    mapfile -t bf < <(bench_filter)
    vols="$(docker volume ls -q "${bf[@]}" | tr '\n' ' ')"
    echo "reset of bench '$NAME' deletes:"
    echo "  containers + network of compose project '$NAME'"
    echo "  volumes: ${vols:-<none>}  (database, Vault data, core storage + Vault key file, pip cache)"
    echo "  generated credentials: $STATE/core.env, $STATE/db.env"
    ((OPT_PURGE)) && echo "  --purge: image lyndrix-bench-core:$NAME and the whole state dir $STATE"
    echo "  NOT touched: the mounted plugin checkouts, other benches"
    if ((!OPT_YES)); then
        [[ -t 0 ]] || die "refusing to reset without --yes (stdin is not a terminal)"
        read -r -p "type the bench name to confirm: " answer
        [[ "$answer" == "$NAME" ]] || die "aborted"
    fi
    if [[ -f "$STATE/core.env" ]]; then
        compose --profile test down -v --remove-orphans
    else
        # No credentials left: remove by label (compose needs the env files to parse);
        # the bench label is part of every filter, the project label alone never suffices.
        docker ps -aq "${bf[@]}" | xargs -r docker rm -f >/dev/null
        # shellcheck disable=SC2086  # ids, word splitting intended
        [[ -z "$vols" ]] || docker volume rm $vols >/dev/null
        docker network ls -q "${bf[@]}" | xargs -r docker network rm >/dev/null
    fi
    rm -f "$STATE/core.env" "$STATE/db.env" "$OVERRIDE"
    if ((OPT_PURGE)); then
        docker image rm "lyndrix-bench-core:$NAME" >/dev/null 2>&1 || true
        rm -rf "$STATE"
    fi
    say "bench '$NAME' reset"
}

cmd_status() {
    load_conf
    require_state
    compose ps --format 'table {{.Service}}\t{{.State}}\t{{.Status}}\t{{.Ports}}'
    mapfile -t _plist < <(plugins)
    "${HELPER[@]}" summary "$STATE/core.env" "$INSTANCE_URLS" "${_plist[@]+"${_plist[@]}"}"
}

cmd_logs() {
    load_conf
    require_state
    if ((${#REST[@]})); then compose logs "${REST[@]}"; else compose logs --tail 200; fi
}

cmd_token() { load_conf; require_state; "${HELPER[@]}" token "$STATE/core.env" "$URL"; }

cmd_env() {
    load_conf
    require_state
    local token
    token="$("${HELPER[@]}" token "$STATE/core.env" "$URL")"
    printf 'export LYNDRIX_BENCH_URL=%q\nexport LYNDRIX_BENCH_TOKEN=%q\n' "$URL" "$token"
}

cmd_api() {
    load_conf
    require_state
    ((${#REST[@]} >= 2)) || die "usage: api METHOD PATH [JSON]"
    "${HELPER[@]}" api "$STATE/core.env" "$URL" "${REST[@]}"
}

cmd_sql() {
    load_conf
    require_state
    if ((${#REST[@]})); then
        printf '%s\n' "${REST[*]}" | db_sql -t
    elif [[ -t 0 ]]; then
        compose exec db sh -c 'MYSQL_PWD="$MARIADB_PASSWORD" exec mariadb -u"$MARIADB_USER" "$MARIADB_DATABASE"'
    else
        db_sql -t
    fi
}

cmd_test() {
    load_conf
    ((${#REST[@]} >= 1)) || die "usage: test <plugin-dir> [pytest args]"
    local src
    src="$(cd "${REST[0]}" 2>/dev/null && pwd)" || die "test: ${REST[0]}: no such directory"
    [[ -d "$src/tests" ]] || die "test: $src has no tests/ directory"
    guard_project
    "${HELPER[@]}" secrets "$STATE" >/dev/null  # compose needs the env files even for the tester
    if ((OPT_BUILD)) || ! docker image inspect "lyndrix-bench-core:$NAME" >/dev/null 2>&1; then
        say "building core image lyndrix-bench-core:$NAME"
        compose build core
    fi
    say "pytest $(basename "$src") in lyndrix-bench-core:$NAME"
    BENCH_TEST_SRC="$src" compose --profile test run --rm --no-deps -T tester "${REST[@]:1}"
}

cmd_selftest() {
    # Own bench name + port so it never touches the developer's bench.
    local name="${NAME}-selftest" port=$(( ${OPT_PORT:-18650} ))
    local self=("$BENCH_DIR/bench.sh" --name "$name" --timeout "$TIMEOUT")
    local ha=()
    [[ "$OPT_HA" == 1 ]] && ha=(--ha)
    local sstate="$REPO_ROOT/.dev/bench/$name"
    local fail=0
    check() {  # check "description" command...
        local what="$1"; shift
        if "$@"; then echo "  PASS  $what"; else echo "  FAIL  $what"; fail=1; fi
    }
    say "selftest: bench '$name' on 127.0.0.1:$port ${ha[*]:-}"
    "${self[@]}" reset --purge --yes >/dev/null 2>&1 || true
    # The probe plugin is copied into the bench state so the version bump below
    # never edits the repository.
    mkdir -p "$sstate"
    rm -rf "$sstate/probe"
    cp -r "$BENCH_DIR/fixtures/bench_probe" "$sstate/probe"

    "${self[@]}" --port "$port" "${ha[@]}" --plugin "$sstate/probe" up || { echo "  FAIL  up"; fail=1; }
    local first_url
    if [[ "$OPT_HA" == 1 ]]; then first_url="http://127.0.0.1:$((port + 1))"; else first_url="http://127.0.0.1:$port"; fi
    local base="http://127.0.0.1:$port"
    check "ready" curl -fsS -o /dev/null "$base/api/ready"
    local token
    token="$("${self[@]}" token)" || token=""
    check "login token" test -n "$token"
    check "authenticated GET /api/auth/me" \
        sh -c "curl -fsS -H 'Authorization: Bearer $token' '$base/api/auth/me' | grep -q '\"admin\"'"
    check "probe plugin route answers 0.1.0" \
        sh -c "curl -fsS -H 'Authorization: Bearer $token' '$base/api/plugins/lyndrix.plugin.bench_probe/ping' | grep -q '\"0.1.0\"'"
    check "unauthenticated plugin route is refused" \
        sh -c "test \"\$(curl -s -o /dev/null -w '%{http_code}' '$base/api/plugins/lyndrix.plugin.bench_probe/ping')\" = 401"

    local before after
    before="$(docker ps -q --filter "label=lyndrix.bench=$name" | sort | xargs docker inspect -f '{{.Id}} {{.State.StartedAt}}')"
    "${self[@]}" up >/dev/null || fail=1
    after="$(docker ps -q --filter "label=lyndrix.bench=$name" | sort | xargs docker inspect -f '{{.Id}} {{.State.StartedAt}}')"
    check "second up is a no-op (same containers, not restarted)" test "$before" = "$after"

    sed -i 's/version="0.1.0"/version="0.1.1"/' "$sstate/probe/entrypoint.py"
    "${self[@]}" sync-plugins >/dev/null || fail=1
    check "version bump picked up by sync-plugins" \
        sh -c "curl -fsS -H 'Authorization: Bearer $token' '$base/api/plugins/lyndrix.plugin.bench_probe/ping' | grep -q '\"0.1.1\"'"
    check "plugin_states row carries 0.1.1" \
        sh -c "'$BENCH_DIR/bench.sh' --name '$name' sql \"SELECT installed_version, desired_version, is_active FROM plugin_states WHERE module_id='lyndrix.plugin.bench_probe'\" | grep -Eq '0\.1\.1 +\| +0\.1\.1 +\| +1'"

    "${self[@]}" down >/dev/null || fail=1
    "${self[@]}" up >/dev/null || fail=1
    check "down + up keeps data (old session token still valid)" \
        sh -c "curl -fsS -o /dev/null -H 'Authorization: Bearer $token' '$base/api/auth/me'"
    check "instance $first_url ready after restart" curl -fsS -o /dev/null "$first_url/api/ready"

    # Empty plugin list (regression: `up`/`status`/`sync-plugins` used to hand the helper
    # one empty plugin path). The probe is unmounted, so its row is deactivated.
    check "up --no-plugins works" "${self[@]}" --no-plugins up
    check "stored plugin list is empty" grep -qx 'BENCH_PLUGINS=()' "$sstate/bench.conf"
    check "status works without plugins" "${self[@]}" status
    check "sync-plugins works without plugins" "${self[@]}" sync-plugins
    check "probe route is gone after --no-plugins" \
        sh -c "test \"\$(curl -s -o /dev/null -w '%{http_code}' -H 'Authorization: Bearer $token' '$base/api/plugins/lyndrix.plugin.bench_probe/ping')\" != 200"
    check "a --name outside the lxbench prefix is refused" \
        sh -c "! '$BENCH_DIR/bench.sh' --name other status >/dev/null 2>&1"

    "${self[@]}" reset --purge --yes >/dev/null || fail=1
    check "reset removed every container, volume and network of the bench" \
        sh -c "test -z \"\$(docker ps -aq --filter label=lyndrix.bench=$name)\" && test -z \"\$(docker volume ls -q --filter label=lyndrix.bench=$name)\" && test -z \"\$(docker network ls -q --filter label=lyndrix.bench=$name)\""
    if ((fail)); then die "selftest FAILED"; fi
    say "selftest passed"
}

case "$CMD" in
    up) cmd_up 0 ;;
    sync-plugins) cmd_up 1 ;;
    down) cmd_down ;;
    reset) cmd_reset ;;
    status) cmd_status ;;
    logs) cmd_logs ;;
    token|login) cmd_token ;;
    env) cmd_env ;;
    api) cmd_api ;;
    sql) cmd_sql ;;
    test) cmd_test ;;
    selftest) cmd_selftest ;;
    help) usage ;;
    *) usage; exit 1 ;;
esac
