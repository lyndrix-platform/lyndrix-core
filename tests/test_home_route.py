"""HOME_ROUTE: validation on load and write, and its exposure on /api/me/access."""
import pytest

import config as config_mod
from config import EDITABLE_SETTINGS, Settings, validate_home_route


@pytest.mark.parametrize("value", ["/dashboard", "/", "/apps/lyndrix-plugin-itsm/itsm", "/a/b?x=1#frag", "/" + "a" * 199])
def test_good_routes(value):
    assert validate_home_route(value) == value


@pytest.mark.parametrize("value", [
    "", None, 5, "dashboard", "//evil.invalid", "https://evil.invalid/x", "/javascript:alert(1)",
    "/a b", "/a\tb", "/a\nb", "/a\\b", "/../etc", "/a/../b", "/a/..", "/" + "a" * 200,
])
def test_bad_routes(value):
    with pytest.raises(ValueError):
        validate_home_route(value)


def test_dotted_names_are_not_traversal():
    assert validate_home_route("/a/..b/c.d") == "/a/..b/c.d"


def test_default_and_load_fallback(monkeypatch):
    monkeypatch.delenv("HOME_ROUTE", raising=False)
    assert Settings.model_validate({}).HOME_ROUTE == "/dashboard"
    monkeypatch.setenv("HOME_ROUTE", "//evil.invalid")
    assert Settings().HOME_ROUTE == "/dashboard"
    monkeypatch.setenv("HOME_ROUTE", "/apps/x/home")
    assert Settings().HOME_ROUTE == "/apps/x/home"


def test_registered_as_editable_setting():
    spec = next(s for s in EDITABLE_SETTINGS if s.field == "HOME_ROUTE")
    assert spec.validated("/apps/x") == "/apps/x"
    with pytest.raises(ValueError):
        spec.validated("//evil.invalid")


def test_write_path_rejects_bad_value_and_keeps_setting(monkeypatch):
    from core.components.settings.logic.system_config_service import system_config_service

    monkeypatch.setattr(config_mod.settings, "HOME_ROUTE", "/dashboard")
    with pytest.raises(ValueError, match="HOME_ROUTE"):
        system_config_service.apply({"HOME_ROUTE": "https://evil.invalid"}, persist=False, apply_runtime=True)
    assert config_mod.settings.HOME_ROUTE == "/dashboard"

    system_config_service.apply({"HOME_ROUTE": "/apps/x"}, persist=False, apply_runtime=True)
    assert config_mod.settings.HOME_ROUTE == "/apps/x"


def test_hydrate_ignores_invalid_vault_value(monkeypatch):
    from types import SimpleNamespace
    import core.services

    stored = {"HOME_ROUTE": "//evil.invalid"}
    v2 = SimpleNamespace(read_secret_version=lambda **_k: {"data": {"data": dict(stored)}})
    client = SimpleNamespace(secrets=SimpleNamespace(kv=SimpleNamespace(v2=v2)))
    monkeypatch.setattr(core.services.vault_instance, "client", client)
    monkeypatch.setattr(core.services.vault_instance, "is_connected", True)
    monkeypatch.delenv("HOME_ROUTE", raising=False)
    monkeypatch.setattr(config_mod, "_DOTENV_FIELDS", frozenset())
    s = Settings()
    s.hydrate_from_vault()
    assert s.HOME_ROUTE == "/dashboard"
