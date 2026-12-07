"""Runtime permissions and roles (core API 1.15): ``ctx.register_permissions`` /
``ctx.register_roles``.

The definitions come from admin-editable plugin data, so the namespace rule on
runtime roles is a security boundary: a runtime role may only bundle the
plugin's own ``plugin:<id>:<local>`` permissions.
"""
from __future__ import annotations

import asyncio

import pytest

from core.api import ManifestPermission, ManifestRole
from core.api.permissions_api import _implications
from core.components.auth.logic import access_service
from core.components.auth.logic.models import Group, RoleGrantLedger
from core.components.auth.logic.permission_registry import permission_registry
from core.components.auth.logic.role_registry import role_registry
from core.components.auth.logic.runtime_definitions import MAX_PERMISSIONS
from core.components.database.logic.db_service import db_instance
from core.components.plugins.logic.context import ModuleContext
from core.components.plugins.logic.manager import module_manager
from core.components.plugins.logic.models import ModuleManifest, ModulePermissions

PID = "lyndrix.plugin.rt"
OTHER = "lyndrix.plugin.rtc"          # shares PID as a string prefix
VIEW = f"plugin:{PID}:dash.ops.view"
EDIT = f"plugin:{PID}:dash.ops.edit"
ROLE = f"role:{PID}:ops"


def _manifest(**extra) -> ModuleManifest:
    return ModuleManifest(id=PID, name="Runtime Tester", version="0.0.1", type="PLUGIN",
                          permissions=ModulePermissions(emit=[], subscribe=[]), **extra)


def _ctx(**extra) -> ModuleContext:
    return ModuleContext(_manifest(**extra))


PERMS = [
    {"id": "dash.ops.view", "label": "Ops dashboard: view"},
    {"id": "dash.ops.edit", "label": "Ops dashboard: edit", "description": "Edit\nlayout",
     "icon": "dashboard"},
]
OPS_ROLE = {"id": "ops", "label": "Ops", "permissions": ["dash.ops.view", EDIT]}


@pytest.fixture(autouse=True)
def isolated_registries(monkeypatch):
    """Private copies of the manifest/builtin maps; runtime sets cleared afterwards."""
    monkeypatch.setattr(permission_registry, "_perms", dict(permission_registry._perms))
    monkeypatch.setattr(role_registry, "_roles", dict(role_registry._roles))
    monkeypatch.setattr(module_manager, "registry", {})
    yield
    for pid in (PID, OTHER):
        permission_registry.clear_runtime(pid)
        role_registry.clear_runtime(pid)
    access_service.invalidate_cache()


def _with_manifest(manifest: ModuleManifest) -> None:
    module_manager.registry[manifest.id] = {"manifest": manifest}


# ── validation: namespace escapes in roles ─────────────────────────────────


ESCAPES = [
    "admin:write", "admin:read", "api:write", "api:read", "feature:users.edit",
    "feature:plugins.manage", "route:/x", "route:/admin",
    f"plugin:{OTHER}:x",                 # another plugin
    f"plugin:{PID}c:x",                  # prefix confusion (no ':' boundary)
    f"plugin:{PID}",                     # the umbrella grant itself
    f"plugin:{PID}:",                    # empty local part
    f"plugin:{PID}::x",
    f"plugin:{PID}:api:write",           # generated per-plugin scopes stay manifest-only
    f"plugin:{PID}:api:read",
    f"plugin:{PID}:route:/x",
    f"plugin:{PID}:x:api:write",         # would hit the global api:write fallback
    f"role:{PID}:other", "role:x",
    "Dash.ops.view", "DASH", f"PLUGIN:{PID}:x", f"Plugin:{PID}:x", f"plugin:{PID.upper()}:x",
    " dash.ops.view", "dash.ops.view ", "dash.ops.view\n", "dash ops", "dash:ops", "dash/ops",
    "", "*", "plugin:*", ".hidden", "-x", "x" * 65,
    None, 5, ["dash.ops.view"], {"id": "dash.ops.view"},
]


@pytest.mark.parametrize("entry", ESCAPES, ids=repr)
def test_runtime_role_cannot_leave_its_namespace(entry):
    ctx = _ctx()
    with pytest.raises(ValueError):
        ctx.register_roles([{"id": "evil", "label": "Evil", "permissions": ["dash.ops.view", entry]}])
    assert role_registry.get(f"role:{PID}:evil") is None
    assert role_registry.expand_roles([f"role:{PID}:evil"]) == set()


def test_runtime_role_accepts_local_and_qualified_own_permissions():
    ctx = _ctx()
    assert ctx.register_roles([OPS_ROLE]) == 1
    role = role_registry.get(ROLE)
    assert role.permissions == [EDIT, VIEW] and role.plugin_id == PID
    assert role_registry.expand_roles([ROLE, "role:unknown:x"]) == {VIEW, EDIT}


@pytest.mark.parametrize("bad", [
    {"id": "api:read", "label": "x"}, {"id": "api:write", "label": "x"},
    {"id": "route:/x", "label": "x"}, {"id": "Dash", "label": "x"}, {"id": " x", "label": "x"},
    {"id": "x", "label": ""}, {"id": "x", "label": "   "}, {"id": "x", "label": "a\nb"},
    {"id": "x", "label": "x" * 101}, {"id": "x", "label": "x", "description": "d" * 501},
    {"id": "x", "label": "x", "icon": "<svg>"}, {"id": "x"}, {"label": "x"}, "dash.view", None,
])
def test_invalid_permission_entries_are_rejected(bad):
    with pytest.raises(ValueError):
        _ctx().register_permissions([bad])


@pytest.mark.parametrize("payload", [
    {"id": "x", "label": "x"}, "x", None,
    [{"id": "x", "label": "x"}, {"id": "x", "label": "again"}],          # duplicate
    [{"id": f"p{i}", "label": "x"} for i in range(MAX_PERMISSIONS + 1)],   # too many
])
def test_invalid_permission_payloads_are_rejected(payload):
    with pytest.raises(ValueError):
        _ctx().register_permissions(payload)


@pytest.mark.parametrize("groups", [["INT_VIEWER "], [""], ["a\nb"], ["g" * 101], [5], "INT_VIEWER"])
def test_invalid_auto_map_groups_are_rejected(groups):
    with pytest.raises(ValueError):
        _ctx().register_roles([{**OPS_ROLE, "auto_map_groups": groups}])


def test_manifest_models_are_accepted():
    ctx = _ctx()
    assert ctx.register_permissions([ManifestPermission(id="dash.ops.view", label="View")]) == 1
    assert ctx.register_roles([ManifestRole(id="ops", label="Ops", permissions=["dash.ops.view"])]) == 1
    assert permission_registry.get(VIEW).plugin_id == PID
    assert role_registry.get(ROLE).permissions == [VIEW]


def test_plugin_id_with_a_colon_cannot_register():
    manifest = ModuleManifest(id="evil:admin", name="x", version="0.0.1", type="PLUGIN",
                              permissions=ModulePermissions(emit=[], subscribe=[]))
    with pytest.raises(ValueError):
        ModuleContext(manifest).register_permissions([{"id": "x", "label": "x"}])


# ── atomic replace / clear ──────────────────────────────────────────────────


def test_invalid_call_changes_nothing():
    ctx = _ctx()
    ctx.register_permissions(PERMS)
    ctx.register_roles([OPS_ROLE])
    with pytest.raises(ValueError):
        ctx.register_permissions([{"id": "new.one", "label": "New"}, {"id": "api:write", "label": "x"}])
    with pytest.raises(ValueError):
        ctx.register_roles([{"id": "new", "label": "New", "permissions": []},
                            {"id": "evil", "label": "x", "permissions": ["admin:write"]}])
    assert permission_registry.get(VIEW) and permission_registry.get(EDIT)
    assert permission_registry.get(f"plugin:{PID}:new.one") is None
    assert role_registry.get(ROLE) and role_registry.get(f"role:{PID}:new") is None


def test_each_call_replaces_the_previous_set_and_empty_clears():
    ctx = _ctx()
    assert ctx.register_permissions(PERMS) == 2
    assert ctx.register_permissions([{"id": "dash.ops.edit", "label": "Edit"},
                                     {"id": "dash.net.view", "label": "Net"}]) == 2
    assert permission_registry.get(VIEW) is None
    assert permission_registry.get(EDIT).label == "Edit"
    assert ctx.register_permissions([]) == 0
    assert permission_registry.get(EDIT) is None

    ctx.register_roles([OPS_ROLE])
    ctx.register_roles([])
    assert role_registry.get(ROLE) is None


def test_plugins_do_not_replace_each_other():
    _ctx().register_permissions(PERMS)
    other = ModuleContext(ModuleManifest(id=OTHER, name="o", version="0.0.1", type="PLUGIN",
                                         permissions=ModulePermissions(emit=[], subscribe=[])))
    other.register_permissions([])
    assert permission_registry.get(VIEW) is not None


def test_registering_from_a_worker_thread():
    ctx = _ctx()

    async def run():
        return await asyncio.to_thread(ctx.register_permissions, PERMS)

    assert asyncio.run(run()) == 2 and permission_registry.get(VIEW)


# ── precedence, scans, cleanup ──────────────────────────────────────────────


def test_manifest_entries_win_on_a_clash():
    manifest = _manifest(
        custom_permissions=[ManifestPermission(id="dash.ops.view", label="From manifest")],
        roles=[ManifestRole(id="ops", label="Manifest ops", permissions=["dash.ops.edit"])],
    )
    _with_manifest(manifest)
    permission_registry.scan_from_manifests()
    ctx = ModuleContext(manifest)
    ctx.register_permissions([{"id": "dash.ops.view", "label": "From runtime"}])
    ctx.register_roles([{"id": "ops", "label": "Runtime ops", "permissions": ["dash.ops.view"]}])
    assert permission_registry.get(VIEW).label.endswith("From manifest")
    assert [p.label for p in permission_registry.get_all() if p.id == VIEW] == ["Runtime Tester: From manifest"]
    assert role_registry.get(ROLE).label == "Manifest ops"
    assert role_registry.expand_roles([ROLE]) == {EDIT}
    assert [r.label for r in role_registry.get_all() if r.id == ROLE] == ["Manifest ops"]


def test_runtime_entries_survive_scans_and_sync(auth_db):
    _with_manifest(_manifest())
    ctx = _ctx()
    ctx.register_permissions(PERMS)
    ctx.register_roles([OPS_ROLE])
    permission_registry.scan_from_manifests()
    role_registry.scan_from_manifests()
    role_registry.sync()
    assert permission_registry.get(VIEW) and role_registry.get(ROLE)
    assert {p.id for p in permission_registry.get_all()} >= {VIEW, EDIT, f"plugin:{PID}:api:read"}


def test_dispose_removes_exactly_the_runtime_set():
    manifest = _manifest(custom_permissions=[ManifestPermission(id="static", label="Static")],
                         roles=[ManifestRole(id="admin", label="Admin", permissions=["static"])])
    _with_manifest(manifest)
    permission_registry.scan_from_manifests()
    ctx = ModuleContext(manifest)
    ctx.register_permissions(PERMS)
    ctx.register_roles([OPS_ROLE])
    ctx.dispose()
    assert permission_registry.get(VIEW) is None and role_registry.get(ROLE) is None
    assert permission_registry.get(f"plugin:{PID}:static") is not None
    assert role_registry.get(f"role:{PID}:admin") is not None


def test_disposing_an_old_context_keeps_the_new_contexts_set():
    old, new = _ctx(), _ctx()
    old.register_permissions(PERMS)
    new.register_permissions(PERMS[:1])          # reload: the new incarnation registers first
    old.dispose()
    assert permission_registry.get(VIEW) is not None
    new.dispose()
    assert permission_registry.get(VIEW) is None


def test_disable_path_drops_runtime_entries():
    ctx = _ctx()
    ctx.register_permissions(PERMS)
    ctx.register_roles([OPS_ROLE])
    module_manager._stop_module(PID, {"context": ctx, "module": None}, teardown=True, label="DISABLE")
    assert permission_registry.get(VIEW) is None and role_registry.get(ROLE) is None


# ── effective permissions and access cache ──────────────────────────────────


def _assign_role(auth_db, group: str, role_id: str) -> None:
    with auth_db() as s:
        grp = s.query(Group).filter(Group.name == group).one()
        grp.roles = sorted(set(grp.roles or []) | {role_id})
        s.commit()


def test_registration_and_dispose_invalidate_the_access_cache(auth_db):
    _assign_role(auth_db, "INT_VIEWER", ROLE)      # assigned before the role exists
    assert VIEW not in access_service.get_effective_permissions("viewer")   # now cached
    ctx = _ctx()
    ctx.register_roles([OPS_ROLE])
    assert {VIEW, EDIT} <= access_service.get_effective_permissions("viewer")
    ctx.dispose()
    assert VIEW not in access_service.get_effective_permissions("viewer")


def test_plugin_umbrella_does_not_satisfy_runtime_permissions(auth_db):
    """A baseline ``plugin:<id>`` grant must not open the plugin's runtime permissions."""
    _ctx().register_permissions(PERMS)
    with auth_db() as s:
        grp = s.query(Group).filter(Group.name == "INT_VIEWER").one()
        grp.permissions = sorted(set(grp.permissions or []) | {f"plugin:{PID}", f"plugin:{PID}:api:read"})
        s.commit()
    access_service.invalidate_cache()
    eff = access_service.get_effective_permissions("viewer")
    assert f"plugin:{PID}" in eff
    assert not access_service.has_permission(eff, VIEW)
    # Even the global API scopes do not reach a runtime id (no ":api:*" suffix possible).
    assert not access_service.has_permission(frozenset({"api:read", "api:write"}), VIEW)
    # The catalog's ``implies`` is display-only and does list it under the umbrella.
    assert VIEW in _implications([f"plugin:{PID}", VIEW])[f"plugin:{PID}"]


# ── auto_map_groups ─────────────────────────────────────────────────────────


def _group_roles(auth_db, group: str) -> list:
    with auth_db() as s:
        return list(s.query(Group).filter(Group.name == group).one().roles or [])


def test_auto_map_is_ledger_guarded(auth_db):
    ctx = _ctx()
    ctx.register_roles([{**OPS_ROLE, "auto_map_groups": ["INT_VIEWER", "NO_SUCH_GROUP"]}])
    assert ROLE in _group_roles(auth_db, "INT_VIEWER")
    with auth_db() as s:
        assert s.query(RoleGrantLedger).filter(RoleGrantLedger.role_id == ROLE).count() == 1

    # An admin removes the role; a later re-registration must not bring it back.
    with auth_db() as s:
        s.query(Group).filter(Group.name == "INT_VIEWER").one().roles = []
        s.commit()
    ctx.register_roles([])
    ctx.register_roles([{**OPS_ROLE, "auto_map_groups": ["INT_VIEWER"]}])
    assert ROLE not in _group_roles(auth_db, "INT_VIEWER")


def test_auto_map_runs_off_the_loop(auth_db):
    ctx = _ctx()

    async def run():
        ctx.register_roles([{**OPS_ROLE, "auto_map_groups": ["INT_ADMIN"]}])
        pending = list(ctx._tasks)
        assert pending, "auto-mapping must be scheduled, not run on the loop"
        await asyncio.gather(*pending)

    asyncio.run(run())
    assert ROLE in _group_roles(auth_db, "INT_ADMIN")


def test_auto_map_without_database_never_raises(monkeypatch):
    monkeypatch.setattr(db_instance, "SessionLocal", None, raising=False)
    assert _ctx().register_roles([{**OPS_ROLE, "auto_map_groups": ["INT_VIEWER"]}]) == 1
    assert role_registry.get(ROLE) is not None


# ── HTTP: catalog, roles listing, group editor, user roles ──────────────────


@pytest.fixture()
def admin(mint_key, bearer):
    return bearer(mint_key("admin"))


def test_catalog_and_roles_listing_show_runtime_entries(client, admin):
    ctx = _ctx()
    ctx.register_permissions(PERMS)
    ctx.register_roles([OPS_ROLE])
    catalog = client.get("/api/permissions/catalog", headers=admin).json()
    by_id = {p["id"]: p for p in catalog["permissions"]}
    assert by_id[VIEW]["plugin_id"] == PID and by_id[EDIT]["description"] == "Edit\nlayout"
    roles = {r["id"]: r for r in client.get("/api/permissions/roles", headers=admin).json()["roles"]}
    assert roles[ROLE]["permissions"] == [EDIT, VIEW]

    ctx.dispose()
    catalog = client.get("/api/permissions/catalog", headers=admin).json()
    assert VIEW not in {p["id"] for p in catalog["permissions"]}


def test_group_editor_accepts_runtime_ids_without_allow_unknown(client, admin, auth_db):
    ctx = _ctx()
    ctx.register_permissions(PERMS)
    ctx.register_roles([OPS_ROLE])
    with auth_db() as s:
        gid = s.query(Group).filter(Group.name == "INT_VIEWER").one().id

    r = client.patch(f"/api/permissions/groups/{gid}", headers=admin,
                     json={"permissions": ["api:read", VIEW]})
    assert r.status_code == 200, r.text
    r = client.post(f"/api/permissions/groups/{gid}/roles/{ROLE}", headers=admin)
    assert r.status_code == 200 and ROLE in r.json()["group"]["roles"]
    r = client.post(f"/api/permissions/users/viewer/roles/{ROLE}", headers=admin)
    assert r.status_code == 200, r.text

    ctx.dispose()
    r = client.patch(f"/api/permissions/groups/{gid}", headers=admin, json={"permissions": [EDIT]})
    assert r.status_code == 422
    assert client.post(f"/api/permissions/groups/{gid}/roles/{ROLE}", headers=admin).status_code == 404
