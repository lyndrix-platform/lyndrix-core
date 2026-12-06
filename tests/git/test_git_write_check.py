"""git:check_write, branch selection and author override of the core git service.

Everything runs against local bare repositories; nothing touches the network.
"""
import asyncio
import os
import stat
import subprocess

import pytest

from core.components.git.logic import git_service as gs

SECRET = "tok-SuperSecret-123"


def git(*args, cwd=None):
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


def refs(bare):
    return git("for-each-ref", "--format=%(refname) %(objectname)", cwd=bare)


class Env:
    def __init__(self, tmp_path, monkeypatch):
        home = tmp_path / "home"
        home.mkdir()
        monkeypatch.setenv("HOME", str(home))
        monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(home / ".gitconfig"))
        self.remote = tmp_path / "remote.git"
        seed = tmp_path / "seed"
        git("init", "--bare", "-b", "main", str(self.remote))
        git("init", "-b", "main", str(seed))
        git("config", "user.name", "Seed", cwd=seed)
        git("config", "user.email", "seed@example.invalid", cwd=seed)
        (seed / "a.yml").write_text("a: 1\n")
        git("add", ".", cwd=seed)
        git("commit", "-m", "seed", cwd=seed)
        git("branch", "dev", cwd=seed)
        git("push", str(self.remote), "main", "dev", cwd=seed)

        self.events = []
        monkeypatch.setattr(gs.bus, "emit", lambda topic, payload, **kw: self.events.append((topic, payload)))
        self.service = gs.GitService(base_dir=tmp_path / "repos")
        self.path = tmp_path / "repos" / "r1"

    def run(self, handler, **payload):
        self.events.clear()
        asyncio.run(handler({"repo_id": "r1", "request_id": "req-1", **payload}))
        assert len(self.events) == 1
        topic, body = self.events[0]
        assert topic == "git:status_update"
        return body

    def sync(self, **extra):
        return self.run(self.service.handle_sync, url=str(self.remote), **extra)

    def commit(self, **extra):
        (self.path / "a.yml").write_text(f"a: {len(os.listdir(self.path))}\n{extra!r}\n")
        return self.run(self.service.handle_commit_push, **extra)

    def check(self, **extra):
        return self.run(self.service.handle_check_write, **extra)


@pytest.fixture
def env(tmp_path, monkeypatch):
    return Env(tmp_path, monkeypatch)


# --- git:check_write ---------------------------------------------------------

def test_check_write_succeeds_and_changes_nothing(env):
    assert env.sync()["status"] == "synced"
    remote_before = refs(env.remote)
    local_before = (git("rev-parse", "HEAD", cwd=env.path), git("branch", "-a", cwd=env.path),
                    git("status", "--porcelain", cwd=env.path))

    body = env.check()

    assert body == {"repo_id": "r1", "request_id": "req-1", "status": "write_checked", "can_push": True}
    assert refs(env.remote) == remote_before
    assert (git("rev-parse", "HEAD", cwd=env.path), git("branch", "-a", cwd=env.path),
            git("status", "--porcelain", cwd=env.path)) == local_before


def test_check_write_to_new_branch_does_not_create_it(env):
    env.sync()
    remote_before = refs(env.remote)

    assert env.check(branch="does-not-exist-yet")["can_push"] is True
    assert refs(env.remote) == remote_before


def test_check_write_ignores_fast_forward_state(env):
    env.sync()
    env.commit()  # local commit, not pushed: still a fast-forward
    git("push", "origin", "HEAD:refs/heads/dev", cwd=env.path)
    git("reset", "--hard", "HEAD~1", cwd=env.path)  # now behind dev: push would be non-ff

    assert env.check(branch="dev")["can_push"] is True


def test_check_write_reports_refused_receive_pack(env, tmp_path):
    env.sync()
    refuse = tmp_path / "refuse.sh"
    refuse.write_text("#!/bin/sh\necho 'denied: read-only key' >&2\nexit 1\n")
    refuse.chmod(refuse.stat().st_mode | stat.S_IEXEC)
    git("config", "remote.origin.receivepack", str(refuse), cwd=env.path)

    body = env.check()

    assert body["can_push"] is False
    assert body["status"] == "write_checked"
    assert body["error"]


def test_check_write_unknown_repo_and_unreachable_remote(env):
    assert env.check()["can_push"] is False  # never synced
    env.sync()
    git("remote", "set-url", "origin", str(env.path.parent / "missing.git"), cwd=env.path)
    body = env.check()
    assert body["can_push"] is False and body["error"]


@pytest.mark.parametrize("extra", [{"auth_type": "bogus"}, {"auth_type": "ssh"}, {"branch": "-x"}])
def test_check_write_rejects_bad_input(env, extra):
    env.sync()
    body = env.check(**extra)
    assert body["can_push"] is False and body["error"]


def test_check_write_never_leaks_the_secret(env, monkeypatch):
    env.sync()

    def boom(*a, **kw):
        raise RuntimeError(
            f"fatal: unable to access 'https://oauth2:{SECRET}@host.invalid/x.git/': {SECRET}"
        )

    monkeypatch.setattr(gs, "_check_write", boom)
    body = env.check(auth_type="token", secret_value=SECRET)

    assert body["can_push"] is False
    assert SECRET not in repr(env.events)


def test_scrub_removes_secret_and_basic_auth_form():
    import base64
    basic = base64.b64encode(f"oauth2:{SECRET}".encode()).decode()
    out = gs._scrub(f"x {SECRET} y Authorization: Basic {basic}", SECRET)
    assert SECRET not in out and basic not in out


# --- author ------------------------------------------------------------------

def test_commit_author_override_keeps_service_as_committer(env):
    env.sync()
    assert env.commit(author_name="Ada Lovelace", author_email="ada@example.invalid")["status"] == "pushed"

    fmt = git("log", "-1", "--format=%an|%ae|%cn|%ce", cwd=env.remote)
    assert fmt == "Ada Lovelace|ada@example.invalid|Lyndrix IaC|iac@lyndrix.local"


def test_commit_default_author_unchanged(env):
    env.sync()
    assert env.commit()["status"] == "pushed"
    assert git("log", "-1", "--format=%an|%ae|%cn|%ce", cwd=env.remote) == \
        "Lyndrix IaC|iac@lyndrix.local|Lyndrix IaC|iac@lyndrix.local"


@pytest.mark.parametrize("name,email", [
    ("Ada\nLovelace", "ada@example.invalid"),
    ("Ada <x>", "ada@example.invalid"),
    ("", "ada@example.invalid"),
    ("A" * 101, "ada@example.invalid"),
    ("Ada", "ada@example.invalid\nX: y"),
    ("Ada", "not-an-email"),
    ("Ada", "a<b>@example.invalid"),
    ("Ada", None),
    (None, "ada@example.invalid"),
])
def test_invalid_author_rejected_without_commit(env, name, email):
    env.sync()
    head = git("rev-parse", "HEAD", cwd=env.path)
    (env.path / "a.yml").write_text("changed\n")

    body = env.run(env.service.handle_commit_push, author_name=name, author_email=email)

    assert body["status"] == "error"
    assert git("rev-parse", "HEAD", cwd=env.path) == head


# --- branch ------------------------------------------------------------------

def test_sync_branch_checks_out_remote_branch(env, tmp_path):
    env.sync()
    assert git("branch", "--show-current", cwd=env.path) == "main"
    assert env.sync(branch="dev")["status"] == "synced"
    assert git("branch", "--show-current", cwd=env.path) == "dev"
    # a fresh clone honours the branch too
    env.path.rename(tmp_path / "old")
    assert env.sync(branch="dev")["status"] == "synced"
    assert git("branch", "--show-current", cwd=env.path) == "dev"


def test_sync_missing_remote_branch_is_an_error(env):
    env.sync()
    body = env.sync(branch="nope")
    assert body["status"] == "error" and "nope" in body["error"]


def test_commit_push_goes_to_requested_branch(env):
    env.sync(branch="dev")
    main_before = git("rev-parse", "main", cwd=env.remote)
    assert env.commit(branch="dev")["status"] == "pushed"
    assert git("rev-parse", "main", cwd=env.remote) == main_before
    assert git("rev-parse", "dev", cwd=env.remote) == git("rev-parse", "HEAD", cwd=env.path)


def test_commit_push_requires_branch_checked_out(env):
    env.sync()  # on main
    remote_before = refs(env.remote)
    assert env.commit(branch="dev")["status"] == "error"
    assert refs(env.remote) == remote_before


def test_default_push_without_branch_unchanged(env):
    env.sync()
    assert env.commit()["status"] == "pushed"
    assert git("rev-parse", "main", cwd=env.remote) == git("rev-parse", "HEAD", cwd=env.path)


BAD_BRANCHES = [
    "", "-evil", "--upload-pack=x", "a..b", "a b", "a\tb", "a\nb", "a~1", "a^", "a:b", "a?", "a*",
    "a[", "a\\b", "a.lock", "x/a.lock", "a/", "/a", ".hidden", "a//b", "a@{1}", "@", "a.", "x" * 201,
]


@pytest.mark.parametrize("branch", BAD_BRANCHES)
def test_invalid_branch_names_rejected(branch):
    with pytest.raises(ValueError):
        gs._validate_branch(branch)


@pytest.mark.parametrize("branch", ["main", "dev", "feature/x-1", "release_1.2", "user@host"])
def test_valid_branch_names_accepted(branch):
    gs._validate_branch(branch)


def test_invalid_branch_rejected_by_handlers(env):
    env.sync()
    assert env.sync(branch="--evil")["status"] == "error"
    assert env.run(env.service.handle_commit_push, branch="a..b")["status"] == "error"
