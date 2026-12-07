import ast
import json
import os
import sys
import shutil
import asyncio
import zipfile
import time
import tempfile
import subprocess
import httpx
import re
from pathlib import Path
from config import settings
from core.logger import get_logger, mask_text
from core.bus import bus
from . import git_providers
from .requirements_guard import check_requirements, pip_environment

log = get_logger("Core:PluginService")

# --- Plugin collection source config ---
# The collection is cloned locally by the git-manager plugin.
# git-manager stores repos under /data/storage/git_repos/{repo_id}.
# Source URL is configurable via LYNDRIX_PLUGIN_COLLECTION_URL (defaults to the
# lyndrix-platform org); see config.Settings.
# The URL is an editable setting hydrated from Vault AFTER this module is
# imported, so it must be read when used — as module constants (computed at
# import) the "Plugin Collection URL" setting never took effect.
def collection_repo_url() -> str:
    return settings.LYNDRIX_PLUGIN_COLLECTION_URL


def collection_repo_id() -> str:
    return collection_repo_url().rstrip("/").rsplit("/", 1)[-1].removesuffix(".git")


def collection_json_path() -> Path:
    return Path("/data/storage/git_repos") / collection_repo_id() / "plugin-directory" / "plugins.json"


def collection_fallback_url() -> str:
    """HTTP fallback (used when the local clone is not yet available).
    Override via PLUGIN_COLLECTION_URL env var, else derived from the collection URL."""
    return os.environ.get("PLUGIN_COLLECTION_URL") or _raw_collection_fallback_url(collection_repo_url())


# Backwards-compatible module attributes (COLLECTION_REPO_URL, …): resolved on
# access so importers also see the current setting.
_LAZY_COLLECTION_ATTRS = {
    "COLLECTION_REPO_URL": collection_repo_url,
    "COLLECTION_REPO_ID": collection_repo_id,
    "COLLECTION_LOCAL_PATH": lambda: collection_json_path().parent.parent,
    "COLLECTION_JSON_PATH": collection_json_path,
    "COLLECTION_FALLBACK_URL": collection_fallback_url,
}


def __getattr__(name: str):
    resolver = _LAZY_COLLECTION_ATTRS.get(name)
    if resolver is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return resolver()


def _raw_collection_fallback_url(git_url: str) -> str:
    """Derive the raw GitHub plugins.json URL from the collection git URL."""
    base = git_url.rstrip("/").removesuffix(".git")
    if base.startswith("https://github.com/"):
        owner_repo = base[len("https://github.com/"):]
        return (
            f"https://raw.githubusercontent.com/{owner_repo}"
            "/main/plugin-directory/plugins.json"
        )
    return base

# How often to check for new commits on main (seconds).
COLLECTION_POLL_INTERVAL = int(os.environ.get("PLUGIN_COLLECTION_POLL_INTERVAL", "900"))  # 15 min

class PluginInstallError(RuntimeError):
    """An install/upgrade step failed and the plugin must not be swapped in.

    ``transient`` marks a failure that says nothing about the plugin: the
    package index or the network did not answer (see ``is_transient_failure``).
    The attempt still fails; the cluster reconcile retries it soon instead of
    backing off for minutes.
    """

    def __init__(self, message: str, *, transient: bool = False):
        super().__init__(message)
        self.transient = transient


# pip prints these (on its retry warnings and final errors) when the index or
# the network failed — as opposed to "No matching distribution found" for a
# requirement that does not exist, which no retry will fix. Matched against
# pip's stderr in lower case; a version/requirement problem WITHOUT one of
# these stays permanent.
_PIP_TRANSIENT_MARKERS = (
    "connection broken", "newconnectionerror", "connecttimeouterror", "readtimeouterror",
    "connection refused", "connection reset", "connection aborted", "remote end closed connection",
    "temporary failure in name resolution", "name or service not known", "failed to resolve",
    "network is unreachable", "no route to host", "max retries exceeded", "read timed out",
    "connection timed out", "proxyerror", "sslerror", "ssleoferror", "incompleteread",
    "protocolerror", "http error 429", "http error 500", "http error 502", "http error 503",
    "http error 504", "429 client error", "500 server error", "502 server error",
    "503 server error", "504 server error",
)


def pip_failure_is_transient(stderr_text: str) -> bool:
    """Did pip fail because the index/network did not answer?"""
    text = (stderr_text or "").lower()
    return any(marker in text for marker in _PIP_TRANSIENT_MARKERS)


def is_transient_failure(exc: BaseException) -> bool:
    """True for install failures worth a quick retry: a pip run that could not
    reach its index, and a provider (archive/API) request that failed in
    transport or with 429/5xx."""
    if isinstance(exc, PluginInstallError):
        return bool(exc.transient)
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code == 429 or exc.response.status_code >= 500
    return isinstance(exc, (httpx.TransportError, asyncio.TimeoutError))


class PluginService:
    def __init__(self):
        # FIX: Robust path finding
        # app/core/components/plugins/logic/plugin_service.py -> app/plugins
        self.plugin_dir = Path(__file__).parents[4] / "plugins"
        self.plugin_dir.mkdir(parents=True, exist_ok=True)
        self.github_api_base = "https://api.github.com/repos"
        # Per-repo install serialization (see install_plugin).
        self._install_locks: dict = {}
        # repo folder name → was the latest failed install of it transient?
        # (entry removed by the next successful install). Read by the cluster
        # reconcile to choose between a quick retry and the long back-off.
        self._install_failures: dict = {}
        self._warned_ambiguous_gitlab_host = False
        
        # Cache für Marketplace-Daten
        self._marketplace_cache = []
        self._cache_timestamp = 0
        self._tag_cache = {}
        self._tag_cache_timestamp = {}
        # Version tags shipped in the plugin-collection index, keyed by
        # normalized repo URL. Refreshed whenever the collection is loaded; used
        # to populate version pickers without hitting GitHub on every click.
        self._collection_versions = {}
        self._cache_ttl = 900  # 15 Minuten Cache-Dauer
        # Negative cache: after a failed collection fetch, skip ALL remote
        # retries until this deadline. Without it every /plugins open paid the
        # full HTTP-fallback timeout again while no collection clone exists.
        self._negative_cache_until = 0.0
        self._repo_cache = {}
        self._repo_cache_timestamp = {}
        # Tracks the last known remote HEAD commit to avoid unnecessary git pulls.
        self._last_known_head: str | None = None
        self._watcher_task: asyncio.Task | None = None
        # Background update-checker state: module_id -> newest release tag
        # seen. Deliberately in-memory (cheap to recompute shortly after every
        # boot; same convention as _tag_cache). The cluster-wide truth is the
        # plugin_states.latest_version column the leader writes (core 1.8.1);
        # _latest_from_db() reads it back with a short cache so every instance
        # answers /api/plugins with the same update badge.
        self._latest_known: dict[str, str] = {}
        self._latest_db: dict[str, str] = {}
        self._latest_db_at: float = 0.0
        self._update_checker_task: asyncio.Task | None = None

    def _extract_repo_info(self, github_url: str):
        parts = github_url.rstrip("/").split("/")
        if len(parts) >= 2:
            repo = parts[-1]
            if repo.endswith(".git"):
                repo = repo[:-4]
            return parts[-2], repo
        raise ValueError("Invalid GitHub URL format")

    @staticmethod
    def _extract_manifest_field(entrypoint_path: str, field: str) -> str | None:
        """Statically extract a string field of the ``ModuleManifest(...)`` call
        in an entrypoint.py by parsing the source — never executing it.

        Plugin entrypoints declare their manifest via a top-level
        ``manifest = ModuleManifest(id="...", version="...", ...)`` call and
        routinely use relative imports, so executing the module standalone fails.
        AST parsing avoids that and is also safer: we read the identity/version of
        untrusted code without running it. Returns the value when it is declared
        as a string literal, else ``None``.
        """
        try:
            source = Path(entrypoint_path).read_text(encoding="utf-8")
            tree = ast.parse(source)
        except (OSError, SyntaxError, ValueError) as e:
            log.error(f"Failed to parse entrypoint '{entrypoint_path}': {e}")
            return None

        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            func_name = (
                func.attr if isinstance(func, ast.Attribute)
                else func.id if isinstance(func, ast.Name)
                else None
            )
            if func_name != "ModuleManifest":
                continue
            for kw in node.keywords:
                if kw.arg == field and isinstance(kw.value, ast.Constant) \
                        and isinstance(kw.value.value, str):
                    return kw.value.value
        return None

    @staticmethod
    def _extract_manifest_id(entrypoint_path: str) -> str | None:
        """Statically extract ``manifest.id`` (see ``_extract_manifest_field``)."""
        return PluginService._extract_manifest_field(entrypoint_path, "id")

    def _read_manifest_id(self, plugin_path: Path) -> str | None:
        """Best-effort read of manifest.id from an entrypoint.py without
        importing or executing the module."""
        entrypoint_path = plugin_path / "entrypoint.py"
        if not entrypoint_path.exists():
            return None
        return self._extract_manifest_id(str(entrypoint_path))

    def _read_manifest_version(self, plugin_path: Path) -> str | None:
        """Best-effort read of manifest.version from a plugin dir (no import)."""
        entrypoint_path = plugin_path / "entrypoint.py"
        if not entrypoint_path.exists():
            return None
        return self._extract_manifest_field(str(entrypoint_path), "version")

    # ------------------------------------------------------------------
    # Rollback / restore-point helpers
    # ------------------------------------------------------------------
    def _previous_path(self, safe_repo_name: str) -> Path:
        return self.plugin_dir / f".previous_{safe_repo_name}"

    def has_previous(self, safe_repo_name: str) -> bool:
        """True when a retained previous version exists to revert to."""
        return self._previous_path(safe_repo_name).exists()

    def previous_version(self, safe_repo_name: str) -> str | None:
        """Version label of the retained previous version, if any."""
        prev = self._previous_path(safe_repo_name)
        return self._read_manifest_version(prev) if prev.exists() else None

    def restore_previous(self, safe_repo_name: str) -> bool:
        """Swap the retained ``.previous_<repo>`` back into place, discarding the
        current (failed/unwanted) version. Used by auto-revert and manual
        rollback. Returns True on success."""
        plugin_path = self.plugin_dir / safe_repo_name
        previous_path = self._previous_path(safe_repo_name)
        if not previous_path.exists():
            log.warning(f"ROLLBACK: No previous version retained for '{safe_repo_name}'.")
            return False
        failed_path = self.plugin_dir / f".failed_{safe_repo_name}"
        try:
            if failed_path.exists():
                shutil.rmtree(failed_path, ignore_errors=True)
            if plugin_path.exists():
                plugin_path.rename(failed_path)
            previous_path.rename(plugin_path)
            shutil.rmtree(failed_path, ignore_errors=True)
            log.info(f"ROLLBACK: Restored previous version of '{safe_repo_name}'.")
            return True
        except Exception as exc:
            log.error(f"ROLLBACK: Failed to restore previous '{safe_repo_name}': {exc}", exc_info=True)
            # Best effort: if current was moved out but restore failed, put it back.
            if not plugin_path.exists() and failed_path.exists():
                failed_path.rename(plugin_path)
            return False

    async def rollback_plugin(self, module_id: str, repo_name: str) -> bool:
        """Operator-triggered one-click revert to the retained previous version.
        Restores files, asks the ModuleManager to reload, and records history."""
        safe_repo_name = repo_name.replace("-", "_")
        prev_version = self.previous_version(safe_repo_name)
        if not self.restore_previous(safe_repo_name):
            bus.emit("plugin:install_failed", {"repo": repo_name, "error": "no_previous_version"})
            return False
        self._record_history(module_id, repo_name, prev_version, action="rollback", outcome="ok")
        # Reload the restored version and announce the revert.
        bus.emit("plugin:files_changed", {"action": "install", "name": safe_repo_name})
        bus.emit("plugin:rolled_back", {"repo": repo_name, "module_id": module_id, "version": prev_version})
        log.info(f"ROLLBACK: '{repo_name}' reverted to previous version {prev_version}.")
        return True

    def _record_history(self, module_id, repo_name, version, *, action, outcome,
                        previous_version=None, error=None):
        """Append one audit row to plugin_version_history (best-effort)."""
        try:
            from core.components.database.logic.db_service import db_instance
            from .models import PluginVersionHistory
            if not db_instance.engine:
                return
            # Once per engine, under the cluster bootstrap lock (was: a checkfirst
            # round trip per call, racing between instances).
            from core.components.database.logic.tx import ensure_table_once
            ensure_table_once(PluginVersionHistory.__table__)
            with db_instance.SessionLocal() as session:
                session.add(PluginVersionHistory(
                    module_id=module_id, repo_name=repo_name, version=version,
                    previous_version=previous_version, action=action, outcome=outcome,
                    error=(error[:1000] if isinstance(error, str) else error),
                ))
                session.commit()
        except Exception as exc:
            log.debug(f"HISTORY: could not record {action}/{outcome} for {repo_name}: {exc}")

    def _verify_plugin_identity(self, staging_path: str, expected_id: str) -> bool:
        """Verify the extracted plugin's manifest.id matches the expected
        identity, to prevent install/upgrade-time substitution attacks.

        The id is read statically (see ``_extract_manifest_id``) so plugins that
        use relative imports in their entrypoint verify correctly."""
        entrypoint_path = os.path.join(staging_path, "entrypoint.py")
        if not os.path.exists(entrypoint_path):
            log.error("No entrypoint.py found in downloaded archive.")
            return False

        actual_id = self._extract_manifest_id(entrypoint_path)
        if actual_id is None:
            log.error("Unable to read manifest id from staged entrypoint.py.")
            return False
        if actual_id != expected_id:
            log.error(
                f"Identity mismatch: expected '{expected_id}', "
                f"archive contains '{actual_id}'"
            )
            return False
        return True

    def _normalize_repo_name(self, repo_name: str) -> str:
        return repo_name.replace("-", "_")

    def _repo_aliases(self, repo_name: str):
        normalized = self._normalize_repo_name(repo_name)
        aliases = {normalized}
        # Plugins are mounted under their bare name (e.g. ``discord_notifier``)
        # while the collection lists them as ``lyndrix-plugin-discord-notifier``.
        # Add the prefix-stripped forms so installed records match.
        for prefix in ("lyndrix_plugin_", "lyndrix_", "plugin_"):
            if normalized.startswith(prefix):
                aliases.add(normalized[len(prefix):])
        return aliases

    def _read_marketplace_urls(self):
        list_file = Path(__file__).parents[4] / "assets" / "plugin-list.txt"
        if not list_file.exists():
            return []
        with open(list_file, "r", encoding="utf-8") as handle:
            return [line.strip() for line in handle.readlines() if line.strip() and not line.startswith("#")]

    def _get_remote_head(self) -> str | None:
        """Run git ls-remote to get the current HEAD of the collection repo.
        This is a lightweight network check — no clone or fetch needed.
        Returns the commit SHA, or None on failure.
        """
        try:
            result = subprocess.run(
                ["git", "ls-remote", collection_repo_url(), "HEAD"],
                capture_output=True, text=True, timeout=10,
            )
            if result.returncode == 0 and result.stdout:
                return result.stdout.split()[0]
        except Exception as exc:
            log.debug(f"COLLECTION: ls-remote check failed: {exc}")
        return None

    def _request_git_sync(self):
        """Emit git:sync so the git-manager plugin clones/pulls the collection."""
        log.info("COLLECTION: Requesting git-manager to sync plugin collection...")
        bus.emit("git:sync", {
            "repo_id": collection_repo_id(),
            "url": collection_repo_url(),
            "auth_type": "none",  # public repo — no token needed
        })

    def start_collection_watcher(self):
        """Start a background task that polls for new commits and syncs when needed.
        Call this once from the plugins component setup().
        """
        if self._watcher_task and not self._watcher_task.done():
            return
        self._watcher_task = bus.create_tracked_task(
            self._collection_watcher_loop(), name="plugin_collection_watcher"
        )
        log.info(f"COLLECTION: Watcher started (poll interval: {COLLECTION_POLL_INTERVAL}s).")

    async def _collection_watcher_loop(self):
        """Periodically check the remote HEAD and sync only when it has changed.
        The initial sync is triggered by on_boot_complete() once all plugins
        (including git-manager) are active. This loop only handles periodic polling.
        """
        while True:
            await asyncio.sleep(COLLECTION_POLL_INTERVAL)
            try:
                remote_head = await asyncio.get_event_loop().run_in_executor(
                    None, self._get_remote_head
                )
                if remote_head and remote_head != self._last_known_head:
                    log.info(
                        f"COLLECTION: New commit detected ({remote_head[:8]}). Requesting sync."
                    )
                    self._request_git_sync()
                    self._last_known_head = remote_head
                else:
                    log.debug("COLLECTION: No new commits, skipping sync.")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning(f"COLLECTION: Watcher iteration failed: {exc}")

    def on_boot_complete(self, payload: dict = None):
        """Trigger the initial git sync once all plugins (including git-manager) are active."""
        log.info("COLLECTION: Boot complete — requesting initial collection sync.")
        self._request_git_sync()
        # One immediate update check so the badge appears without waiting a
        # full interval (delayed a little to let the collection sync land).
        bus.create_tracked_task(self._initial_update_check(), name="plugin_update_check_initial")

    # ------------------------------------------------------------------
    # Background update checker (WS-2.B)
    # ------------------------------------------------------------------

    def start_update_checker(self):
        """Start the periodic latest-version check. Call once from setup()."""
        if self._update_checker_task and not self._update_checker_task.done():
            return
        self._update_checker_task = bus.create_tracked_task(
            self._update_checker_loop(), name="plugin_update_checker"
        )
        log.info("UPDATES: Background update checker started.")

    async def _initial_update_check(self):
        await asyncio.sleep(30)
        await self._check_all_updates()

    async def _update_checker_loop(self):
        while True:
            try:
                from config import settings

                interval = max(300, int(getattr(settings, "LYNDRIX_PLUGIN_UPDATE_CHECK_INTERVAL_S", 21600)))
            except Exception:
                interval = 21600
            await asyncio.sleep(interval)
            try:
                await self._check_all_updates()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning(f"UPDATES: Check iteration failed: {exc}")

    async def _check_all_updates(self):
        """Compare every installed plugin against its newest release tag.

        Cluster: only the leader checks (one set of tags-API calls per cluster
        instead of one per instance — the unauthenticated GitHub limit is 60
        requests/hour per egress IP). It records the newest tag in
        plugin_states.latest_version for every instance to read and emits
        plugin:update_available (bridged) on a new 'newer available' transition.
        Reuses get_plugin_versions (900s tag cache).
        """
        from packaging.version import InvalidVersion, Version

        from .manager import module_manager

        if not self._announces_updates():
            return
        found: dict[str, str] = {}
        for module_id, entry in list(module_manager.registry.items()):
            manifest = entry.get("manifest")
            if manifest is None or getattr(manifest, "type", "PLUGIN") != "PLUGIN":
                continue
            repo_url = getattr(manifest, "repo_url", None)
            if not repo_url:
                continue
            try:
                versions = await self.get_plugin_versions(repo_url)
            except Exception as exc:
                log.debug(f"UPDATES: version fetch failed for {module_id}: {exc}")
                continue
            parsed: list[tuple] = []
            for tag in versions or []:
                if tag == "latest":
                    continue
                try:
                    parsed.append((Version(str(tag).lstrip("v")), str(tag)))
                except InvalidVersion:
                    continue
            if not parsed:
                continue
            latest_v, latest_tag = max(parsed, key=lambda p: p[0])
            previous = self._latest_known.get(module_id)
            self._latest_known[module_id] = latest_tag
            found[module_id] = latest_tag
            try:
                current_v = Version(str(manifest.version).lstrip("v"))
            except InvalidVersion:
                continue
            if latest_v > current_v and previous != latest_tag:
                log.info(
                    f"UPDATES: {module_id} has an update: {manifest.version} -> {latest_tag}"
                )
                bus.emit("plugin:update_available", {
                    "plugin_id": module_id,
                    "current_version": str(manifest.version),
                    "latest_version": latest_tag,
                })
        if found:
            await asyncio.to_thread(self._store_latest, found)

    def _store_latest(self, found: dict[str, str]) -> None:
        """Persist the newest tags (blocking) so every instance shows them."""
        from datetime import datetime, timezone

        from core.components.database.logic.db_service import db_instance
        from .models import PluginState

        if not (db_instance.is_connected and db_instance.SessionLocal):
            return
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        try:
            with db_instance.SessionLocal() as s:
                for module_id, latest in found.items():
                    row = s.get(PluginState, module_id)
                    if row is not None:
                        row.latest_version = latest
                        row.latest_checked_at = now
                s.commit()
            self._latest_db.update(found)
            self._latest_db_at = time.time()
        except Exception as exc:
            log.debug(f"UPDATES: could not store latest versions: {exc}")

    def _latest_from_db(self, max_age_s: float = 60.0) -> dict[str, str]:
        """``{module_id: latest_tag}`` from plugin_states (cached ``max_age_s``)."""
        if time.time() - self._latest_db_at < max_age_s:
            return self._latest_db
        from core.components.database.logic.db_service import db_instance
        from .models import PluginState

        self._latest_db_at = time.time()
        if not (db_instance.is_connected and db_instance.SessionLocal):
            return self._latest_db
        try:
            with db_instance.SessionLocal() as s:
                rows = s.query(PluginState.module_id, PluginState.latest_version).all()
            self._latest_db = {mid: ver for mid, ver in rows if ver}
        except Exception as exc:
            log.debug(f"UPDATES: could not read latest versions: {exc}")
        return self._latest_db

    def note_latest(self, module_id: str, latest_tag: str | None) -> None:
        """A peer (the leader) announced a newer tag — remember it right away."""
        if module_id and latest_tag:
            self._latest_known[module_id] = str(latest_tag)
            self._latest_db[module_id] = str(latest_tag)

    def latest_version_info(self, module_id: str, current_version: str) -> tuple[str | None, bool]:
        """(latest_tag, update_available) from the in-memory check — no I/O.

        Defensive on non-semver versions: any parse failure means
        (None, False), never an exception on the /api/plugins hot path.
        """
        from packaging.version import InvalidVersion, Version

        latest = self._latest_known.get(module_id) or self._latest_from_db().get(module_id)
        if not latest:
            return None, False
        try:
            return latest, Version(latest.lstrip("v")) > Version(str(current_version).lstrip("v"))
        except InvalidVersion:
            return latest, False

    def on_git_status_update(self, payload: dict):
        """Called when git-manager emits git:status_update.
        Invalidates the marketplace cache so the next fetch reads fresh data.
        """
        if payload.get("repo_id") != collection_repo_id():
            return
        if payload.get("status") == "synced":
            log.info("COLLECTION: git-manager sync complete — invalidating marketplace cache.")
            self._marketplace_cache = []
            self._cache_timestamp = 0
            # A fresh clone just arrived — drop any armed negative cache so the
            # next fetch reads it immediately instead of waiting out the window.
            self._negative_cache_until = 0.0

    def get_marketplace_source_map(self) -> dict:
        """Returns a sync map of normalized repo name -> url.
        Uses the in-memory cache populated by fetch_marketplace_data.
        Falls back to the local plugin-list.txt if the cache is empty.
        """
        if self._marketplace_cache:
            return {p["repo_safe"]: p["url"] for p in self._marketplace_cache}
        # Fallback: parse local txt file synchronously (e.g. before first async refresh)
        repo_map = {}
        for url in self._read_marketplace_urls():
            try:
                _, repo = self._extract_repo_info(url)
                for alias in self._repo_aliases(repo):
                    repo_map[alias] = url
            except ValueError:
                continue
        return repo_map

    @staticmethod
    def _norm_url_key(url: str) -> str:
        """Host/owner/repo key for matching, ignoring scheme, .git and slashes."""
        if not url:
            return ""
        key = url.strip().lower().rstrip("/")
        for prefix in ("https://", "http://", "git@"):
            if key.startswith(prefix):
                key = key[len(prefix):]
                break
        key = key.replace(":", "/")  # scp-style git@host:owner/repo
        if key.endswith(".git"):
            key = key[:-4]
        return key

    def _versions_with_latest(self, version_tags) -> list:
        """['latest'] followed by the de-duplicated version tags."""
        tags = [t for t in (version_tags or []) if t and t != "latest"]
        return ["latest"] + tags

    @staticmethod
    def _kind_and_tags_from_topics(topics) -> tuple:
        """Derive ``(kind, tags)`` from GitHub topics.

        ``lyndrix-kind-<kind>`` with an allowed kind sets the kind (first one
        wins, none -> ``"app"``). Every other topic is a tag; ``lyndrix-kind-*``
        topics never are (even an unknown kind).
        """
        from core.components.plugins.logic.models import PLUGIN_KINDS, normalize_tags

        prefix = "lyndrix-kind-"
        kind = None
        rest = []
        for topic in topics if isinstance(topics, (list, tuple)) else []:
            if not isinstance(topic, str):
                continue
            t = topic.strip().lower()
            if t.startswith(prefix):
                candidate = t[len(prefix):]
                if kind is None and candidate in PLUGIN_KINDS:
                    kind = candidate
            else:
                rest.append(t)
        return kind or "app", normalize_tags(rest)

    def apply_installed_kind_and_tags(self, entries: list, installed: list) -> list:
        """Let the manifest of an installed plugin win over the GitHub topics.

        ``installed`` is a list of ``(manifest, folder_name)`` pairs. A marketplace
        entry matches when the manifest's ``repo_url`` is the entry's URL or the
        plugin folder name is one of the entry's repo aliases. Matching entries get
        the manifest's ``kind``/``tags`` (``topics`` stays untouched); the entry
        dicts are copied, never mutated, so the marketplace cache stays topic-based.
        """
        by_url: dict = {}
        by_alias: dict = {}
        for manifest, folder in installed:
            if getattr(manifest, "repo_url", None):
                by_url[self._norm_url_key(manifest.repo_url)] = manifest
            by_alias[self._normalize_repo_name(folder)] = manifest

        out = []
        for entry in entries:
            manifest = by_url.get(self._norm_url_key(entry.get("url", "")))
            if manifest is None:
                manifest = next((by_alias[a] for a in entry.get("repo_aliases", []) if a in by_alias), None)
            if manifest is not None:
                entry = {**entry, "kind": manifest.kind, "tags": list(manifest.tags)}
            out.append(entry)
        return out

    def _collection_entry_to_marketplace(self, entry: dict) -> dict:
        """Convert a plugins.json entry from lyndrix-plugin-collection to marketplace format."""
        html_url = entry.get("html_url", "")
        name = entry.get("name", "")
        full_name = entry.get("full_name", "")
        author = full_name.split("/")[0] if "/" in full_name else "Unknown"
        repo_safe = self._normalize_repo_name(name)
        kind, tags = self._kind_and_tags_from_topics(entry.get("topics"))
        return {
            "name": name.replace("-", " ").title(),
            # Left empty when the collection has none; the UI falls back to the
            # installed plugin's manifest description.
            "description": entry.get("description") or "",
            "stars": entry.get("stargazers_count", 0),
            "url": html_url,
            "repo_url": html_url,  # mirrors installed PluginOut.repo_url — used by the React UI to detect installed state
            "clone_url": entry.get("clone_url", html_url),
            "author": author,
            "repo_safe": repo_safe,
            "repo_aliases": sorted(self._repo_aliases(name)),
            # Version tags shipped by the collection — pre-populates the picker
            # without a GitHub call; the refresh button fetches newer ones.
            "versions": self._versions_with_latest(entry.get("version_tags")),
            "topics": entry.get("topics", []),
            "kind": kind,
            "tags": tags,
            "archived": entry.get("archived", False),
            "metadata_source": "collection",
        }

    def _custom_repo_to_marketplace(self, row) -> dict:
        """Convert a CustomPluginRepository row to the marketplace dict shape.

        Mirrors :meth:`_collection_entry_to_marketplace` so custom repos render,
        install, update and badge through the same code path as collection
        plugins. ``metadata_source`` is ``"custom"`` and ``custom_id`` carries
        the DB row id so the UI can offer a remove-source action.
        """
        try:
            ref = git_providers.parse_repo(row.repo_url)
            repo_name = ref.repo
            author = ref.namespace.split("/")[0] if ref.namespace else ref.host
        except ValueError:
            repo_name = row.name
            author = "Unknown"
        repo_safe = self._normalize_repo_name(repo_name)
        return {
            "name": (row.name or repo_name.replace("-", " ").title()),
            "description": row.description or "Custom repository.",
            "stars": 0,
            "url": row.repo_url,
            "repo_url": row.repo_url,  # mirrors installed PluginOut.repo_url — used by the React UI to detect installed state
            "clone_url": row.repo_url,
            "author": author,
            "repo_safe": repo_safe,
            "repo_aliases": sorted(self._repo_aliases(repo_name)),
            "versions": ["latest"],  # fetched live via the refresh button
            "topics": [],
            "kind": "app",
            "tags": [],
            "archived": False,
            "metadata_source": "custom",
            "custom_id": row.id,
            "provider": row.provider,
        }

    def _get_headers(self, include_auth: bool = True) -> dict:
        """Build GitHub request headers (used for the public collection fallback).

        Provider-aware install/version requests use :meth:`_request_headers`.
        """
        headers = {
            "User-Agent": "Lyndrix-Core/1.0",
            "Accept": "application/vnd.github.v3+json"
        }
        if not include_auth:
            return headers
        token = self._global_token(git_providers.GITHUB)
        if token:
            headers["Authorization"] = f"token {token}"
        return headers

    @staticmethod
    def _read_vault_setting(key: str) -> str | None:
        try:
            from core.services import vault_instance
            if vault_instance.is_connected:
                resp = vault_instance.client.secrets.kv.v2.read_secret_version(
                    path="core/settings", mount_point="lyndrix"
                )
                return resp['data']['data'].get(key)
        except Exception:
            pass
        return None

    def _global_token(self, provider: str) -> str | None:
        """Global token for a provider: env var first, then Vault core/settings."""
        if provider == git_providers.GITHUB:
            return os.environ.get("GITHUB_TOKEN") or self._read_vault_setting("github_token")
        return os.environ.get("GITLAB_TOKEN") or self._read_vault_setting("gitlab_token")

    def _gitlab_token_host(self) -> str | None:
        """The one host the global GitLab token belongs to (SC-07).

        ``LYNDRIX_PLUGIN_GITLAB_TOKEN_HOST`` names it explicitly. Without it the
        token is bound to the only non-GitHub host on the allowlist — the common
        single-GitLab setup keeps working unchanged. With several candidates the
        token is sent to none of them: guessing would hand an internal PAT to
        every allowlisted host.
        """
        configured = str(getattr(settings, "LYNDRIX_PLUGIN_GITLAB_TOKEN_HOST", "") or "").strip()
        if configured:
            return configured
        candidates = [
            host for host in self._allowed_repo_hosts()
            if git_providers.provider_for_host(host) == git_providers.GITLAB
        ]
        if len(candidates) == 1:
            return candidates[0]
        if len(candidates) > 1 and not self._warned_ambiguous_gitlab_host:
            self._warned_ambiguous_gitlab_host = True
            log.warning(
                "SECURITY: several GitLab hosts are allowed for plugins but "
                "LYNDRIX_PLUGIN_GITLAB_TOKEN_HOST is not set — the global GitLab "
                "token is not sent to any of them."
            )
        return None

    def _resolve_token(self, url: str, ref: "git_providers.RepoRef") -> str | None:
        """Resolve the token for a repo reference.

        Order: per-repo override (Vault, via the custom repo row — matched by
        the exact repository URL) → global provider token (env/Vault), which is
        only used for the host it is configured for → None (anonymous).
        """
        try:
            from .custom_repo_service import custom_repo_service
            row = custom_repo_service.get_by_url(url)
            if row and row.has_token:
                token = custom_repo_service.get_token(row.id)
                if token:
                    return token
        except Exception:
            pass
        if ref.provider == git_providers.GITHUB:
            # GitHub requests only ever go to (api.)github.com — hard-coded URLs.
            return self._global_token(git_providers.GITHUB)
        if git_providers.token_allowed_for(ref, self._gitlab_token_host()):
            return self._global_token(git_providers.GITLAB)
        return None

    def _request_headers(self, url: str, ref: "git_providers.RepoRef") -> tuple[dict, dict]:
        """``(base_headers, auth_headers)`` for requests about ``ref``.

        Kept apart on purpose: the auth header is passed per request and only
        to the origin it belongs to, never as a client default that would ride
        along on a redirect (httpx only strips ``Authorization`` cross-origin,
        GitLab's ``PRIVATE-TOKEN`` survived). Only ever called after
        :meth:`validate_repo_url` passed for ``url``. Raises ``ValueError`` when
        a token would have to travel over plain http.
        """
        base = {"User-Agent": "Lyndrix-Core/1.0"}
        base.update(git_providers.accept_header(ref.provider))
        token = self._resolve_token(url, ref)
        if not token:
            return base, {}
        if ref.provider != git_providers.GITHUB and ref.scheme != "https":
            raise ValueError(
                f"Refusing to send the access token for '{ref.host}' over "
                f"{ref.scheme}:// — use an https:// repository URL"
            )
        return base, git_providers.auth_header(ref.provider, token)

    @staticmethod
    def _limit_bytes(setting: str, default_mb: int) -> int:
        """A size limit setting (MB) in bytes; a non-positive value falls back to the default."""
        try:
            megabytes = int(getattr(settings, setting, default_mb) or default_mb)
        except (TypeError, ValueError):
            megabytes = default_mb
        return (megabytes if megabytes > 0 else default_mb) * 1024 * 1024

    @classmethod
    async def _get_archive(cls, client, url: str, ref: "git_providers.RepoRef", auth: dict,
                           dest: Path, max_redirects: int = 5):
        """Download an archive URL into ``dest``, following redirects by hand.

        Redirects (SC-07): same-origin keeps the auth header. A redirect to one
        of the provider's known download hosts (GitHub → codeload.github.com)
        is followed without it. Anything else is refused: the token must not
        follow a 3xx to another host and the installer must not be steered to
        an arbitrary one.

        Size (SC-13): the body is streamed to disk and cut off at
        ``LYNDRIX_PLUGIN_MAX_ARCHIVE_MB`` instead of being held in memory in
        full. Only a 200 response is written; for every other status the
        (closed) response is returned so the caller can try its fallbacks.
        """
        max_bytes = cls._limit_bytes("LYNDRIX_PLUGIN_MAX_ARCHIVE_MB", 200)
        origin = url
        headers = dict(auth)
        for _ in range(max_redirects + 1):
            request = client.build_request("GET", url, headers=headers)
            response = await client.send(request, stream=True, follow_redirects=False)
            try:
                if response.status_code == 200:
                    await cls._stream_to_file(response, dest, max_bytes)
                    return response
                location = response.headers.get("location")
                if response.status_code not in (301, 302, 303, 307, 308) or not location:
                    return response
            finally:
                await response.aclose()

            target = str(response.url.join(location))
            if not git_providers.same_origin(origin, target):
                target_parts = httpx.URL(target)
                allowed = git_providers.ARCHIVE_REDIRECT_HOSTS.get(ref.provider, frozenset())
                if target_parts.scheme != "https" or (target_parts.host or "").lower() not in allowed:
                    raise PluginInstallError(
                        f"archive download was redirected to an unexpected host "
                        f"('{target_parts.host}') — refused"
                    )
                headers = {}  # signed download URL: no token beyond the origin
            url = target
        raise PluginInstallError("archive download: too many redirects")

    @staticmethod
    async def _stream_to_file(response, dest: Path, max_bytes: int) -> None:
        """Write a streamed response body to ``dest``; abort beyond ``max_bytes``."""
        too_large = PluginInstallError(
            f"plugin archive is larger than {max_bytes // (1024 * 1024)} MB "
            f"(LYNDRIX_PLUGIN_MAX_ARCHIVE_MB)"
        )
        declared = response.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > max_bytes:
            raise too_large
        written = 0
        # Blocking file IO stays off the event loop, chunk by chunk.
        handle = await asyncio.to_thread(open, dest, "wb")
        try:
            async for chunk in response.aiter_bytes(chunk_size=256 * 1024):
                written += len(chunk)
                if written > max_bytes:
                    raise too_large
                await asyncio.to_thread(handle.write, chunk)
        finally:
            await asyncio.to_thread(handle.close)

    @classmethod
    def _check_archive_limits(cls, zip_ref: zipfile.ZipFile) -> None:
        """Refuse a zip bomb before a single file is extracted (SC-13).

        ``zipfile`` never writes more than an entry's declared size, so checking
        the declared sizes bounds what extraction can put on disk.
        """
        entries = zip_ref.infolist()
        try:
            max_files = int(getattr(settings, "LYNDRIX_PLUGIN_MAX_ARCHIVE_FILES", 20000) or 20000)
        except (TypeError, ValueError):
            max_files = 20000
        if len(entries) > max_files:
            raise PluginInstallError(
                f"plugin archive has {len(entries)} entries, more than the allowed "
                f"{max_files} (LYNDRIX_PLUGIN_MAX_ARCHIVE_FILES)"
            )
        max_extracted = cls._limit_bytes("LYNDRIX_PLUGIN_MAX_EXTRACTED_MB", 1024)
        if sum(entry.file_size for entry in entries) > max_extracted:
            raise PluginInstallError(
                f"plugin archive would extract to more than "
                f"{max_extracted // (1024 * 1024)} MB (LYNDRIX_PLUGIN_MAX_EXTRACTED_MB)"
            )

    def _allowed_repo_hosts(self) -> list[str]:
        """Configured git host allowlist (``LYNDRIX_PLUGIN_REPO_HOSTS``)."""
        raw = getattr(settings, "LYNDRIX_PLUGIN_REPO_HOSTS", "") or ""
        return [h.strip() for h in raw.split(",") if h.strip()]

    def validate_repo_url(self, url: str) -> "git_providers.RepoRef":
        """Parse ``url`` and enforce the SSRF host allowlist in one call.

        Central entry point for every caller-supplied repo URL — install,
        upgrade and version-fetch all go through this before issuing any HTTP
        request. Raises ``ValueError`` with a message safe to surface as an
        API 400/422.
        """
        ref = git_providers.parse_repo(url)
        git_providers.validate_repo_host(ref, self._allowed_repo_hosts())
        return ref

    def get_known_versions(self, url: str) -> list:
        """Synchronously return cached versions for a repo URL — no network.

        Prefers a recent live result (from a forced refresh) over the
        collection-shipped tags. Returns ``[]`` when nothing is cached, so the
        caller can fall back to a placeholder until the refresh button is used.
        """
        if url in self._tag_cache:
            return self._versions_with_latest(self._tag_cache[url])
        return list(self._collection_versions.get(self._norm_url_key(url), []))

    async def get_plugin_versions(self, github_url: str, force_refresh: bool = False):
        if not force_refresh:
            if github_url in self._tag_cache and (
                time.time() - self._tag_cache_timestamp.get(github_url, 0) < self._cache_ttl
            ):
                return self._tag_cache[github_url]
            # Fall back to collection-shipped tags rather than calling GitHub.
            collection = self._collection_versions.get(self._norm_url_key(github_url))
            if collection:
                return [v for v in collection if v != "latest"]

        try:
            ref = self.validate_repo_url(github_url)
        except ValueError as exc:
            log.warning(f"VERSIONS: rejected repo URL '{github_url}': {exc}")
            raise

        api_url = git_providers.tags_url(ref)
        try:
            headers, auth = self._request_headers(github_url, ref)
            # No redirects here: this is a pure provider-API (tags) call, so a
            # 3xx would only ever mean something unexpected is happening.
            async with httpx.AsyncClient(headers=headers, follow_redirects=False) as client:
                resp = await client.get(api_url, headers=auth)
                if resp.status_code == 200:
                    raw_tags = git_providers.tag_names(ref.provider, resp.json())
                    def parse_v(t):
                        c = t.lstrip('v')
                        parts = []
                        for p in re.split(r'[^0-9]+', c):
                            if p:
                                parts.append(int(p))
                        return parts
                    tag_list = sorted(raw_tags, key=parse_v, reverse=True)
                    self._tag_cache[github_url] = tag_list
                    self._tag_cache_timestamp[github_url] = time.time()
                    return tag_list
        except Exception as e:
            log.error(f"Failed to fetch tags for {github_url}: {e}")
        return []

    @staticmethod
    def _alternate_tag_forms(version: str) -> list[str]:
        """Other spellings of a release tag worth trying after a 404.

        ``1.1.2`` → ``["v1.1.2"]``, ``v1.1.2`` → ``["1.1.2"]``; anything that is
        not a plain version (branch names, ``latest``) has no alternative.
        """
        v = (version or "").strip()
        if not v or v == "latest":
            return []
        if v.startswith(("v", "V")) and v[1:2].isdigit():
            return [v[1:]]
        if v[:1].isdigit():
            return [f"v{v}"]
        return []

    def _install_lock(self, safe_repo_name: str) -> asyncio.Lock:
        lock = self._install_locks.get(safe_repo_name)
        if lock is None:
            lock = self._install_locks[safe_repo_name] = asyncio.Lock()
        return lock

    def last_failure_was_transient(self, repo_url: str) -> bool:
        """Whether the latest install attempt for ``repo_url`` failed for a
        transient reason (network / package index). False when it succeeded,
        failed for another reason or was never tried."""
        try:
            name = self.validate_repo_url(repo_url).repo.replace("-", "_")
        except Exception:
            return False
        return bool(self._install_failures.get(name, False))

    async def install_plugin(self, github_url: str, version: str = "latest", upgrade: bool = False,
                             notify: bool = True, lead: bool = True):
        """Downloads, extracts and registers a new plugin from GitHub or GitLab.

        ``lead=False`` marks a *follower* install: this instance converges on a
        version another instance already recorded in ``plugin_states`` (cluster
        reconcile). The ModuleManager then loads and activates the files but
        never writes ``installed_version`` — only the instance that executed
        the operator's install/upgrade/rollback (or the identical
        ``LYNDRIX_PLUGINS_DESIRED`` pin) leads the row.

        Installs of the same repo are serialized per instance: the boot-time
        desired-plugin reconcile, the reconcile that runs after every install
        event and the cluster reconcile can all ask for the same plugin within
        the same second. Two concurrent ``shutil.move`` calls into
        ``/app/plugins/<name>`` ended with "File exists" for the loser. Under the
        lock a plain install of a plugin that is already on disk is a no-op.

        ``notify=False`` (reconcile installs: boot-time LYNDRIX_PLUGINS_DESIRED,
        cluster convergence) skips the user-facing ``plugin:installed`` event and
        the "Plugin installed" notification — only the instance that executed the
        operator's action announces it; N peers catching up stay silent.
        """
        try:
            safe_repo_name = self.validate_repo_url(github_url).repo.replace("-", "_")
        except Exception:
            # Let the real implementation produce the proper rejection + event.
            return await self._install_plugin_unlocked(github_url, version=version, upgrade=upgrade,
                                                       notify=notify, lead=lead)
        async with self._install_lock(safe_repo_name):
            if not upgrade and (self.plugin_dir / safe_repo_name / "entrypoint.py").exists():
                log.info(f"INSTALL: '{safe_repo_name}' is already installed — duplicate install request skipped.")
                # Nothing gets loaded, so nobody else would ever report: without
                # this an operation opened for the request sat "running" until
                # the timeout sweep closed it as "install failed / no report".
                await self._report_operation_outcome(safe_repo_name, "done", "already installed")
                return True
            return await self._install_plugin_unlocked(github_url, version=version, upgrade=upgrade,
                                                       notify=notify, lead=lead)

    async def _install_plugin_unlocked(self, github_url: str, version: str = "latest", upgrade: bool = False,
                                       notify: bool = True, lead: bool = True):
        try:
            ref = self.validate_repo_url(github_url)
        except ValueError as exc:
            # SSRF host allowlist rejection (or an unparseable URL) — every
            # caller (API background task, reconcile-on-boot, NiceGUI) treats
            # a False return the same way an install failure always has.
            # A rejected URL may be rejected precisely because it carries
            # credentials — it goes through the masker, never raw.
            safe_url = mask_text(str(github_url))
            log.error(f"INSTALL: rejected repo URL '{safe_url}': {exc}")
            bus.emit("plugin:install_failed", {"repo": safe_url, "error": str(exc)})
            return False
        try:
            # The version becomes part of provider URLs (SC-10).
            version = git_providers.validate_ref_name(version)
        except ValueError as exc:
            log.error(f"INSTALL: rejected version for '{ref.repo}': {exc}")
            bus.emit("plugin:install_failed", {"repo": ref.repo, "error": str(exc)})
            await self._report_operation_failure(ref.repo.replace("-", "_"), str(exc))
            return False
        repo = ref.repo
        provider = ref.provider

        # FIX: Python-kompatiblen Ordnernamen erzwingen (keine Bindestriche)
        safe_repo_name = repo.replace("-", "_")
        plugin_path = self.plugin_dir / safe_repo_name
        
        # Stage outside the watched plugin directory so dev reloads only happen
        # after the final move into /app/plugins.
        staging_base = Path(tempfile.mkdtemp(prefix=f"lyndrix_plugin_{safe_repo_name}_"))
        zip_path = staging_base / f"{repo}.zip"
        extracted_dir = None
        
        action_name = "UPGRADE" if upgrade else "INSTALL"
        log.info(f"{action_name}: Requesting plugin '{repo}' version '{version}' from {github_url}")
        bus.emit("plugin:install_started", {"repo": repo, "version": version})

        if plugin_path.exists() and not upgrade:
            log.warning(f"CONFLICT: Plugin directory '{safe_repo_name}' already exists. Operation aborted")
            await self._report_operation_failure(
                safe_repo_name, f"plugin directory '{safe_repo_name}' already exists (no entrypoint.py) — remove it first",
            )
            return False

        # Set once the old version has been moved aside (filled from the swap thread).
        swap_started: list[bool] = []

        try:
            headers, auth = self._request_headers(github_url, ref)
            # No automatic redirects and no auth header on the client itself:
            # the token is passed per request, and archive redirects are
            # followed by hand (_get_archive) so it never travels to another
            # host. GitHub's archive URLs redirect to codeload.github.com —
            # that hop is allowed, without the token.
            async with httpx.AsyncClient(follow_redirects=False, headers=headers) as client:
                # 1. Fetch Repository Metadata (to discover the default branch)
                api_url = git_providers.metadata_url(ref)
                resp = await client.get(api_url, headers=auth)

                if resp.status_code == 403:
                    log.warning("INSTALL: Rate limit hit for metadata. Assuming 'main' branch.")
                    default_branch = "main"
                else:
                    resp.raise_for_status()
                    repo_info = resp.json()
                    default_branch = repo_info.get("default_branch", "main")

                # 2. Download Archive
                is_latest = version == "latest"
                ref_name = default_branch if is_latest else version
                zip_url = git_providers.archive_url(ref, ref_name, is_tag=not is_latest)

                log.info(f"DOWNLOAD: Fetching source from {zip_url}")
                response = await self._get_archive(client, zip_url, ref, auth, zip_path)

                # GitHub fallback: many repos default to 'master' instead of 'main'.
                if (
                    response.status_code == 404
                    and is_latest
                    and provider == git_providers.GITHUB
                    and default_branch == "main"
                ):
                    log.info("DOWNLOAD: 'main' not found, trying 'master'...")
                    zip_url = git_providers.archive_url(ref, "master", is_tag=False)
                    response = await self._get_archive(client, zip_url, ref, auth, zip_path)

                # Tag-form fallback: plugin_states stores the manifest version
                # ("1.1.2") while many repos only tag "v1.1.2" (or the other way
                # round). A cluster reconcile converging on the recorded version
                # must not fail on that spelling difference.
                if response.status_code == 404 and not is_latest:
                    for alt in self._alternate_tag_forms(version):
                        alt_url = git_providers.archive_url(ref, alt, is_tag=True)
                        log.info(f"DOWNLOAD: tag '{version}' not found, trying '{alt}'...")
                        response = await self._get_archive(client, alt_url, ref, auth, zip_path)
                        if response.status_code != 404:
                            zip_url = alt_url
                            break

                # A 200 body has already been streamed into zip_path (size-capped).
                response.raise_for_status()

            # 3. Safe Extraction into Staging (ZIP Slip protected)
            log.info("FILESYSTEM: Extracting archive into hidden staging area...")

            def _extract_archive() -> Path:
                with zipfile.ZipFile(zip_path, 'r') as zip_ref:
                    # TODO(agent): require signed/allowlisted plugin sources before
                    # extraction and install (supply-chain hardening — CORE-AUTH-PLUGINS-008).
                    # This is a larger architectural change (signing keys + source
                    # allowlist + dependency sandboxing) deferred out of this pass;
                    # the ZIP-slip and requirements checks below are the interim guards.
                    self._check_archive_limits(zip_ref)
                    staging_resolved = staging_base.resolve()
                    root_folder = zip_ref.namelist()[0].split('/')[0]
                    # Validate all paths stay within staging_base. Use is_relative_to
                    # (not a string prefix, which a sibling dir sharing the prefix could
                    # satisfy) so the ZIP-slip guard is correct.
                    for member in zip_ref.namelist():
                        member_path = (staging_base / member).resolve()
                        if member_path != staging_resolved and not member_path.is_relative_to(staging_resolved):
                            raise ValueError(f"SECURITY: ZIP contains path traversal entry: {member}")
                    zip_ref.extractall(staging_base)
                    return staging_base / root_folder

            # Extraction is CPU + IO heavy for large archives — run it off the loop.
            extracted_dir = await asyncio.to_thread(_extract_archive)

            # 4. Identity verification — when upgrading an existing plugin we
            # know the expected manifest.id from the installed copy. Refuse the
            # archive if it declares a different id. This runs BEFORE the
            # dependency install on purpose (SC-03): pip may execute build code
            # of the archive's dependencies, and that must not happen for an
            # archive that is not the plugin being upgraded. The check is
            # static (AST), so it needs no dependencies.
            if upgrade and plugin_path.exists():
                expected_id = self._read_manifest_id(plugin_path)
                if expected_id and not self._verify_plugin_identity(
                    str(extracted_dir), expected_id
                ):
                    log.error(
                        f"SECURITY: Aborting upgrade of '{safe_repo_name}' — "
                        f"plugin identity mismatch."
                    )
                    bus.emit(
                        "plugin:install_failed",
                        {"repo": repo, "error": "identity_mismatch"},
                    )
                    await self._report_operation_failure(safe_repo_name, "identity_mismatch")
                    return False

            # 4b. Dependency Management in Staging
            await self._install_requirements(extracted_dir)

            # 5. ATOMIC SWAP (Protects against dev server hot-reload crashes).
            # Runs off the event loop: staging is a tempdir that may be on a
            # different filesystem than /app/plugins, so shutil.move can be a full
            # copy, and rmtree of a retained prior version is IO-heavy.
            def _swap_in_new_version():
                backup_path = self.plugin_dir / f".backup_{safe_repo_name}"
                previous_path = self._previous_path(safe_repo_name)
                prior = self._read_manifest_version(plugin_path) if plugin_path.exists() else None
                if plugin_path.exists():
                    log.info(f"UPGRADE: Swapping old directory {plugin_path} for new version...")
                    if backup_path.exists():
                        shutil.rmtree(backup_path, ignore_errors=True)
                    plugin_path.rename(backup_path)
                    # From here on a leftover backup belongs to THIS attempt
                    # (see _restore_after_failed_install).
                    swap_started.append(True)

                shutil.move(str(extracted_dir), str(plugin_path))

                # Retain the prior version as a rollback restore point (replacing
                # any older one). On a fresh install there is no backup, so no
                # restore point is created. The ModuleManager health-gates the new
                # version and auto-reverts to this directory if verification fails.
                if backup_path.exists():
                    if previous_path.exists():
                        shutil.rmtree(previous_path, ignore_errors=True)
                    backup_path.rename(previous_path)

                return prior, self._read_manifest_version(plugin_path)

            prior_version, new_version = await asyncio.to_thread(_swap_in_new_version)
            self._record_history(
                None, repo, new_version,
                action="upgrade" if upgrade else "install",
                outcome="ok", previous_version=prior_version,
            )

            # 6. INTEGRATION: Announce the change via the event bus.
            # The ModuleManager will be listening for this.
            bus.emit("plugin:files_changed", {"action": "install", "name": safe_repo_name, "lead": bool(lead)})
            log.info(f"SUCCESS: Plugin files for '{repo}' are in place. Notifying system.")
            if notify:
                bus.emit("plugin:installed", {"repo": repo, "path": str(plugin_path)})
            else:
                log.info(f"INSTALL: '{repo}' installed by reconcile — no user notification.")
            self._install_failures.pop(safe_repo_name, None)
            return True

        except Exception as e:
            self._install_failures[safe_repo_name] = is_transient_failure(e)
            log.error(f"INSTALL_ERROR: Installation failed for {repo}: {str(e)}", exc_info=True)
            
            # Put the plugin directory back into a consistent state (off the
            # loop: removing a half-copied tree is IO-heavy).
            backup_path = self.plugin_dir / f".backup_{safe_repo_name}"
            try:
                await asyncio.to_thread(
                    self._restore_after_failed_install,
                    plugin_path, backup_path, upgrade, bool(swap_started),
                )
            except OSError:
                log.error(f"INSTALL_ERROR: could not restore '{safe_repo_name}' after the failure", exc_info=True)
            bus.emit("plugin:install_failed", {"repo": repo, "error": str(e)})
            await self._report_operation_failure(safe_repo_name, str(e))
            return False
        finally:
            if staging_base.exists():
                shutil.rmtree(staging_base, ignore_errors=True)

    @staticmethod
    def _restore_after_failed_install(
        plugin_path: Path, backup_path: Path, upgrade: bool, swap_started: bool
    ) -> None:
        """Undo a swap that failed midway (BG-10).

        Once the old version was moved aside (``swap_started``) and the backup
        is still there, the new one did not make it completely: whatever sits
        at ``plugin_path`` is a partial copy (``shutil.move`` across filesystems
        is copy+delete). Remove it and put the backup back — previously the
        partial directory blocked the restore and the backup stayed orphaned.
        A stale backup of an earlier crash is never restored over a working
        directory. A failed fresh install leaves nothing behind, so a retry is
        not skipped as "already installed".
        """
        if swap_started and backup_path.exists():
            if plugin_path.exists():
                shutil.rmtree(plugin_path, ignore_errors=True)
            backup_path.rename(plugin_path)
        elif backup_path.exists() and not plugin_path.exists():
            backup_path.rename(plugin_path)
        elif plugin_path.exists() and not upgrade:
            shutil.rmtree(plugin_path, ignore_errors=True)

    @staticmethod
    async def _report_operation_failure(repo_name: str, message: str) -> None:
        """This instance could not even get the files in place — tell the
        cluster-wide operation (core 1.8) so it does not wait for a load report."""
        await PluginService._report_operation_outcome(repo_name, "failed", message)

    @staticmethod
    async def _report_operation_outcome(repo_name: str, status: str, message: str) -> None:
        """Report this instance's outcome for an install that ends before the
        ModuleManager's load handler (the usual reporter) ever runs. A no-op
        when no operation tracks the repo."""
        try:
            from .operations import operation_tracker

            await asyncio.to_thread(
                operation_tracker.report, plugin_id=None, repo_name=repo_name,
                status=status, message=message[:500],
            )
        except Exception:
            log.debug("OPS: outcome report skipped", exc_info=True)

    @staticmethod
    def _announces_updates() -> bool:
        """Only one instance checks for and announces newer releases — the
        leader (single mode: always). The result lives in plugin_states so the
        update badge in /api/plugins is the same wherever the request lands."""
        try:
            from core.components.cluster.logic.cluster_service import cluster_service

            return cluster_service.mode != "cluster" or bool(cluster_service.is_leader)
        except Exception:
            return True

    async def _install_requirements(self, plugin_path: Path, timeout: int = 300):
        """Installs plugin vendor dependencies with a timeout."""
        req_file = plugin_path / "requirements.txt"
        if not req_file.exists():
            return

        # Allowlist, not blocklist (SC-03): every line must be a plain requirement
        # specifier. See requirements_guard for what pip would otherwise accept.
        req_content = await asyncio.to_thread(req_file.read_text, encoding="utf-8", errors="replace")
        problems = check_requirements(req_content)
        if problems:
            detail = "; ".join(problems[:5])
            log.error(f"SECURITY: Blocked requirements of {plugin_path.name}: {detail}")
            # BG-10: a plugin without its dependencies must not be swapped in.
            raise PluginInstallError(f"requirements.txt rejected: {detail}")

        # TODO(agent): require hash-pinned requirements and isolate dependency
        # installs in a sandboxed runtime (CORE-AUTH-PLUGINS-008). Deferred —
        # needs a sandbox/runtime design beyond this pass. --only-binary=:all:
        # would stop sdist build code at install time but breaks plugins whose
        # dependencies ship no wheel (e.g. docker-py) — revisit with SC-04.

        log.info(f"DEPENDENCIES: Installing requirements for {plugin_path.name} into private vendor directory...")
        vendor_dir = plugin_path / "vendor"
        vendor_dir.mkdir(exist_ok=True)

        try:
            # Optional shared wheel cache (LYNDRIX_PLUGIN_PIP_CACHE_DIR): speeds up
            # the followers of a cluster, but a writable shared cache lets anyone
            # with write access to that storage poison the next install on every
            # instance — so it is OFF by default and, when set, created 0700.
            cache_args: list[str] = []
            cache_setting = str(getattr(settings, "LYNDRIX_PLUGIN_PIP_CACHE_DIR", "") or "").strip()
            if cache_setting:
                cache_dir = Path(cache_setting)
                try:
                    cache_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
                    os.chmod(cache_dir, 0o700)
                    cache_args = ["--cache-dir", str(cache_dir)]
                except OSError as exc:
                    log.warning(f"DEPENDENCIES: pip cache dir {cache_dir} unusable ({exc}); installing without cache.")
            # Optional package index (internal mirror). --isolated ignores PIP_*
            # variables and user config, so this setting is the only way in.
            index_args: list[str] = []
            index_url = str(getattr(settings, "LYNDRIX_PLUGIN_PIP_INDEX_URL", "") or "").strip()
            if index_url:
                index_args = ["--index-url", index_url]
            process = await asyncio.create_subprocess_exec(
                sys.executable, "-m", "pip", "install",
                # --isolated: no pip.conf / PIP_* influence on where code comes from.
                "--isolated", "--no-input", "--disable-pip-version-check",
                *index_args, *cache_args,
                "--target", str(vendor_dir),
                "-r", str(req_file),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                # pip and sdist build backends must not inherit the core's
                # secrets (DB password, master key, provider tokens).
                env=pip_environment(),
            )
            stdout, stderr = await asyncio.wait_for(
                process.communicate(), timeout=timeout
            )
        except asyncio.TimeoutError:
            log.error(f"TIMEOUT: pip install for {plugin_path.name} exceeded {timeout}s. Killing process.")
            # Kill AND reap: without the wait the child stays a zombie and its
            # pipes stay open until the core exits.
            try:
                process.kill()
            except ProcessLookupError:
                pass  # exited on its own between the timeout and the kill
            await process.wait()
            shutil.rmtree(vendor_dir, ignore_errors=True)
            # A pip that hangs is waiting for the index, not for the plugin.
            raise PluginInstallError(
                f"dependency installation timed out after {timeout}s", transient=True
            ) from None

        if process.returncode != 0:
            # pip output can echo index URLs; the logger masks credentials in them.
            pip_output = stderr.decode(errors="replace")
            # Classified on the whole output: the connection warnings come
            # first, the logged excerpt may not reach them.
            transient = pip_failure_is_transient(pip_output)
            pip_error = pip_output[:500]
            log.error(f"PIP_ERROR: Dependency installation failed: {pip_error}")
            shutil.rmtree(vendor_dir, ignore_errors=True)
            raise PluginInstallError(
                f"dependency installation failed (pip exit code {process.returncode}"
                + (", package index/network not reachable)" if transient else ")"),
                transient=transient,
            )
        log.info("SUCCESS: All dependencies resolved into private vendor directory.")

    async def uninstall_plugin(self, module_id: str, repo_name: str):
        """Löscht den Plugin-Ordner physisch."""
        plugin_path = self.plugin_dir / repo_name
        if not plugin_path.exists():
            log.warning(f"UNINSTALL: Plugin path {plugin_path} not found.")
            return False
        
        try:
            shutil.rmtree(plugin_path)
            # Also drop any retained restore points / stale backups for this plugin.
            safe_repo_name = repo_name.replace("-", "_")
            for stale in (
                self._previous_path(safe_repo_name),
                self.plugin_dir / f".backup_{safe_repo_name}",
                self.plugin_dir / f".failed_{safe_repo_name}",
            ):
                if stale.exists():
                    shutil.rmtree(stale, ignore_errors=True)
            # Announce the successful deletion so the ModuleManager can unload it from memory.
            bus.emit("plugin:files_changed", {"action": "uninstall", "id": module_id})
            log.info(f"SUCCESS: Plugin files for '{repo_name}' removed.")
            return True
        except Exception as e:
            log.error(f"ERROR: Failed to delete plugin files: {e}", exc_info=True)
            return False

    async def fetch_marketplace_data(self, force_refresh: bool = False):
        """Load plugin list from the local git clone (preferred) or fall back to HTTP.
        The local clone is kept up to date by the collection watcher / git-manager.
        """
        if not force_refresh and self._marketplace_cache and (time.time() - self._cache_timestamp < self._cache_ttl):
            log.debug("MARKETPLACE: Loading from cache")
            return [dict(p) for p in self._marketplace_cache]

        # Negative cache: a recent fetch failed and nothing has invalidated it
        # (git sync / force refresh) — answer from whatever we have with zero I/O.
        if not force_refresh and time.time() < self._negative_cache_until:
            log.debug("MARKETPLACE: Negative cache active, skipping remote fetch")
            if self._marketplace_cache:
                return [dict(p) for p in self._marketplace_cache]
            return [dict(p) for p in self._fetch_custom_marketplace_entries()]

        data = None

        # 1. Prefer the local git clone — fast, no network, no tokens.
        json_path = collection_json_path()
        if json_path.exists():
            try:
                data = json.loads(json_path.read_text(encoding="utf-8"))
                log.debug(f"MARKETPLACE: Loaded collection from local clone ({json_path})")
            except Exception as exc:
                log.warning(f"MARKETPLACE: Failed to read local collection JSON: {exc}")

        # 2. Fall back to HTTP if the clone isn't available yet.
        if data is None:
            log.info(f"MARKETPLACE: Local clone not ready, falling back to HTTP ({collection_fallback_url()})")
            try:
                # Public raw.githubusercontent.com URL — no auth headers needed.
                async with httpx.AsyncClient(headers=self._get_headers(include_auth=False), follow_redirects=True) as client:
                    resp = await client.get(collection_fallback_url(), timeout=5.0)
                    resp.raise_for_status()
                    data = resp.json()
            except Exception as exc:
                log.warning(f"MARKETPLACE: HTTP fallback also failed: {exc}")
                # Arm the negative cache so the next page opens don't pay the
                # network timeout again; a git sync or force refresh clears it.
                self._negative_cache_until = time.time() + 60.0
                # Collection unavailable — still surface custom repos. Prefer a
                # previously cached collection list if we have one.
                if self._marketplace_cache:
                    return [dict(p) for p in self._marketplace_cache]
                custom = self._fetch_custom_marketplace_entries()
                return [dict(p) for p in custom]

        raw_plugins = (data or {}).get("plugins", [])
        plugins = [self._collection_entry_to_marketplace(entry) for entry in raw_plugins]

        # Cache the collection's version tags by normalized URL so version
        # pickers can be populated without contacting GitHub.
        for entry in raw_plugins:
            versions = self._versions_with_latest(entry.get("version_tags"))
            for url in (entry.get("clone_url"), entry.get("html_url")):
                key = self._norm_url_key(url)
                if key:
                    self._collection_versions[key] = versions

        # Merge user-added custom repositories. Collection entries win on
        # repo_safe collisions so a curated plugin is never shadowed.
        custom = self._fetch_custom_marketplace_entries()
        if custom:
            seen = {p["repo_safe"] for p in plugins}
            for entry in custom:
                if entry["repo_safe"] not in seen:
                    plugins.append(entry)
                    seen.add(entry["repo_safe"])

        if plugins:
            self._marketplace_cache = plugins
            self._cache_timestamp = time.time()
            log.info(
                f"MARKETPLACE: Loaded {len(plugins)} plugin(s) "
                f"({len(custom)} custom)."
            )

        return [dict(p) for p in plugins]

    def _fetch_custom_marketplace_entries(self) -> list:
        """Marketplace entries for enabled custom repositories (DB-backed)."""
        try:
            from .custom_repo_service import custom_repo_service
            return [
                self._custom_repo_to_marketplace(row)
                for row in custom_repo_service.list_enabled()
            ]
        except Exception as exc:
            log.debug(f"MARKETPLACE: custom repo fetch skipped: {exc}")
            return []

plugin_service = PluginService()