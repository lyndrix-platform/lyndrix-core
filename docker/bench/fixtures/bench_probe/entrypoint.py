"""Bench probe — the smallest real plugin, used by ``docker/bench/bench.sh selftest``.

It exists only to prove that a bench loads, enables and routes a mounted plugin:
one authenticated route that echoes the manifest version. Not a template for
real plugins (see docs/plugins.md for the canonical layout).
"""

from core.api import APIRouter, ModuleManifest

manifest = ModuleManifest(
    id="lyndrix.plugin.bench_probe",
    name="Bench Probe",
    version="0.1.0",
    description="Self-test plugin of the plugin test bench (docker/bench).",
    author="Lyndrix",
    icon="science",
    type="PLUGIN",
    # Same as most real plugins: the bench has to enable it explicitly.
    auto_enable_on_install=False,
    placement="any",
)

router = APIRouter()


@router.get("/ping", summary="Bench probe: echo the loaded version")
async def ping() -> dict:
    return {"plugin": manifest.id, "version": manifest.version}


def setup(ctx) -> None:
    ctx.register_routes(router)
