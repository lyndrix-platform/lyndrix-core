"""Role registry — manifest-declared permission bundles (Identity 2.0).

Roles are NOT database entities and NOT checkable permission ids directly. A
``ManifestRole`` is declarative metadata: "this plugin's *admin* role means
these permissions, and it should attach to these groups by default". The
registry mirrors ``PermissionRegistry`` (in-memory, rebuilt from manifests).

Roles are assignable and expanded at resolution time: a role id lives in
``Group.roles`` (assigned via :meth:`apply_role_to_group` or the auto-mapping
pass below) and its permissions are unioned in live by
``access_service.get_effective_permissions`` via :meth:`expand_roles` — so a
plugin upgrade that changes what a role grants takes effect immediately
(after the 5s cache), unlike the old melt-once-into-Group.permissions model.
Auto-mapping a role onto its declared default groups still happens AT MOST
ONCE per (role, group) pair, recorded in the ``RoleGrantLedger`` table, so an
admin who later removes the role from a group is never silently re-added on
reboot or plugin re-activation.

Plugins can also register roles at runtime (``ctx.register_roles``, API 1.15).
Those live in a separate per-plugin store, are validated by
``runtime_definitions`` (own namespace only), lose against a manifest role
with the same id and disappear when the plugin's context is disposed.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional

from core.logger import get_logger
from .runtime_store import RuntimeStore

log = get_logger("Core:RoleRegistry")


@dataclass
class RoleDef:
    id: str                      # "role:<plugin_id>:<suffix>"
    label: str
    plugin_id: str
    permissions: List[str] = field(default_factory=list)   # fully-qualified ids
    auto_map_groups: List[str] = field(default_factory=list)
    description: str = ""


def _qualify(plugin_id: str, perm: str) -> str:
    """Namespace a local suffix; pass fully-qualified ids through verbatim.

    Manifest roles only — runtime roles (``ctx.register_roles``) are qualified
    by ``runtime_definitions`` and restricted to the plugin's own namespace."""
    if perm.startswith(("api:", "feature:", "route:", "plugin:")):
        return perm
    return f"plugin:{plugin_id}:{perm}"


class RoleRegistry:
    def __init__(self) -> None:
        self._roles: Dict[str, RoleDef] = {}
        # Plugin-registered at runtime (ctx.register_roles, API 1.15). Kept
        # apart from _roles so scans/sync never touch them and removal is exact.
        self._runtime: RuntimeStore[RoleDef] = RuntimeStore()

    def register(self, rdef: RoleDef) -> None:
        self._roles[rdef.id] = rdef

    def set_runtime(self, plugin_id: str, defs: Dict[str, RoleDef], owner: object) -> bool:
        """Replace ``plugin_id``'s runtime roles with ``defs`` (already
        validated by ``runtime_definitions.build_roles``). Returns True when
        the set changed."""
        for rid in sorted(set(defs) & set(self._roles)):
            log.warning(f"ROLES: runtime role '{rid}' is shadowed by the manifest role.")
        return self._runtime.replace(plugin_id, defs, owner)

    def clear_runtime(self, plugin_id: str, owner: Optional[object] = None) -> bool:
        """Drop ``plugin_id``'s runtime roles (only ``owner``'s, when given)."""
        return self._runtime.clear(plugin_id, owner)

    def get(self, role_id: str) -> Optional[RoleDef]:
        # A manifest role wins over a runtime role with the same id.
        return self._roles.get(role_id) or self._runtime.get(role_id)

    def get_all(self) -> List[RoleDef]:
        merged = {**self._runtime.all(), **self._roles}
        return sorted(merged.values(), key=lambda r: r.id)

    def expand_roles(self, role_ids: Iterable[str]) -> set[str]:
        """Union of the permission lists of the given registered role ids.

        Unknown ids (e.g. a role from a since-uninstalled/renamed plugin) are
        skipped with a debug log — a stale entry in ``Group.roles`` must never
        break authorization resolution.
        """
        result: set[str] = set()
        for rid in role_ids or []:
            role = self.get(rid)
            if role is None:
                log.debug(f"ROLES: expand_roles() — unknown role id '{rid}', skipping.")
                continue
            result.update(role.permissions)
        return result

    # ------------------------------------------------------------------
    # Assignment (Group.roles mutation — used by the permissions API)
    # ------------------------------------------------------------------

    def apply_role_to_group(self, group_id: int, role_id: str):
        """Assign ``role_id`` to a group's ``Group.roles`` list (deduped,
        sorted). Returns the updated ``Group`` row, or ``None`` if the group
        doesn't exist. Callers validate ``role_id`` against the registry
        themselves (the permissions API does, for a clean 404/400) — this
        method stores whatever id it's given."""
        from core.components.database.logic.db_service import db_instance
        from .models import Group

        with db_instance.SessionLocal() as s:
            grp = s.query(Group).filter(Group.id == group_id).first()
            if grp is None:
                return None
            roles = set(grp.roles or [])
            if role_id not in roles:
                roles.add(role_id)
                grp.roles = sorted(roles)
                s.commit()
                s.refresh(grp)
                log.info(f"ROLES: assigned '{role_id}' to group '{grp.name}'.")
            return grp

    def remove_role_from_group(self, group_id: int, role_id: str):
        """Remove ``role_id`` from a group's ``Group.roles`` list. Returns the
        updated ``Group`` row, or ``None`` if the group doesn't exist."""
        from core.components.database.logic.db_service import db_instance
        from .models import Group

        with db_instance.SessionLocal() as s:
            grp = s.query(Group).filter(Group.id == group_id).first()
            if grp is None:
                return None
            roles = list(grp.roles or [])
            if role_id in roles:
                roles.remove(role_id)
                grp.roles = sorted(roles)
                s.commit()
                s.refresh(grp)
                log.info(f"ROLES: removed '{role_id}' from group '{grp.name}'.")
            return grp

    def scan_from_manifests(self) -> None:
        """Rebuild role defs from every loaded manifest (idempotent)."""
        try:
            from core.components.plugins.logic.manager import module_manager
        except Exception as e:  # pragma: no cover - defensive
            log.warning(f"ROLES: Could not import module_manager: {e}")
            return

        for manifest in module_manager.get_manifests():
            for role in getattr(manifest, "roles", None) or []:
                self.register(RoleDef(
                    id=f"role:{manifest.id}:{role.id}",
                    label=role.label,
                    plugin_id=manifest.id,
                    permissions=[_qualify(manifest.id, p) for p in role.permissions],
                    auto_map_groups=list(role.auto_map_groups),
                    description=role.description,
                ))

    # ------------------------------------------------------------------
    # Auto-mapping (ledger-guarded, applied at IAM bootstrap + plugin enable)
    # ------------------------------------------------------------------

    def apply_auto_mappings(self) -> int:
        """Assign each role's id to its auto_map groups — once.

        Unlike the old melt-once model, this seeds the ROLE ID into
        ``Group.roles`` rather than expanding its permissions into
        ``Group.permissions`` — the permissions are unioned in live by
        ``access_service`` via :meth:`expand_roles`, so a later plugin
        upgrade changing what the role grants takes effect immediately.

        Returns the number of (role, group) pairs newly applied. Unknown
        groups are skipped with a warning (they may be seeded later; the next
        pass picks them up because no ledger row was written). Still applied
        AT MOST ONCE per (role, group) pair via ``RoleGrantLedger`` — an admin
        who later removes the role from ``Group.roles`` is never silently
        re-added on reboot or plugin re-activation. Never raises.
        """
        applied = 0
        try:
            from core.components.database.logic.db_service import db_instance
            from .models import Group, RoleGrantLedger
            from . import access_service
        except Exception as e:  # pragma: no cover - defensive
            log.warning(f"ROLES: auto-mapping unavailable: {e}")
            return 0

        try:
            with db_instance.SessionLocal() as s:
                done = {
                    (row.role_id, row.group_name)
                    for row in s.query(RoleGrantLedger).all()
                }
                for role in self.get_all():
                    for group_name in role.auto_map_groups:
                        if (role.id, group_name) in done:
                            continue
                        grp = s.query(Group).filter(Group.name == group_name).first()
                        if grp is None:
                            log.warning(
                                f"ROLES: auto-map target group '{group_name}' for "
                                f"{role.id} does not exist yet — skipping."
                            )
                            continue
                        roles = set(grp.roles or [])
                        if role.id not in roles:
                            roles.add(role.id)
                            grp.roles = sorted(roles)
                        s.add(RoleGrantLedger(role_id=role.id, group_name=group_name))
                        applied += 1
                        log.info(f"ROLES: assigned {role.id} -> {group_name}")
                if applied:
                    s.commit()
        except Exception as e:  # pragma: no cover - defensive
            log.warning(f"ROLES: auto-mapping failed: {e}")
            return applied

        if applied:
            access_service.invalidate_cache()
        return applied


    def apply_baseline_grants(self) -> int:
        """Zero-config per-plugin visibility for the default INT_* groups.

        For every PLUGIN manifest (once per plugin+group, ledger key
        ``baseline:<plugin_id>``): ``plugin:<id>`` + ``plugin:<id>:api:read``
        to all three default groups, ``plugin:<id>:api:write`` to INT_USER and
        INT_ADMIN. Plugins needing stricter defaults declare a ManifestRole
        with a narrower ``auto_map_groups`` on top. Never raises.
        """
        grants: dict[str, tuple[str, ...]] = {
            "INT_VIEWER": ("plugin:{id}", "plugin:{id}:api:read"),
            "INT_USER": ("plugin:{id}", "plugin:{id}:api:read", "plugin:{id}:api:write"),
            "INT_ADMIN": ("plugin:{id}", "plugin:{id}:api:read", "plugin:{id}:api:write"),
        }
        applied = 0
        try:
            from core.components.database.logic.db_service import db_instance
            from core.components.plugins.logic.manager import module_manager
            from .models import Group, RoleGrantLedger
            from . import access_service
        except Exception as e:  # pragma: no cover - defensive
            log.warning(f"ROLES: baseline grants unavailable: {e}")
            return 0

        try:
            plugin_ids = [
                m.id for m in module_manager.get_manifests()
                if getattr(m, "type", "PLUGIN") == "PLUGIN"
            ]
            with db_instance.SessionLocal() as s:
                done = {
                    (row.role_id, row.group_name)
                    for row in s.query(RoleGrantLedger).all()
                }
                for pid in plugin_ids:
                    ledger_id = f"baseline:{pid}"
                    for group_name, templates in grants.items():
                        if (ledger_id, group_name) in done:
                            continue
                        grp = s.query(Group).filter(Group.name == group_name).first()
                        if grp is None:
                            continue  # default group not seeded yet — next pass
                        perms = list(grp.permissions or [])
                        added = [
                            t.format(id=pid) for t in templates
                            if t.format(id=pid) not in perms
                        ]
                        if added:
                            grp.permissions = sorted(perms + added)
                        s.add(RoleGrantLedger(role_id=ledger_id, group_name=group_name))
                        applied += 1
                if applied:
                    s.commit()
        except Exception as e:  # pragma: no cover - defensive
            log.warning(f"ROLES: baseline grants failed: {e}")
            return applied

        if applied:
            log.info(f"ROLES: applied baseline plugin grants ({applied} pair(s)).")
            access_service.invalidate_cache()
        return applied

    def sync(self) -> None:
        """Full pass: rebuild defs from manifests, then apply baseline + role
        auto-mappings. Called on system:boot_complete and plugin activation."""
        self.scan_from_manifests()
        self.apply_baseline_grants()
        self.apply_auto_mappings()


# Singleton
role_registry = RoleRegistry()
