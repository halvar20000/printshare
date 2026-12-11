"""Tests. Slicing tests need OrcaSlicer: set ORCA_ROOT to the extracted AppImage dir."""
from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest

from printshare.config import PrinterConfig, Settings, SlicingConfig
from printshare.fetch import FetchError, RemoteFile, choose_file, parse_source
from printshare.pipeline import run_job
from printshare.printers import get_adapter

from .fakes import FakeCentauri, FakeMoonraker

ORCA_ROOT = os.environ.get("ORCA_ROOT", "/opt/orca")
HAS_ORCA = Path(ORCA_ROOT, "AppRun").exists()
needs_orca = pytest.mark.skipif(not HAS_ORCA, reason="OrcaSlicer not available")


# ---------- fetch ----------
def test_parse_source():
    assert parse_source("https://www.printables.com/model/123456-benchy") == ("printables", "123456")
    assert parse_source("https://www.printables.com/de/model/99-x/files") == ("printables", "99")
    assert parse_source("https://www.thingiverse.com/thing:763622") == ("thingiverse", "763622")
    assert parse_source("https://example.com/a/part.stl")[0] == "url"
    with pytest.raises(FetchError):
        parse_source("not a link")


def test_choose_file():
    fs = [RemoteFile("printables", "1", str(i), n) for i, n in
          enumerate(["readme.pdf", "body.stl", "lid.stl"])]
    with pytest.raises(FetchError, match="choose one"):
        choose_file(fs, None)
    assert choose_file(fs, 2).name == "lid.stl"
    assert choose_file(fs, "body").name == "body.stl"
    assert choose_file(fs + [RemoteFile("printables", "1", "9", "plate.3mf")], None).name == "plate.3mf"


# ---------- printer adapters against fakes ----------
def test_moonraker_adapter(tmp_path):
    async def go():
        fake = FakeMoonraker(port=7125)
        await fake.start()
        try:
            g = tmp_path / "cube.gcode"
            g.write_text("PRINT_START\nG1 X1\nPRINT_END\n")
            # URL without port: first candidate (port 80) fails, :7125 fallback must work
            ad = get_adapter(PrinterConfig(id="m", type="moonraker", url="http://127.0.0.1"))
            res = await ad.send(g, start=True)
            st = await ad.status()
        finally:
            await fake.stop()
        return fake, res, st
    fake, res, st = asyncio.run(go())
    assert res == {"uploaded": "cube.gcode", "started": True}
    assert fake.uploads[0]["root"] == "gcodes" and fake.uploads[0]["print"] == "true"
    assert st["state"] == "printing" and st["progress"] == 3.1 and st["layer"] == 3


def test_elegoo_adapter(tmp_path):
    async def go():
        fake = FakeCentauri()
        await fake.start()
        try:
            g = tmp_path / "big.gcode"
            g.write_bytes(os.urandom(2_500_000))  # forces 3 chunks
            ad = get_adapter(PrinterConfig(id="cc", type="elegoo_sdcp", host="127.0.0.1"))
            res = await ad.send(g, start=True)
            st = await ad.status()
        finally:
            await fake.stop()
        return fake, res, st, g
    fake, res, st, g = asyncio.run(go())
    assert res == {"uploaded": "big.gcode", "started": True}
    assert fake.files["big.gcode"] == g.read_bytes()
    start = [c for c in fake.commands if c["Cmd"] == 128][0]
    assert start["Data"]["Filename"] == "big.gcode"
    assert "nozzle" in st
    assert st["state"] == "printing" and st["file"] == "big.gcode"


def _send_with_dropped_starts(tmp_path, dropped, rest_status=0):
    async def go():
        fake = FakeCentauri(drop_starts=dropped, rest_status=rest_status)
        await fake.start()
        try:
            g = tmp_path / "part.gcode"
            g.write_text("G1 X1\n")
            ad = get_adapter(PrinterConfig(id="cc", type="elegoo_sdcp", host="127.0.0.1",
                                           mainboard_id="FAKECC0001"))
            try:
                return fake, await ad.send(g, start=True)
            except Exception as e:  # noqa: BLE001
                return fake, e
        finally:
            await fake.stop()
    return asyncio.run(go())


def test_elegoo_start_retried_when_silently_dropped(tmp_path, monkeypatch):
    # live CC1: a start right after the upload is acknowledged but ignored
    monkeypatch.setattr("printshare.printers.elegoo.START_TIMEOUT_S", 3)
    fake, res = _send_with_dropped_starts(tmp_path, dropped=1)
    assert res == {"uploaded": "part.gcode", "started": True}
    assert [c["Cmd"] for c in fake.commands].count(128) == 2
    assert fake.printing == "part.gcode"


@pytest.mark.parametrize("rest_status", [8, 9])
def test_elegoo_dropped_start_detected_after_previous_print(tmp_path, monkeypatch, rest_status):
    # live 2026-09-28: printer still "completed" from the last print -> that is not a new start
    monkeypatch.setattr("printshare.printers.elegoo.START_TIMEOUT_S", 3)
    fake, res = _send_with_dropped_starts(tmp_path, dropped=1, rest_status=rest_status)
    assert res == {"uploaded": "part.gcode", "started": True}
    assert [c["Cmd"] for c in fake.commands].count(128) == 2 and fake.printing == "part.gcode"


def test_elegoo_start_that_never_happens_is_an_error(tmp_path, monkeypatch):
    from printshare.printers.elegoo import PrinterStartError
    monkeypatch.setattr("printshare.printers.elegoo.START_TIMEOUT_S", 3)
    fake, res = _send_with_dropped_starts(tmp_path, dropped=5)
    assert isinstance(res, PrinterStartError) and "did not start part.gcode" in str(res)
    assert fake.files["part.gcode"] and fake.printing is None


# ---------- slicing + full pipeline ----------
def _settings(tmp_path) -> Settings:
    s = Settings(orca_binary=f"{ORCA_ROOT}/AppRun", orca_profiles_dir=f"{ORCA_ROOT}/resources/profiles",
                 work_dir=str(tmp_path / "work"), gcode_dir=str(tmp_path / "gcode"))
    Path(s.work_dir).mkdir(parents=True)
    return s


def _cube(tmp_path) -> Path:
    import trimesh
    p = tmp_path / "cube.stl"
    trimesh.creation.box(extents=(20, 20, 20)).export(p)
    return p


@needs_orca
def test_pipeline_cosmos_moonraker(tmp_path):
    s = _settings(tmp_path)
    s.printers = [PrinterConfig(id="dom", type="moonraker", url="http://127.0.0.1:7125",
                                slicing=SlicingConfig(machine_preset="cosmos"))]
    model = _cube(tmp_path)

    async def go():
        fake = FakeMoonraker()
        await fake.start()
        try:
            return fake, await run_job(s, str(model), "dom")
        finally:
            await fake.stop()
    fake, res = asyncio.run(go())
    gcode = fake.uploads[0]["data"].decode()
    assert "PRINT_START EXTRUDER=" in gcode and "BED=60" in gcode
    assert "TOOL=0" in gcode and "SET_PRINT_STATS_INFO TOTAL_LAYER=" in gcode   # AFC start (Dominique's profile)
    assert "M729" not in gcode and "M8213" not in gcode      # would e-stop COSMOS
    assert res.print_time and res.filament_g


@needs_orca
def test_pipeline_stock_elegoo(tmp_path):
    s = _settings(tmp_path)
    s.printers = [PrinterConfig(id="cc", type="elegoo_sdcp", host="127.0.0.1")]
    model = _cube(tmp_path)

    async def go():
        fake = FakeCentauri()
        await fake.start()
        try:
            return fake, await run_job(s, str(model), "cc")
        finally:
            await fake.stop()
    fake, res = asyncio.run(go())
    gcode = fake.files["cube.gcode"].decode()
    assert ";printer_model:Elegoo Centauri Carbon" in gcode
    assert "M190 S60" in gcode
    assert any(c["Cmd"] == 128 for c in fake.commands)


@pytest.mark.parametrize("leveling,expected", [(None, 1), (True, 1), (False, 0)])
def test_elegoo_leveling_per_print(tmp_path, leveling, expected):
    async def go():
        fake = FakeCentauri()
        await fake.start()
        try:
            g = tmp_path / "part.gcode"
            g.write_text("G1 X1\n")
            ad = get_adapter(PrinterConfig(id="cc", type="elegoo_sdcp", host="127.0.0.1",
                                           mainboard_id="FAKECC0001"))
            await ad.send(g, start=True, leveling=leveling)
            return fake
        finally:
            await fake.stop()
    fake = asyncio.run(go())
    start = [c for c in fake.commands if c["Cmd"] == 128][0]
    assert start["Data"]["Calibration_switch"] == expected


def _two_colour_3mf(tmp_path) -> Path:
    """A real OrcaSlicer project with two objects: filament 1 red, filament 2 green - like a multicolour
    model from Printables/MakerWorld. Made by OrcaSlicer itself: it crashes on hand-written project 3MFs
    that lack parts of its project structure (plates, object files …)."""
    import subprocess

    import trimesh

    from printshare.slicer import Slicer
    s = _settings(tmp_path / "project")
    printer = PrinterConfig(id="cc", type="elegoo_sdcp", host="127.0.0.1")
    work = tmp_path / "project"
    m, p, fs = Slicer(s).build_presets(printer, work, printer.slicing.__class__(
        filaments=["Elegoo PLA @ECC", "Elegoo PLA @ECC"]), ["#FF0000", "#00AE42"])
    for name in ("red", "green"):
        trimesh.creation.box(extents=(20, 20, 10)).export(work / f"{name}.stl")
    r = subprocess.run([s.orca_binary, "--arrange", "1", "--load-settings", f"{m};{p}",
                        "--load-filaments", ";".join(map(str, fs)), "--load-filament-ids", "1,2",
                        "--slice", "1", "--outputdir", str(work / "out"), "--export-3mf", "two_colours.3mf",
                        str(work / "red.stl"), str(work / "green.stl")],
                       capture_output=True, text=True, cwd=work, timeout=300)
    path = work / "out" / "two_colours.3mf"
    assert path.is_file(), r.stdout[-2000:] + r.stderr[-2000:]
    return path


@needs_orca
def test_slice_two_colour_3mf_for_centauri(tmp_path):
    """Real OrcaSlicer: one filament preset per model colour; CANVAS colour changes in the G-code."""
    from printshare.config import JobOptions
    from printshare.gcode_preview import build
    from printshare.slicer import Slicer
    s = _settings(tmp_path)
    printer = PrinterConfig(id="cc", type="elegoo_sdcp", host="127.0.0.1")
    slicing = JobOptions(filaments=["Elegoo PLA @ECC", "Elegoo PLA @ECC"]).apply(printer.slicing)
    res = Slicer(s).slice(_two_colour_3mf(tmp_path), printer, tmp_path / "out", slicing)
    gcode = res.gcode_path.read_text()
    assert "\nT1" in gcode, res.log[-3000:]                       # switches to filament 2
    assert "M6211" in gcode                                       # CANVAS change on stock firmware
    assert [f["color"] for f in res.filaments] == ["#FF0000", "#00AE42"]
    assert all(f["grams"] and f["grams"] > 0 for f in res.filaments), res.filaments
    preview = build(res.gcode_path)
    assert preview["filament_colors"][:2] == ["#FF0000", "#00AE42"]
    assert {p[1] for lay in preview["layers"] for p in lay["paths"]} >= {0, 1}


def test_cosmos_preset_uses_afc_tool_changes():
    """Dominique's COSMOS AFC profile: AFC tool change instead of Elegoo's CANVAS M6211."""
    o = SlicingConfig(machine_preset="cosmos").machine_overrides
    assert o["change_filament_gcode"].startswith("T[next_extruder] PURGE_LENGTH=[flush_length]")
    assert "M6211" not in o["change_filament_gcode"] and "TOOL={initial_tool}" in o["machine_start_gcode"]
    assert o["cooling_tube_length"] == "0" and o["parking_pos_retraction"] == "0"


@needs_orca
def test_slice_two_colour_3mf_for_cosmos_afc(tmp_path):
    from printshare.config import JobOptions
    from printshare.slicer import Slicer
    s = _settings(tmp_path)
    printer = PrinterConfig(id="dom", type="moonraker", url="http://127.0.0.1:7125",
                            slicing=SlicingConfig(machine_preset="cosmos"))
    slicing = JobOptions(filaments=["Elegoo PLA @ECC", "Elegoo PLA @ECC"]).apply(printer.slicing)
    res = Slicer(s).slice(_two_colour_3mf(tmp_path), printer, tmp_path / "out", slicing)
    gcode = res.gcode_path.read_text()
    assert "T1 PURGE_LENGTH=" in gcode, res.log[-3000:]    # AFC switches to filament 2
    assert "M6211" not in gcode                           # Elegoo's CANVAS command is not for COSMOS
    assert "TOOL=0" in gcode and "M729" not in gcode
    assert len(res.filaments) == 2 and all(f["grams"] for f in res.filaments)
    # lane selection (issue #6) on the real G-code: colour 1 -> lane T2, colour 2 -> lane T3
    from printshare.lanes import remap_tools
    mapped = remap_tools(res.gcode_path, {0: 2, 1: 3}, tmp_path / "mapped").read_text()
    code = [ln for ln in mapped.splitlines() if not ln.startswith(";")]
    assert any("PRINT_START" in ln and "TOOL=2" in ln for ln in code)
    assert any(ln.startswith("T3 PURGE_LENGTH=") for ln in code)
    assert not any(ln.startswith(("T0", "T1")) for ln in code)


@needs_orca
def test_uploaded_afc_cosmos_preset_slices(tmp_path):
    """Issue #2: Dominique's own COSMOS AFC printer preset, uploaded and assigned like from the app."""
    from printshare import user_profiles
    from printshare.config import load_settings
    from printshare.profiles import ProfileLibrary
    from printshare.slicer import Slicer
    conf = tmp_path / "cfg"
    conf.mkdir()
    (conf / "config.yaml").write_text(
        f"work_dir: {tmp_path / 'w'}\ngcode_dir: {tmp_path / 'g'}\norca_binary: {ORCA_ROOT}/AppRun\n"
        f"orca_profiles_dir: {ORCA_ROOT}/resources/profiles\nprinters:\n  - id: dom\n    type: moonraker\n"
        "    url: http://127.0.0.1:7125\n    slicing:\n      machine_preset: cosmos\n")
    lib = ProfileLibrary.cached(f"{ORCA_ROOT}/resources/profiles")
    afc = Path(__file__).parent / "data" / "afc_cosmos_machine.json"
    file = user_profiles.store(conf, afc.name, afc.read_bytes(), lib)[0]["file"]
    user_profiles.assign_machine(conf, "dom", file, lib)
    s = load_settings(conf / "config.yaml")
    printer = s.printers[0]
    assert printer.slicing.machine_preset is None
    res = Slicer(s).slice(_cube(tmp_path), printer, tmp_path / "out")
    gcode = res.gcode_path.read_text()
    assert "PRINT_START EXTRUDER=2" in gcode and "BED=60" in gcode and "TOOL=0" in gcode, gcode[:3000]
    code = "\n".join(line for line in gcode.splitlines() if not line.startswith(";"))  # without the settings dump
    assert "[first_layer_temperature]" not in code and "SET_PRINT_STATS_INFO TOTAL_LAYER=" in code
    assert "M729" not in gcode and "M6211" not in gcode


@needs_orca
def test_slice_with_own_process_and_filament_presets(tmp_path):
    """Uploaded quality + material presets (#2, groundwork for Orca Cloud #7) are used by the real Orca."""
    import json

    from printshare import user_profiles
    from printshare.config import JobOptions, load_settings
    from printshare.profiles import ProfileLibrary
    from printshare.slicer import Slicer
    conf = tmp_path / "cfg"
    conf.mkdir()
    (conf / "config.yaml").write_text(
        f"work_dir: {tmp_path / 'w'}\ngcode_dir: {tmp_path / 'g'}\norca_binary: {ORCA_ROOT}/AppRun\n"
        f"orca_profiles_dir: {ORCA_ROOT}/resources/profiles\nprinters:\n  - id: cc\n    type: elegoo_sdcp\n"
        "    host: 127.0.0.1\n")
    lib = ProfileLibrary.cached(f"{ORCA_ROOT}/resources/profiles")
    own = [{"name": "Meine PLA", "inherits": "Elegoo PLA @ECC", "from": "User", "filament_settings_id": ["Meine PLA"],
            "nozzle_temperature": ["205"], "nozzle_temperature_initial_layer": ["205"]},
           {"name": "Mein Standard", "inherits": "0.20mm Standard @Elegoo CC 0.4 nozzle", "from": "User",
            "print_settings_id": "Mein Standard", "wall_loops": "4"}]
    for p in own:
        user_profiles.store(conf, f"{p['name']}.json", json.dumps(p).encode(), lib)
    s = load_settings(conf / "config.yaml")
    Path(s.work_dir).mkdir(parents=True, exist_ok=True)
    printer = s.printers[0]
    slicing = JobOptions(filament="Meine PLA", process="Mein Standard").apply(printer.slicing)
    res = Slicer(s).slice(_cube(tmp_path), printer, tmp_path / "out", slicing)
    gcode = res.gcode_path.read_text()
    assert "M104 S205" in gcode or "M109 S205" in gcode, "own filament temperature not used"
    assert "; wall_loops = 4" in gcode and "; filament_settings_id = \"Meine PLA\"" in gcode


def test_compatible_printers_condition():
    """Prusa / CORE One presets pick their printers by condition, as OrcaSlicer evaluates it."""
    from printshare.profiles import condition_matches
    mk4s = {"printer_notes": "Don't remove\nPRINTER_VENDOR_PRUSA3D\nPRINTER_MODEL_MK4S\n", "nozzle_diameter": ["0.4"]}
    hf = {**mk4s, "printer_notes": mk4s["printer_notes"] + "HF_NOZZLE\n"}
    plain = "printer_notes=~/.*MK4S.*/ and nozzle_diameter[0]==0.4"
    assert condition_matches(plain, mk4s) and condition_matches(plain, hf)
    assert not condition_matches(plain, {**mk4s, "nozzle_diameter": ["0.6"]})
    no_hf = plain + " and printer_notes!~/.*HF_NOZZLE.*/"
    assert condition_matches(no_hf, mk4s) and not condition_matches(no_hf, hf)
    core = "printer_notes=~/.*PRINTER_MODEL_COREONE[^_a-zA-Z0-9].*/ and nozzle_diameter[0]==0.4"
    assert condition_matches(core, {"printer_notes": "PRINTER_MODEL_COREONE\n", "nozzle_diameter": ["0.4"]})
    assert not condition_matches(core, {"printer_notes": "PRINTER_MODEL_COREONE_L\n", "nozzle_diameter": ["0.4"]})
    assert condition_matches("printer_notes=~/.*MK4S.*/ and single_extruder_multi_material",
                             {**mk4s, "single_extruder_multi_material": "1"})
    assert not condition_matches("printer_notes=~/.*MK4S.*/ and single_extruder_multi_material",
                                 {**mk4s, "single_extruder_multi_material": "0"})
    assert condition_matches("nozzle_diameter[0]==0.6 or printer_notes=~/.*MK4S.*/", mk4s)
    assert not condition_matches("num_extruders() > 1 &&", mk4s)       # unknown syntax: never offered


@needs_orca
def test_prusa_qualities_and_library_materials_slice(tmp_path):
    """A cloud Prusa printer (PrusaLink via the app): Prusa's own qualities (selected by condition) and the
    printer-independent material library are offered and slice with the real Orca."""
    from printshare.config import JobOptions
    from printshare.profiles import ProfileLibrary
    from printshare.slicer import Slicer
    lib = ProfileLibrary.cached(f"{ORCA_ROOT}/resources/profiles")
    mk4s = "Prusa MK4S 0.4 nozzle"
    qualities, materials = lib.compatible("process", mk4s), lib.compatible("filament", mk4s)
    assert "0.20mm SPEED @MK4S 0.4" in qualities and "0.15mm STRUCTURAL @MK4S 0.4" in qualities
    assert not [q for q in qualities if "HF" in q or "Elegoo" in q]
    assert "Generic PLA @Prusa MK4S" in materials and "Generic PETG @System" in materials
    # OrcaSlicer 2.4's name of that preset still works (renamed in 2.5, `renamed_from`)
    assert lib.canonical("filament", "Prusa Generic PLA @MK4S") == "Generic PLA @Prusa MK4S"
    assert "Generic PETG @System" in lib.compatible("filament", "Elegoo Centauri Carbon 0.4 nozzle")
    s = _settings(tmp_path)
    s.printers = [PrinterConfig(id="mk4s", type="prusalink", url="http://127.0.0.1",
                                slicing=SlicingConfig(machine=mk4s, process="0.20mm SPEED @MK4S 0.4",
                                                      filament="Prusa Generic PLA @MK4S")),
                  PrinterConfig(id="cc", type="elegoo_sdcp", host="127.0.0.1")]
    for pid, process, filament, model in (("mk4s", "0.15mm STRUCTURAL @MK4S 0.4", "Generic PETG @System", "MK4S"),
                                          ("cc", None, "Generic PETG @System", "Elegoo Centauri Carbon")):
        printer = s.printer(pid)
        slicing = JobOptions(process=process, filament=filament).apply(printer.slicing)
        res = Slicer(s).slice(_cube(tmp_path), printer, tmp_path / f"out-{pid}", slicing)
        gcode = res.gcode_path.read_text()
        assert model in gcode
        assert '; filament_settings_id = "Generic PETG @System"' in gcode and res.print_time
        if pid == "mk4s":
            assert "; print_settings_id = 0.15mm STRUCTURAL @MK4S 0.4" in gcode


@needs_orca
def test_orca_cloud_bundle_preset_slices(tmp_path):
    """A printer preset from a shared Orca Cloud bundle (#7, recorded COSMOS bundle) slices with the real Orca."""
    import json

    import httpx

    from printshare import orca_cloud
    from printshare.config import load_settings
    from printshare.profiles import ProfileLibrary
    from printshare.slicer import Slicer
    conf = tmp_path / "cfg"
    conf.mkdir()
    (conf / "config.yaml").write_text(
        f"work_dir: {tmp_path / 'w'}\ngcode_dir: {tmp_path / 'g'}\norca_binary: {ORCA_ROOT}/AppRun\n"
        f"orca_profiles_dir: {ORCA_ROOT}/resources/profiles\nprinters:\n  - id: dom\n    type: moonraker\n"
        "    url: http://127.0.0.1:7125\n")
    lib = ProfileLibrary.cached(f"{ORCA_ROOT}/resources/profiles")
    bundle = json.loads((Path(__file__).parent / "data" / "orca_cloud_cosmos_bundle.json").read_text())
    http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json=bundle)))
    out = orca_cloud.import_bundle(conf, "https://cloud.orcaslicer.com/b/3fad3c38f25f", lib, http)
    assert len(out["imported"]) == 8 and not out["skipped"]
    afc = next(p for p in out["imported"] if p["name"] == "Elegoo Centauri Carbon 0.4 nozzle - Cosmos AFC")
    from printshare import user_profiles
    user_profiles.assign_machine(conf, "dom", afc["file"], lib)
    s = load_settings(conf / "config.yaml")
    Path(s.work_dir).mkdir(parents=True, exist_ok=True)
    printer = s.printers[0]
    res = Slicer(s).slice(_cube(tmp_path), printer, tmp_path / "out", printer.slicing)
    code = "\n".join(line for line in res.gcode_path.read_text().splitlines() if not line.startswith(";"))
    assert "PRINT_START" in code and "SET_PRINT_STATS_INFO TOTAL_LAYER=" in code and "M729" not in code


@needs_orca
def test_thumbnails_for_the_printer_screen(tmp_path):
    """The Orca CLI writes no thumbnails headless; the slicer adds the sizes/formats the printer preset asks for."""
    import re

    from printshare.slicer import Slicer
    s = _settings(tmp_path)
    cc = PrinterConfig(id="cc", type="elegoo_sdcp", host="127.0.0.1")
    mk4s = PrinterConfig(id="mk4s", type="prusalink", url="http://127.0.0.1", slicing=SlicingConfig(
        machine="Prusa MK4S 0.4 nozzle", process="0.20mm SPEED @MK4S 0.4", filament="Prusa Generic PLA @MK4S"))
    found = {}
    for p in (cc, mk4s):
        g = Slicer(s).slice(_cube(tmp_path), p, tmp_path / p.id, p.slicing).gcode_path.read_text()
        found[p.id] = re.findall(r"^; (thumbnail\w*) begin (\d+x\d+) \d+$", g, re.M)
        assert g.index("; THUMBNAIL_BLOCK_START") < g.index("; EXECUTABLE_BLOCK_START")
    assert found["cc"] == [("thumbnail", "144x144")]
    assert ("thumbnail_QOI", "16x16") in found["mk4s"] and ("thumbnail", "640x480") in found["mk4s"]


def test_renamed_presets_keep_working(tmp_path):
    """OrcaSlicer 2.5 renamed presets and keeps the old names in `renamed_from`: old names resolve to the new preset."""
    import json as _json

    from printshare.profiles import ProfileLibrary
    d = tmp_path / "Prusa" / "filament" / "sub"
    d.mkdir(parents=True)
    (d / "base.json").write_text(_json.dumps({"name": "Generic PLA @base", "nozzle_temperature": ["215"]}))
    (d / "new.json").write_text(_json.dumps({"name": "Generic PLA @Prusa MK4S", "inherits": "Old PLA @base",
                                             "renamed_from": "Prusa Generic PLA @MK4S;Even Older PLA",
                                             "instantiation": "true"}))
    (d / "base2.json").write_text(_json.dumps({"name": "Old PLA @base", "renamed_from": "Generic PLA @base",
                                               "inherits": "Generic PLA @base"}))
    lib = ProfileLibrary(tmp_path)
    assert lib.canonical("filament", "Prusa Generic PLA @MK4S") == "Generic PLA @Prusa MK4S"
    assert lib.canonical("filament", "Even Older PLA") == "Generic PLA @Prusa MK4S"
    assert lib.canonical("filament", "Generic PLA @base") == "Generic PLA @base"   # still exists: never redirected
    assert lib.canonical("filament", "unknown") == "unknown"
    flat = lib.resolve("filament", "Prusa Generic PLA @MK4S")
    assert flat["name"] == "Generic PLA @Prusa MK4S" and flat["nozzle_temperature"] == ["215"]


def test_profile_includes_are_merged(tmp_path):
    """OrcaSlicer 2.5 keeps the Bambu start/end G-code in `include`d templates: parent, then includes in order,
    then the preset's own keys (PresetBundle.cpp). Before, the generic `M109 S205` start code reached every P1S."""
    import json

    from printshare.profiles import ProfileError, ProfileLibrary
    mdir = tmp_path / "BBL" / "machine"
    mdir.mkdir(parents=True)

    def put(**d):
        (mdir / f"{d['name']}.json").write_text(json.dumps({"type": "machine", **d}))
    put(name="fdm_machine_common", instantiation="false", machine_start_gcode="M109 S205", machine_end_gcode="END0",
        layer_change_gcode="L0", printer_model="")
    put(name="P1S template start", instantiation="false", machine_start_gcode="BAMBU START [nozzle_temperature]")
    put(name="P1S template end", instantiation="false", machine_end_gcode="BAMBU END", layer_change_gcode="L1")
    put(name="P1S template override", instantiation="false", layer_change_gcode="L2")
    put(name="P1S 0.4", inherits="fdm_machine_common", instantiation="true", printer_model="Bambu Lab P1S",
        include=["P1S template start", "P1S template end", "P1S template override"])
    put(name="P1S 0.4 own end", inherits="P1S 0.4", instantiation="true", machine_end_gcode="MINE")
    put(name="Loop", inherits="fdm_machine_common", instantiation="true", include="Loop")
    lib = ProfileLibrary(tmp_path)
    m = lib.resolve("machine", "P1S 0.4")
    assert m["machine_start_gcode"] == "BAMBU START [nozzle_temperature]" and m["machine_end_gcode"] == "BAMBU END"
    assert m["layer_change_gcode"] == "L2"                           # later include wins over an earlier one
    assert m["name"] == "P1S 0.4" and m["instantiation"] == "true" and "include" not in m
    child = lib.resolve("machine", "P1S 0.4 own end")              # a child's own key beats its parent's includes
    assert child["machine_end_gcode"] == "MINE" and child["machine_start_gcode"].startswith("BAMBU START")
    with pytest.raises(ProfileError, match="loop"):
        lib.resolve("machine", "Loop")


@needs_orca
def test_bambu_p1s_slices_with_its_own_start_gcode(tmp_path):
    """P1S + PETG with the real Orca: Bambu's start code (with the material's temperatures), never fdm_machine_common's
    generic one that heated the nozzle to a fixed 205 °C and printed PETG as spaghetti (seen live 2026-11-28)."""
    import re

    from printshare.config import JobOptions
    from printshare.slicer import Slicer
    s = _settings(tmp_path)
    s.printers = [PrinterConfig(id="p1s", type="bambu_lan", host="127.0.0.1", password="12345678",
                                slicing=SlicingConfig(machine="Bambu Lab P1S 0.4 nozzle"))]
    printer = s.printer("p1s")
    slicing = JobOptions(filament="Generic PETG @System").apply(printer.slicing)
    res = Slicer(s).slice(_cube(tmp_path), printer, tmp_path / "out", slicing)
    gcode = res.gcode_path.read_text()
    body = gcode.split("; CONFIG_BLOCK_END")[-1]                   # Orca 2.5 puts the settings block first
    assert ";===== machine: P1S" in body and "Draw the first line" not in body
    assert "M109 S205" not in body
    temps = {int(t) for t in re.findall(r"^M10[49] S(\d+)", body, re.M)}
    assert max(temps) >= 230, temps                                  # PETG temperature reaches the nozzle


def test_project_fix_reads_orca_range_errors_and_clamps(tmp_path):
    """Bambu Studio projects can carry values OrcaSlicer 2.4.2's CLI refuses (seen live: raft_first_layer_expansion -1)."""
    import json
    import zipfile

    from printshare import project_fix
    log = ('warning: x.3mf: value "enabled" for ensure_vertical_shell_thickness is not valid, using "ensure_all"\n'
           "Param values in 3mf/config error: \n"
           "raft_first_layer_expansion: -1 not in range [0, 3.40282e+38]\n"
           "top_shell_layers: 2000 not in range [0, 1000]\n")
    fixes = project_fix.out_of_range(log)
    assert fixes == {"raft_first_layer_expansion": (0.0, 3.40282e38), "top_shell_layers": (0.0, 1000.0)}
    assert project_fix.out_of_range("something else: -1 not in range [0, 1]") == {}

    src, dst = tmp_path / "p.3mf", tmp_path / "fixed" / "p.3mf"
    with zipfile.ZipFile(src, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("3D/3dmodel.model", "<model/>")
        z.writestr("Metadata/project_settings.config", json.dumps(
            {"raft_first_layer_expansion": "-1", "top_shell_layers": ["2000"], "wall_loops": "3"}))
        z.writestr("Metadata/model_settings.config",
                   '<config><object id="1"><metadata key="raft_first_layer_expansion" value="-1"/></object></config>')
    assert project_fix.clamp_project(src, dst, fixes) == ["raft_first_layer_expansion", "top_shell_layers"]
    with zipfile.ZipFile(dst) as z:
        cfg = json.loads(z.read("Metadata/project_settings.config"))
        assert (cfg["raft_first_layer_expansion"], cfg["top_shell_layers"], cfg["wall_loops"]) == ("0", ["1000"], "3")
        assert 'value="0"' in z.read("Metadata/model_settings.config").decode()
        assert z.read("3D/3dmodel.model") == b"<model/>"
    assert project_fix.clamp_project(dst, tmp_path / "again.3mf", fixes) == []   # nothing left to fix
    assert not (tmp_path / "again.3mf").exists()


@needs_orca
def test_slice_project_with_out_of_range_value(tmp_path):
    """Real OrcaSlicer: a project with raft_first_layer_expansion -1 (as from Bambu Studio) fails with
    'Param values in 3mf/config error'; the slicer clamps the value and slices again."""
    import json
    import zipfile

    from printshare.slicer import Slicer
    good = _two_colour_3mf(tmp_path)
    bad = tmp_path / "bambu_project.3mf"
    with zipfile.ZipFile(good) as zin, zipfile.ZipFile(bad, "w", zipfile.ZIP_DEFLATED) as zout:
        for info in zin.infolist():
            data = zin.read(info.filename)
            if info.filename.lstrip("/") == "Metadata/project_settings.config":
                cfg = json.loads(data)
                cfg["raft_first_layer_expansion"] = "-1"
                data = json.dumps(cfg).encode()
            zout.writestr(info, data)
    s = _settings(tmp_path / "s")
    printer = PrinterConfig(id="cc", type="elegoo_sdcp", host="127.0.0.1")
    res = Slicer(s).slice(bad, printer, tmp_path / "out")
    assert res.gcode_path.is_file(), res.log[-3000:]
    assert "raft_first_layer_expansion" in " ".join(res.warnings), res.log[-3000:]
