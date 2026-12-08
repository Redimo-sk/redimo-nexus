"""R377A regression adapter: complete(fixture) runs the pure legacy decision of the reviewed controller
(foundation/nexus_upgrade.py, loaded from this checkout) and records only a completion it returns."""
import importlib.util
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "foundation" / "nexus_upgrade.py"


def _controller():
    spec = importlib.util.spec_from_file_location("nexus_upgrade_r377a", SOURCE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def complete(fixture):
    u = _controller()
    try:
        outcome, receipt = u.legacy_completion(fixture.read_inputs())
    except u.Refused:
        return "refused"
    if outcome == "completed":
        fixture.mark_complete(receipt)
    return outcome