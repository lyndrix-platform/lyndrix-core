"""Validation of permissions and roles a plugin registers at runtime (core API 1.15).

``ctx.register_permissions`` / ``ctx.register_roles`` take definitions that a
plugin usually reads from an admin-editable file. This module is the security
boundary between that data and the permission/role registries:

* ids are namespaced exactly like manifest entries —
  permission ``plugin:<plugin id>:<local id>``, role ``role:<plugin id>:<local id>``;
* local ids are short slugs without ``:`` (``[a-z0-9][a-z0-9_.-]{0,63}``), so a
  runtime id can never look like a generated one (``api:read``, ``api:write``,
  ``route:<path>``) or a scope the access checks treat specially;
* a runtime role may only bundle permissions of the plugin's OWN namespace
  (``<local id>`` or ``plugin:<own id>:<local id>``) — never ``admin:*``,
  ``api:*``, ``feature:*``, ``route:*``, ``role:*``, the umbrella
  ``plugin:<own id>`` or another plugin's permissions;
* counts and text lengths are capped, so a huge or malformed file cannot bloat
  the registries.

A call is validated as a whole: the first invalid entry raises ``ValueError``
and nothing is registered (fail closed). Input is never "repaired" — ids with
other casing, whitespace or extra colons are rejected, not normalised.
"""
from __future__ import annotations

import re
from typing import Any, Dict

from .permission_registry import PermissionDef
from .role_registry import RoleDef

# Local ids: lowercase slug, no ":" (fullmatch only — "$" would accept a trailing newline).
LOCAL_ID_RE = re.compile(r"[a-z0-9][a-z0-9_.-]{0,63}")
# Plugin ids end up inside the qualified ids; one with ":" would blur the namespace.
_PLUGIN_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}")
_ICON_RE = re.compile(r"[a-z0-9_]{1,64}")

MAX_PERMISSIONS = 200
MAX_ROLES = 50
MAX_ROLE_PERMISSIONS = 200
MAX_AUTO_MAP_GROUPS = 10
MAX_LABEL = 100
MAX_DESCRIPTION = 500
MAX_GROUP_NAME = 100     # Group.name / RoleGrantLedger.group_name column size
MAX_ROLE_ID = 150        # RoleGrantLedger.role_id column size


def _plugin_id(plugin_id: str) -> str:
    if not isinstance(plugin_id, str) or not _PLUGIN_ID_RE.fullmatch(plugin_id):
        raise ValueError(f"plugin id {plugin_id!r} cannot own runtime permissions")
    return plugin_id


def _entries(value: Any, kind: str, limit: int) -> list:
    if not isinstance(value, (list, tuple)):
        raise ValueError(f"{kind} must be a list, got {type(value).__name__}")
    if len(value) > limit:
        raise ValueError(f"too many {kind}: {len(value)} > {limit}")
    return list(value)


def _field(entry: Any, name: str, default: Any = None) -> Any:
    """Read ``name`` from a dict or a ManifestPermission/ManifestRole-like object."""
    if isinstance(entry, dict):
        return entry.get(name, default)
    return getattr(entry, name, default)


def _local_id(value: Any, what: str) -> str:
    if not isinstance(value, str) or not LOCAL_ID_RE.fullmatch(value):
        raise ValueError(
            f"{what} {value!r} is not a valid local id "
            f"(lowercase letters, digits, '.', '_', '-'; max 64; no ':')"
        )
    return value


def _text(value: Any, what: str, limit: int, *, multiline: bool) -> str:
    """Labels are required single-line text; descriptions are optional and may
    contain line breaks."""
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ValueError(f"{what} must be a string")
    value = value.strip()
    if not multiline and not value:
        raise ValueError(f"{what} must not be empty")
    if len(value) > limit:
        raise ValueError(f"{what} is longer than {limit} characters")
    allowed = "\n\t" if multiline else ""
    if any(not ch.isprintable() and ch not in allowed for ch in value):
        raise ValueError(f"{what} contains control characters")
    return value


def _icon(value: Any, what: str) -> str:
    if value in (None, ""):
        return "lock"
    if not isinstance(value, str) or not _ICON_RE.fullmatch(value):
        raise ValueError(f"{what} {value!r} is not a valid icon name")
    return value


def _role_permission(plugin_id: str, value: Any, what: str) -> str:
    """Qualify one role entry — only the plugin's own namespace is accepted."""
    if isinstance(value, str):
        if LOCAL_ID_RE.fullmatch(value):
            return f"plugin:{plugin_id}:{value}"
        prefix = f"plugin:{plugin_id}:"
        # The prefix ends with ":", so "plugin:a.b:" never matches "plugin:a.bc:…";
        # the rest must be one local id (no further ":" → no api:/route: suffixes).
        if value.startswith(prefix) and LOCAL_ID_RE.fullmatch(value[len(prefix):]):
            return value
    raise ValueError(
        f"{what} {value!r} is outside this plugin's namespace — a runtime role may "
        f"only contain '<local id>' or 'plugin:{plugin_id}:<local id>'"
    )


def _group_name(value: Any, what: str) -> str:
    if (
        not isinstance(value, str)
        or not value
        or value != value.strip()
        or len(value) > MAX_GROUP_NAME
        or not value.isprintable()
    ):
        raise ValueError(f"{what} {value!r} is not a valid group name")
    return value


def build_permissions(plugin_id: str, entries: Any) -> Dict[str, PermissionDef]:
    """Validate ``entries`` and return ``{qualified id: PermissionDef}``."""
    plugin_id = _plugin_id(plugin_id)
    out: Dict[str, PermissionDef] = {}
    for i, entry in enumerate(_entries(entries, "permissions", MAX_PERMISSIONS)):
        what = f"permissions[{i}]"
        local = _local_id(_field(entry, "id"), f"{what}.id")
        pid = f"plugin:{plugin_id}:{local}"
        if pid in out:
            raise ValueError(f"{what}: duplicate id {local!r}")
        out[pid] = PermissionDef(
            id=pid,
            label=_text(_field(entry, "label"), f"{what}.label", MAX_LABEL, multiline=False),
            category="api",   # same category as manifest custom_permissions
            description=_text(_field(entry, "description"), f"{what}.description",
                              MAX_DESCRIPTION, multiline=True),
            icon=_icon(_field(entry, "icon"), f"{what}.icon"),
            plugin_id=plugin_id,
        )
    return out


def build_roles(plugin_id: str, entries: Any) -> Dict[str, RoleDef]:
    """Validate ``entries`` and return ``{qualified id: RoleDef}``."""
    plugin_id = _plugin_id(plugin_id)
    out: Dict[str, RoleDef] = {}
    for i, entry in enumerate(_entries(entries, "roles", MAX_ROLES)):
        what = f"roles[{i}]"
        local = _local_id(_field(entry, "id"), f"{what}.id")
        rid = f"role:{plugin_id}:{local}"
        if len(rid) > MAX_ROLE_ID:
            raise ValueError(f"{what}: role id {rid!r} is longer than {MAX_ROLE_ID} characters")
        if rid in out:
            raise ValueError(f"{what}: duplicate id {local!r}")
        perms = _entries(_field(entry, "permissions", []), f"{what}.permissions",
                         MAX_ROLE_PERMISSIONS)
        groups = _entries(_field(entry, "auto_map_groups", []), f"{what}.auto_map_groups",
                          MAX_AUTO_MAP_GROUPS)
        out[rid] = RoleDef(
            id=rid,
            label=_text(_field(entry, "label"), f"{what}.label", MAX_LABEL, multiline=False),
            plugin_id=plugin_id,
            permissions=sorted({
                _role_permission(plugin_id, p, f"{what}.permissions[{j}]")
                for j, p in enumerate(perms)
            }),
            auto_map_groups=sorted({
                _group_name(g, f"{what}.auto_map_groups[{j}]") for j, g in enumerate(groups)
            }),
            description=_text(_field(entry, "description"), f"{what}.description",
                              MAX_DESCRIPTION, multiline=True),
        )
    return out
