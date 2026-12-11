#!/usr/bin/env python3
"""Helper for docker/bench/bench.sh — stdlib only, runs on the host.

bench.sh does the docker compose orchestration; everything that needs JSON,
HTTP or a little parsing lives here:

  secrets STATE_DIR                 create core.env / db.env once (mode 600, never printed)
  manifest PLUGIN_DIR               print the static manifest of a plugin checkout as JSON
  override OUT HA UI PLUGIN...      write the compose override with the plugin/UI mounts
  sync-sql PLUGIN...                read plugin_states rows (TSV) on stdin, print the SQL that
                                    makes them match the mounted plugins (changes go to stderr)
  wait-ready TIMEOUT URL...         wait until every instance answers GET /api/ready with 200
  ensure ENV TIMEOUT URLS PLUGIN... enable the mounted plugins in dependency order and wait
                                    until each is active with the mounted version everywhere
  summary ENV URLS PLUGIN...        one line per instance and plugin
  token ENV URL                     log in as the bench admin, print the session token
  api ENV URL METHOD PATH [BODY]    authenticated call (session token), prints the JSON answer

URLS is a comma-separated list of instance base URLs (first = the one used for writes).
"""

from __future__ import annotations

import ast
import json
import os
import re
import secrets
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

# ---------------------------------------------------------------------------
# small utilities
# ---------------------------------------------------------------------------


def die(msg: str, code: int = 1) -> None:
    print(f"bench: {msg}", file=sys.stderr)
    sys.exit(code)


def read_env(path: str) -> dict:
    values: dict = {}
    for line in Path(path).read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip()
    return values


def http(method: str, url: str, *, headers: dict | None = None, body=None, timeout: float = 10.0):
    """Return ``(status, parsed_json_or_text)``; ``status`` 0 = not reachable."""
    data = None
    hdrs = {"Accept": "application/json"}
    if headers:
        hdrs.update(headers)
    if body is not None:
        data = json.dumps(body).encode()
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            status = resp.status
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        status = exc.code
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        return 0, str(exc)
    try:
        return status, json.loads(raw.decode() or "null")
    except ValueError:
        return status, raw.decode(errors="replace")


def system_headers(env: dict) -> dict:
    # The bench's own control calls use the system API key (never printed).
    return {"X-API-Key": env["LYNDRIX_SYSTEM_API_KEY"]}


def login(env: dict, base: str) -> str:
    deadline = time.time() + 30
    while True:
        status, data = http(
            "POST",
            f"{base}/api/auth/login",
            body={"username": env["LYNDRIX_ADMIN_USER"], "password": env["LYNDRIX_ADMIN_PASSWORD"]},
        )
        if status == 200 and isinstance(data, dict) and data.get("token"):
            return data["token"]
        # 503/429 carry Retry-After: the identity chain may still be warming up.
        if status in (0, 429, 503) and time.time() < deadline:
            time.sleep(2)
            continue
        die(f"login at {base} failed: HTTP {status} {str(data)[:200]}")


# ---------------------------------------------------------------------------
# secrets
# ---------------------------------------------------------------------------


def cmd_secrets(state_dir: str) -> None:
    state = Path(state_dir)
    state.mkdir(parents=True, exist_ok=True)
    os.chmod(state, 0o700)
    core_env, db_env = state / "core.env", state / "db.env"
    if core_env.exists() and db_env.exists():
        return
    tok = lambda: secrets.token_urlsafe(32)  # noqa: E731 - 43 url-safe chars, no quoting issues
    db_password = tok()
    core = {
        "ENV_TYPE": "dev",
        "LOG_LEVEL": "INFO",
        "STORAGE_SECRET": tok(),
        "LYNDRIX_ADMIN_USER": "admin",
        "LYNDRIX_ADMIN_PASSWORD": tok(),
        "LYNDRIX_MASTER_KEY": tok(),
        "LYNDRIX_SYSTEM_API_KEY": tok(),
        "LYNDRIX_PLUGINS_AUTO_UPDATE": "false",
        "DB_HOST": "db",
        "DB_NAME": "lyndrix",
        "DB_USER": "lyndrix",
        "DB_PASSWORD": db_password,
        "VAULT_URL": "http://vault:8200",
    }
    db = {
        "MARIADB_ROOT_PASSWORD": tok(),
        "MARIADB_DATABASE": "lyndrix",
        "MARIADB_USER": "lyndrix",
        "MARIADB_PASSWORD": db_password,
    }
    header = "# Generated by docker/bench/bench.sh for a local throwaway bench. Never commit, never share.\n"
    for path, values in ((core_env, core), (db_env, db)):
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(header + "".join(f"{k}={v}\n" for k, v in values.items()))
    print("bench: generated new random credentials (core.env, db.env, mode 600)")


# ---------------------------------------------------------------------------
# manifest (static read, no import — the host has no core on the path)
# ---------------------------------------------------------------------------


def _resolve(node, names: dict):
    if isinstance(node, ast.Name) and node.id in names:
        return _resolve(names[node.id], names)
    if isinstance(node, ast.List):
        return [_resolve(e, names) for e in node.elts]
    if isinstance(node, ast.Tuple):
        return tuple(_resolve(e, names) for e in node.elts)
    if isinstance(node, ast.Dict):
        return {_resolve(k, names): _resolve(v, names) for k, v in zip(node.keys, node.values)}
    if isinstance(node, ast.Call) and getattr(node.func, "id", None) in ("dict", "ModuleDependency"):
        return {kw.arg: _resolve(kw.value, names) for kw in node.keywords}
    return ast.literal_eval(node)


def read_manifest(plugin_dir: str) -> dict:
    root = Path(plugin_dir)
    entry = root / "entrypoint.py"
    if not entry.is_file():
        die(f"{plugin_dir}: no entrypoint.py — not a plugin checkout")
    tree = ast.parse(entry.read_text(), filename=str(entry))
    names: dict = {}
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
            names[stmt.targets[0].id] = stmt.value
        elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.value is not None:
            names[stmt.target.id] = stmt.value
    call = None
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", None)) == "ModuleManifest":
            call = node
            break
    if call is None:
        die(f"{entry}: no ModuleManifest(...) call found")
    fields: dict = {}
    for kw in call.keywords:
        if kw.arg in ("id", "name", "version", "repo_url", "auto_enable_on_install", "dependencies", "placement"):
            try:
                fields[kw.arg] = _resolve(kw.value, names)
            except (ValueError, TypeError, SyntaxError):
                fields[kw.arg] = None
    for key in ("id", "version"):
        if not isinstance(fields.get(key), str) or not fields[key]:
            die(f"{entry}: manifest '{key}' must be a literal string (or a module-level constant)")
    deps = []
    for dep in fields.get("dependencies") or []:
        dep_id = dep.get("id") if isinstance(dep, dict) else None
        if isinstance(dep_id, str):
            deps.append(dep_id)
    repo_url = fields.get("repo_url") if isinstance(fields.get("repo_url"), str) else None
    # Folder name = what the core's installer would use (repo name, '-' → '_'), so the
    # core finds the row's folder and never tries to rename a bind mount (EBUSY).
    if repo_url:
        folder = repo_url.rstrip("/").rsplit("/", 1)[-1].removesuffix(".git")
    else:
        folder = fields["id"]
    folder = re.sub(r"[^A-Za-z0-9_]", "_", folder)
    return {
        "dir": str(root.resolve()),
        "id": fields["id"],
        "name": fields.get("name") or fields["id"],
        "version": fields["version"],
        "repo_url": repo_url,
        "auto_enable": bool(fields.get("auto_enable_on_install")),
        "dependencies": deps,
        "placement": fields.get("placement") or "any",
        "folder": folder,
    }


def load_plugins(dirs: list[str]) -> list[dict]:
    if any(not d for d in dirs):
        die("an empty plugin path was passed to the helper (internal error)")
    plugins = [read_manifest(d) for d in dirs]
    seen: dict = {}
    for p in plugins:
        for key in ("id", "folder"):
            other = seen.get((key, p[key]))
            if other:
                die(f"two mounted plugins share the {key} '{p[key]}': {other} and {p['dir']}")
            seen[(key, p[key])] = p["dir"]
    return dependency_order(plugins)


def dependency_order(plugins: list[dict]) -> list[dict]:
    by_id = {p["id"]: p for p in plugins}
    ordered: list[dict] = []
    state: dict = {}

    def visit(p):
        if state.get(p["id"]) == "done":
            return
        if state.get(p["id"]) == "visiting":
            die(f"dependency cycle at {p['id']}")
        state[p["id"]] = "visiting"
        for dep in p["dependencies"]:
            if dep in by_id:
                visit(by_id[dep])
        state[p["id"]] = "done"
        ordered.append(p)

    for p in plugins:
        visit(p)
    return ordered


def cmd_manifest(plugin_dir: str) -> None:
    print(json.dumps(read_manifest(plugin_dir), indent=2))


# ---------------------------------------------------------------------------
# compose override (plugin + UI mounts)
# ---------------------------------------------------------------------------


def cmd_override(out: str, ha: str, ui: str, dirs: list[str]) -> None:
    plugins = load_plugins(dirs)
    mounts = []
    for p in plugins:
        # Read-only: the core must not write __pycache__/vendor into the developer's checkout.
        mounts.append((p["dir"], f"/app/plugins/{p['folder']}"))
    if ui:
        if not (Path(ui) / "index.html").is_file():
            die(f"--ui {ui}: no index.html (expected a built lyndrix-ui dist directory)")
        mounts.append((str(Path(ui).resolve()), "/app/ui_dist"))
    services = ["core", "core-b"] if ha == "1" else ["core"]
    lines = ["# Generated by docker/bench/bench.sh from the bench's plugin list. Do not edit.", "services:"]
    for svc in services:
        lines.append(f"  {svc}:")
        if not mounts:
            lines.append("    volumes: []")
            continue
        lines.append("    volumes:")
        for src, target in mounts:
            lines += [
                "      - type: bind",
                f"        source: {json.dumps(src)}",
                f"        target: {target}",
                "        read_only: true",
            ]
    content = "\n".join(lines) + "\n"
    path = Path(out)
    if not path.exists() or path.read_text() != content:  # unchanged file → compose sees no change
        path.write_text(content)
    for p in plugins:
        deps = f"  (needs {', '.join(p['dependencies'])})" if p["dependencies"] else ""
        print(f"  plugin  {p['id']:<42} {p['version']:<10} {p['dir']} -> plugins/{p['folder']}{deps}")


# ---------------------------------------------------------------------------
# plugin_states sync
# ---------------------------------------------------------------------------


def _q(value) -> str:
    if value is None:
        return "NULL"
    return "'" + str(value).replace("\\", "\\\\").replace("'", "''") + "'"


def cmd_sync_sql(dirs: list[str]) -> None:
    """stdin: ``module_id<TAB>is_active<TAB>installed<TAB>desired<TAB>repo_url<TAB>auto_update`` rows."""
    plugins = load_plugins(dirs)
    rows: dict = {}
    for line in sys.stdin.read().splitlines():
        if not line.strip():
            continue
        cols = (line.split("\t") + [""] * 6)[:6]
        cols = [None if c == "NULL" else c for c in cols]
        rows[cols[0]] = {
            "is_active": cols[1] == "1",
            "installed": cols[2],
            "desired": cols[3],
            "repo_url": cols[4],
            "auto_update": cols[5] == "1",
        }
    statements = []
    mounted = set()
    for p in plugins:
        mid = p["id"]
        mounted.add(mid)
        row = rows.get(mid)
        if row is None:
            statements.append(
                "INSERT INTO plugin_states (module_id, is_active, installed_version, desired_version, repo_url, auto_update) "
                f"VALUES ({_q(mid)}, 1, {_q(p['version'])}, {_q(p['version'])}, {_q(p['repo_url'])}, 0);"
            )
            print(f"  plugin_states: {mid} new row, {p['version']}, active", file=sys.stderr)
            continue
        changes = []
        if row["installed"] != p["version"] or row["desired"] != p["version"]:
            changes.append(f"version {row['installed']}/{row['desired']} -> {p['version']}")
        if not row["is_active"]:
            changes.append("inactive -> active")
        if row["auto_update"]:
            changes.append("auto_update off")
        if p["repo_url"] and row["repo_url"] != p["repo_url"]:
            changes.append("repo_url")
        if changes:
            repo = f", repo_url = {_q(p['repo_url'])}" if p["repo_url"] else ""
            statements.append(
                f"UPDATE plugin_states SET is_active = 1, installed_version = {_q(p['version'])}, "
                f"desired_version = {_q(p['version'])}, auto_update = 0{repo} WHERE module_id = {_q(mid)};"
            )
            print(f"  plugin_states: {mid} {', '.join(changes)}", file=sys.stderr)
    # A row of a plugin that is no longer mounted: in cluster mode an active row
    # without a folder makes every core download the plugin from repo_url at boot.
    for mid, row in rows.items():
        if mid not in mounted and row["is_active"]:
            statements.append(f"UPDATE plugin_states SET is_active = 0 WHERE module_id = {_q(mid)};")
            print(f"  plugin_states: {mid} not mounted -> inactive", file=sys.stderr)
    if statements:
        print("\n".join(statements))


# ---------------------------------------------------------------------------
# readiness, plugin activation, summary
# ---------------------------------------------------------------------------


def cmd_wait_ready(timeout: float, urls: list[str]) -> None:
    deadline = time.time() + timeout
    pending = list(urls)
    last: dict = {}
    while pending and time.time() < deadline:
        for url in list(pending):
            status, data = http("GET", f"{url}/api/ready", timeout=4)
            last[url] = (status, data)
            if status == 200:
                pending.remove(url)
                iid = data.get("instance_id") if isinstance(data, dict) else "?"
                print(f"  ready   {url}  instance={iid}")
        if pending:
            time.sleep(2)
    if pending:
        for url in pending:
            status, data = last.get(url, (0, "no answer"))
            reasons = data.get("reasons") if isinstance(data, dict) else data
            print(f"bench: NOT READY after {int(timeout)}s: {url} -> HTTP {status} {reasons}", file=sys.stderr)
        sys.exit(1)


def _plugin_list(env: dict, url: str) -> dict | None:
    status, data = http("GET", f"{url}/api/plugins", headers=system_headers(env))
    if isinstance(data, dict):  # {"status", "count", "plugins": [...]}
        data = data.get("plugins")
    if status != 200 or not isinstance(data, list):
        return None
    return {p.get("id"): p for p in data if isinstance(p, dict)}


def _matches(entry: dict | None, plugin: dict) -> bool:
    return (
        entry is not None
        and entry.get("status") == "active"
        and str(entry.get("version", "")).lstrip("vV") == plugin["version"].lstrip("vV")
    )


def cmd_ensure(env_path: str, timeout: float, urls: list[str], dirs: list[str]) -> None:
    env = read_env(env_path)
    plugins = load_plugins(dirs)
    if not plugins:
        return
    by_id = {p["id"]: p for p in plugins}
    deadline = time.time() + timeout
    enabled: set = set()
    views: dict = {}
    broken_since: dict = {}
    while True:
        views = {url: _plugin_list(env, url) for url in urls}
        done = all(view is not None and all(_matches(view.get(p["id"]), p) for p in plugins) for view in views.values())
        if done:
            return
        lead = views.get(urls[0]) or {}
        # Enable in dependency order: a dependant is only switched on once its host is active.
        for p in plugins:
            entry = lead.get(p["id"])
            if entry is None or entry.get("is_active") or p["id"] in enabled:
                continue
            if not all(_matches(lead.get(d), by_id[d]) for d in p["dependencies"] if d in by_id):
                break
            status, data = http("POST", f"{urls[0]}/api/plugins/{p['id']}/enable", headers=system_headers(env), timeout=60)
            if status >= 300 or status == 0:
                print(f"bench: enabling {p['id']} answered HTTP {status}: {str(data)[:300]}", file=sys.stderr)
            else:
                print(f"  enabled {p['id']}")
            enabled.add(p["id"])
            break  # re-read the state before the next one
        # An import error or a setup that raised does not heal by waiting: give up after 30 s
        # instead of the full timeout.
        now = time.time()
        for url, view in views.items():
            for p in plugins:
                entry = (view or {}).get(p["id"])
                key = (url, p["id"])
                # Not loaded at all (import error) or setup raised after the enable.
                if entry is None or (entry.get("status") == "failed" and (entry.get("is_active") or p["id"] in enabled)):
                    broken_since.setdefault(key, now)
                else:
                    broken_since.pop(key, None)
        if now > deadline or any(now - t > 30 for t in broken_since.values()):
            break
        time.sleep(2)
    waited = int(time.time() - (deadline - timeout))
    print(f"bench: plugins not active with the mounted version (gave up after {waited}s):", file=sys.stderr)
    for url, view in views.items():
        for p in plugins:
            entry = (view or {}).get(p["id"])
            if _matches(entry, p):
                continue
            if entry is None:
                state = "not loaded (check the core log for an import error)"
            else:
                state = f"status={entry.get('status')} version={entry.get('version')} active={entry.get('is_active')}"
                if entry.get("error_message"):
                    state += f" error={entry['error_message']}"
            print(f"  {url}  {p['id']} (mounted {p['version']}): {state}", file=sys.stderr)
    sys.exit(1)


def cmd_summary(env_path: str, urls: list[str], dirs: list[str]) -> None:
    env = read_env(env_path)
    plugins = load_plugins(dirs)
    for url in urls:
        status, data = http("GET", f"{url}/api/ready", timeout=4)
        if isinstance(data, dict):
            state = "ready" if status == 200 else f"NOT ready {data.get('reasons')}"
            print(f"  instance {data.get('instance_id', '?'):<22} {url:<26} {state} mode={data.get('mode')} leader={data.get('leader')}")
        else:
            print(f"  instance {'?':<22} {url:<26} unreachable")
            continue
        view = _plugin_list(env, url) or {}
        for p in plugins:
            entry = view.get(p["id"])
            if entry is None:
                print(f"    {p['id']:<44} mounted {p['version']:<8} NOT LOADED")
                continue
            # error_message can outlive a recovered problem (e.g. a dependency that was
            # missing at load time), so it is shown only for a plugin that is not active.
            extra = f" ({entry['error_message']})" if entry.get("error_message") and entry.get("status") != "active" else ""
            print(f"    {p['id']:<44} {entry.get('version'):<16} {entry.get('status')}{extra}")


def cmd_token(env_path: str, url: str) -> None:
    print(login(read_env(env_path), url))


def check_api_path(path: str) -> str:
    """The admin token is sent along, so ``path`` must be a path on the bench itself.

    ``f"{url}{path}"`` with ``@evil.example/x`` or ``.evil.example`` would otherwise
    change the host the request goes to.
    """
    if not path.startswith("/") or path.startswith("//") or "\\" in path or any(c.isspace() or ord(c) < 32 for c in path):
        die(f"api: PATH must be a plain path starting with a single '/', got {path!r} (the admin token is only sent to the bench)")
    return path


def cmd_api(env_path: str, url: str, method: str, path: str, body: str | None) -> None:
    check_api_path(path)
    env = read_env(env_path)
    token = login(env, url)
    payload = json.loads(body) if body else None
    status, data = http(method.upper(), f"{url}{path}", headers={"Authorization": f"Bearer {token}"}, body=payload, timeout=60)
    print(json.dumps(data, indent=2) if not isinstance(data, str) else data)
    if status == 0 or status >= 400:
        print(f"bench: HTTP {status}", file=sys.stderr)
        sys.exit(1)


def main(argv: list[str]) -> None:
    sys.stdout.reconfigure(line_buffering=True)  # keep stdout/stderr lines in order
    if not argv:
        die(__doc__ or "usage")
    cmd, args = argv[0], argv[1:]
    if cmd == "secrets":
        cmd_secrets(args[0])
    elif cmd == "manifest":
        cmd_manifest(args[0])
    elif cmd == "override":
        cmd_override(args[0], args[1], args[2], args[3:])
    elif cmd == "sync-sql":
        cmd_sync_sql(args)
    elif cmd == "wait-ready":
        cmd_wait_ready(float(args[0]), args[1:])
    elif cmd == "ensure":
        cmd_ensure(args[0], float(args[1]), args[2].split(","), args[3:])
    elif cmd == "summary":
        cmd_summary(args[0], args[1].split(","), args[2:])
    elif cmd == "token":
        cmd_token(args[0], args[1])
    elif cmd == "api":
        cmd_api(args[0], args[1], args[2], args[3], args[4] if len(args) > 4 else None)
    else:
        die(f"unknown helper command {cmd}")


if __name__ == "__main__":
    main(sys.argv[1:])
