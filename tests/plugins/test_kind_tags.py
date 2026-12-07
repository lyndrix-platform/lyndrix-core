"""Plugin kind and tags: manifest normalisation, ``PluginOut`` and marketplace entries."""
from types import SimpleNamespace

import pytest

from core.components.plugins.api import plugins_api
from core.components.plugins.logic.models import ModuleManifest
from core.components.plugins.logic.plugin_service import plugin_service

PID = "lyndrix.plugin.kind_test"


def _manifest(**kw) -> ModuleManifest:
    return ModuleManifest(id=PID, name="Kind Tester", version="0.0.1", type="PLUGIN", **kw)


def test_defaults_are_app_without_tags():
    m = _manifest()
    assert m.kind == "app"
    assert m.tags == []


@pytest.mark.parametrize("kind", ["app", "connector", "card", "dashboard", "notifier", "service", "theme"])
def test_allowed_kinds_are_kept(kind):
    assert _manifest(kind=kind).kind == kind


@pytest.mark.parametrize("raw,expected", [
    ("  Connector ", "connector"),
    ("CARD", "card"),
    ("widget", "app"),       # unknown -> app, manifest does not fail
    ("", "app"),
    (None, "app"),
    (42, "app"),
])
def test_kind_is_normalised_never_rejected(raw, expected):
    assert _manifest(kind=raw).kind == expected


def test_tags_are_cleaned():
    m = _manifest(tags=[" Metrics ", "metrics", "grafana-2", "-bad", "has space", "UPPER", "", 7, "x" * 41, "ok" * 20])
    assert m.tags == ["metrics", "grafana-2", "upper", "ok" * 20]


def test_tags_are_capped_at_twelve_and_keep_order():
    m = _manifest(tags=[f"t{i}" for i in range(20)])
    assert m.tags == [f"t{i}" for i in range(12)]


def test_non_list_tags_degrade_to_empty():
    assert _manifest(tags="metrics").tags == []


def test_plugin_out_carries_kind_and_tags():
    m = _manifest(kind="Card", tags=["Status"])
    out = plugins_api._to_plugin_out(m.id, {"manifest": m, "status": "active"}).model_dump()
    assert out["kind"] == "card" and out["tags"] == ["status"]

    plain = plugins_api._to_plugin_out(PID, {"manifest": _manifest(), "status": "active"}).model_dump()
    assert plain["kind"] == "app" and plain["tags"] == []


def test_core_module_reports_its_manifest_kind_not_core():
    m = ModuleManifest(id="lyndrix.core.x", name="X", version="1.0.0", type="CORE")
    out = plugins_api._to_plugin_out(m.id, {"manifest": m, "status": "active"}).model_dump()
    assert out["type"] == "CORE" and out["kind"] == "app"


# ─── marketplace ─────────────────────────────────────────────────────────────

def _entry(topics):
    return {"name": "lyndrix-plugin-demo", "full_name": "org/lyndrix-plugin-demo",
            "html_url": "https://github.com/org/lyndrix-plugin-demo", "topics": topics}


def test_marketplace_kind_topic_sets_kind_and_rest_are_tags():
    out = plugin_service._collection_entry_to_marketplace(
        _entry(["lyndrix-plugin", "lyndrix-kind-connector", "Monitoring"]))
    assert out["kind"] == "connector"
    assert out["tags"] == ["lyndrix-plugin", "monitoring"]
    assert out["topics"] == ["lyndrix-plugin", "lyndrix-kind-connector", "Monitoring"]  # untouched


def test_marketplace_without_kind_topic_is_app():
    out = plugin_service._collection_entry_to_marketplace(_entry(["lyndrix-plugin", "ops"]))
    assert out["kind"] == "app" and out["tags"] == ["lyndrix-plugin", "ops"]


def test_marketplace_first_kind_topic_wins_and_no_kind_topic_is_a_tag():
    out = plugin_service._collection_entry_to_marketplace(
        _entry(["lyndrix-kind-card", "lyndrix-kind-theme", "lyndrix-kind-bogus"]))
    assert out["kind"] == "card"
    assert out["tags"] == []


def test_marketplace_unknown_kind_topic_is_app_and_not_a_tag():
    out = plugin_service._collection_entry_to_marketplace(_entry(["lyndrix-kind-bogus", "x"]))
    assert out["kind"] == "app" and out["tags"] == ["x"]


def test_marketplace_entry_without_topics():
    entry = _entry([])
    del entry["topics"]
    out = plugin_service._collection_entry_to_marketplace(entry)
    assert out["kind"] == "app" and out["tags"] == [] and out["topics"] == []


def test_custom_repo_is_app_without_tags():
    row = SimpleNamespace(id=1, name="Mine", repo_url="https://github.com/org/mine",
                          provider="github", description=None)
    out = plugin_service._custom_repo_to_marketplace(row)
    assert out["kind"] == "app" and out["tags"] == [] and out["topics"] == []


# ─── installed plugins: the manifest wins over the topics ────────────────────

def test_installed_manifest_wins_over_topics_by_url_or_folder():
    entries = [
        plugin_service._collection_entry_to_marketplace(_entry(["lyndrix-kind-theme", "from-topic"])),
        plugin_service._collection_entry_to_marketplace(
            {"name": "lyndrix-plugin-other", "html_url": "https://github.com/org/lyndrix-plugin-other",
             "full_name": "org/lyndrix-plugin-other", "topics": ["lyndrix-kind-card"]}),
        plugin_service._collection_entry_to_marketplace(
            {"name": "lyndrix-plugin-untouched", "html_url": "https://github.com/org/lyndrix-plugin-untouched",
             "full_name": "org/lyndrix-plugin-untouched", "topics": ["lyndrix-kind-card", "t"]}),
    ]
    by_url = _manifest(kind="connector", tags=["from-manifest"], repo_url="https://github.com/org/lyndrix-plugin-demo.git")
    by_folder = ModuleManifest(id="lyndrix.plugin.other", name="Other", version="1.0.0", kind="service")

    out = plugin_service.apply_installed_kind_and_tags(entries, [(by_url, "demo"), (by_folder, "other")])

    assert (out[0]["kind"], out[0]["tags"]) == ("connector", ["from-manifest"])
    assert (out[1]["kind"], out[1]["tags"]) == ("service", [])
    assert (out[2]["kind"], out[2]["tags"]) == ("card", ["t"])       # not installed: topics
    assert out[0]["topics"] == ["lyndrix-kind-theme", "from-topic"]   # raw topics untouched
    assert entries[0]["kind"] == "theme"                              # cached entry not mutated
