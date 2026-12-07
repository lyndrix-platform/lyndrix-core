"""core.api.user_permission_checker — a user's rights without a request (API 1.15)."""
from core.api import user_permission_checker
from core.components.auth.logic import access_service
from core.components.auth.logic.models import Group, User


def _grant(auth_db, username, *, groups=None, roles=None, extra=None):
    with auth_db() as s:
        user = s.query(User).filter(User.username == username).one()
        if groups is not None:
            user.groups = groups
        if roles is not None:
            user.roles = roles
        if extra is not None:
            user.extra_permissions = extra
        s.commit()
    access_service.invalidate_cache(username)


def test_group_and_extra_permissions_decide(auth_db):
    with auth_db() as s:
        s.add(Group(name="dash", permissions=["plugin:x:dashboard.view"]))
        s.commit()
    _grant(auth_db, "viewer", groups=["dash"], roles=[], extra=["plugin:x:extra"])
    allows = user_permission_checker("viewer")
    assert allows("plugin:x:dashboard.view") is True
    assert allows("plugin:x:extra") is True
    assert allows("plugin:x:dashboard.control") is False


def test_global_api_right_covers_the_plugin_api_right(auth_db):
    _grant(auth_db, "viewer", groups=[], roles=[], extra=["api:read"])
    allows = user_permission_checker("viewer")
    assert allows("plugin:x:api:read") is True
    assert allows("plugin:x:api:write") is False


def test_superadmin_flag_allows_everything(auth_db):
    _grant(auth_db, "viewer", groups=[], roles=["superadmin"], extra=[])
    assert user_permission_checker("viewer")("plugin:x:anything") is True


def test_bot_flag_grants_nothing(auth_db):
    _grant(auth_db, "viewer", groups=[], roles=["bot"], extra=[])
    assert user_permission_checker("viewer")("plugin:x:anything") is False


def test_unknown_user_is_denied_everything(auth_db):
    allows = user_permission_checker("nobody")
    assert allows("api:read") is False
    assert allows("plugin:x:api:read") is False


def test_database_error_denies_everything(auth_db, monkeypatch):
    from core.components.database.logic.db_service import db_instance

    _grant(auth_db, "viewer", groups=[], roles=["superadmin"], extra=[])

    def broken():
        raise RuntimeError("database gone")

    monkeypatch.setattr(db_instance, "SessionLocal", broken)
    assert user_permission_checker("viewer")("api:read") is False


def test_a_checker_is_a_snapshot(auth_db):
    _grant(auth_db, "viewer", groups=[], roles=[], extra=["plugin:x:one"])
    before = user_permission_checker("viewer")
    _grant(auth_db, "viewer", extra=[])
    assert before("plugin:x:one") is True
    assert user_permission_checker("viewer")("plugin:x:one") is False
