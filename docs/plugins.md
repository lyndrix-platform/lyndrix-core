# Plugin Development Guide

This guide explains how to build plugins for Lyndrix Core and how the core runtime interacts with them.

---

## Plugin model

A Lyndrix plugin is a Python package inside `/app/plugins/<plugin_folder>` with an `entrypoint.py` module.

At minimum, a plugin provides:

- a `manifest`
- a `setup(ctx)` function

The manifest tells Lyndrix what the plugin is, what permissions it needs, and how it should behave during activation.

---

## Directory structure

### Minimal plugin

A simple, single-page plugin:

```text
app/plugins/my_plugin/
├── entrypoint.py           # manifest + lifecycle hooks
├── requirements.txt        # optional
├── vendor/                 # generated during install — do NOT commit this
├── assets/                 # optional static assets
└── locales/                # optional translation files, auto-registered
```

### Recommended structure for non-trivial plugins

For any plugin with persistent data, multiple UI pages, or business logic beyond a single page, it is **strongly recommended** to move all logic into an `./app/` sub-package and keep `entrypoint.py` as a thin wiring layer.

This is the pattern used by the reference implementation `lyndrix-plugin-server-manager`.

```text
app/plugins/my_plugin/
├── entrypoint.py           # manifest + lifecycle hooks only — no business logic
├── requirements.txt        # optional
├── vendor/                 # generated during install — do NOT commit this
├── assets/                 # optional static assets
├── locales/                # optional translation files
├── examples/               # optional: example YAML/JSON configs for operators
└── app/
    ├── __init__.py
    ├── model/              # data layer: ORM models, DB session helpers, external loaders
    ├── controller/         # business logic: service singletons, event handlers
    └── ui/                 # NiceGUI components: pages, widgets, dialogs
```

**Layer responsibilities:**

| Layer | Responsibility | Examples |
|---|---|---|
| `model/` | ORM models, DB session, external YAML/JSON loaders | `models.py`, `database.py`, `catalog.py` |
| `controller/` | Business logic, CRUD, service singletons, event emission | `service.py`, `configurator/` |
| `ui/` | NiceGUI pages, widgets, dialogs | `overview.py`, `widget.py` |

**Rules for the `./app/` pattern:**

- UI components must never write to the database directly — all DB access goes through the controller layer
- `entrypoint.py` must only contain: `manifest`, lifecycle hook functions (`setup`, `teardown`, `render_settings_ui`, `render_dashboard_widget`), and imports — no business logic, no inline UI components
- If your plugin holds state (DB sessions, caches, runtime configuration), expose a single service object from `app/controller/service.py` and import it where needed — avoid creating multiple instances
- Include an `examples/` directory if your plugin requires operator-provided configuration files (YAML, JSON) — this helps operators understand the expected format without reading source code

**Naming rules:**

- the folder name must be a valid Python identifier
- if a repository name contains `-`, Lyndrix normalizes it to `_` for imports
- `vendor/` is generated at install time — add it to your `.gitignore`

---

## Stable plugin API

Plugin code should import from `core.api` rather than from internal core modules.

```python
from core.api import __api_version__, ModuleManifest
```

Current stable API version:

- `__api_version__ = "1.15.0"`

The goal is to give plugin authors a stable surface even when the internal core structure evolves.

### Database integration

If your plugin needs persistent storage, use the `Base` and `db_instance` exported from `core.api`:

```python
from core.api import db_instance, Base
```

- Inherit your SQLAlchemy models from `Base` — this registers them with the shared metadata
- Use `db_instance.is_connected` to guard DB operations during setup
- Call your table bootstrap logic when the `db:connected` event fires (see *Event integration*)
- Never write raw SQL against the core database schema — only interact with tables your plugin owns

Example model:

```python
from core.api import Base
from sqlalchemy import Column, Integer, String

class MyRecord(Base):
    __tablename__ = "my_plugin_records"
    id = Column(Integer, primary_key=True)
    name = Column(String(255))
```

---

## Manifest fields

`ModuleManifest` supports the following fields:

| Field | Required | Description |
|---|---|---|
| `id` | ✅ | Unique plugin ID — typically `lyndrix.plugin.<name>` — must be stable across releases |
| `name` | ✅ | Display name shown in the marketplace and plugin manager |
| `version` | ✅ | Plugin version string — should match the git tag for installable releases |
| `description` | recommended | Short description shown in marketplace and plugin cards |
| `author` | recommended | Author name or organization |
| `icon` | recommended | Material icon name for the plugin card |
| `type` | ✅ | Use `PLUGIN` for user plugins |
| `ui_route` | if using NiceGUI | NiceGUI sidebar route mounted by the plugin |
| `react_ui` / `react_routes` | if using React | Whether the plugin ships a React bundle + its routes `[{path, label, icon, sidebar_visible}]`. Each route auto-registers a `plugin:<id>:route:<path>` permission. |
| `permissions.subscribe` | as needed | Topics the plugin may subscribe to — unauthorized access raises a `PermissionError` |
| `permissions.emit` | as needed | Topics the plugin may emit — unauthorized access raises a `PermissionError` |
| `permissions.vault_paths` | as needed | Additional Vault paths beyond the plugin's default namespace |
| `custom_permissions` | as needed | Fine-grained permissions the plugin declares (see below) — `[ManifestPermission]` |
| `roles` | as needed | Named permission bundles with optional group auto-mapping — `[ManifestRole]` |
| `settings_schema` | optional | Schema-driven settings rendered by core (`GET/PUT /api/plugins/<id>/settings`); fields of `kind: "action"` become buttons (see *Settings actions*) |
| `dependencies` | as needed | List of `{id, version_constraint}` entries for required plugins/modules |
| `min_core_version` | recommended | Minimum Lyndrix API version required by this plugin |
| `auto_enable_on_install` | recommended | Whether the plugin auto-activates on install — **default is `False`; the manifest defaults to not activating until configured** |
| `repo_url` | recommended | Source repository URL — used for update checks and marketplace metadata — must point to the canonical `lyndrix-platform` org URL |
| `notification_endpoints` | as needed | List of `NotificationEndpoint`s the plugin can route through the central [Notification Router](core-components/notification-router.md) |
| `panels` | optional | Floating, per-user pinnable shell windows rendered from the plugin's React bundle — `[{id, label, icon, description?, default_size?, permission?}]` (see *Panels*, API 1.11) |
| `kind` | optional | What the plugin is for: `app` (default), `connector`, `card`, `dashboard`, `notifier`, `service` or `theme`. Lower-cased and stripped; an unknown or malformed value is normalised to `app` instead of failing the manifest. Part of `PluginOut` (`GET /api/plugins`), so the plugin manager can filter by it (core 1.13) |
| `tags` | optional | Up to 12 filter keywords, each `[a-z0-9][a-z0-9-]{0,39}`; lower-cased, stripped, de-duplicated (order kept), invalid ones dropped. Part of `PluginOut` |
| `ai_instructions` | optional | Markdown the plugin hands to the AI assistant about itself (purpose, API paths, vocabulary, cautions; max 20 kB). Never served to shells — read through `core.api.module_registry` (API 1.11) |

**Kind and tags in the marketplace.** `GET /api/plugins/marketplace` entries carry `kind` and `tags`,
derived from the repository's GitHub topics: a topic `lyndrix-kind-<kind>` with an allowed kind sets
`kind` (the first one wins; none means `app`); every other topic becomes a tag (cleaned like manifest
tags). `lyndrix-kind-*` topics are never tags. The raw `topics` list stays as it was (the collection's
`plugins.json` already carries each repository's `topics`). Custom repositories report `kind: "app"`
and `tags: []`. For a plugin that is installed, the entry shows the `kind` and `tags` of the installed
manifest instead of the topics; the manifest is the source of truth once the code is on disk.

### Settings actions (API 1.6)

A `settings_schema` field with `kind: "action"` is rendered as a **button** in the core's plugin
settings dialog instead of a value. Clicking it calls `<method> /api/plugins/<id><action>` — a route
on the plugin's own router, so the plugin's permission gates apply — and shows the reply's `message`.
Nothing is stored in Vault for action fields; a `PUT /settings` naming one is rejected with 400.

```python
settings_schema=[
    {"key": "action_prune", "label": "Prune old heartbeats now", "kind": "action",
     "action": "/maintenance/prune", "category": "Maintenance",
     "description": "Runs the hourly retention job right away."},
    {"key": "action_delete_all", "label": "Delete ALL monitors", "kind": "action",
     "action": "/maintenance/delete-monitors/all", "confirm": True, "danger": True},
]
```

`confirm: true` asks before running, `danger: true` renders the button destructively, `method`
defaults to `POST` (`PUT`/`DELETE` allowed). The route should return JSON with a human-readable
`message` plus any counts; it runs with the caller's identity, so gate it with the plugin's
`api:write` (or a custom permission) exactly like any other mutating route.

### Permissions & roles (1.0)

Every plugin automatically gets `plugin:<id>`, `plugin:<id>:api:read` and
`plugin:<id>:api:write` in the permission catalog — no declaration needed. Guard
a route with the per-plugin id via the context helper (which namespaces it for
you):

```python
# in a route mounted through ctx.register_routes(...)
router.get("/things", dependencies=[Depends(ctx.require_permission("api:read"))])
```

Declare finer permissions and roles in the manifest:

```python
from core.api import ModuleManifest, ManifestPermission, ManifestRole

manifest = ModuleManifest(
    id="lyndrix.plugin.example",
    # ...
    custom_permissions=[
        ManifestPermission(id="api:apply", label="Apply changes", icon="bolt"),
    ],
    roles=[
        ManifestRole(
            id="admin", label="Example Administrator",
            # local suffixes are namespaced; already-qualified ids pass through
            permissions=["api:read", "api:write", "plugin:lyndrix.plugin.example:api:apply"],
            auto_map_groups=["INT_ADMIN"],   # applied once, ledger-guarded
        ),
    ],
)
```

- A **custom permission** `api:apply` becomes `plugin:<id>:api:apply` in the catalog and is enforced with `ctx.require_permission("api:apply")`.
- A **role** is registry metadata, not a DB entity. Its `permissions` attach to each `auto_map_groups` group exactly once (see [Auth](core-components/auth.md)). Reference a custom permission by its **fully-qualified** id inside a role — a bare `api:*` suffix is treated as the global permission, not the plugin one.
- Global `api:read`/`api:write` remain a permanent fallback, so a plugin that never declares anything still works for any user holding them.

**Important notes on `repo_url`:**

The `repo_url` field must always point to the current canonical repository under the `lyndrix-platform` organization. A stale or wrong URL will break the update and marketplace flow.

```python
# ✅ Correct
repo_url="https://github.com/lyndrix-platform/lyndrix-plugin-my-name",

# ❌ Wrong — personal fork, stale URL
repo_url="https://github.com/my-personal-account/lyndrix-my-name",
```

---

## Lifecycle hooks

### Required hook

- `setup(ctx)` — can be synchronous or asynchronous. Called when the plugin becomes active.

### Optional hooks

- `teardown(ctx)` — cleanup during deactivation or unload
- `render_settings_ui(ctx)` — render plugin settings inside the platform settings UI
- `render_dashboard_widget(ctx)` — render a compact widget on the main dashboard

### Lifecycle rules

- `setup(ctx)` must not block indefinitely — long-running work belongs in `ctx.create_task(...)`
- If your plugin needs the database, guard DB operations behind `db:connected` (see *Event integration*)
- If setup raises an unhandled exception, the plugin status transitions to `failed` and a `plugin:setup_failed` event is emitted

---

## Runtime states

Plugins can move through the following internal states:

| State | Meaning |
|---|---|
| `initializing` | Plugin is being loaded and `setup()` is running |
| `active` | Plugin is fully operational |
| `disabled` | Manually disabled by an operator |
| `blocked` | Enabled, but a declared dependency is missing or inactive |
| `failed` | `setup()` raised an unhandled exception |
| `degraded` | Loaded but manifest validation found issues |

---

## ModuleContext

Each plugin receives a `ModuleContext` instance named `ctx`. This is the supported bridge into the core runtime.

| Member | Description |
|---|---|
| `ctx.manifest` | Validated manifest object |
| `ctx.log` | Plugin-specific logger — lines are tagged `Plugin:<name>` and are viewable in the plugin manager and via `GET /api/logs?source=Plugin:<name>` |
| `ctx.require_permission(suffix)` | FastAPI dependency that requires `plugin:<this-id>:<suffix>` (namespaced automatically) |
| `ctx.state` | Transient in-memory state dictionary — **lost on restart** |
| `ctx.subscribe(topic)` | Permission-checked event subscription decorator |
| `ctx.emit(topic, payload)` | Permission-checked event emission |
| `ctx.create_task(coro, name=...)` | Tracked async task creation |
| `ctx.get_secret(key)` | Read from the plugin Vault namespace |
| `ctx.set_secret(key, value)` | Write into the plugin Vault namespace |
| `ctx.register_routes(router)` | Mount a FastAPI `APIRouter` under `/api/plugins/<id>/` |
| `ctx.notify(endpoint_name, …)` | Emit a manifest-declared notification through the [Notification Router](core-components/notification-router.md) |
| `ctx.register_gateway_adapter(adapter)` | Register a [Messaging Gateway](core-components/messaging.md) provider adapter |
| `ctx.register_theme_overrides(overrides)` | Register plugin-scoped [theme](core-components/settings.md#theming) style overrides |

### Choosing the right storage mechanism

| What you need to store | Use |
|---|---|
| Temporary runtime flags, cached objects | `ctx.state` |
| Credentials, tokens, sensitive configuration | `ctx.get_secret` / `ctx.set_secret` |
| Persistent business data that must survive restarts | DB models (via `Base`) |

> ⚠️ `ctx.state` is **in-memory only**. Do not store anything in `ctx.state` that must survive a process restart or plugin reload.

### Vault isolation

Secrets are separated by module identity:

- core components use `core/<manifest.id>`
- plugins use `plugins/<manifest.id>`
- both are stored inside the Vault mount `lyndrix` using KV v2

Plugins do not automatically share secret space with each other.

---

## Runtime status (startup sequence / maintenance window)

A plugin whose warm-up takes a while (an initial probe sweep, a large import) or that needs a
maintenance window reports it through the context instead of letting its endpoints time out:

```python
ctx.set_status("starting", message="Initial probe sweep", progress=(done, total), blocking=True)
# ... work ...
ctx.set_status("ready")

async with ctx.maintenance("Re-importing inventory"):   # blocking=True by default
    await asyncio.to_thread(self._reimport)
```

| Phase | Meaning |
|---|---|
| `starting` | warming up; optionally `progress=(done, total)` |
| `ready` | normal operation (the default — a plugin that never calls `set_status` is ready) |
| `degraded` | working with reduced function (never blocking) |
| `maintenance` | temporarily unavailable on purpose |

Effects of a **blocking** `starting`/`maintenance` status:

- the core answers every route of the plugin with `503`, `Retry-After` and an
  `X-Plugin-Runtime` header (JSON status) — public routes included;
- the React shell shows a warm-up panel with message, progress and elapsed time instead of the
  plugin UI and mounts the UI by itself when `ready` arrives;
- `/api/health` does not call the plugin's `health()` while it is `starting` or in a blocking
  `maintenance` (it reports `unknown` with `details.reason`).

A non-blocking status only adds a banner above the plugin UI. The status is broadcast as
`plugin:runtime_status` (a core-owned topic, no manifest permission needed), exposed as
`runtime` in `GET /api/plugins` and `/api/health`, coalesced to one progress update per second,
and reset to `ready` when the plugin is disabled, unloaded or its setup fails. Guard the call with
`getattr(ctx, "set_status", None)` when the plugin must still load on cores older than API 1.5.

Related guard: the core caps every SQL statement on its pooled connections
(`DB_STATEMENT_TIMEOUT_SECONDS`, default 60 s, MariaDB `max_statement_time`). Keep `health()` and
per-request queries small and do bulk deletes in chunks.

## Event integration

Plugins should communicate through the event bus via `ctx` instead of importing the global bus directly.

```python
# ✅ Correct — uses ctx, respects permission declarations
@ctx.subscribe("db:connected")
async def _on_db_ready(payload):
    ...

# ❌ Wrong — bypasses permission checking
from core.bus import global_bus
global_bus.subscribe("db:connected")(my_handler)
```

**Permission enforcement:**

- Every subscribed topic must be declared in `permissions.subscribe`
- Every emitted topic must be declared in `permissions.emit`
- Unauthorized access raises a `PermissionError` immediately — it does not silently fail

**Subscriber identity:**

- Every distinct callback is delivered: bound methods of two instances (`a.on_event`, `b.on_event`),
  closures produced by a factory and lambdas all receive the event. (Cores before this change
  de-duplicated by module + qualified name and silently kept only the first of them.)
- Subscribing the *same* callback twice — the same function object, or the same bound method of the
  same instance — is a no-op.
- Subscriptions made through `ctx.subscribe` are removed when the plugin is disabled, unloaded,
  reloaded or its `setup()` fails, so a later `setup()` never double-subscribes. Handlers subscribed
  directly on the bus are only removed when the plugin is unloaded — one more reason to use `ctx`.

**Common platform topics:**

| Topic | When it fires |
|---|---|
| `vault:ready_for_data` | Vault is unsealed and ready for secret access |
| `system:boot_complete` | All core components have finished booting |
| `db:connected` | Database connection established (also fires on reconnect) |
| `plugin:install_started` | A plugin installation has begun |
| `plugin:installed` | A plugin installation completed successfully |
| `plugin:install_failed` | A plugin installation failed |
| `plugin:files_changed` | Plugin files on disk were modified |
| `plugin:setup_failed` | A plugin's `setup()` raised an unhandled exception |
| `git:status_update` | Git component has a new status |
| `ui:needs_refresh` | The UI should refresh its state |

---

## Dependencies inside a plugin

If a plugin contains a `requirements.txt`, Lyndrix installs those dependencies during plugin installation or upgrade into the plugin-local `vendor/` folder.

This keeps plugin dependencies isolated from the core application environment.

**Notes:**

- installation happens before the plugin is moved into its final runtime directory
- install failures abort the operation and trigger cleanup
- suspicious requirement lines (e.g. local-path style entries) are rejected
- `vendor/` must be in your `.gitignore` — it is generated by Lyndrix and should never be committed to source control
- vendored packages do not have priority over core packages — they cannot shadow or override core dependencies

**Declaring inter-plugin dependencies:**

Use the `dependencies` manifest field to declare that your plugin requires another plugin to be active:

```python
dependencies=[
    {"id": "lyndrix.plugin.other_plugin", "version_constraint": ">=1.2.0"}
]
```

- Lyndrix checks that the dependency is installed and active before activating your plugin
- `version_constraint` is evaluated against the dependency's `manifest.version`
- A plugin with an unmet or version-incompatible dependency enters `blocked` state

---

## Testing against a real core

`docker/bench/bench.sh --plugin <your-checkout> up` starts a real core with the plugin
mounted and enabled; `bench.sh test <your-checkout>` runs its pytest suite with the core
on the path in single mode. See [Plugin test bench](plugin-test-bench.md).

## Installation and versioning

Lyndrix can install plugins directly from GitHub repositories.

**Supported flows:**

- install the default branch as `latest`
- install a specific tag such as `v1.2.3`
- upgrade an existing plugin through an atomic staging and swap workflow

**During installation, Lyndrix:**

1. resolves repository metadata through the GitHub API
2. downloads a branch or tag archive
3. extracts the archive into a staging directory
4. validates extraction paths to prevent ZIP path traversal
5. verifies that the extracted `manifest.id` matches the expected plugin identity
6. installs dependencies into `vendor/` if needed
7. moves the plugin into `/app/plugins`
8. emits plugin lifecycle events

**Versioning guidance for plugin authors:**

- use semantic versioning: `MAJOR.MINOR.PATCH`
- `manifest.version` must match the git tag used for the release
- tag releases with `git tag v0.1.0 && git push --tags`
- `latest` always tracks the default branch HEAD — only pin to a tag for production deployments
- maintain a `CHANGELOG.md` in your plugin repository so operators know what they are upgrading to

---

## Desired plugin state

`LYNDRIX_PLUGINS_DESIRED` allows operators to define plugins that should exist after reconciliation.

Format:

```text
https://github.com/lyndrix-platform/plugin-a@v1.2.0,https://github.com/lyndrix-platform/plugin-b
```

Rules:

- omit `@version` to mean `latest`
- set `LYNDRIX_PLUGINS_AUTO_UPDATE=true` to auto-update `latest` plugins during reconcile

---

## Cluster placement and leases (API 1.7)

A Lyndrix deployment may run several core instances behind a load balancer
(`LYNDRIX_CLUSTER_MODE=cluster`). Plugins keep **one code path**: in single mode every lease is
granted to the only instance and `cluster=True` is a no-op.

```python
manifest = ModuleManifest(..., placement="any")     # any | singleton | pinned:<role>

def setup(ctx):
    ctx.register_routes(router)                       # every instance
    on_lease = getattr(ctx, "on_lease", None)         # older cores: start directly
    if callable(on_lease):
        on_lease("myplugin:worker", acquired=svc.start, lost=svc.stop)   # exactly one instance
    else:
        svc.start()
    ctx.emit("myplugin:items_changed", {...}, cluster=True)  # peers receive it with payload["_origin"]
```

- `on_lease`: `acquired` fires when this instance obtains the lease, `lost` when a peer took it or
  the coordinator was unreachable for a full TTL — stop the work in `lost`. Leases are released on
  `dispose()`. `ctx.release_lease(name)` (API 1.9) gives a wanted lease up at runtime — e.g. when a
  setting excludes this instance from the work — and fires `lost` when it was held.
- `ctx.emit` is thread-safe (core 1.7): a call from a worker thread (`asyncio.to_thread` code,
  blocking Vault/DB helpers) is handed over to the application loop.
- `ctx.lease(name)` is a one-shot lease for a piece of work; `ctx.is_leader`, `ctx.instance_id`,
  `ctx.cluster_size`, `ctx.roles`, `ctx.cluster_mode` for diagnostics and one-off tasks.
- `placement="pinned:<role>"`: `setup()` runs only on instances with that role; the others answer
  503 `X-Plugin-Runtime: {"phase": "remote"}` and the shell shows "runs on another instance".
- Rules for cluster-safe plugins (idempotent locked DDL, tolerate MariaDB 1020 on concurrent
  writes, no in-process state peers need, standby-aware `health()`):
  [High Availability → For plugin developers](ha/plugin-development.md).

### Lease fencing and instance lifecycle (API 1.14)

```python
ctx.on_lease("x", acquired=lambda token: svc.start(token), lost=svc.stop)  # token only if declared
ctx.lease_token("x")            # int while held here (grows with every acquisition), else None
ctx.instance_state(iid)         # {"state", "known", "roles", "incarnation", "last_heartbeat", "age_s"}
ctx.role_state("runner")        # {"role", "state", "instances": {id: state}}
ctx.has_live_role("runner")     # False only when the role is known to be gone
ctx.incarnation                 # boot nonce of this process, new on every start

@ctx.subscribe("cluster:instance_lost")   # local event, once per dead peer on every live instance
async def _lost(payload): ...             # {instance_id, roles, last_heartbeat, incarnation, graceful}
```

- `lost` fires *before* a peer can hold the lease (the holder fences itself ahead of the TTL).
  Stamp writes with the token (`… WHERE lease_token <= :t`, 0 rows → stale holder).
- A peer is `alive`, `draining`, `restarting` (stopped on purpose, expected back within
  `LYNDRIX_RESTART_GRACE_SECONDS`), `dead` or `unknown`. `ctx.cluster_instances` entries also
  carry `state`, `incarnation`, `heartbeat_at` and `age_s`.
- Guard every call with `getattr(ctx, …)` on older cores. Details and patterns:
  [High Availability → For plugin developers](ha/plugin-development.md).
- `await ctx.aget_secret(key)`, `aset_secret`, `aget_setting`, `aget_all_settings` are the
  off-loop variants of the synchronous Vault/settings helpers — use them in async handlers.

## Cluster-wide operations (core 1.8)

An install, upgrade or rollback triggered through the API is one *operation* for the whole
cluster: the leading instance opens it with every live instance as participant, every instance
reports its outcome once it loaded (or failed to load) the files — the lead directly, the followers
through the reconcile — and the last report closes it. The operator gets **one** notification
("'state_monitoring' upgrade → 1.6.1 on 6/6 instance(s)" or the failed/unreported instances).

- `GET /api/plugins/operations?active=true&limit=20` and `GET /api/plugins/operations/{id}` list
  operations with their per-instance outcomes; SSE `plugin:operation_changed` reports progress.
- `POST /api/plugins/upgrade-all` upgrades every plugin whose newest release tag is newer than the
  loaded version (one operation each, run one after another).
- Participants that never report are closed as `skipped` by the leader after 10 minutes, so an
  operation cannot stay "running" forever.
- Plugin authors see nothing of this — `health()` after `setup()` decides the instance's outcome,
  exactly as before (the verification waits up to 24 s for a bootstrapping plugin).

## Navigation entries (API 1.9)

A plugin whose pages are *data* — one entry per embedded external service, a per-site console, a
saved dashboard — cannot declare them as `react_routes` in the manifest. It publishes sidebar
entries at runtime instead:

```python
ctx.register_nav_entries([
    {"id": "grafana", "label": "Grafana", "url": "https://grafana.example",
     "icon": "insights", "open_mode": "iframe", "group": "Services",
     "description": "Dashboards", "order": 10},
])
ctx.clear_nav_entries()       # same as register_nav_entries([])
```

- Each call **replaces** the plugin's previous set — always pass the complete list.
- `url` is an absolute http(s) URL or a path on this origin; `open_mode` is `iframe` (the shell
  embeds the page full-height at `/ext/<plugin>/<id>`), `new_tab`, or `route` (API 1.10: a path
  inside the shell such as `/apps/<plugin>/<route>` — use it to expose an optional page of your own
  React UI without a permanent sidebar tab); `group` names the sidebar section (default
  `Services`); `icon` is a Material icon name.
- The shell lists a plugin itself only when one of its `react_routes` has `sidebar_visible: true`;
  a React UI that only consists of a settings page is reached through the header gear and the
  Plugins page (`settings_ui_route`).
- Shells read `GET /api/nav` (`api:read`, like the plugin list), which returns only entries of
  plugins the caller may see (`plugin:<id>` grant, as in `/api/me/access`), and refetch on the
  `nav:changed` SSE topic.
- Entries are **per instance**: register them from the shared database on every instance and
  re-register when a peer announces a change (`ctx.emit(..., cluster=True)`). They never touch the
  module registry, so the plugin set and its cluster fingerprint stay what is installed.
- `dispose()` (disable/unload) removes the plugin's entries automatically.
- Guard with `getattr(ctx, "register_nav_entries", None)` to stay loadable on older cores.

Reference: `plugins/lyndrix-plugin-external-services` (`app/logic/routing.py`).

## Panels (API 1.11)

A **panel** is a floating window the React shell hosts *above every page* — a chat, a live log, a
quick form. The user opens it from the launcher in the header, drags and resizes it, minimises,
pins or closes it; the shell remembers all of that **per user** and across devices. The content is
the plugin's own React bundle, so a plugin needs `react_ui=True` and a built `ui_bundle.js`.

```python
manifest = ModuleManifest(
    ...,
    react_ui=True,
    panels=[
        {
            "id": "chat",                       # slug [a-z][a-z0-9_-]{0,40}, unique per plugin
            "label": "Assistant",               # title-bar text (required)
            "icon": "smart_toy",                # Material icon name (default "extension")
            "description": "Ask the AI about this installation",      # optional, launcher hint
            "default_size": {"width": 420, "height": 560},            # optional, px (min 320×240)
            "permission": "plugin:lyndrix.plugin.ai_assistant:api:read",  # optional extra gate
        },
    ],
)
```

- Invalid declarations fail manifest validation (`ValueError`), exactly like the other manifest
  fields. `panels` is part of `PluginOut` (`GET /api/plugins`).
- **Visibility.** The launcher lists a panel when the caller may see the plugin (`plugin:<id>`
  grant, as for sidebar entries) *and* — if `permission` is set — holds that permission too.
  Enforcement still happens in the plugin's API; the flag only decides what is offered.
- **The `panel` prop.** The shell mounts the bundle's `PluginApp` with one optional prop:

  ```tsx
  // What the shell passes — nothing when the plugin is rendered as a page.
  interface PluginPanelContext { id: string; pluginId: string }

  export default function PluginApp({ panel }: { panel?: PluginPanelContext }) {
    if (panel?.id === 'chat') return <ChatView compact />   // panel-aware: compact layout
    return <FullPage />                                     // page route (and unknown panels)
  }
  ```

  A plugin that ignores the prop simply shows its default view inside the window — existing
  bundles keep working unchanged. The same bundle instance serves pages and panels, so keep
  module-level state panel-agnostic (two mounts can be alive at once).
- **Per-user state** lives in the account preferences document (`GET/PUT /api/me/preferences`,
  deep-merged server-side) under the `panels` namespace, one entry per `"<plugin_id>/<panel_id>"`:
  `{open, pinned, minimized, x, y, width, height, z}`. The shell writes it debounced; position and
  size are always restored, `open` is restored only for **pinned** panels (an unpinned panel is
  closed again on the next login). Plugins never touch this document.
- **Lifecycle.** The window remounts its content on `plugin:state_changed` for the plugin (same as
  a page route); warm-up (`ctx.set_status(..., blocking=True)`) and `pinned:<role>` "remote" states
  render the same stand-ins as a page. Below the `md` breakpoint open panels appear as a bottom
  sheet (no drag/resize).
- Guard nothing: the field is ignored by older cores (unknown manifest fields are dropped by the
  validator), so declaring `panels` is safe for plugins that also run on cores < 1.9.

### `module_registry` (API 1.11)

Plugins that need to know about *other* plugins — the AI assistant collects every plugin's
`ai_instructions` — read the loaded manifests through a read-only view instead of reaching into
`core.components.plugins.*`:

```python
from core.api import module_registry

for m in module_registry.get_manifests():          # List[ModuleManifest]
    if m.ai_instructions:
        write_instruction_file(m.id, m.ai_instructions)
module_registry.get("lyndrix.plugin.itsm")         # ModuleManifest | None
module_registry.is_active("lyndrix.plugin.itsm")   # loaded *and* active
```

It is a view: no loading, enabling or mutation. Treat the result as optional data — another
plugin may be absent or disabled — and refresh it on `plugin:state_changed`.

## AI instructions (API 1.12)

A plugin describes itself to the AI assistant in two tiers — and stays the single
source of truth for both:

- `ai_instructions` (manifest, API 1.11): one short paragraph — what the plugin is for
  and when an assistant should reach for it. Not in `PluginOut`; read through
  `core.api.module_registry`.
- `ai_instructions_route` (manifest, API 1.12): the path below the plugin's API prefix
  where the plugin serves its **full operating guide**, by convention `/ai/instructions`.
  The route is the plugin's own and answers
  `{"plugin_id", "version", "format": "markdown", "markdown": "<guide>"}` — read live
  from a Markdown file in the plugin repo (e.g. `ai/INSTRUCTIONS.md`), so the text is
  always the running version's and nothing is copied anywhere:

```python
manifest = ModuleManifest(..., ai_instructions="GitOps control plane … reach for it to …",
                          ai_instructions_route="/ai/instructions")

@router.get("/ai/instructions")
async def ai_instructions(_identity: ApiIdentity = Depends(require_permission(PERM_READ))):
    path = Path(__file__).resolve().parents[1] / "ai" / "INSTRUCTIONS.md"
    text = await asyncio.to_thread(lambda: path.read_text(encoding="utf-8") if path.is_file() else "")
    return {"plugin_id": PLUGIN_ID, "version": manifest.version, "format": "markdown", "markdown": text}
```

The core only indexes: `GET /api/ai/plugins` (`api:read`) returns
`{"generated_at", "plugins": [{id, name, version, status (active|remote), purpose,
instructions_url}]}` built purely from the registry — no plugin knowledge, no stored
bodies; a plugin with neither field does not appear. `module_registry.status(id)` (API
1.12) exposes the registry status for in-process consumers. The AI assistant plugin
generates its `CLAUDE.md` from this index and fetches a guide on demand, cached per
plugin version. Older cores ignore the new manifest field (no `min_core_version` bump
needed for the field alone).

## Maintenance windows (API 1.13)

`core.api.maintenance` is the shared vocabulary of the maintenance-window feature. The core
provides the **model, the time evaluation and the bus contract** — no persistence, no
endpoints, no plugin knowledge. Every plugin implements its own maintenance capability on top
of it and treats the other plugins as optional (an orchestrator-only installation must work).

```python
from core.api import maintenance as mw      # core >= 1.11; optional: try/except ImportError

schedules = mw.parse_windows(item["windows"], default_tz="Europe/Berlin")
state = mw.effective_state(schedules, overrides, mw.utcnow())
if state.active:                            # window or override running
    suppress_alerts_until(state.until)      # state.source == "window" | "override"
    if state.open_ended:                    # no real end known — see below
        recheck_at(state.until)
upcoming = state.next_start                 # next window that is not yet running
```

**Result semantics** (`MaintenanceState`: `active, until, source, next_start, note, open_ended`):

| Situation | `active` | `until` | `open_ended` | `next_start` |
|---|---|---|---|---|
| nothing running | `False` | `None` | `False` | start of the next window within `horizon` (30 days), else `None` |
| window/override with a real end | `True` | that end (occurrences that overlap or abut are merged into one window; a running window is followed past the horizon to its real end) | `False` | next window after it, else `None` |
| windows that never pause | `True` | **lower bound** — maintenance certainly lasts until then, very likely longer | `True` | `None` |

A window "never pauses" when its occurrences overlap or abut without a gap for 256 occurrences in
a row — e.g. `cron: {expr: "*/5 * * * *", duration_minutes: 10}`, `0 * * * *` with
`duration_minutes: 60`, or weekly windows that cover the whole week. For those there is no end to
report: `until` is the end of the last occurrence that was looked at, a time at which the CI is
still in maintenance. **Never store an `open_ended` `until` as the moment maintenance ends**
(e.g. as a suppression end) — show it as "ongoing" and evaluate again when it is reached.
`open_ended` was added after core 1.11.1 — use `getattr(state, "open_ended", False)` when the
plugin must run on older cores (which reported `now + 30 days` here). `active_until()`, `current_interval()` and `next_window()` return
the same lower bound as their end for such windows. Evaluation cost is bounded by that limit
(a few milliseconds per call); callers that evaluate many CIs per request should still do it off
the event loop and once per request.

**Window formats** (input form in `service.yml`/iac-controller, normal form on the bus):

| Input | Normal form |
|---|---|
| `- weekly: {days: [sun], start: "02:00", end: "04:00", tz: Europe/Berlin}` | `{"type":"weekly","days":["sun"],"start":"02:00","end":"04:00","tz":"Europe/Berlin"}` |
| `- once: {start: "2026-11-02T22:00+01:00", end: "2026-11-03T02:00+01:00", note: "…"}` | `{"type":"once","start":"2026-11-02T21:00:00Z","end":"2026-11-03T01:00:00Z","note":"…"}` |
| `- cron: {expr: "0 2 1 * *", duration_minutes: 180, tz: Europe/Berlin}` | `{"type":"cron","expr":"0 2 1 * *","duration_minutes":180,"tz":"Europe/Berlin"}` |

`weekly.end <= start` means "over midnight"; `days` take `mon…sun` or `0…6` (0 = Monday).
Cron has five fields with Vixie semantics (day **or** weekday when both are restricted, names,
`0`/`7` = Sunday, no `@` macros); the window lasts `duration_minutes` from each fire. A missing
`tz` is the caller's `default_tz` (site time zone, else UTC). Evaluation is DST-safe through
`zoneinfo`; all returned datetimes are aware UTC. `validate_windows()` returns error texts for
linters and UIs; `parse_window()` raises `ScheduleError` with a specific message.

**Kinds** are the Entity-Registry kinds and are **open**: validate with `is_valid_kind()`
(lower-case slug), never against a fixed list; `KNOWN_KINDS` is display order only.

**Topics and payloads** (constants `TOPIC_*`, shapes as `TypedDict`s in the module):

| Topic | Emitter | Payload |
|---|---|---|
| `maintenance:windows_published` | every plugin that owns windows (orchestrator from controller + `service.yml`, monitoring for manual windows) | `{source, published_at, replaces: true, items: [{ci_id, kind, name, host_ci_id?, windows: [normal form…], inherited_from: null\|"host"\|"stage_default"\|"site_default", deploy_policy?, incidents?}]}` |
| `maintenance:override_started` | a running deploy, a manual override | `{override_id, ci_ids, until, reason, source, started_at, linger_minutes}` |
| `maintenance:override_ended` | same | `{override_id, source, ended_at, linger_minutes}` |
| `maintenance:window_missing` | orchestrator when a `deploy_policy: window` deploy runs at once because no window lies within the horizon | `{event_id, ci_id, kind, name, host_ci_id?, site, stage, horizon_days, job_id, source, detected_at, reason}` → ITSM opens a task |
| `monitoring:outage_persisted` | monitoring, once per outage after `offline_minutes` outside maintenance | `{outage_id, ci_id, kind, name, host_ci_id?, monitor_id, since, persisted_at, duration_s, rule, error?}` |
| `monitoring:outage_recovered` | monitoring | `{outage_id, ci_id, since, recovered_at, duration_s}` |

`replaces: true` means the consumer drops every earlier item of that `source` in one
transaction. Ids are deterministic: `make_outage_id(ci_id, since)` =
`"<ci_id>:<since ISO UTC>"`, `make_window_missing_id(ci_id, job_id)`; ITSM uses them as
`external_id` for idempotent upserts.

**Transport rule:** emit `maintenance:*` and `monitoring:outage_*` **locally** (no
`cluster=True`). Plugins with `placement=any` run on every instance, so the emitter's local
consumer writes the shared DB exactly once. Handlers stay idempotent anyway (unique keys,
delete+insert per `source`), and a consumer with an in-memory cache invalidates its peers with
its **own** cluster broadcast.

**Overrides** are active from `started_at` until `until`; after `override_ended` they linger
for `linger_minutes` (default 15) and then expire — consumers evaluate at read time
(`override_active`, `effective_state`), no timers. An emitter that does not know the end in
advance (a deploy job) sends `until = now + DEFAULT_MAX_OVERRIDE_MINUTES` (240).

**Incident rules** (`IncidentRule`: `enabled, offline_minutes, severity, auto_resolve`) cascade
with `resolve_incident_rule(own, kind, stage_defaults, site_defaults)` — the own block wins and
may be partial, then the first `incident_defaults` mapping that defines the kind;
`offline_minutes: 0` disables the rule.

Shell/NiceGUI expose the state colour as `--lx-state-maintenance` (badge `lx-badge--maintenance`,
rail `lx-status-rail--maintenance`, falls back to the paused colour on older servers). Tests:
`tests/maintenance/` (pure stdlib — they also run on a bare host).

## Runtime permissions and roles (core API ≥ 1.15)

Permissions and roles that are *data* — one view permission per dashboard an admin defines in a
file, say — cannot live in the manifest. The plugin registers them at runtime (core 1.13.0):

```python
from core.api import ManifestPermission, ManifestRole   # dicts work as well

def apply_definitions(ctx, doc: dict) -> None:
    ctx.register_permissions([
        {"id": "dash.ops.view", "label": "Ops dashboard: view", "icon": "dashboard"},
        {"id": "dash.ops.edit", "label": "Ops dashboard: edit"},
    ])
    ctx.register_roles([
        {"id": "ops", "label": "Ops",
         "permissions": ["dash.ops.view", "plugin:lyndrix.plugin.example:dash.ops.edit"],
         "auto_map_groups": ["INT_USER"]},          # optional, applied once
    ])
```

- Ids are namespaced like manifest entries: `plugin:<plugin id>:<id>` and `role:<plugin id>:<id>`.
  A local id is a slug `[a-z0-9][a-z0-9_.-]{0,63}` — lowercase, **no `:`** — so it can never
  collide with the generated `api:read`, `api:write` or `route:<path>` ids. Labels are single-line
  (≤ 100 chars), descriptions ≤ 500 chars, at most 200 permissions and 50 roles per plugin, 200
  permissions and 10 `auto_map_groups` per role. Input is validated, not normalised: other casing
  or surrounding whitespace is an error.
- **Namespace rule:** a runtime role may only contain the plugin's own permissions, written as
  `<id>` or `plugin:<plugin id>:<id>`. `admin:*`, `api:*`, `feature:*`, `route:*`, `role:*`, the
  umbrella `plugin:<plugin id>`, the generated `plugin:<plugin id>:api:*`/`:route:*` scopes and
  other plugins' permissions are rejected. (Manifest roles are unchanged and may still reference
  qualified ids — they are code the operator installed, not runtime data.)
- Each call **replaces** the plugin's previous runtime set (`[]` clears it) and is **atomic**: one
  invalid entry raises `ValueError` and nothing changes — keep the last good set and report the
  error to the admin.
- A manifest entry (`custom_permissions`, `roles`) with the same id **wins**; the runtime one is
  ignored (with a warning in the log).
- Runtime entries appear in `GET /api/permissions/catalog` and `GET /api/permissions/roles`, and
  the group editor, `POST /api/permissions/groups/{id}/roles/{role}` and
  `POST /api/permissions/users/{user}/roles/{role}` accept them without `allow_unknown`.
- The access cache is invalidated on every change. There is no dedicated SSE topic for permission
  changes; shells refetch `/api/me/access` as they do after any other permission edit.
- `auto_map_groups` seeds the role into each named group **once** per (role, group), guarded by
  the `role_grant_ledger` like a manifest role — an admin who removes it is never overridden, also
  not after the plugin re-registers. The database work runs off the event loop; when the database
  is not ready yet, the next role sync (`system:boot_complete`, `plugin:state_changed`) applies it.
- A user holding only the umbrella `plugin:<plugin id>` (every default group gets it) does **not**
  hold `plugin:<plugin id>:dash.ops.view`; neither do global `api:read`/`api:write`. Grant the
  permission or a role that contains it. (The catalog's `implies` map lists every
  `plugin:<id>:*` under the umbrella for display; `has_permission` does not evaluate it.)
- **Cleanup:** disable, reload, uninstall and `dispose()` drop the plugin's runtime set. Group and
  user assignments of a role id stay in the database and simply expand to nothing until the role
  is registered again.
- **Cluster:** runtime entries are per instance — not persisted, not replicated by the core. Call
  `register_*` in `setup(ctx)` on every instance and re-register when a peer announces a change
  (`ctx.emit(..., cluster=True)`). Until an instance has registered, role-derived permissions are
  absent there (fail closed).
- Guard with `getattr(ctx, "register_permissions", None)` to stay loadable on older cores.

### Group membership (core API ≥ 1.15)

`core.api.user_group_names(username)` returns the sorted names of the groups a user is a member of
(`()` for an unknown user). It is a blocking database read: call it with `asyncio.to_thread` from
async code. Authorise with permissions (`identity.allows(...)`); use group names only where the
membership itself is the question, for example to pick the shared account assigned to one of the
caller's groups.

### Permission check for a user without a request (core API ≥ 1.15)

Inside a route, authorise with the request's identity (`identity.allows(...)`). Where a plugin acts
for a user *without* their request — a ticket-authenticated stream that must re-check rights while it
is open, a background job started by a user — use `core.api.user_permission_checker(username)`. It
returns a function `permission -> bool` that judges like the core judges an unscoped browser session of
that user at that moment: effective permissions, the per-plugin `api:read`/`api:write` fallback and
the `superadmin` flag. An unknown user or an unreadable database denies everything. It is a blocking
database read (`asyncio.to_thread`), and it is a snapshot: fetch a new one for every re-check instead
of keeping it. It never reflects the scopes of an API key — a scoped key must not be widened to its
owner's rights this way.

## Authentication extensions

Plugins can register custom authentication providers at runtime through the event bus.

Relevant event:

- `auth:register_provider` with payload `{"provider": <AuthProvider instance>}`

If you do this, the provider ID must also be listed in `LYNDRIX_AUTH_PROVIDERS` so the provider chain can activate it.

---

## Extension points

Beyond events and routes, plugins can extend several core subsystems through `ctx`:

| Subsystem | How | Reference |
|---|---|---|
| **Messaging providers** | Subclass `GatewayAdapter` and call `ctx.register_gateway_adapter(...)` to add a delivery channel (Discord, Slack, …) | [Messaging Gateway](core-components/messaging.md) |
| **Notifications** | Declare `notification_endpoints` in the manifest and emit via `ctx.notify(...)`; operators route them internally/externally | [Notification Router](core-components/notification-router.md) |
| **Socket providers** | Subclass `BaseSocketProvider` and register it for privileged host-socket access behind core auth | [Sockets](core-components/sockets.md) |
| **Theming** | Call `ctx.register_theme_overrides({...})` for plugin-scoped UI style overrides | [Settings → Theming](core-components/settings.md#theming) |
| **API authorization** | Guard plugin routes with `require_api_auth` / `require_permission(...)` from `core.api` | [Auth → API authentication](core-components/auth.md#api-authentication-and-authorization) |

---

## Testing your plugin

Plugin code that follows the `./app/` pattern is independently testable — the `model/` and `controller/` layers have no dependency on a running core.

**Recommended test setup:**

- create a `tests/` directory alongside `app/`
- mirror the core toolchain: include `pytest`, `pytest-asyncio`, `pytest-cov`, `mypy`, `ruff`, and `black` in a `requirements-dev.txt`
- unit-test `model/` and `controller/` logic without a running Lyndrix instance
- mock `ctx` for lifecycle hook tests — the `ModuleContext` interface is stable

```text
app/plugins/my_plugin/
├── entrypoint.py
├── app/
│   ├── model/
│   ├── controller/
│   └── ui/
├── tests/
│   ├── test_service.py
│   └── test_models.py
└── requirements-dev.txt
```

---

## Minimal example

```python
from core.api import ModuleManifest
from nicegui import ui

manifest = ModuleManifest(
    id="lyndrix.plugin.hello",
    name="Hello Plugin",
    version="1.0.0",
    description="Example plugin",
    author="Example",
    icon="waving_hand",
    type="PLUGIN",
    ui_route="/hello",
    auto_enable_on_install=False,
    repo_url="https://github.com/lyndrix-platform/lyndrix-plugin-hello",
    permissions={"subscribe": ["system:boot_complete"], "emit": []},
)

async def setup(ctx):
    @ui.page('/hello')
    async def hello_page():
        ui.label('Hello from plugin')
```

---

## Best practices

**Manifest and identity:**

- keep `manifest.id` stable across releases — changing it creates a new plugin identity
- set `auto_enable_on_install=False` for plugins that require configuration before first use
- always set `repo_url` to the canonical `lyndrix-platform` org URL
- declare `min_core_version` when your plugin depends on newer core behavior

**Code structure:**

- import from `core.api` whenever possible — never from internal `core.*` modules
- use the `./app/` sub-package pattern for any plugin with more than trivial logic
- keep `entrypoint.py` as a pure wiring layer — manifest, hooks, and imports only
- do not write to the filesystem from plugin code; use `ctx.state`, Vault secrets, or plugin-owned DB tables

**State and secrets:**

- use `ctx.get_secret` / `ctx.set_secret` for credentials and sensitive configuration — never plain files or environment variables
- use plugin-owned `Base` models for data that must survive restarts
- reserve `ctx.state` for transient runtime objects only

**Async and tasks:**

- move long-running or background work into `ctx.create_task(...)`
- never block in `setup(ctx)` — use `db:connected` and `vault:ready_for_data` events to defer initialization

**Events:**

- declare all subscribed and emitted topics in `permissions` — unauthorized access raises immediately
- emit well-documented events from your service layer so other plugins can integrate with your plugin

**Releases:**

- tag every release with a semver git tag that matches `manifest.version`
- maintain a `CHANGELOG.md`
- add `vendor/` to your `.gitignore`

---

## Troubleshooting

### Plugin does not load

Check:

- `entrypoint.py` exists and imports without errors
- `manifest` is present and is a valid `ModuleManifest` instance
- the folder name is a valid Python identifier
- all entries in `requirements.txt` can be installed cleanly

### Plugin is blocked

Check:

- all entries in `dependencies` are installed and in `active` state
- the dependency plugin IDs match exactly (check `manifest.id` in each dependency's entrypoint)
- `version_constraint` entries are satisfiable against the installed dependency versions

### Plugin is in `failed` state

Check:

- the `plugin:setup_failed` event payload for the exception message
- `setup(ctx)` does not raise during DB bootstrap or Vault access
- the plugin waited for the appropriate event (`db:connected`, `vault:ready_for_data`) before accessing those subsystems

### Secret access returns nothing

Check:

- whether Vault is unsealed (wait for `vault:ready_for_data`)
- whether the secret was written under the plugin's own namespace (`plugins/<manifest.id>`)

### Upgrade fails

Check:

- whether the requested tag exists in the source repository
- whether the downloaded archive is valid and the `manifest.id` matches the expected plugin identity
- whether `requirements.txt` installs cleanly in isolation

### Permission error on emit or subscribe

Check:

- whether the topic is declared in `permissions.emit` (for `ctx.emit`) or `permissions.subscribe` (for `ctx.subscribe`)
- unauthorized access raises a `PermissionError` — it will appear in the plugin log and in the platform error stream
