"""Load the HA-independent `api` package without importing the integration's __init__ (which will need homeassistant)."""

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "custom_components" / "no_road_weather"
FIXTURES = ROOT / "tests" / "fixtures"


def load():
    if "nrw_api" not in sys.modules:
        spec = importlib.util.spec_from_file_location("nrw_api", PKG / "api" / "__init__.py", submodule_search_locations=[str(PKG / "api")])
        mod = importlib.util.module_from_spec(spec)
        sys.modules["nrw_api"] = mod
        spec.loader.exec_module(mod)
    import nrw_api.geo  # noqa: F401, E401

    return sys.modules["nrw_api"]


def const():
    spec = importlib.util.spec_from_file_location("nrw_const", PKG / "const.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod
