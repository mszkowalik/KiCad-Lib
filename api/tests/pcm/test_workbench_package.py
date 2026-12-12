"""The Layout Workbench is the fifth package of the PCM repository (decisions
0117 and 0119). It replaced Gloss, which the repository no longer offers.

What must hold: the zip carries every file KiCad runs and none of the files
written for people or for development; the package entry declares the IPC
runtime; the token goes on the URL and not into the shared zip; an index
built before the package existed still renders; an index from the Gloss days
lists no Gloss; and a Workbench change keeps the versions of every other
package.

No database: the mirror is a few files in a temporary DATA_DIR.

Run from `api/`:
    python -m pytest tests/pcm -q
"""
import json
import pathlib
import sys
import zipfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))

import pytest

from app.config import settings
from app.services import pcm


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    """A mirror with one base symbol, one footprint and one model."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    mirror = tmp_path / "mirror"
    files = {
        f"Symbols/{pcm.BASE_LIB_FILE}": "(kicad_symbol_lib)\n",
        "Footprints/7Sigma.pretty/R_0603.kicad_mod": '(footprint "R_0603")\n',
        "3DModels/R_0603.step": "ISO-10303-21;\n",
    }
    for rel, text in files.items():
        (mirror / rel).parent.mkdir(parents=True, exist_ok=True)
        (mirror / rel).write_text(text)
    entries = [{"path": rel, "sha256": str(hash(text))} for rel, text in files.items()]
    (mirror / "manifest.json").write_text(
        json.dumps({"generated_at": "2026-12-01T10:00:00", "files": entries}))
    return tmp_path


def entry(document, identifier):
    return next(p for p in document["packages"] if p["identifier"] == identifier)


def test_the_zip_ships_what_kicad_runs_and_nothing_else(data_dir):
    meta = pcm.ensure_built()
    with zipfile.ZipFile(data_dir / "pcm" / meta["packages"]["workbench"]["zip"]) as zf:
        names = set(zf.namelist())
    src = pcm._WORKBENCH_SRC
    manifest = json.loads((src / "plugin.json").read_text())
    assert manifest["identifier"] == pcm.WORKBENCH_ID
    needed = {"plugins/plugin.json", "plugins/requirements.txt", "resources/icon.png"}
    for action in manifest["actions"]:
        needed.add(f"plugins/{action['entrypoint']}")
        needed.update(f"plugins/{icon}" for icon in action["icons-light"] + action["icons-dark"])
    # every module, or the entrypoint's imports fail on the user's machine
    needed.update(f"plugins/{f.name}" for f in src.glob("*.py"))
    assert needed <= names
    assert not {"plugins/README.md", "plugins/AGENTS.md", "plugins/CLAUDE.md", "plugins/icon-pcm.png"} & names
    assert not any(n.startswith(("plugins/tests/", "plugins/tools/")) for n in names)


def test_the_entry_declares_the_ipc_runtime_and_kicad_10(data_dir):
    meta = pcm.ensure_built()
    wb = entry(pcm._packages_document(meta["packages"]), pcm.WORKBENCH_ID)
    version = wb["versions"][0]
    assert (wb["type"], version["version"], version["runtime"], version["kicad_version"]) == \
        ("plugin", pcm.WORKBENCH_VERSION, "ipc", "10.0")


def test_a_personal_index_puts_the_token_on_the_shared_zip(data_dir):
    meta = pcm.ensure_built()
    document = json.loads(pcm.personal_packages(meta, "tok123"))
    version = entry(document, pcm.WORKBENCH_ID)["versions"][0]
    assert version["download_url"].endswith(f"/{meta['packages']['workbench']['zip']}?t=tok123")
    assert version["download_sha256"] == meta["packages"]["workbench"]["sha256"]


def test_an_index_from_before_the_package_still_renders(data_dir):
    meta = pcm.ensure_built()
    old = dict(meta["packages"])
    del old["workbench"]
    identifiers = [p["identifier"] for p in pcm._packages_document(old)["packages"]]
    assert identifiers == [pcm.LIB_ID, pcm.MODELS_ID, pcm.PLUGIN_ID, pcm.SIMILAR_ID]


def test_an_index_from_the_gloss_days_lists_no_gloss(data_dir):
    meta = pcm.ensure_built()
    old = dict(meta["packages"])
    old["gloss"] = dict(old.pop("workbench"))
    identifiers = [p["identifier"] for p in pcm._packages_document(old)["packages"]]
    assert "com.sevensigma.gloss" not in identifiers
    assert identifiers == [pcm.LIB_ID, pcm.MODELS_ID, pcm.PLUGIN_ID, pcm.SIMILAR_ID]


def test_a_workbench_change_keeps_the_other_versions(data_dir, monkeypatch):
    first = pcm.ensure_built()
    shipped = pcm._workbench_files()
    monkeypatch.setattr(pcm, "_workbench_files", lambda: shipped + [("plugins/new.py", b"x = 1\n")])
    second = pcm.ensure_built()
    assert second["packages_file"] != first["packages_file"]
    for key in ("library", "models", "plugin", "similar"):
        assert second["packages"][key]["version"] == first["packages"][key]["version"]
        assert second["packages"][key]["zip"] == first["packages"][key]["zip"]
    assert second["packages"]["workbench"]["zip"] != first["packages"]["workbench"]["zip"]


def test_the_zip_carries_the_field_solver_for_the_live_impedance(data_dir):
    """Decision 0122: a line area solves on the user's computer with the solver package."""
    meta = pcm.ensure_built()
    with zipfile.ZipFile(data_dir / "pcm" / meta["packages"]["workbench"]["zip"]) as zf:
        names = set(zf.namelist())
    src = pcm._FIELDSOLVER_SRC
    needed = {f"plugins/fieldsolver/{f.name}" for f in src.glob("*.py")}
    needed |= {"plugins/fieldsolver/data/stackups.json", "plugins/fieldsolver/data/materials.json"}
    assert needed <= names
    assert not any(n.startswith("plugins/fieldsolver/") and n.endswith((".md", ".pyc")) for n in names)


def test_the_field_solver_parses_as_python_3_9():
    """KiCad 10.0 on macOS runs plugins on its bundled Python 3.9. The platform runs a newer
    Python, so syntax such as match or except* in the solver would break only the plugin."""
    import ast
    for f in sorted(pcm._FIELDSOLVER_SRC.glob("*.py")):
        ast.parse(f.read_text(), filename=str(f), feature_version=(3, 9))
