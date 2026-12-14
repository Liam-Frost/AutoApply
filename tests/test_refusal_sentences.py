"""Internal codes never reach the screen: every refusal code the program raises has a sentence (en/zh/fr), in the
interface's table (refusal.*, used by ui.js for every refused action) and in the program's (server.refusal.*, used for a
task that stopped for that reason)."""
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend" / "autoapply"
LOCALES = ROOT / "frontend" / "src" / "locales"
CODE = r"""["']([a-z][a-z0-9_]{2,60})["']"""
RAISED = [re.compile(r"HTTPException\(\s*4\d\d\s*,\s*(?:detail\s*=\s*)?" + CODE),
          re.compile(r"Conflict\(\s*" + CODE),
          re.compile(r"ValueError\(\s*" + CODE)]


def raised_codes() -> set[str]:
    codes = set()
    for path in BACKEND.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        for pattern in RAISED:
            codes.update(m.group(1) for m in pattern.finditer(text))
    return codes


def _nested(d, key):
    for part in key.split("."):
        d = d.get(part) if isinstance(d, dict) else None
    return d


@pytest.mark.parametrize("lang", ["en", "zh", "fr"])
def test_every_raised_code_has_a_sentence(lang):
    codes = raised_codes()
    assert len(codes) > 100        # (the scan still finds what the program raises)
    ui = json.loads((LOCALES / f"{lang}.json").read_text(encoding="utf-8"))
    server = json.loads((LOCALES / "server" / f"{lang}.json").read_text(encoding="utf-8"))
    missing_ui = sorted(c for c in codes if not _nested(ui, "refusal." + c))
    missing_server = sorted(c for c in codes if not server.get("server.refusal." + c))
    assert not missing_ui, f"refusal.* in {lang}.json has no sentence for {missing_ui}"
    assert not missing_server, f"server.refusal.* in server/{lang}.json has no sentence for {missing_server}"


def test_a_task_that_stopped_for_a_known_reason_is_explained(app_env):
    from autoapply import humanize

    inside = humanize.explain("KeyError: 'x'")["message"]
    for raw in ("ValueError: missing_text", "Conflict: consent_changed", "HTTPException: 409: posting_changed", "material_pending"):
        said = humanize.explain(raw)
        assert said["message"] and said["message"] != inside and "_" not in said["message"], raw
        assert said["detail"] == raw
    assert humanize.explain("ValueError: identity")["message"] != inside
