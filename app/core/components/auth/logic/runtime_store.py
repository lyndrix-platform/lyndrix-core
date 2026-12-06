"""Per-plugin store for definitions registered at runtime (core API 1.15).

The permission and role registries keep manifest/builtin entries in their own
dict, which is rebuilt by ``scan_from_manifests()`` and never shrinks. Runtime
entries live here instead, one immutable set per plugin, so that

* a scan or ``role_registry.sync()`` never touches them,
* removing a plugin's set is exact and can never delete a manifest entry,
* a replace is atomic: writers swap the whole mapping under a lock
  (copy-on-write), readers take one reference and never see half an update —
  safe from ``asyncio.to_thread`` code.

Each set remembers its owner (the registering ``ModuleContext``): a context
disposed after a newer context of the same plugin registered — reload order —
does not remove the newer set.
"""
from __future__ import annotations

import threading
from typing import Dict, Generic, Mapping, Optional, Tuple, TypeVar

T = TypeVar("T")


class RuntimeStore(Generic[T]):
    def __init__(self) -> None:
        self._lock = threading.Lock()
        # plugin id -> (owner, {qualified id: definition}); replaced, never mutated.
        self._sets: Dict[str, Tuple[object, Dict[str, T]]] = {}

    def replace(self, plugin_id: str, defs: Mapping[str, T], owner: object) -> bool:
        """Install ``defs`` as ``plugin_id``'s complete set (empty → remove).
        Returns True when the set of definitions changed."""
        new_defs = dict(defs)
        with self._lock:
            old = self._sets.get(plugin_id)
            sets = dict(self._sets)
            if new_defs:
                sets[plugin_id] = (owner, new_defs)
            else:
                sets.pop(plugin_id, None)
            self._sets = sets
        return (old[1] if old else {}) != new_defs

    def clear(self, plugin_id: str, owner: Optional[object] = None) -> bool:
        """Remove ``plugin_id``'s set — only if ``owner`` registered it (when given).
        Returns True when something was removed."""
        with self._lock:
            current = self._sets.get(plugin_id)
            if current is None or (owner is not None and current[0] is not owner):
                return False
            sets = dict(self._sets)
            del sets[plugin_id]
            self._sets = sets
        return True

    def get(self, qualified_id: str) -> Optional[T]:
        for _owner, defs in self._sets.values():
            found = defs.get(qualified_id)
            if found is not None:
                return found
        return None

    def all(self) -> Dict[str, T]:
        """Every runtime definition, keyed by qualified id."""
        merged: Dict[str, T] = {}
        for _owner, defs in self._sets.values():
            merged.update(defs)
        return merged
