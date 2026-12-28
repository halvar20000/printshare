"""Why a print paused (0.55.0): COSMOS sensors, console history, AFC errors, notifications and the job's history."""
from __future__ import annotations

import asyncio
import time

import pytest

from printshare import jobtrack, pause_reason
from printshare.config import PrinterConfig
from printshare.printers import get_adapter, moonraker
from printshare.push import notify, relay
from tests.fakes import FakeMoonraker

TANGLE, COVER = "gcode_button toolhead_tangle_detection", "gcode_button toolhead_front_cover_detection"


@pytest.fixture(autouse=True)
def forget():
    moonraker._PAUSE.clear()
    moonraker._LAST_PRINTING.clear()


def say(message: str, ago: float = 0, typ: str = "response") -> dict:
    return {"message": message, "time": time.time() - ago, "type": typ}


def watch(*steps, afc: bool = True) -> list:
    """Status after each step; a step changes the fake printer. A new adapter each time, like the server does."""
    async def go():
        fake = FakeMoonraker(afc=afc)
        fake.extra = {TANGLE: {"state": "RELEASED"}, COVER: {"state": "RELEASED"}}
        await fake.start()
        try:
            out = []
            for step in steps:
                step(fake)
                st = await get_adapter(PrinterConfig(id="d", type="moonraker", url="http://127.0.0.1:7125")).status()
                out.append(st["pause_reason"])
            return out
        finally:
            await fake.stop()
    return asyncio.run(go())


def printing(f):
    f.state = "printing"


def paused(console=(), afc_error=None, **buttons):
    def step(f):
        f.state = "paused"
        f.console = list(console)
        for obj, state in ((TANGLE, buttons.get("tangle")), (COVER, buttons.get("cover"))):
            f.extra[obj] = {"state": "PRESSED" if state else "RELEASED"}
        f.afc_error = afc_error
    return step


def test_sensor_still_triggered_names_the_slot_in_the_toolhead():
    r = watch(printing, paused(tangle=True))
    assert r[0] is None and r[1]["code"] == "tangle" and r[1]["lane"] == "lane1" and r[1]["material"]
    assert watch(printing, paused(cover=True))[1] == {"code": "cover", "text": None, "lane": None, "material": None}


def test_sensor_free_again_the_console_still_knows():
    r = watch(printing, paused([say("echo: Filament tangle detected!"), say("echo: Filament tangle has been resolved")]))
    assert r[1]["code"] == "tangle" and r[1]["text"] == "Filament tangle detected!"


def test_paused_by_hand_has_no_reason_even_if_the_filament_is_pulled_later():
    old = say("echo: Filament tangle detected!", ago=3600)
    r = watch(printing, paused([old]), paused([old, say("echo: Filament tangle detected!")], tangle=True))
    assert r == [None, None, None]


def test_reason_is_kept_until_the_print_goes_on():
    r = watch(printing, paused(tangle=True), paused(), printing, paused())
    assert [x and x["code"] for x in r] == [None, "tangle", "tangle", None, None]


def test_server_started_during_the_pause_only_trusts_the_sensors():
    assert watch(paused([say("echo: Filament tangle detected!")])) == [None]


def test_afc_errors():
    r = watch(printing, paused([say("!! Runout triggered for lane lane2 and runout lane is not setup to switch")]))
    assert r[1]["code"] == "runout" and r[1]["lane"] == "lane2"
    err = {"error_state": True, "message": {"message": "lane3 filament did not trigger hub sensor", "type": "error"}}
    assert pause_reason.from_afc(err) == {"code": "error", "text": "lane3 filament did not trigger hub sensor"}
    assert pause_reason.from_afc({**err, "error_state": False}) is None, "an old message in AFC's queue"
    # a command that merely contains the words is no message of the printer
    assert pause_reason.from_console([say("filament tangle detected", typ="command")], 0) is None


def test_printer_without_these_sensors():
    async def go():
        fake = FakeMoonraker()
        fake.state = "paused"
        await fake.start()
        try:
            return await get_adapter(PrinterConfig(id="d", type="moonraker", url="http://127.0.0.1:7125")).status()
        finally:
            await fake.stop()
    assert asyncio.run(go())["pause_reason"] is None


def test_job_remembers_its_pauses():
    reason = {"code": "tangle", "text": None, "lane": "CANVAS_2", "material": "PLA"}
    job = {"state": "started", "printer_file": "a.gcode", "started_at": 0}
    st = {"file": "a.gcode", "progress": 10, "layer": 84}
    jobtrack.track(job, st, "active", 100)
    assert "pauses" not in job
    assert jobtrack.track(job, st, "paused", 130)
    assert job["pauses"] == [{"at": 130, "until": None, "layer": 84, "code": None, "text": None, "lane": None,
                              "material": None}]
    jobtrack.track(job, {**st, "pause_reason": reason}, "paused", 160)      # known one look later
    assert not jobtrack.track(job, {**st, "pause_reason": reason}, "paused", 190)
    jobtrack.track(job, st, "active", 220)
    jobtrack.track(job, {**st, "pause_reason": reason}, "paused", 300)
    jobtrack.track(job, {"file": "a.gcode"}, "stopped", 330)
    assert job["state"] == "cancelled"
    assert [(p["at"], p["until"], p["code"], p["lane"]) for p in job["pauses"]] == \
        [(130, 220, "tangle", "CANVAS_2"), (300, 330, "tangle", "CANVAS_2")]


def test_notification_texts():
    r = {"code": "tangle", "text": None, "lane": "CANVAS_2", "material": "PLA"}
    assert notify.pause_text(r, "de", 84, printer="Centauri", file="Benchy") == (
        "Filament verheddert",
        "Centauri hat Benchy bei Schicht 84 angehalten. Prüfe Slot 2 (PLA) und setze den Druck dann fort.")
    assert notify.pause_text({**r, "lane": None}, "en", None, printer="C", file="B")[1] == \
        "C paused B. Check the spool, then resume the print."
    assert notify.pause_text({**r, "code": "runout"}, "de", None, printer="C", file="B")[1] == \
        "C hat B angehalten. Lege Filament nach (Slot 2, PLA) und setze den Druck dann fort."
    assert notify.pause_text({"code": "error", "text": "hub not clear"}, "de", None, printer="C", file="B")[1] == \
        "C hat B angehalten: hub not clear"
    assert notify.pause_text({"code": "something-new"}, "de") is None


def test_live_activity_carries_the_code():
    st = notify.activity_state({"state": "started"}, {"progress": 5, "pause_reason": {"code": "tangle"}}, "paused")
    assert st == {"s": "paused", "p": 5, "r": "tangle"} and relay.activity_state(st) == st
    assert "r" not in relay.activity_state({**st, "r": "free text from somewhere"})
    assert "r" not in notify.activity_state({"state": "started"}, {"progress": 5}, "paused")
