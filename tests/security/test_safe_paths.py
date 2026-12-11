"""Request values that become file paths stay below their base directory."""
import asyncio
import os

import pytest
from fastapi import HTTPException

import core.services  # noqa: F401  (breaks the core.api import cycle)
from core.components.sockets.api import socket_api
from core.safe_paths import resolve_within, resolve_within_any


def test_resolve_within_accepts_plain_names(tmp_path):
    assert resolve_within(tmp_path, "theme", "tokens.json") == (tmp_path / "theme" / "tokens.json").resolve()
    assert resolve_within(tmp_path) == tmp_path.resolve()


@pytest.mark.parametrize("part", ["..", "../x", "a/../../x", "/etc/passwd", "a/../..", "\x00"])
def test_resolve_within_refuses_escapes(tmp_path, part):
    with pytest.raises(ValueError):
        resolve_within(tmp_path, part)


def test_resolve_within_does_not_treat_a_sibling_prefix_as_inside(tmp_path):
    (tmp_path / "base").mkdir()
    (tmp_path / "base-other").mkdir()
    with pytest.raises(ValueError):
        resolve_within(tmp_path / "base", "../base-other")


def test_resolve_within_refuses_a_symlink_that_leaves_the_base(tmp_path):
    base, outside = tmp_path / "base", tmp_path / "outside"
    base.mkdir()
    outside.mkdir()
    os.symlink(outside, base / "link")
    with pytest.raises(ValueError):
        resolve_within(base, "link", "secret.txt")


def test_resolve_within_any(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    assert resolve_within_any(a, [b, a]) == a.resolve()
    assert resolve_within_any(a / "x" / "y", [a]) == (a / "x" / "y").resolve()
    assert resolve_within_any(tmp_path, [a, b]) is None
    assert resolve_within_any(a / ".." / "b", [a]) is None
    assert resolve_within_any("/", [a]) is None


@pytest.fixture
def managed_dirs(tmp_path, monkeypatch):
    storage, security = tmp_path / "storage", tmp_path / "security"
    storage.mkdir()
    security.mkdir()
    for name in ("LOGS_DIR", "PLUGINS_DIR"):
        monkeypatch.setattr(socket_api.settings, name, str(tmp_path / name.lower()))
    monkeypatch.setattr(socket_api.settings, "STORAGE_DIR", str(storage))
    monkeypatch.setattr(socket_api.settings, "SECURITY_DIR", str(security))
    return storage, security


def _health(required_dirs):
    return asyncio.run(socket_api.socket_health(required_dirs=required_dirs, auth=None))


def test_health_inspects_a_managed_mount(managed_dirs):
    storage, _security = managed_dirs
    report = _health(str(storage))
    assert str(storage.resolve()) in report["mounts"]


@pytest.mark.parametrize("path", ["/etc", "/", "{storage}/../elsewhere"])
def test_health_refuses_paths_outside_the_managed_mounts(managed_dirs, path):
    storage, _security = managed_dirs
    with pytest.raises(HTTPException) as exc:
        _health(path.format(storage=storage))
    assert exc.value.status_code == 403


def test_health_refuses_the_whole_request_if_one_entry_is_outside(managed_dirs):
    storage, _security = managed_dirs
    with pytest.raises(HTTPException) as exc:
        _health(f"{storage},/etc")
    assert exc.value.status_code == 403


def test_a_background_symlinked_out_of_the_user_dir_is_not_served(tmp_path, monkeypatch):
    from core.api import auth_api

    base = tmp_path / "user_backgrounds"
    (base / "alice").mkdir(parents=True)
    outside = tmp_path / "outside.png"
    outside.write_bytes(b"x")
    os.symlink(outside, base / "alice" / "dark.png")
    monkeypatch.setattr(auth_api, "_user_backgrounds_base", lambda: base)
    assert auth_api._find_bg_file("alice", "dark") is None
