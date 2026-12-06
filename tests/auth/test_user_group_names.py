"""core.api.user_group_names — group membership for plugins (API 1.15)."""
from core.api import user_group_names
from core.components.auth.logic.models import User


def test_returns_sorted_group_names(auth_db):
    with auth_db() as s:
        user = s.query(User).filter(User.username == "admin").one()
        user.groups = ["zeta", "INT_ADMIN", "zeta"]
        s.commit()
    assert user_group_names("admin") == ("INT_ADMIN", "zeta")
    assert user_group_names("viewer") == ("INT_VIEWER",)


def test_no_groups_and_unknown_user(auth_db):
    assert user_group_names("breakglass") == ()
    assert user_group_names("nobody") == ()


def test_database_error_yields_empty(auth_db, monkeypatch):
    from core.components.database.logic.db_service import db_instance

    def broken():
        raise RuntimeError("database gone")

    monkeypatch.setattr(db_instance, "SessionLocal", broken)
    assert user_group_names("admin") == ()
