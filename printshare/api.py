"""HTTP API + the PocketPrint3D web app (PWA) on port 8484.

App flow (all /api endpoints need `Authorization: Bearer <api_token>` or `?token=`):
  GET  /api/info            server name/version (the app uses it to test the connection)
  GET  /api/server          public: {"cloud": bool, "login": "token"|"email"} (no login needed)
Cloud mode only (settings.cloud, docs/CLOUD.md) - accounts instead of one token:
  POST /api/auth/code {"email", "lang"} -> login code by e-mail;  POST /api/auth/login {"email", "code", "device"}
  GET /api/auth/me · POST /api/auth/logout · DELETE /api/auth/account?confirm=true · GET /api/admin/stats (operator)
  POST /api/printers · PATCH|DELETE /api/printers/{id}   the account's printers (no addresses)
  GET  /api/machines   OrcaSlicer printer models [{"name", "vendor"}] (model choice for Prusa/OctoPrint printers)
  /spoolman/api/v1/info|spool|spool/{id}|spool/{id}/use   the account's spools in Spoolman's shapes (0.17.0)
  POST /api/profiles/orca-cloud {"link"}   import a bundle shared on cloud.orcaslicer.com (#7, 0.18.0)
  GET|PUT|DELETE /api/orca-cloud, POST /api/orca-cloud/connect|sync   sync own presets from an Orca Cloud account (0.42.0)
  PUT /api/orca-cloud/schedule {interval_h, on_prepare}   how often it syncs (0.45.0)
  GET  /api/filament-db/brands · /api/filament-db/filaments?brand=&diameter=   SpoolmanDB presets for spools (0.19.0)
  GET|PUT|DELETE /api/manyfold/config · GET /api/manyfold/image/{model}/{file}   own Manyfold library (0.21.0, not in the cloud)
  GET|PUT|DELETE /api/failure-detection/config · /api/printers/{id}/watch/frame|mute   AI failure detection (0.23.0, own servers)
  POST /api/bridge/pair/start|poll · POST /api/bridges/pair · GET|PATCH|DELETE /api/bridges · WS /api/bridge/ws   bridges (0.24.0, cloud)
  GET  /api/pairing?url=&remote=   pairing link + QR code (SVG) for the app, shown in the web UI (#10)
  GET  /api/printers
  GET  /api/printers/{id}/options[?process=...]   presets and defaults for the pickers
  POST /api/uploads?name=part.stl   raw file body -> {"link": "upload:<id>", ...}
  GET  /api/files?link=...  (link: http(s) URL or "upload:<id>")
  GET|DELETE /api/inbox · DELETE /api/inbox/{id}   new model files in the watched folder (0.49.0, own servers)
  GET  /api/inspect?link=...&file=...   colours/filaments of a model (downloads it, cached for a day)
  GET  /api/model-file?link=...&file=... the model file itself, for the 3D view in the app (same cache)
  GET  /api/sources         model sources for search (Thingiverse only with a token)
  GET  /api/profiles        uploaded OrcaSlicer presets;  POST /api/profiles?filename=x.json (raw body)
  DELETE /api/profiles/{file}
  GET|PUT /api/printers/{id}/profile   {"machine_file": "<uploaded file>" | null}
  GET  /api/search?q=...&source=printables|thingiverse&page=1&sort=relevant|popular|makes
  GET  /api/models/{source}/{id}   details: images, description, license, author's settings, files
  POST /api/jobs            {"link", "printer", "file", "options": {...}}  -> download + slice only
  GET  /api/jobs            recent jobs, newest first
  GET  /api/jobs/{id}
  POST /api/jobs/{id}/send  {"start": true, "confirm": true}  -> upload (and start) after review
  DELETE /api/jobs/{id}
  GET  /api/printers/{id}/status   (+ "kind": idle|active|paused|done|stopped|error|unknown)
  GET  /api/printers/{id}/lanes    slots live, or the last ones seen while the printer is off (0.50.0)
  GET  /api/printers/{id}/power     smart plug state {available, state}; POST {"on": bool} (issue #9)
  GET/PUT/DELETE /api/printers/{id}/power/config   Home Assistant URL / token (never returned) / entity
  POST /api/printers/{id}/power/test | /power/entities   check the settings, list switchable entities
  GET  /api/printers/{id}/controls   heaters/fans/lights/speed the printer has (issue #5)
  POST /api/printers/{id}/adjust     {"kind": "heater"|"fan"|"light"|"speed", "id", "value", "confirm"}
  GET  /api/printers/{id}/temperatures   history {heater: [[seconds before now, actual, target], …]}
  GET  /api/printers/{id}/camera   {"available", "stream", …};  …/camera/snapshot?w=640 (JPEG);  …/camera/stream (MJPEG)
  POST /api/printers/{id}/control  {"action": "pause"|"resume"|"cancel", "confirm": true}
  GET  /api/push, POST/PUT/DELETE /api/push/devices[/{id}], POST /api/jobs/{id}/live-activity   push (0.51.0, docs/PUSH.md)
  POST /api/jobs/{id}/decision     {"action": "start"|"abort", "confirm"} for a job waiting in needs_decision (0.51.0)
  POST /push/register | /push/send | /push/unregister    the push relay (cloud only)
One-shot (CLI / iOS Shortcut):
  POST /api/print   {"link": "...", "printer": "cc-thomas", "file": 1, "start": true}
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import dataclasses
import hashlib
import hmac
import html as htmllib
import ipaddress
import json
import logging
import os
import re
import secrets
import shutil
import socket
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.exception_handlers import http_exception_handler
from starlette.exceptions import HTTPException as StarletteHTTPException
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .cloud import accounts
from .cloud.spools import Spools
from .cloud.bridges import Bridges
from .cloud.bookings import Bookings
from .cloud.upload_keys import IMPORT_ID, UploadKeys
from . import gcode_info
from . import filament as filament_mod
from . import spooltags as spooltags_mod
from . import spool_source
from .jobstore import JobStore, job_dir
from . import jobtrack
from .timelapse import FILE_NAME as TIMELAPSE_FILE, TimelapseRecorder
from .cloud.hub import BridgeError, BridgeHub
from .bridge.client import BridgeClient, default_name as bridge_default_name
from .bridge.dispatch import dispatch as bridge_dispatch
from . import orca_cloud
from . import orca_sync
from . import motion as motion_mod
from . import filament_db
from . import manyfold as mf
from . import failure_watch as fw
from . import inbox as inbox_mod
from .push import apns as push_apns, notify as push_notify, relay as push_relay
from .cloud.mail import BrevoMailer, LogMailer, Mailer, MailError
from .config import BRIM_TYPES, INFILL_PATTERNS, SUPPORT_TYPES, JobOptions, PrinterConfig, Settings, load_settings, printer_from_config
from . import camera as cam
from . import gcode_preview
from .fetch import SLICEABLE, FetchError, Fetcher
from .pipeline import JobResult, fetch_model, inspect_model, prepare_job, run_job, send_job
from .printers import CONTROL_ACTIONS, LEVELING_TYPES, NEEDS_MACHINE, PRINTER_TYPES, get_adapter
from . import lanes as lane_map
from . import power as plug
from . import wake as wake_mod
from . import user_profiles
from .profiles import ProfileError, ProfileLibrary, load_user_preset
from .search import Search

WEB = Path(__file__).parent / "web"
PLATES = ["Textured PEI Plate", "High Temp Plate", "Cool Plate", "Engineering Plate", "Supertack Plate"]
MAX_JOBS = 50                 # per account (cloud) / per server (home)
JOB_MAX_AGE_DAYS = 14         # older jobs and their G-code are deleted (BE-05)
JOB_SYNC_S = 2
MAX_UPLOAD = 300 * 1024 * 1024
UPLOAD_PREFIX = "upload:"

settings = load_settings()
@contextlib.asynccontextmanager
async def _lifespan(_app):
    global _MAIN_LOOP
    _MAIN_LOOP = asyncio.get_running_loop()      # push notifications from endpoints in the thread pool
    if not settings.cloud:
        WATCHER.start()            # AI failure detection (0.23.0); idles until it is set up
        BRIDGE_CLIENT.start()      # bridge mode (0.25.0); idles until it is switched on
        TIMELAPSE.start_loop()     # time-lapse recordings (0.32.0)
        _spawn(_jobs_track_loop()) # started jobs → finished / cancelled (0.33.0)
        _spawn(_inbox_loop())      # inbox folder: new model files from a CAD program (0.49.0)
    else:
        _spawn(_bookings_loop())   # spool bookings of bridge printers (0.29.0), checked by the cloud itself
    _spawn(_jobs_loop())           # jobs survive restarts (0.30.0)
    _spawn(_orca_sync_loop())      # own presets from Orca Cloud accounts (0.42.0)
    yield
    await BRIDGE_CLIENT.stop()
    await asyncio.to_thread(JOB_STORE.sync, JOBS)


app = FastAPI(title="PocketPrint3D", version="0.53.0", lifespan=_lifespan)
BRIDGE_CLIENT = BridgeClient(lambda: settings, bridge_dispatch, app.version)
app.add_middleware(GZipMiddleware, minimum_size=2000)  # layer previews are large but compress well
app.mount("/static", StaticFiles(directory=WEB), name="static")
JOBS: dict[str, dict[str, Any]] = {}
# jobs survive restarts (every cloud update restarts the server): mirrored into SQLite next to the account database
# (cloud) or in the work folder (home server)
JOB_STORE = JobStore(Path(settings.cloud_db).parent / "jobs.db" if settings.cloud else Path(settings.work_dir) / "jobs.db",
                     keep_per_owner=MAX_JOBS, max_age_days=JOB_MAX_AGE_DAYS)
JOBS.update(JOB_STORE.load())
# temperature history for printers that don't keep one (Centauri): filled from status queries
TEMP_LOG: dict[str, deque] = {}
TEMP_LOG_SECONDS = 30 * 60
_SEARCH: Search | None = None
_TASKS: set[asyncio.Task] = set()  # keep references so tasks are not garbage-collected


@dataclass
class Account:
    """Who is asking. Single household: "local" with the server's own configuration. Cloud mode: one user with
    their own printers, profiles, uploads, downloads and G-code (a per-user copy of the settings)."""
    id: str
    settings: Settings
    user: accounts.User | None = None
    token: str | None = None

    @property
    def cloud(self) -> bool:
        return self.user is not None


ACCOUNTS: accounts.Accounts | None = None
MAILER: Mailer | None = None
SPOOLS: Spools | None = None
BRIDGES: Bridges | None = None
BOOKINGS: Bookings | None = None
UPLOAD_KEYS: UploadKeys | None = None
HUB = BridgeHub()


def _cloud_setup() -> None:
    global ACCOUNTS, MAILER, SPOOLS, BRIDGES, BOOKINGS, UPLOAD_KEYS
    if not settings.cloud:
        ACCOUNTS = MAILER = SPOOLS = BRIDGES = BOOKINGS = UPLOAD_KEYS = None
        return
    ACCOUNTS = accounts.Accounts(settings.cloud_db)
    SPOOLS = Spools(ACCOUNTS)
    BRIDGES = Bridges(ACCOUNTS)
    BOOKINGS = Bookings(ACCOUNTS, SPOOLS)
    UPLOAD_KEYS = UploadKeys(ACCOUNTS)
    HUB.on_seen = BRIDGES.seen
    HUB.on_printers = lambda *a: _sync_bridge_printers(*a)       # defined further down
    HUB.listeners[:] = [lambda *a: _bridge_event(*a)]
    MAILER = BrevoMailer(settings.brevo_api_key) if settings.mail == "brevo" else LogMailer()


def _user_account(user: accounts.User, token: str) -> Account:
    base = settings
    cfg_dir = Path(base.config_dir or "/config") / "users" / user.id
    work, gcode = Path(base.work_dir) / "users" / user.id, Path(base.gcode_dir) / "users" / user.id
    for d in (cfg_dir, work, gcode):
        d.mkdir(parents=True, exist_ok=True)
    printers = []
    for p in ACCOUNTS.printers(user.id):
        try:
            printers.append(printer_from_config(p, cfg_dir, base.orca_profiles_dir))
        except (TypeError, ValueError):      # a stored printer that no longer loads: leave it out, don't lock the user out
            continue
    view = dataclasses.replace(base, printers=printers, config_dir=str(cfg_dir), work_dir=str(work),
                               gcode_dir=str(gcode), api_token="")
    return Account(user.id, view, user, token)


_cloud_setup()


SESSION_COOKIE = "pp3d_session"
SESSION_COOKIE_DAYS = 180
CSRF_HEADER = ("x-requested-with", "pocketprint3d")


def _token(request: Request) -> str:
    header = request.headers.get("authorization", "")
    return header.removeprefix("Bearer ").strip() or request.query_params.get("token", "")


def _home_session() -> str:
    """Home server, web app: the cookie holds a value derived from the access token (not the token itself). A new
    token in config.yaml ends every browser session."""
    return hmac.new(settings.api_token.encode(), b"pp3d-web-session", hashlib.sha256).hexdigest()


def auth(request: Request) -> Account:
    token = _token(request)
    from_cookie = False
    if not token:
        # the web app (docs/WEB.md): session in an HttpOnly cookie that page scripts can't read. SameSite=Strict keeps
        # other sites from using it; changes additionally need a header that a plain form or link can't send.
        token = request.cookies.get(SESSION_COOKIE, "")
        from_cookie = bool(token)
        if from_cookie and request.method not in ("GET", "HEAD", "OPTIONS") \
                and request.headers.get(CSRF_HEADER[0]) != CSRF_HEADER[1]:
            raise HTTPException(403, "request not allowed from this page")
    if settings.cloud:
        user = ACCOUNTS.user_for_token(token) if token else None
        if user is not None:
            return _user_account(user, token)
        if settings.api_token and token and secrets.compare_digest(token, settings.api_token):
            return Account("admin", dataclasses.replace(settings, printers=[]))   # operator: stats only
        raise HTTPException(401, "please log in")
    if settings.api_token:
        expected = _home_session() if from_cookie else settings.api_token
        if not secrets.compare_digest(token, expected):
            raise HTTPException(401, "invalid token")
    return Account("local", settings)       # no token configured: only acceptable on a trusted LAN


def _local_only(acct: Account) -> None:
    """In the cloud the printer is on the user's home network: the app talks to it, not the server."""
    if acct.cloud or acct.id == "admin":
        raise HTTPException(409, "the printer is reached through the app on your home network")


def _via_bridge(acct: "Account", printer_id: str) -> tuple[str, str] | None:
    """Cloud: (bridge id, printer id on the bridge) when the printer sits behind one of the account's bridges."""
    if not acct.cloud:
        return None
    p = _printer(acct, printer_id)
    return (p.bridge, p.remote or p.id) if p.bridge else None


async def _forward(acct: "Account", printer_id: str, method: str, **params: Any) -> Any:
    bridge_id, remote = _via_bridge(acct, printer_id)
    return await bridge_call(acct, bridge_id, method, {"printer": remote, **params})


def _printer(acct: "Account", printer_id: str | None) -> PrinterConfig:
    try:
        return acct.settings.printer(printer_id)
    except KeyError as e:
        raise HTTPException(404, str(e).strip("'\""))


def _library() -> ProfileLibrary:
    return ProfileLibrary.cached(settings.orca_profiles_dir)


def _spawn(coro) -> None:
    task = asyncio.create_task(coro)
    _TASKS.add(task)
    task.add_done_callback(_TASKS.discard)


def _new_job(kind: str, state: str, request: dict[str, Any], owner: str = "local") -> dict[str, Any]:
    # at most MAX_JOBS per account and none older than JOB_MAX_AGE_DAYS - with their G-code (BE-05)
    JOB_STORE.prune(JOBS)
    job = {"id": uuid.uuid4().hex[:10], "kind": kind, "state": state, "log": [], "result": None,
           "error": None, "created": time.time(), "request": request, "owner": owner}
    JOBS[job["id"]] = job
    return job


@app.get("/api/info")
def info(acct: Account = Depends(auth)) -> dict[str, Any]:
    return {"name": "PrintShare", "version": app.version, "printers": len(acct.settings.printers),
            "cloud": settings.cloud}


@app.get("/api/server")
def server_info() -> dict[str, Any]:
    """Public (no login): what kind of server this is, so an app knows whether to ask for a token or an e-mail."""
    return {"name": "PrintShare", "version": app.version, "cloud": settings.cloud,
            "login": "email" if settings.cloud else "token"}


# ---------- cloud mode: accounts (docs/CLOUD.md) ----------
def _cloud_only() -> accounts.Accounts:
    if not settings.cloud or ACCOUNTS is None:
        raise HTTPException(404, "this server has no accounts - it uses an access token")
    return ACCOUNTS


def _client_ip(request: Request) -> str | None:
    """Behind Caddy the client address comes in X-Forwarded-For (only trusted from a private proxy address)."""
    peer = request.client.host if request.client else None
    fwd = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    if fwd and peer and re.match(r"^(10\.|172\.(1[6-9]|2\d|3[01])\.|192\.168\.|127\.|::1|fd)", peer):
        return fwd
    return peer


class CodeRequest(BaseModel):
    email: str
    lang: str = "en"


class LoginRequest(BaseModel):
    email: str
    code: str
    device: str | None = None       # e.g. "Pixel 8" - shown later in a list of logged-in devices
    cookie: bool = False            # web app: keep the session in an HttpOnly cookie instead of returning it


def _https(request: Request | None) -> bool:
    if request is None:
        return True
    proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip()
    return (proto or request.url.scheme) == "https"


def _set_session_cookie(response: Response, token: str, request: Request | None = None) -> None:
    # home servers are often plain http on the LAN: a Secure cookie would never be stored there
    response.set_cookie(SESSION_COOKIE, token, max_age=SESSION_COOKIE_DAYS * 86400, path="/", secure=_https(request),
                        httponly=True, samesite="strict")


def _clear_session_cookie(response: Response, request: Request | None = None) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/", secure=_https(request), httponly=True, samesite="strict")


class TokenLogin(BaseModel):
    token: str


_TOKEN_FAILS: deque[float] = deque(maxlen=50)


@app.post("/api/auth/token")
async def auth_token(req: TokenLogin, request: Request, response: Response) -> dict[str, Any]:
    """Home server, web app: the access token once -> a browser session in an HttpOnly cookie (docs/WEB.md)."""
    if settings.cloud:
        raise HTTPException(404, "this server uses e-mail login")
    if settings.api_token:
        if not secrets.compare_digest(req.token.strip(), settings.api_token):
            now = time.time()
            _TOKEN_FAILS.append(now)
            await asyncio.sleep(1 if sum(1 for t in _TOKEN_FAILS if now - t < 60) < 10 else 5)
            raise HTTPException(401, "invalid token")
        _set_session_cookie(response, _home_session(), request)
    return {"ok": True, "name": "PrintShare", "version": app.version}


@app.post("/api/auth/code")
async def auth_code(req: CodeRequest, request: Request) -> dict[str, Any]:
    """Step 1: send a 6-digit login code by e-mail (creates the account on the first login)."""
    db = _cloud_only()
    try:
        email = accounts.normalize_email(req.email)
        code = await asyncio.to_thread(db.request_code, email, _client_ip(request))
    except accounts.AccountError as e:
        raise HTTPException(e.status, str(e))
    try:
        await asyncio.to_thread(MAILER.send_code, email, code, "de" if req.lang.lower().startswith("de") else "en")
    except MailError as e:
        raise HTTPException(502, str(e))
    return {"sent": True, "email": email}


@app.post("/api/auth/login")
async def auth_login(req: LoginRequest, response: Response) -> dict[str, Any]:
    """Step 2: the code from the e-mail -> a session token for this device (send it as `Authorization: Bearer`).
    With `cookie: true` (web app) the session goes into an HttpOnly cookie and `token` is null."""
    db = _cloud_only()
    try:
        user, token = await asyncio.to_thread(db.verify_code, req.email, req.code, req.device)
    except accounts.AccountError as e:
        raise HTTPException(e.status, str(e))
    if req.cookie:
        _set_session_cookie(response, token)
        return {"token": None, "user": {"id": user.id, "email": user.email}}
    return {"token": token, "user": {"id": user.id, "email": user.email}}


@app.get("/api/auth/me")
def auth_me(acct: Account = Depends(auth)) -> dict[str, Any]:
    if not acct.cloud:
        raise HTTPException(404, "not logged in with an account")
    return {"id": acct.user.id, "email": acct.user.email, "printers": len(acct.settings.printers),
            "limits": {"slices_per_day": settings.limit_slices_per_day,
                       "slices_today": ACCOUNTS.usage_today(acct.id), "upload_mb": settings.limit_upload_mb}}


@app.post("/api/auth/logout")
def auth_logout(request: Request, response: Response, acct: Account = Depends(auth)) -> dict[str, Any]:
    if acct.cloud:
        ACCOUNTS.logout(acct.token)
    _clear_session_cookie(response, request)
    return {"ok": True}


@app.delete("/api/auth/account")
async def auth_delete_account(response: Response, confirm: bool = False, acct: Account = Depends(auth)) -> dict[str, Any]:
    """Delete the account and everything of it: printers, profiles, uploads, G-code, jobs (Apple/Google require
    this in the app). Needs ?confirm=true."""
    if not acct.cloud:
        raise HTTPException(404, "not logged in with an account")
    if not confirm:
        raise HTTPException(400, "deleting the account needs confirm=true")
    for jid in [j["id"] for j in JOBS.values() if j.get("owner") == acct.id]:
        JOBS.pop(jid, None)
    for d in (acct.settings.config_dir, acct.settings.work_dir, acct.settings.gcode_dir):
        shutil.rmtree(d, ignore_errors=True)
    bridge_ids = [b["id"] for b in BRIDGES.list(acct.id)]
    ACCOUNTS.delete_user(acct.id)
    _tags().forget_owner(acct.id)
    _notifier().remove_owner(acct.id)
    for bid in bridge_ids:
        await HUB.disconnect(bid, "the account was deleted")
    response.delete_cookie(SESSION_COOKIE, path="/", secure=True, httponly=True, samesite="strict")
    return {"deleted": True}


@app.get("/api/admin/stats")
def admin_stats(acct: Account = Depends(auth)) -> dict[str, Any]:
    if acct.id != "admin":
        raise HTTPException(403, "operator only")
    return {**ACCOUNTS.stats(), "spools": SPOOLS.count(), "bridges": BRIDGES.count(), "bridges_online": HUB.count(),
            "jobs": len(JOBS),
            "slicing_now": sum(1 for j in JOBS.values() if j["state"] == "slicing")}


# ---------- bridge mode: this server as a bridge for PocketPrint3D Cloud (docs/BRIDGE.md, 0.25.0) ----------
class BridgeSwitch(BaseModel):
    enabled: bool


def _bridge_home(acct: Account) -> None:
    if settings.cloud or acct.cloud or acct.id == "admin":
        raise HTTPException(404, "bridge mode is for home servers")


@app.get("/api/bridge")
def bridge_state(acct: Account = Depends(auth)) -> dict[str, Any]:
    """Bridge mode of this home server: on/off, pairing code to enter in the app, connection, paired account."""
    _bridge_home(acct)
    return BRIDGE_CLIENT.public()


@app.post("/api/bridge")
def bridge_switch(req: BridgeSwitch, acct: Account = Depends(auth)) -> dict[str, Any]:
    _bridge_home(acct)
    BRIDGE_CLIENT.set_enabled(req.enabled)
    return BRIDGE_CLIENT.public()


@app.post("/api/bridge/reset")
def bridge_reset(acct: Account = Depends(auth)) -> dict[str, Any]:
    """Forget the pairing (e.g. to connect another account): a new code is shown."""
    _bridge_home(acct)
    BRIDGE_CLIENT.forget()
    return BRIDGE_CLIENT.public()


# ---------- ready-made bridge (Raspberry Pi image, bridge container): found and paired from the app on the Wi-Fi ----------
def _mask_email(email: str | None) -> str | None:
    """"thomas@example.org" → "t***@example.org": enough to recognise one's own account, not to read someone else's."""
    if not email or "@" not in email:
        return None
    user, domain = email.split("@", 1)
    return f"{user[:1]}***@{domain}"


def _local_pairing(request: Request) -> bool:
    """The pairing code is handed out without a token only by a bridge-only install, only to the home network, and only
    when the page was opened by the bridge's own address - an IP address, localhost, <name>.local or its host name. That
    keeps out other websites (DNS rebinding: evil.example pointing at the bridge) and anyone behind a reverse proxy."""
    if settings.cloud or not settings.bridge_only:
        return False
    if any(h in request.headers for h in ("x-forwarded-for", "forwarded", "x-real-ip")):
        return False
    try:
        peer = ipaddress.ip_address(request.client.host if request.client else "")
    except ValueError:
        return False
    if not (peer.is_private or peer.is_loopback or peer.is_link_local):
        return False
    host = urlsplit("//" + request.headers.get("host", "")).hostname or ""
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        pass
    host = host.lower().rstrip(".")
    own = socket.gethostname().lower()
    return host in ("localhost", own) or host.endswith(".local")


def _pairable() -> bool:
    st = BRIDGE_CLIENT.public()
    return bool(st["enabled"] and st["state"] == "pairing" and st["code"] and not st["paired"])


@app.get("/api/bridge/hello")
def bridge_hello() -> dict[str, Any]:
    """No token: lets the app recognise a PocketPrint3D bridge on the Wi-Fi (and whether it still needs an account)."""
    if settings.cloud:
        raise HTTPException(404, "not a bridge")
    st = BRIDGE_CLIENT.public()
    return {"pocketprint3d": "bridge" if st["enabled"] else "server", "version": app.version,
            "name": bridge_default_name(), "bridge_id": st["bridge_id"], "state": st["state"],
            "paired": st["paired"], "account": _mask_email(st["account"]), "bridge_only": settings.bridge_only,
            "pairable": settings.bridge_only and _pairable()}


@app.get("/api/bridge/local-code")
def bridge_local_code(request: Request) -> dict[str, Any]:
    """The pairing code for the app on the same Wi-Fi ("Connect" on a found bridge) - see _local_pairing."""
    if not _local_pairing(request):
        raise HTTPException(403, "only from the home network, on a PocketPrint3D bridge")
    if not _pairable():
        raise HTTPException(409, "the bridge is not waiting for an account")
    st = BRIDGE_CLIENT.public()
    return {"code": st["code"], "expires_in": st["code_expires_in"], "name": bridge_default_name()}


_BRIDGE_TEXT = {
    "de": {"title": "PocketPrint3D-Brücke", "connected": "Verbunden mit dem Konto {account}. Alles fertig.",
           "pair": "Öffne die PocketPrint3D-App im selben WLAN: Einstellungen → Erweitert → Unterwegs drucken. "
                   "Die Brücke erscheint unter „Im WLAN gefunden“ - tippe auf „Verbinden“. Oder gib diesen Code ein:",
           "valid": "Gültig für {min} Minuten - danach erscheint hier ein neuer.",
           "wait": "Die Brücke startet ({state}) … diese Seite lädt sich selbst neu.",
           "remote": "Den Kopplungscode zeigt diese Seite nur im Heimnetz, wenn sie über die Adresse der Brücke "
                     "geöffnet wurde (z. B. http://pocketprint3d.local).",
           "off": "Die Verbindung zu PocketPrint3D Cloud ist ausgeschaltet.",
           "foot": "Diese Seite ist nur in deinem Heimnetz erreichbar. Die Brücke baut nur ausgehende Verbindungen auf."},
    "en": {"title": "PocketPrint3D bridge", "connected": "Connected to the account {account}. All set.",
           "pair": "Open the PocketPrint3D app on the same Wi-Fi: Settings → Advanced → Print from anywhere. The bridge "
                   "shows up under “Found on your Wi-Fi” - tap “Connect”. Or enter this code:",
           "valid": "Valid for {min} minutes - a new one appears here afterwards.",
           "wait": "The bridge is starting ({state}) … this page reloads by itself.",
           "remote": "This page shows the pairing code only on the home network, opened by the bridge's address "
                     "(e.g. http://pocketprint3d.local).",
           "off": "The connection to PocketPrint3D Cloud is switched off.",
           "foot": "This page is only reachable on your home network. The bridge only makes outgoing connections."},
}


@app.get("/bridge", response_class=HTMLResponse)
def bridge_page(request: Request) -> HTMLResponse:
    """Status page of a bridge (the Raspberry Pi image shows it at http://pocketprint3d.local): connected, or the code."""
    if settings.cloud:
        raise HTTPException(404, "not a bridge")
    lang = "de" if request.headers.get("accept-language", "").lower().startswith("de") else "en"
    tx = _BRIDGE_TEXT[lang]
    st = BRIDGE_CLIENT.public()
    esc = htmllib.escape
    if not st["enabled"]:
        body = f"<p>{esc(tx['off'])}</p>"
    elif st["state"] == "connected":
        body = f'<p class="ok">✓ {esc(tx["connected"].format(account=_mask_email(st["account"]) or "?"))}</p>'
    elif _pairable() and _local_pairing(request):
        minutes = max(1, round((st["code_expires_in"] or 0) / 60))
        body = (f"<p>{esc(tx['pair'])}</p><p class=\"code\">{esc(st['code'])}</p>"
                f"<p class=\"sub\">{esc(tx['valid'].format(min=minutes))}</p>")
    elif _pairable():
        body = f"<p>{esc(tx['remote'])}</p>"
    else:
        body = f"<p>{esc(tx['wait'].format(state=st['state']))}</p>"
        if st["error"]:
            body += f'<p class="sub">{esc(str(st["error"]))}</p>'
    page = f"""<!doctype html><html lang="{lang}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="refresh" content="10">
<title>{esc(tx['title'])}</title><style>
:root{{--bg:#f6f7f9;--card:#fff;--text:#16181d;--sub:#5b6270;--accent:#ff6a13;--ok:#1a7f37}}
@media (prefers-color-scheme:dark){{:root{{--bg:#111318;--card:#1b1e25;--text:#eceef2;--sub:#9aa1ad;--ok:#3fb950}}}}
body{{margin:0;background:var(--bg);color:var(--text);font:17px/1.5 system-ui,-apple-system,sans-serif}}
main{{max-width:560px;margin:40px auto;padding:0 16px}} .card{{background:var(--card);border-radius:16px;padding:24px}}
h1{{font-size:22px;margin:0 0 4px}} .name{{color:var(--sub);margin:0 0 16px}} .sub{{color:var(--sub);font-size:15px}}
.code{{font-size:40px;font-weight:700;letter-spacing:6px;text-align:center;color:var(--accent);margin:20px 0 8px}}
.ok{{color:var(--ok);font-weight:600}} footer{{color:var(--sub);font-size:13px;margin-top:16px}}
</style></head><body><main><div class="card"><h1>{esc(tx['title'])}</h1>
<p class="name">{esc(bridge_default_name())} · {esc(app.version)}</p>{body}</div>
<footer>{esc(tx['foot'])}</footer></main></body></html>"""
    return HTMLResponse(page, headers={"Cache-Control": "no-store", "X-Frame-Options": "DENY",
                                       "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'"})


# ---------- cloud: spool bookings in the account (docs/WEB.md step 2, 0.29.0) ----------
BOOKINGS_CHECK_S = 60


def _bookings() -> Bookings:
    if not settings.cloud or BOOKINGS is None:
        raise HTTPException(404, "bookings exist only in PocketPrint3D Cloud")
    return BOOKINGS


def _bookings_call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except accounts.AccountError as e:
        raise HTTPException(e.status, str(e))


class BookingUse(BaseModel):
    spool: int
    grams: float
    label: str | None = None


class BookingCreate(BaseModel):
    printer: str
    file: str                          # the file name on the printer (compared with what the printer reports)
    uses: list[BookingUse]
    printer_name: str | None = None
    job: str | None = None


class BookingObserve(BaseModel):
    statuses: dict[str, dict[str, Any] | None]    # printer id → its status (as from /status), null = not reachable


class BookingResolve(BaseModel):
    part: float = Field(ge=0, le=1)


@app.get("/api/bookings")
def bookings_list(acct: Account = Depends(auth)) -> dict[str, Any]:
    """Spool bookings of the account: waiting (print not finished), open (the user decides), booked (recently)."""
    if not acct.cloud:
        raise HTTPException(404, "bookings exist only in PocketPrint3D Cloud")
    return _bookings().list(acct.id)


@app.post("/api/bookings")
def bookings_create(req: BookingCreate, acct: Account = Depends(auth)) -> dict[str, Any]:
    """A print started with spools of the account: book them when it is finished."""
    if not acct.cloud:
        raise HTTPException(404, "bookings exist only in PocketPrint3D Cloud")
    _printer(acct, req.printer)
    b = _bookings_call(_bookings().create, acct.id, req.printer, req.file, [u.model_dump() for u in req.uses],
                       req.printer_name, req.job)
    return {"booking": b}


@app.post("/api/bookings/observe")
def bookings_observe(req: BookingObserve, acct: Account = Depends(auth)) -> dict[str, Any]:
    """The app reports printer statuses it saw (printers on its Wi-Fi); finished prints are booked. Answers the list."""
    if not acct.cloud:
        raise HTTPException(404, "bookings exist only in PocketPrint3D Cloud")
    db = _bookings()
    known = {p.id for p in acct.settings.printers}
    booked = []
    for pid, st in list(req.statuses.items())[:50]:
        if pid in known:
            st = st if isinstance(st, dict) else None
            booked += _bookings_call(db.observe, acct.id, pid, st)
            _track_jobs(acct.id, pid, st)
    return {**db.list(acct.id), "booked_now": booked}


@app.post("/api/observe")
def observe(req: BookingObserve, acct: Account = Depends(auth)) -> dict[str, Any]:
    """The app reports the statuses of printers it reaches on its Wi-Fi (cloud): started jobs learn that they finished,
    spool bookings in the account are settled. Same as /api/bookings/observe."""
    return bookings_observe(req, acct)


@app.post("/api/bookings/{booking_id}/resolve")
def bookings_resolve(booking_id: str, req: BookingResolve, acct: Account = Depends(auth)) -> dict[str, Any]:
    if not acct.cloud:
        raise HTTPException(404, "bookings exist only in PocketPrint3D Cloud")
    return {"booking": _bookings_call(_bookings().resolve, acct.id, booking_id, req.part)}


@app.delete("/api/bookings/{booking_id}")
def bookings_delete(booking_id: str, acct: Account = Depends(auth)) -> dict[str, Any]:
    if not acct.cloud or not _bookings().delete(acct.id, booking_id):
        raise HTTPException(404, "unknown booking")
    return {"deleted": booking_id}


def _track_jobs(owner: str, printer_id: str, status: dict[str, Any] | None) -> None:
    """Started jobs of this printer learn from its status that they finished or were cancelled (0.33.0); a print
    started elsewhere (OrcaSlicer straight to the printer …) becomes a job of its own (0.40.0)."""
    kind = printer_kind(status.get("state")) if status else None
    mine = [j for j in list(JOBS.values()) if j.get("owner", "local") == owner
            and (j.get("printer") or (j.get("result") or {}).get("printer")) == printer_id]
    for job in mine:
        if job.get("state") in jobtrack.TRACKED:
            before = job.get("state")
            jobtrack.track(job, status, kind)
            _push_job_changed(job, before, status, kind)      # notifications + Live Activity (0.51.0)
    ext = jobtrack.external(mine, printer_id, status, kind)
    if ext is not None:
        job = _new_job(jobtrack.EXTERNAL, "started", ext.pop("request"), owner=owner)
        job.update(ext)
        job["log"].append("Started on the printer, not through PocketPrint3D")
        _push_event(job, "external")
        if _push_enabled():
            _push_run(_safe(_notifier().start_activity(owner, job, printer_id)))
        if not settings.cloud and owner == "local" and _timelapse_wanted(None):
            _spawn(_external_timelapse(job))


async def _external_timelapse(job: dict[str, Any]) -> None:
    """Time-lapse of a print started elsewhere ("always" setting) - only where the printer has a camera."""
    printer_id = job["printer"]
    if TIMELAPSE.active.get(printer_id) is not None:
        return
    try:
        await _camera(Account("local", settings), printer_id)
    except HTTPException:
        return
    out = _external_dir(settings, job)
    job["dir"] = str(out)      # job_dir(): where the endpoint finds the video and the cleanup removes it
    rec = TIMELAPSE.start(printer_id, job["id"], job["printer_file"], out)
    rec.seen_active = True
    job["timelapse"] = {"state": rec.state, "frames": 0}


def _external_dir(s: Settings, job: dict[str, Any]) -> Path:
    """Folder of a print started elsewhere: it has no G-code of its own, so no job_dir() before its time-lapse starts."""
    return Path(s.gcode_dir) / job["printer"] / job["id"]


def _bridge_printers() -> set[tuple[str, str]]:
    """Every printer behind a bridge that is online now (prints started elsewhere show up as jobs, 0.40.0)."""
    if ACCOUNTS is None:
        return set()
    out = set()
    for conn in list(HUB.conns.values()):
        for row in ACCOUNTS.printers(conn.user_id):
            if row.get("bridge") == conn.bridge_id and row.get("id"):
                out.add((conn.user_id, row["id"]))
    return out


def _started_printers() -> set[tuple[str, str]]:
    return {(j.get("owner", "local"), j.get("printer") or (j.get("result") or {}).get("printer"))
            for j in list(JOBS.values()) if j.get("state") in jobtrack.TRACKED}


async def _check_bridge_bookings() -> None:
    """Printers behind a bridge with waiting bookings or started jobs: ask the bridge for the status (nobody has to have
    the app open)."""
    if BOOKINGS is None:
        return
    for user_id, printer_id in sorted(set(BOOKINGS.waiting_printers()) | _started_printers() | _bridge_printers()):
        row = next((p for p in ACCOUNTS.printers(user_id) if p.get("id") == printer_id), None)
        if not row or not row.get("bridge"):
            continue                       # reached by the phone: it reports the status itself
        if not HUB.online(row["bridge"]):
            status = None                   # judged as "not reachable" (only matters after 3 days)
        else:
            try:
                st = await HUB.call(row["bridge"], user_id, "printer.status", {"printer": row.get("remote") or printer_id})
                status = st if isinstance(st, dict) else None
            except BridgeError as e:
                if e.code not in ("offline", "bridge_offline", "unknown_printer"):
                    continue                # busy / timeout: try again next round
                status = None
        _track_jobs(user_id, printer_id, status)
        try:
            await asyncio.to_thread(BOOKINGS.observe, user_id, printer_id, status)
        except accounts.AccountError:
            continue


async def _bookings_loop() -> None:
    while True:
        await asyncio.sleep(BOOKINGS_CHECK_S)
        try:
            await _check_bridge_bookings()
        except Exception:  # noqa: BLE001 - never stop checking
            import logging
            logging.getLogger(__name__).exception("bookings check")


# ---------- cloud: send from OrcaSlicer (docs/WEB.md step 3, 0.31.0) ----------
# OrcaSlicer's physical printer "Octo/Klipper" → https://api.pocketprint3d.com/octoprint with X-Api-Key = the printer's key.
# The G-code becomes a job of the account ("ready to print": spools, slots, confirmation in the app). "Upload and Print"
# starts it right away on printers behind a bridge (the user confirmed in OrcaSlicer) and books the spool used last.
OCTO_VERSION = {"api": "0.1", "server": "1.10.0", "text": "OctoPrint 1.10.0 (PocketPrint3D)"}
GCODE_SUFFIXES = (".gcode", ".gco", ".g")


def _upload_keys() -> UploadKeys:
    if not settings.cloud or UPLOAD_KEYS is None:
        raise HTTPException(404, "sending from OrcaSlicer works with PocketPrint3D Cloud")
    return UPLOAD_KEYS


def _public_url(request: Request) -> str:
    from . import bootstrap
    return (bootstrap.server_url() or str(request.base_url)).rstrip("/")


@app.get("/api/printers/{printer_id}/orca-upload")
def orca_upload_state(printer_id: str, request: Request, acct: Account = Depends(auth)) -> dict[str, Any]:
    """Is sending from OrcaSlicer set up for this printer? (The key itself is only shown when it is created.)"""
    if not acct.cloud:
        raise HTTPException(404, "sending from OrcaSlicer works with PocketPrint3D Cloud")
    _printer(acct, printer_id)
    info = _upload_keys().info(acct.id, printer_id)
    return {"enabled": info is not None, "url": _public_url(request) + "/octoprint", **(info or {})}


@app.post("/api/printers/{printer_id}/orca-upload")
def orca_upload_create(printer_id: str, request: Request, acct: Account = Depends(auth)) -> dict[str, Any]:
    """A new key for OrcaSlicer (shown once; an older key of this printer stops working)."""
    if not acct.cloud:
        raise HTTPException(404, "sending from OrcaSlicer works with PocketPrint3D Cloud")
    _printer(acct, printer_id)
    key = _upload_keys().create(acct.id, printer_id)
    return {"enabled": True, "url": _public_url(request) + "/octoprint", "key": key}


@app.delete("/api/printers/{printer_id}/orca-upload")
def orca_upload_delete(printer_id: str, acct: Account = Depends(auth)) -> dict[str, Any]:
    if not acct.cloud:
        raise HTTPException(404, "sending from OrcaSlicer works with PocketPrint3D Cloud")
    return {"deleted": _upload_keys().delete(acct.id, printer_id)}


def _octo_auth(request: Request) -> tuple[Account, PrinterConfig]:
    key = request.headers.get("x-api-key") or request.query_params.get("apikey") or ""
    found = _upload_keys().resolve(key) if key else None
    if found and found[1] == IMPORT_ID:
        found = None                    # an "Open in PocketPrint3D" key doesn't send G-code to printers
    user = ACCOUNTS.user(found[0]) if found else None
    if user is None:
        raise HTTPException(403, "Invalid API key - create one in the PocketPrint3D app (printer → Send from OrcaSlicer)")
    acct = _user_account(user, "")
    try:
        return acct, acct.settings.printer(found[1])
    except KeyError:
        raise HTTPException(403, "this key's printer no longer exists - create a new key in the app")


@app.get("/octoprint/api/version")
def octoprint_version(request: Request) -> dict[str, Any]:
    """OrcaSlicer's "Test" button."""
    _octo_auth(request)
    return OCTO_VERSION


def _gcode_result(printer: PrinterConfig, name: str, path: Path) -> JobResult:
    from .slicer import _parse_estimates, filament_grams
    print_time, grams, meters, layers = _parse_estimates(path)
    info = gcode_info.orca_settings(path)
    per = filament_grams(path)
    fils = info.get("filaments") or []
    colours = info.get("colours") or []
    filaments = [{"index": i + 1, "color": colours[i] if i < len(colours) else None, "preset": fils[i] if i < len(fils) else "",
                  "grams": per[i] if i < len(per) else None} for i in range(max(len(per), len(fils)))] if len(per) > 1 else []
    profiles = {"machine": info.get("printer") or "OrcaSlicer", "process": info.get("process") or "",
                "filament": fils[0] if fils else "", "bed_type": ""}
    return JobResult(printer.id, name, str(path), print_time, grams, meters, layers, profiles, {}, filaments=filaments)


async def _orca_print(acct: Account, job: dict[str, Any]) -> None:
    """"Upload and Print": send and start (switching the printer on when set up), then book the spool used last on it."""
    try:
        await send(job["id"], SendRequest(start=True, confirm=True, wake=True), acct)
    except HTTPException as e:
        job["log"].append(f"Not started: {e.detail}")
        return
    if _push_enabled():
        # nobody's phone started this print: the Live Activity comes by push-to-start (0.53.1)
        _push_run(_safe(_notifier().start_activity(job.get("owner", "local"), job, job["printer"])))
    for _ in range(30 * 60):             # switching on and booting the printer included (wake.WAKE_TIMEOUT_S)
        if job["state"] != "sending":
            break
        await asyncio.sleep(1)
    if job["state"] != "started" or BOOKINGS is None:
        return
    grams = [f["grams"] for f in (job["result"].get("filaments") or [])] or [job["result"].get("filament_g")]
    last = BOOKINGS.last_spool(acct.id, job["printer"])
    if last is None or len(grams) != 1 or not grams[0]:
        job["log"].append("No spool booked - choose it in the app next time (single colour, cloud spools)")
        return
    try:
        BOOKINGS.create(acct.id, job["printer"], job.get("printer_file") or Path(job["result"]["gcode"]).name,
                        [{"spool": last["spool"], "grams": grams[0], "label": last.get("label") or ""}],
                        printer_name=_printer(acct, job["printer"]).name, job=job["id"])
        job["log"].append(f"Spool booked when finished: {last.get('label') or '#' + str(last['spool'])}")
    except accounts.AccountError as e:
        job["log"].append(f"No spool booked: {e}")


@app.post("/octoprint/api/files/local", status_code=201)
async def octoprint_upload(request: Request) -> dict[str, Any]:
    """OrcaSlicer "Upload" / "Upload and Print": multipart `file` (+ `print`, `select`, `path`)."""
    acct, printer = _octo_auth(request)
    return await _octo_files_local(acct, printer, request)


async def _octo_files_local(acct: Account, printer: PrinterConfig, request: Request) -> dict[str, Any]:
    job, name, started = await _orca_receive(acct, printer, request)
    return {"done": True, "effectiveSelect": False, "effectivePrint": started,
            "files": {"local": {"name": name, "path": name, "origin": "local",
                                "refs": {"resource": f"{_public_url(request)}/api/jobs/{job['id']}"}}}}


def _orca_file_name(raw: str) -> str:
    return re.sub(r"[^\w.\- ()]+", "_", Path(raw or "print.gcode").name).strip(" .")[:120] or "print.gcode"


async def _orca_receive(acct: Account, printer: PrinterConfig, request: Request) -> tuple[dict[str, Any], str, bool]:
    """A G-code from OrcaSlicer (either dialect) becomes a job; `print=true` starts it. Returns (job, name, started)."""
    limit = settings.limit_upload_mb * 1024 * 1024
    if int(request.headers.get("content-length") or 0) > limit + 1_000_000:
        raise HTTPException(413, f"the G-code is larger than {settings.limit_upload_mb} MB")
    form = await request.form(max_files=1, max_fields=10)
    upload = form.get("file")
    if upload is None or not hasattr(upload, "read"):
        raise HTTPException(400, "no file in the upload")
    name = _orca_file_name(upload.filename or "")
    if not name.lower().endswith(GCODE_SUFFIXES):
        raise HTTPException(415, "only G-code (.gcode) can be sent - binary G-code (.bgcode) and 3MF are not supported")
    start = str(form.get("print") or "").lower() == "true"
    job = _new_job("prepare", "uploading", {"link": f"orcaslicer:{name}", "printer": printer.id, "file": None,
                                            "source": "orcaslicer"}, owner=acct.id)
    job["printer"] = printer.id
    dest = Path(acct.settings.gcode_dir) / printer.id / job["id"] / name
    dest.parent.mkdir(parents=True, exist_ok=True)
    size = 0
    try:
        with dest.open("wb") as fh:
            while chunk := await upload.read(1 << 20):
                size += len(chunk)
                if size > limit:
                    raise HTTPException(413, f"the G-code is larger than {settings.limit_upload_mb} MB")
                fh.write(chunk)
        result = await asyncio.to_thread(_gcode_result, printer, name, dest)
    except HTTPException:
        JOBS.pop(job["id"], None)
        shutil.rmtree(dest.parent, ignore_errors=True)
        raise
    job.update(state="sliced", result=result.as_dict())
    job["log"].append("Received from OrcaSlicer")
    sliced_for = result.profiles.get("machine")
    if printer.slicing.machine and sliced_for not in ("OrcaSlicer", printer.slicing.machine):
        job["log"].append(f"Sliced for {sliced_for}, this printer is set to {printer.slicing.machine}")
    return job, name, _orca_start(acct, printer, job) if start else False


def _orca_start(acct: Account, printer: PrinterConfig, job: dict[str, Any]) -> bool:
    """Start an OrcaSlicer job: own servers and printers behind a bridge (the phone starts the others)."""
    if acct.cloud and not printer.bridge:
        job["log"].append("Start it in the app (this printer is reached by your phone on the Wi-Fi)")
        return False
    job["orca_start"] = time.time()     # before the job leaves "sliced": a quick second start must not start it again
    _spawn(_orca_print(acct, job))
    return True


# ---------- OrcaSlicer as if PocketPrint3D were the printer (0.46.0) ----------
# Physical printer in OrcaSlicer: host <server>/orca/<printer id>, API key = the server's token (own server) or the
# printer's upload key (cloud). Both of Orca's ways to talk to Klipper work there:
# - host type "Octo/Klipper": /api/version + /api/files/local ("Upload" / "Upload and Print")
# - Orca 2.4's Moonraker printer agent (Device tab, filament sync): /server/info, /server/database/item?namespace=
#   lane_data (the printer's lanes, also while it is off), /server/files/upload, /printer/gcode/script with
#   SDCARD_PRINT_FILE ("Print"), /printer/print/start, /printer/objects/list|query.
# A start goes through /send with wake=true: a switched-off printer whose plug has auto_on is switched on first.
MOONRAKER_INFO_VERSION = "v0.9.3-pocketprint3d"
LANE_CACHE_DIR = "orca-lanes"


def _orca_host(request: Request, printer_id: str) -> tuple[Account, PrinterConfig]:
    if settings.cloud:
        acct, printer = _octo_auth(request)
        if printer.id != printer_id:
            raise HTTPException(403, "this key belongs to another printer")
        return acct, printer
    key = request.headers.get("x-api-key") or request.query_params.get("apikey") or _token(request) or ""
    if ":" in key:                       # the key for path-less addresses (0.53.3) works here too
        key = key.rpartition(":")[0]
    if settings.api_token and not (key and secrets.compare_digest(key, settings.api_token)):
        raise HTTPException(401, "invalid API key - use the server's token (Settings → Connect app)")
    acct = Account("local", settings)
    return acct, _printer(acct, printer_id)


def _orca_root(request: Request) -> tuple[Account, PrinterConfig]:
    """OrcaSlicer's Moonraker printer agent drops the path of the host address (2.4.2 `dev_id_from_address`), so it
    reaches `<server>/server/info` instead of `<server>/orca/<id>/server/info` (0.53.3). The printer comes from the
    API key: the printer's upload key in the cloud; on an own server the token alone (one printer) or
    `<token>:<printer id>`."""
    if settings.cloud:
        return _octo_auth(request)
    key = request.headers.get("x-api-key") or request.query_params.get("apikey") or _token(request) or ""
    token, _, printer_id = key.rpartition(":") if ":" in key else (key, "", "")
    if settings.api_token and not (token and secrets.compare_digest(token, settings.api_token)):
        raise HTTPException(401, "invalid API key - use the server's token (Settings → Connect app)")
    acct = Account("local", settings)
    if printer_id:
        return acct, _printer(acct, printer_id)
    printers = acct.settings.printers
    if len(printers) != 1:
        raise HTTPException(409, "several printers on this server - use the API key <token>:<printer id> in OrcaSlicer"
                            if printers else "no printer on this server")
    return acct, printers[0]


def _moonraker_ok(result: Any) -> dict[str, Any]:
    return {"result": result}


@app.get("/orca/{printer_id}/api/version")
def orca_host_version(printer_id: str, request: Request) -> dict[str, Any]:
    _orca_host(request, printer_id)
    return OCTO_VERSION


@app.post("/orca/{printer_id}/api/files/local", status_code=201)
async def orca_host_files_local(printer_id: str, request: Request) -> dict[str, Any]:
    acct, printer = _orca_host(request, printer_id)
    return await _octo_files_local(acct, printer, request)


@app.get("/orca/{printer_id}/server/info")
def orca_host_server_info(printer_id: str, request: Request) -> dict[str, Any]:
    return _orca_server_info(_orca_host(request, printer_id)[1])


@app.get("/server/info")
def orca_root_server_info(request: Request) -> dict[str, Any]:
    return _orca_server_info(_orca_root(request)[1])


def _orca_server_info(printer: PrinterConfig) -> dict[str, Any]:
    """Always "ready": OrcaSlicer may send while the printer itself is off."""
    return _moonraker_ok({"klippy_connected": True, "klippy_state": "ready", "hostname": printer.name,
                          "machine_name": printer.name, "moonraker_version": MOONRAKER_INFO_VERSION,
                          "api_version": [1, 5, 0], "api_version_string": "1.5.0", "components": ["database"],
                          "failed_components": [], "registered_directories": ["gcodes"], "warnings": []})


@app.get("/orca/{printer_id}/printer/objects/list")
def orca_host_objects_list(printer_id: str, request: Request) -> dict[str, Any]:
    _orca_host(request, printer_id)
    return _orca_objects_list()


@app.get("/printer/objects/list")
def orca_root_objects_list(request: Request) -> dict[str, Any]:
    _orca_root(request)
    return _orca_objects_list()


def _orca_objects_list() -> dict[str, Any]:
    return _moonraker_ok({"objects": ["print_stats", "virtual_sdcard", "extruder", "heater_bed", "fan"]})


async def _orca_status(acct: Account, printer_id: str) -> dict[str, Any] | None:
    try:
        return await asyncio.wait_for(status(printer_id, acct), 20)
    except Exception:  # noqa: BLE001 - off, unreachable, phone-only printer in the cloud
        return None


@app.get("/orca/{printer_id}/printer/objects/query")
async def orca_host_objects_query(printer_id: str, request: Request) -> dict[str, Any]:
    return await _orca_objects_query(*_orca_host(request, printer_id), request)


@app.get("/printer/objects/query")
async def orca_root_objects_query(request: Request) -> dict[str, Any]:
    return await _orca_objects_query(*_orca_root(request), request)


async def _orca_objects_query(acct: Account, printer: PrinterConfig, request: Request) -> dict[str, Any]:
    """Klipper printers that are on: the real answer (e.g. Happy Hare's `mmu` for Orca's filament sync); otherwise
    a small status built from the adapter's (standby while the printer is off)."""
    printer_id = printer.id
    if printer.type == "moonraker" and not acct.cloud:
        real = await _moonraker_get(printer, "/printer/objects/query", dict(request.query_params))
        if real is not None:
            return real
    st = await _orca_status(acct, printer_id) or {}
    wanted = set(request.query_params) - {"apikey", "token"}
    state = st.get("state") if printer_kind(st.get("state")) != "unknown" else None
    full = {"print_stats": {"state": {"idle": "standby", "done": "complete", "stopped": "cancelled", "active": "printing",
                                      "paused": "paused"}.get(printer_kind(state), "standby"),
                            "filename": st.get("file") or ""},
            "virtual_sdcard": {"progress": (st.get("progress") or 0) / 100},
            "extruder": {"temperature": st.get("nozzle") or 0, "target": st.get("nozzle_target") or 0},
            "heater_bed": {"temperature": st.get("bed") or 0, "target": st.get("bed_target") or 0}}
    return _moonraker_ok({"eventtime": time.time(), "status": {k: v for k, v in full.items() if k in wanted}})


async def _moonraker_get(printer: PrinterConfig, path: str, params: dict[str, Any]) -> dict[str, Any] | None:
    """GET on the printer's own Moonraker (read only), None when it doesn't answer."""
    import httpx
    adapter = get_adapter(printer)
    params = {k: v for k, v in params.items() if k not in ("apikey", "token")}
    try:
        async with httpx.AsyncClient(timeout=8) as client:
            base = await asyncio.wait_for(adapter._resolve_base(client), 10)
            r = await client.get(f"{base}{path}", params=params, headers=adapter.headers)
        return r.json() if r.status_code == 200 else None
    except Exception:  # noqa: BLE001
        return None


def lane_data(lanes: list[dict[str, Any]], printer_data: dict[str, Any] | None = None) -> dict[str, Any]:
    """Our lanes in the layout AFC writes to Moonraker's `lane_data` namespace for OrcaSlicer (key laneN, "lane" =
    tool number). An empty lane has no material, so Orca shows it as empty. Temperatures, TD and scan time come from
    the printer's own `lane_data` entry of the same tool when there is one."""
    own = {str(v.get("lane")): v for v in (printer_data or {}).values() if isinstance(v, dict)}
    out: dict[str, Any] = {}
    for ln in lanes:
        if not isinstance(ln.get("tool"), int):
            continue
        loaded = ln.get("loaded") is not False
        extra = own.get(str(ln["tool"])) or {}
        out[f"lane{len(out) + 1}"] = {
            "color": (ln.get("color") or "") if loaded else "", "material": (ln.get("material") or "") if loaded else "",
            "bed_temp": extra.get("bed_temp") if loaded else None,
            "nozzle_temp": extra.get("nozzle_temp") if loaded else None,
            "scan_time": (extra.get("scan_time") or "") if loaded else "", "td": (extra.get("td") or "") if loaded else "",
            "lane": str(ln["tool"]),
            "spool_id": ln.get("spool_id") if isinstance(ln.get("spool_id"), int) else None}
    return out


def _lane_cache(acct: Account, printer_id: str) -> Path:
    return Path(acct.settings.config_dir) / LANE_CACHE_DIR / f"{printer_id}.json"


@app.get("/orca/{printer_id}/server/database/item")
async def orca_host_database(printer_id: str, request: Request, namespace: str = "", key: str | None = None
                             ) -> dict[str, Any]:
    acct, printer = _orca_host(request, printer_id)
    return await _orca_database(acct, printer, namespace, key)


@app.get("/server/database/item")
async def orca_root_database(request: Request, namespace: str = "", key: str | None = None) -> dict[str, Any]:
    acct, printer = _orca_root(request)
    return await _orca_database(acct, printer, namespace, key)


async def _orca_database(acct: Account, printer: PrinterConfig, namespace: str, key: str | None) -> dict[str, Any]:
    """OrcaSlicer's filament sync. The lanes as PocketPrint3D reads them from the printer (AFC's lane objects); the
    printer's own `lane_data` only when PocketPrint3D sees no lanes - AFC doesn't always keep it up to date (seen
    2026-11-22: a loaded lane listed as empty there). The last answer is kept, so Orca can sync while the printer is off."""
    printer_id = printer.id
    if namespace != "lane_data":
        raise HTTPException(404, f"Namespace '{namespace}' not found")
    value: dict[str, Any] | None = None
    real: dict[str, Any] | None = None
    if printer.type == "moonraker" and not acct.cloud:
        got = ((await _moonraker_get(printer, "/server/database/item", {"namespace": "lane_data"}) or {})
               .get("result") or {}).get("value")
        if isinstance(got, dict) and got:
            real = got
    st = await _orca_status(acct, printer_id)
    if st is not None and st.get("lanes"):
        value = lane_data(st["lanes"], real)
    elif real is not None:
        value = real
    cache = _lane_cache(acct, printer_id)
    if value:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(value))
    else:
        try:
            value = json.loads(cache.read_text())
        except (OSError, ValueError):
            raise HTTPException(404, "Namespace 'lane_data' not found")
    if key is not None:
        if key not in value:
            raise HTTPException(404, f"Key '{key}' in namespace 'lane_data' not found")
        return _moonraker_ok({"namespace": namespace, "key": key, "value": value[key]})
    return _moonraker_ok({"namespace": namespace, "value": value})


@app.post("/orca/{printer_id}/server/files/upload", status_code=201)
async def orca_host_upload(printer_id: str, request: Request) -> dict[str, Any]:
    return await _orca_upload(*_orca_host(request, printer_id), request)


@app.post("/server/files/upload", status_code=201)
async def orca_root_upload(request: Request) -> dict[str, Any]:
    return await _orca_upload(*_orca_root(request), request)


async def _orca_upload(acct: Account, printer: PrinterConfig, request: Request) -> dict[str, Any]:
    """Moonraker answers an upload with a bare object, not the {"result": ...} envelope of its other endpoints.
    OrcaSlicer 2.5 reads `item.path` (the stored, cleaned-up name) and `print_started` from the top level: with the
    envelope (0.46.0-0.53.3) it took the original name and called /printer/print/start itself after a print we had
    already started - "not found" although the print ran (0.53.4)."""
    job, name, started = await _orca_receive(acct, printer, request)
    return {"item": {"path": name, "root": "gcodes"}, "print_started": started, "print_queued": False,
            "action": "create_file"}


ORCA_ROOTS = [{"name": "gcodes", "path": "/gcodes", "permissions": "rw"}]


@app.get("/orca/{printer_id}/server/files/roots")
def orca_host_roots(printer_id: str, request: Request) -> dict[str, Any]:
    _orca_host(request, printer_id)
    return _moonraker_ok(ORCA_ROOTS)


@app.get("/server/files/roots")
def orca_root_roots(request: Request) -> dict[str, Any]:
    """OrcaSlicer 2.5 lists the storage roots before an upload (before 0.53.4 it got the web app's page here)."""
    _orca_root(request)
    return _moonraker_ok(ORCA_ROOTS)


def _orca_job_for(acct: Account, printer_id: str, filename: str) -> dict[str, Any]:
    """The newest OrcaSlicer job of this printer with that file that wasn't started yet."""
    name = _orca_file_name(filename.strip().strip('"\''))
    for job in sorted(JOBS.values(), key=lambda j: j.get("created") or 0, reverse=True):
        if (job.get("owner", "local") == acct.id and job.get("printer") == printer_id
                and (job.get("request") or {}).get("source") == "orcaslicer" and job["state"] in ("sliced", "uploaded")
                and not job.get("orca_start")
                and Path((job.get("result") or {}).get("gcode") or "").name == name):
            return job
    raise HTTPException(400, f"File '{filename}' not found - send it from OrcaSlicer again")


def _orca_started_already(acct: Account, printer_id: str, filename: str) -> bool:
    """A start for a file whose upload started the print already (`print=true`) within the last 10 minutes: nothing
    to do. Orca falls back to its own start when it misreads the upload answer - that must not fail."""
    name = _orca_file_name(filename.strip().strip('"\''))
    for job in JOBS.values():
        if (job.get("owner", "local") == acct.id and job.get("printer") == printer_id
                and (job.get("request") or {}).get("source") == "orcaslicer"
                and job["state"] in ("sliced", "sending", "needs_decision", "started")
                and time.time() - (job.get("orca_start") or 0) < 600
                and not (job["state"] == "sliced" and job.get("error"))      # that start failed: say so
                and Path((job.get("result") or {}).get("gcode") or "").name == name):
            return True
    return False


class OrcaScript(BaseModel):
    script: str = ""


@app.post("/orca/{printer_id}/printer/gcode/script")
async def orca_host_script(printer_id: str, req: OrcaScript, request: Request) -> dict[str, Any]:
    return _orca_script(*_orca_host(request, printer_id), req)


@app.post("/printer/gcode/script")
async def orca_root_script(req: OrcaScript, request: Request) -> dict[str, Any]:
    return _orca_script(*_orca_root(request), req)


def _orca_script(acct: Account, printer: PrinterConfig, req: OrcaScript) -> dict[str, Any]:
    """Only the start of a file sent before (Orca's "Print": upload, then SDCARD_PRINT_FILE). Anything else - pause,
    cancel, own G-code - belongs in the app, where it is confirmed."""
    printer_id = printer.id
    m = re.fullmatch(r"\s*SDCARD_PRINT_FILE\s+FILENAME=(.+?)\s*", req.script, re.I)
    if not m:
        raise HTTPException(400, "only SDCARD_PRINT_FILE is supported here - control the printer in the PocketPrint3D app")
    if _orca_started_already(acct, printer_id, m.group(1)):
        return _moonraker_ok("ok")
    job = _orca_job_for(acct, printer_id, m.group(1))
    if not _orca_start(acct, printer, job):
        raise HTTPException(400, "this printer is started from the PocketPrint3D app on your phone")
    return _moonraker_ok("ok")


class OrcaPrintStart(BaseModel):
    filename: str


@app.post("/orca/{printer_id}/printer/print/start")
async def orca_host_print_start(printer_id: str, req: OrcaPrintStart, request: Request) -> dict[str, Any]:
    return _orca_print_start(*_orca_host(request, printer_id), req)


@app.post("/printer/print/start")
async def orca_root_print_start(req: OrcaPrintStart, request: Request) -> dict[str, Any]:
    return _orca_print_start(*_orca_root(request), req)


def _orca_print_start(acct: Account, printer: PrinterConfig, req: OrcaPrintStart) -> dict[str, Any]:
    if _orca_started_already(acct, printer.id, req.filename):
        return _moonraker_ok("ok")
    job = _orca_job_for(acct, printer.id, req.filename)
    if not _orca_start(acct, printer, job):
        raise HTTPException(400, "this printer is started from the PocketPrint3D app on your phone")
    return _moonraker_ok("ok")


# ---------- cloud mode: bridges at home (docs/BRIDGE.md) ----------
def _bridges() -> Bridges:
    if not settings.cloud or BRIDGES is None:
        raise HTTPException(404, "bridges exist only in PocketPrint3D Cloud")
    return BRIDGES


def _bridge_call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except accounts.AccountError as e:
        raise HTTPException(e.status, str(e))


def _bridge_out(b: dict[str, Any]) -> dict[str, Any]:
    live = HUB.info(b["id"])
    return {**{k: b[k] for k in ("id", "name", "version", "public_key", "created", "last_seen")},
            "online": live["online"], "printers": live["printers"], "connected": live["connected"]}


class BridgePairStart(BaseModel):
    bridge_id: str
    public_key: str | None = None      # X25519, base64 - the apps seal printer secrets with it
    version: str | None = None
    name: str | None = None            # suggestion, e.g. the host name; the user can change it


class BridgePairPoll(BaseModel):
    bridge_id: str
    poll: str


class BridgePair(BaseModel):
    code: str
    name: str | None = None


class BridgeRename(BaseModel):
    name: str


@app.post("/api/bridge/pair/start")
def bridge_pair_start(req: BridgePairStart, request: Request) -> dict[str, Any]:
    """Bridge (no login yet): get a pairing code to show at home."""
    return _bridge_call(_bridges().start_pairing, req.bridge_id, req.public_key, req.version, req.name,
                        _client_ip(request))


@app.post("/api/bridge/pair/poll")
def bridge_pair_poll(req: BridgePairPoll) -> dict[str, Any]:
    """Bridge: {"status": "waiting"} until the user entered the code, then once {"status": "paired", "token"}."""
    return _bridge_call(_bridges().poll_pairing, req.bridge_id, req.poll)


@app.post("/api/bridges/pair")
def bridges_pair(req: BridgePair, acct: Account = Depends(auth)) -> dict[str, Any]:
    """App: the code shown by the bridge → the bridge belongs to this account."""
    if not acct.cloud:
        raise HTTPException(404, "bridges exist only in PocketPrint3D Cloud")
    b = _bridge_call(_bridges().confirm_pairing, acct.id, req.code, req.name)
    ACCOUNTS.delete_bridge_printers(b["id"], keep_user=acct.id)     # it may have belonged to another account
    return _bridge_out(b)


@app.get("/api/bridges")
def bridges_list(acct: Account = Depends(auth)) -> list[dict[str, Any]]:
    if not acct.cloud:
        return []
    return [_bridge_out(b) for b in _bridges().list(acct.id)]


@app.patch("/api/bridges/{bridge_id}")
def bridges_rename(bridge_id: str, req: BridgeRename, acct: Account = Depends(auth)) -> dict[str, Any]:
    if not acct.cloud:
        raise HTTPException(404, "unknown bridge")
    return _bridge_out(_bridge_call(_bridges().rename, acct.id, bridge_id, req.name))


@app.delete("/api/bridges/{bridge_id}")
async def bridges_delete(bridge_id: str, acct: Account = Depends(auth)) -> dict[str, Any]:
    """Remove a bridge: its token stops working and its connection is closed."""
    if not acct.cloud or not _bridges().delete(acct.id, bridge_id):
        raise HTTPException(404, "unknown bridge")
    await HUB.disconnect(bridge_id)
    ACCOUNTS.delete_bridge_printers(bridge_id)
    return {"deleted": bridge_id}


def _bridge_from_request(token: str) -> dict[str, Any]:
    bridge = _bridges().for_token(token) if token else None
    if bridge is None:
        raise HTTPException(401, "unknown bridge token - pair the bridge again")
    return bridge


@app.websocket("/api/bridge/ws")
async def bridge_socket(ws: WebSocket) -> None:
    """The bridge's own connection (opened by the bridge; Authorization: Bearer <bridge token>)."""
    header = ws.headers.get("authorization", "")
    token = header.removeprefix("Bearer ").strip()
    bridge = BRIDGES.for_token(token) if (settings.cloud and BRIDGES is not None and token) else None
    await ws.accept()
    if bridge is None:           # accepted first, so the bridge sees the reason (4401 = pair again)
        await ws.close(4401, "unknown bridge token - pair the bridge again")
        return
    await HUB.serve(ws, bridge)


@app.get("/api/bridge/jobs/{job_id}/gcode")
async def bridge_gcode(job_id: str, request: Request, lanes: str | None = None) -> FileResponse:
    """A bridge fetches the G-code of a job of its own account (job.send)."""
    bridge = _bridge_from_request(_token(request))
    user = ACCOUNTS.user(bridge["user_id"])
    if user is None:
        raise HTTPException(401, "unknown bridge token - pair the bridge again")
    return await download_gcode(job_id, lanes, _user_account(user, ""))


def _sync_bridge_printers(bridge_id: str, user_id: str, printers: list[dict[str, Any]]) -> None:
    """The bridge's printers become printers of the account (kept while the bridge is offline, so jobs and profiles stay).
    Name, type and slicing model come from the bridge; a name the user changed in the app stays."""
    rows = ACCOUNTS.printers(user_id)
    mine = {r.get("remote"): r for r in rows if r.get("bridge") == bridge_id}
    taken = {r["id"] for r in rows if r.get("bridge") != bridge_id}
    seen = set()
    for p in printers[:50]:
        rid = p["id"]
        caps = p.get("capabilities") if isinstance(p.get("capabilities"), dict) else {}
        old = mine.get(rid) or {}
        pid = old.get("id")
        if not pid:
            base = re.sub(r"[^a-z0-9]+", "-", rid.lower()).strip("-")[:24] or "printer"
            pid = base if base not in taken else f"{base}-{bridge_id[:4].lower()}"
        taken.add(pid)
        seen.add(rid)
        sl = dict(old.get("slicing") or {})
        if p.get("machine"):
            sl["machine"] = p["machine"]
        if caps.get("cosmos"):
            sl["machine_preset"] = "cosmos"
        else:
            sl.pop("machine_preset", None)
        cfg = {"id": pid, "type": str(p.get("type") or old.get("type") or "moonraker"),
               "name": old["name"] if old.get("custom_name") else str(p.get("name") or rid)[:60],
               "auto_leveling": caps.get("leveling") if isinstance(caps.get("leveling"), bool) else old.get("auto_leveling", True),
               "slicing": sl, "bridge": bridge_id, "remote": rid, "custom_name": bool(old.get("custom_name"))}
        if cfg != old:
            ACCOUNTS.save_printer(user_id, cfg)
    for rid, old in mine.items():
        if rid not in seen:
            ACCOUNTS.delete_printer(user_id, old["id"])


def _bridge_event(bridge_id: str, user_id: str, event: str, data: dict[str, Any]) -> None:
    """Upload steps of job.send show up in the job's log, like on a home server."""
    if event == "timelapse.state":
        job = JOBS.get(str(data.get("job") or ""))
        if job is not None and job.get("owner") == user_id and data.get("state") in ("recording", "rendering", "failed"):
            job["timelapse"] = {"state": data["state"], "frames": int(data.get("frames") or 0),
                                "error": str(data.get("error") or "")[:200] or None}
        return
    if event == "job.progress":
        job = JOBS.get(str(data.get("job") or ""))
        if job is not None and job.get("owner") == user_id and isinstance(data.get("message"), str):
            job.setdefault("log", []).append(data["message"][:200])
        return
    if event == "job.decision":
        # 0.51.0: the bridge switched the printer on and a slot holds another material - it waits for the user
        job = JOBS.get(str(data.get("job") or ""))
        problems = data.get("problems") if isinstance(data.get("problems"), list) else []
        if job is not None and job.get("owner") == user_id and job.get("state") == "sending" and problems:
            until = data.get("until") if isinstance(data.get("until"), (int, float)) else time.time() + DECISION_S
            job.update(state="needs_decision", slot_problems=problems[:16],
                       decision={"until": until, "problems": problems[:16]})
            _push_event(job, "decision", once=False, problem_data=problems[0])
            _push_activity(job)
        return
    if event == "watch.alert" and ACCOUNTS is not None:
        remote = str(data.get("printer") or "")
        row = next((p for p in ACCOUNTS.printers(user_id) if p.get("bridge") == bridge_id
                    and (p.get("remote") or p.get("id")) == remote), None)
        if row is not None:
            job = next((j for j in JOBS.values() if j.get("owner") == user_id and j.get("state") == "started"
                        and _job_printer(j) == row["id"]), None)
            _push_event(job, "ai_alert", printer=row["id"], owner=user_id, once=False)


class BridgePrinterAdd(BaseModel):
    printer: dict[str, Any]           # {"name", "type", "machine"?, "cosmos"?} - nothing secret
    sealed: str | None = None         # pp3d-seal-v1 blob of {"address", "password"?, "api_key"?} for this bridge


class BridgeDiscover(BaseModel):
    subnet: str | None = None          # the phone's Wi-Fi, e.g. "192.168.1.0/24" (when it is at home)


@app.post("/api/bridges/{bridge_id}/discover")
async def bridges_discover(bridge_id: str, req: BridgeDiscover | None = None,
                           acct: Account = Depends(auth)) -> list[dict[str, Any]]:
    """Printers the bridge finds on its home network (to add them with one tap)."""
    if not acct.cloud:
        raise HTTPException(404, "unknown bridge")
    _bridge_call(_bridges().get, acct.id, bridge_id)
    from .bridge.discovery import subnet_hint
    hint = subnet_hint(req.subnet) if req and req.subnet else None
    return await bridge_call(acct, bridge_id, "discover", {"subnet": hint} if hint else {})


@app.post("/api/bridges/{bridge_id}/printers")
async def bridges_add_printer(bridge_id: str, req: BridgePrinterAdd, acct: Account = Depends(auth)) -> dict[str, Any]:
    """Add a printer at home through the bridge; it becomes a printer of the account right away."""
    if not acct.cloud:
        raise HTTPException(404, "unknown bridge")
    _bridge_call(_bridges().get, acct.id, bridge_id)
    fields = {k: req.printer[k] for k in ("name", "type", "machine", "cosmos") if k in req.printer}
    added = await bridge_call(acct, bridge_id, "printer.add", {"printer": fields, "sealed": req.sealed})
    _sync_bridge_printers(bridge_id, acct.id, HUB.info(bridge_id)["printers"] or [added])
    row = next((p for p in ACCOUNTS.printers(acct.id) if p.get("bridge") == bridge_id and p.get("remote") == added.get("id")), None)
    if row is None:
        raise HTTPException(502, "the bridge added the printer but didn't report it")
    return _printer_json(_user_account(acct.user, acct.token), row["id"])


class BridgePrinterAccess(BaseModel):
    sealed: str                       # new address / password / key, sealed for the printer's bridge


@app.put("/api/printers/{printer_id}/bridge-access")
async def bridge_printer_access(printer_id: str, req: BridgePrinterAccess, acct: Account = Depends(auth)) -> dict[str, Any]:
    """Change how the bridge reaches a printer it was given by the app (address, password, API key)."""
    if not _via_bridge(acct, printer_id):
        raise HTTPException(409, "this printer is not reached through a bridge")
    await _forward(acct, printer_id, "printer.update", sealed=req.sealed)
    return {"ok": True}


TIMELAPSE_MAX_MB = 300


@app.post("/api/bridge/jobs/{job_id}/timelapse")
async def bridge_timelapse_upload(job_id: str, request: Request) -> dict[str, Any]:
    """A bridge delivers the finished time-lapse of a job of its account."""
    bridge = _bridge_from_request(_token(request))
    job = JOBS.get(job_id)
    if job is None or job.get("owner") != bridge["user_id"]:
        raise HTTPException(404, "unknown job")
    d = job_dir(job)
    if d is None:
        raise HTTPException(409, "this job has no folder for a video")
    d.mkdir(parents=True, exist_ok=True)
    tmp, size = d / (TIMELAPSE_FILE + ".part"), 0
    with tmp.open("wb") as fh:
        async for chunk in request.stream():
            size += len(chunk)
            if size > TIMELAPSE_MAX_MB * 1024 * 1024:
                fh.close()
                tmp.unlink(missing_ok=True)
                raise HTTPException(413, "time-lapse too large")
            fh.write(chunk)
    tmp.replace(d / TIMELAPSE_FILE)
    job["timelapse"] = {"state": "ready", "frames": (job.get("timelapse") or {}).get("frames", 0), "size": size}
    return {"ok": True, "size": size}


async def bridge_call(acct: Account, bridge_id: str, method: str, params: dict[str, Any] | None = None) -> Any:
    """A request to one of the account's bridges; errors become HTTP errors with a clear text."""
    try:
        return await HUB.call(bridge_id, acct.id, method, params)
    except BridgeError as e:
        raise HTTPException(e.status, str(e))


@app.get("/api/machines")
async def machines(acct: Account = Depends(auth)) -> list[dict[str, str]]:
    """OrcaSlicer printer models to choose from (cloud printers of type prusalink/octoprint need one)."""
    return await asyncio.to_thread(lambda: _library().machines())


# ---------- cloud mode: the account's printers (no addresses - the app reaches them at home) ----------
MAX_PRINTERS = 10


class PrinterSettings(BaseModel):
    name: str | None = None
    type: str | None = None             # elegoo_sdcp | moonraker | prusalink | octoprint | bambu_lan
    machine: str | None = None          # OrcaSlicer printer preset; required for Prusa/OctoPrint/Bambu
    cosmos: bool | None = None          # Centauri Carbon with OpenCentauri COSMOS (Klipper)
    auto_leveling: bool | None = None


def _printer_config(pid: str, req: PrinterSettings, old: dict[str, Any] | None = None) -> dict[str, Any]:
    old = old or {}
    name = (req.name if req.name is not None else old.get("name", "")).strip()
    ptype = old.get("type") if old.get("bridge") else (req.type or old.get("type"))
    if not 1 <= len(name) <= 60:
        raise HTTPException(400, "the printer needs a name (up to 60 characters)")
    if ptype not in PRINTER_TYPES:
        raise HTTPException(400, f"type must be one of {', '.join(PRINTER_TYPES)}")
    sl = dict(old.get("slicing") or {})
    if req.machine is not None:
        sl["machine"] = req.machine
    if req.cosmos is not None:
        if req.cosmos:
            sl["machine_preset"] = "cosmos"
        else:
            sl.pop("machine_preset", None)
    if ptype in NEEDS_MACHINE and not sl.get("machine"):
        raise HTTPException(400, "choose the printer model (OrcaSlicer printer profile) for this printer")
    if sl.get("machine"):
        try:
            _library().resolve("machine", sl["machine"])
        except ProfileError as e:
            raise HTTPException(400, str(e))
    cfg = {"id": pid, "name": name, "type": ptype,
           "auto_leveling": req.auto_leveling if req.auto_leveling is not None else old.get("auto_leveling", True),
           "slicing": sl}
    if old.get("bridge"):                       # a bridge printer stays one (type and link come from the bridge)
        cfg.update(type=old["type"], bridge=old["bridge"], remote=old.get("remote"),
                   custom_name=bool(old.get("custom_name")) or (req.name is not None and req.name.strip() != old.get("name")))
    return cfg


@app.post("/api/printers")
def add_printer(req: PrinterSettings, acct: Account = Depends(auth)) -> dict[str, Any]:
    if not acct.cloud:
        raise HTTPException(409, "printers are set up in the server's configuration")
    if sum(1 for p in acct.settings.printers if not p.bridge) >= MAX_PRINTERS:
        raise HTTPException(400, f"at most {MAX_PRINTERS} printers per account")
    pid = re.sub(r"[^a-z0-9]+", "-", (req.name or "printer").lower()).strip("-")[:24] or "printer"
    if any(p.id == pid for p in acct.settings.printers):
        pid = f"{pid}-{uuid.uuid4().hex[:4]}"
    cfg = _printer_config(pid, req)
    try:
        printer_from_config(cfg, Path(acct.settings.config_dir), settings.orca_profiles_dir)
    except (TypeError, ValueError) as e:
        raise HTTPException(400, str(e))
    ACCOUNTS.save_printer(acct.id, cfg)
    return _printer_json(_user_account(acct.user, acct.token), pid)


@app.patch("/api/printers/{printer_id}")
def update_printer(printer_id: str, req: PrinterSettings, acct: Account = Depends(auth)) -> dict[str, Any]:
    if not acct.cloud:
        raise HTTPException(409, "printers are set up in the server's configuration")
    old = next((p for p in ACCOUNTS.printers(acct.id) if p["id"] == printer_id), None)
    if old is None:
        raise HTTPException(404, f"Unknown printer {printer_id!r}")
    cfg = _printer_config(printer_id, req, old)
    try:
        printer_from_config(cfg, Path(acct.settings.config_dir), settings.orca_profiles_dir)
    except (TypeError, ValueError) as e:
        raise HTTPException(400, str(e))
    ACCOUNTS.save_printer(acct.id, cfg)
    return _printer_json(_user_account(acct.user, acct.token), printer_id)


@app.delete("/api/printers/{printer_id}")
async def delete_printer(printer_id: str, acct: Account = Depends(auth)) -> dict[str, Any]:
    if not acct.cloud:
        raise HTTPException(409, "printers are set up in the server's configuration")
    if _via_bridge(acct, printer_id):
        # only printers added through the app can go; the bridge says so for the others
        await _forward(acct, printer_id, "printer.remove")
        ACCOUNTS.delete_printer(acct.id, printer_id)        # may already be gone through the bridge's printers.changed
        user_profiles.write_overlay(acct.settings.config_dir, printer_id, {})
        return {"deleted": printer_id}
    if not ACCOUNTS.delete_printer(acct.id, printer_id):
        raise HTTPException(404, f"Unknown printer {printer_id!r}")
    if UPLOAD_KEYS is not None:
        UPLOAD_KEYS.delete(acct.id, printer_id)
    _tags().forget_printer(acct.id, printer_id)
    user_profiles.write_overlay(acct.settings.config_dir, printer_id, {})     # its profile/power settings too
    return {"deleted": printer_id}


# ---------- cloud: spools of the account, in Spoolman's API shapes (docs/API.md "Spoolman") ----------
class SpoolFilament(BaseModel):
    name: str | None = Field(None, max_length=64)
    vendor: str | None = Field(None, max_length=64)
    material: str | None = Field(None, max_length=64)
    color_hex: str | None = Field(None, pattern=r"^#?[0-9A-Fa-f]{6}([0-9A-Fa-f]{2})?$")
    density: float | None = Field(None, gt=0.3, le=5)        # g/cm³
    diameter: float | None = Field(None, gt=0.5, le=5)       # mm
    weight: float | None = Field(None, gt=0, le=20000)       # g of filament on a new spool


class SpoolChange(BaseModel):
    filament: SpoolFilament | None = None
    initial_weight: float | None = Field(None, gt=0, le=20000)
    remaining_weight: float | None = Field(None, ge=0, le=20000)
    spool_weight: float | None = Field(None, ge=0, le=5000)
    location: str | None = Field(None, max_length=64)
    comment: str | None = Field(None, max_length=1024)
    archived: bool | None = None


class SpoolUse(BaseModel):
    use_weight: float | None = Field(None, ge=-20000, le=20000)
    use_length: float | None = Field(None, ge=-1e7, le=1e7)


def _spool_user(acct: Account = Depends(auth)) -> str:
    if not acct.cloud or SPOOLS is None:
        raise HTTPException(404, "spools are kept in the cloud only - at home use your own Spoolman")
    return acct.id


def _spools_call(fn, *args, **kw):
    try:
        return fn(*args, **kw)
    except accounts.AccountError as e:
        raise HTTPException(e.status, str(e))


@app.get("/spoolman/api/v1/info")
def spools_info(user: str = Depends(_spool_user)) -> dict[str, Any]:
    return {"version": app.version, "name": "PocketPrint3D", "debug_mode": False, "automatic_backups": True,
            "data_dir": "", "logs_dir": "", "backups_dir": "", "db_type": "sqlite", "external_db_name": ""}


@app.get("/spoolman/api/v1/spool")
def spools_list(allow_archived: bool = False, user: str = Depends(_spool_user)) -> list[dict[str, Any]]:
    """Like Spoolman's GET /spool: recently used first (other filter/sort parameters are accepted and ignored)."""
    return SPOOLS.list(user, allow_archived)


@app.post("/spoolman/api/v1/spool")
def spools_create(req: SpoolChange, user: str = Depends(_spool_user)) -> dict[str, Any]:
    return _spools_call(SPOOLS.create, user, req.model_dump(exclude_unset=True))


@app.get("/spoolman/api/v1/spool/{num}")
def spools_get(num: int, user: str = Depends(_spool_user)) -> dict[str, Any]:
    return _spools_call(SPOOLS.get, user, num)


@app.patch("/spoolman/api/v1/spool/{num}")
def spools_update(num: int, req: SpoolChange, user: str = Depends(_spool_user)) -> dict[str, Any]:
    return _spools_call(SPOOLS.update, user, num, req.model_dump(exclude_unset=True))


@app.delete("/spoolman/api/v1/spool/{num}")
def spools_delete(num: int, user: str = Depends(_spool_user)) -> dict[str, Any]:
    _spools_call(SPOOLS.delete, user, num)
    return {"deleted": num}


@app.put("/spoolman/api/v1/spool/{num}/use")
def spools_use(num: int, req: SpoolUse, user: str = Depends(_spool_user)) -> dict[str, Any]:
    return _spools_call(SPOOLS.use, user, num, req.use_weight, req.use_length)


@app.get("/api/pairing")
async def pairing(request: Request, url: str | None = None, remote: str | None = None, acct: Account = Depends(auth)) -> dict[str, Any]:
    """Pairing code for the app (issue #10), so nobody needs the command line or the container log.
    Addresses: query > PRINTSHARE_URL / HA server_url (remote: PRINTSHARE_REMOTE_URL / HA remote_url) >
    the address this page was opened with. Needs the token like every /api endpoint - the code contains it."""
    _local_only(acct)
    import segno

    from . import bootstrap
    from .cli import pairing_link
    configured = await asyncio.to_thread(bootstrap.server_url) if url is None else ""
    home = (url if url is not None else configured or str(request.base_url)).strip().rstrip("/")
    away = (remote if remote is not None else bootstrap.remote_url()).strip().rstrip("/")
    if not home:
        raise HTTPException(400, "url is required")
    hosts = {}
    for u, name in ((home, "url"), (away, "remote")):
        if not u:
            continue
        try:
            parts = urlsplit(u)
            parts.port                       # raises ValueError for a broken port
        except ValueError:
            parts = None
        if not parts or parts.scheme not in ("http", "https") or not parts.hostname or re.search(r"\s", u) \
                or parts.query or parts.fragment:
            raise HTTPException(400, f"{name} must look like http://192.168.1.10:8484 or https://name:port")
        hosts[name] = parts.hostname.lower()
    warnings = []
    host = hosts["url"]
    if host in ("localhost", "::1", "0.0.0.0") or host.startswith("127."):
        warnings.append("localhost")          # the phone can't reach the server's own loopback address
    if request.headers.get("x-ingress-path") or "/api/hassio_ingress/" in home:
        warnings.append("ingress")            # Home Assistant ingress: not reachable for the app
    link = pairing_link(home, acct.settings.api_token, away)
    svg = segno.make(link, error="m").svg_inline(scale=5, border=2, light="#fff", omitsize=True)  # viewBox: scales in CSS
    return {"link": link, "svg": svg, "url": home, "remote_url": away, "token": acct.settings.api_token,
            "configured": bool(configured), "warnings": warnings}


# ---------- printers ----------
def printer_kind(state: str | None) -> str:
    """Normalise Moonraker/SDCP states for the app (same buckets for every adapter)."""
    s = (state or "").lower()
    if not s:
        return "unknown"
    if s in ("paused", "unloading_paused", "attention"):  # attention: Prusa waits for the user
        return "paused"
    if s in ("idle", "standby", "ready"):
        return "idle"
    if s in ("completed", "complete"):
        return "done"
    if s in ("stopped", "cancelled"):
        return "stopped"
    if s in ("error", "offline"):
        return "error"
    return "active"


@app.get("/api/printers")
def printers(acct: Account = Depends(auth)) -> list[dict[str, Any]]:
    return [_printer_json(acct, p.id) for p in acct.settings.printers]


def _printer_json(acct: Account, printer_id: str) -> dict[str, Any]:
    p = _printer(acct, printer_id)
    return {"id": p.id, "name": p.name or p.id, "type": p.type, "machine": p.slicing.machine,
            # DO-01: the app shows the leveling switch only where it works per print
            "leveling": p.auto_leveling if p.type in LEVELING_TYPES else None,
            # issue #9: a smart plug is set up -> the app offers "switch on" while the printer is off
            "power": (pw := plug.load(acct.settings.config_dir, p.id)) is not None,
            # 0.46.0: the plug switches the printer on for a start with wake=true (OrcaSlicer, and the apps since 0.50.0)
            "auto_on": bool(pw and pw.auto_on),
            "cosmos": p.slicing.machine_preset == "cosmos",
            # docs/BRIDGE.md: reached through a bridge at home (the app uses these endpoints instead of the Wi-Fi)
            "bridge": p.bridge}


def _defaults(acct: "Account", printer: PrinterConfig, process: str) -> dict[str, Any]:
    s = printer.slicing
    proc = user_profiles.resolve_preset(_library(), acct.settings.config_dir or None, "process", process,
                                        s.process_overrides if process == s.process else None)
    support = "off"
    if str(proc.get("enable_support", "0")) == "1":
        support = "tree" if str(proc.get("support_type", "")).startswith("tree") else "normal"
    brim = next((k for k, v in BRIM_TYPES.items() if v == proc.get("brim_type")), "auto")
    try:
        infill = int(str(proc.get("sparse_infill_density", "")).rstrip("%"))
    except ValueError:
        infill = None
    try:
        walls = int(proc.get("wall_loops"))
    except (TypeError, ValueError):
        walls = None
    try:  # mm; a percentage of the nozzle (e.g. "100%") gives null, the apps assume ~0.45 mm then
        line_width = float(proc.get("sparse_infill_line_width"))
    except (TypeError, ValueError):
        line_width = None
    return {"filament": s.filament, "process": process, "bed_type": s.bed_type,
            "supports": support, "brim": brim, "infill": infill, "walls": walls,
            # Orca reads the legacy "zig-zag" as rectilinear (PrintConfig handle_legacy); Elegoo CC presets still use it
            "infill_pattern": {"zig-zag": "rectilinear"}.get(pat := proc.get("sparse_infill_pattern") or None, pat),
            "infill_line_width": line_width or None,
            "layer_height": proc.get("layer_height")}


def _own_presets(acct: "Account", printer: PrinterConfig, kind: str, lib: ProfileLibrary) -> list[str]:
    """Uploaded presets of `kind` that fit this printer (its system base or its own uploaded printer preset)."""
    machines = [printer.slicing.machine]
    if printer.slicing.machine_file:
        try:
            machines.append(json.loads(Path(printer.slicing.machine_file).read_text(encoding="utf-8")).get("name"))
        except (OSError, ValueError):
            pass
    return user_profiles.compatible_user_presets(lib, acct.settings.config_dir or None, kind, [m for m in machines if m])


@app.get("/api/printers/{printer_id}/options")
async def options(printer_id: str, process: str | None = None, acct: Account = Depends(auth)) -> dict[str, Any]:
    printer = _printer(acct, printer_id)
    if acct.settings.config_dir and not process:     # first load of the prepare screen, not a quality change
        await ORCA_SYNC.before_prepare(acct.settings.config_dir)   # newest own presets from Orca Cloud (0.45.0)
    lib = await asyncio.to_thread(_library)
    machine = printer.slicing.machine
    materials, processes = await asyncio.gather(
        asyncio.to_thread(lib.compatible, "filament", machine),
        asyncio.to_thread(lib.compatible, "process", machine))
    # uploaded quality/material presets (#2, later Orca Cloud #7) come first, marked as own
    own_m, own_p = await asyncio.gather(
        asyncio.to_thread(_own_presets, acct, printer, "filament", lib),
        asyncio.to_thread(_own_presets, acct, printer, "process", lib))
    materials = own_m + [m for m in materials if m not in own_m]
    processes = own_p + [p for p in processes if p not in own_p]
    # configured presets are always offered, even if Orca doesn't list them as compatible
    for name, names in ((printer.slicing.filament, materials), (printer.slicing.process, processes)):
        if name not in names:
            names.insert(0, name)
    try:
        defaults = await asyncio.to_thread(_defaults, acct, printer, process or printer.slicing.process)
    except ProfileError as e:
        raise HTTPException(400, str(e))
    return {"printer": printer.id, "materials": materials, "processes": processes,
            "own": {"materials": own_m, "processes": own_p},
            "plates": PLATES, "supports": ["off", *SUPPORT_TYPES], "brims": list(BRIM_TYPES),
            "infill_patterns": list(INFILL_PATTERNS), "defaults": defaults}


@app.get("/api/printers/{printer_id}/status")
async def status(printer_id: str, acct: Account = Depends(auth)) -> dict[str, Any]:
    if _via_bridge(acct, printer_id):
        st = await _forward(acct, printer_id, "printer.status")
        _remember_lanes(acct, printer_id, st)
        return st
    _local_only(acct)
    printer = _printer(acct, printer_id)
    try:
        st = await get_adapter(printer).status()
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"printer not reachable: {e}")
    _log_temperatures(printer_id, st)
    _remember_lanes(acct, printer_id, st)
    out = {**st, "kind": printer_kind(st.get("state"))}
    watch_cfg = fw.load_config(settings)
    if watch_cfg.configured:
        out["watch"] = WATCHER.state(printer_id, watch_cfg)     # AI failure detection (0.23.0)
    return out


# ---------- last known lanes (0.50.0): slots can be chosen while the printer is off ----------
KNOWN_LANES_DIR = "printer-lanes"


def _known_lanes_file(acct: Account, printer_id: str) -> Path | None:
    if not acct.settings.config_dir or not re.fullmatch(r"[A-Za-z0-9_.-]+", printer_id):
        return None
    return Path(acct.settings.config_dir) / KNOWN_LANES_DIR / f"{printer_id}.json"


def _remember_lanes(acct: Account, printer_id: str, st: Any) -> None:
    """Keep the lanes of every status that has some; a printer without a filament system never writes the file."""
    lanes = st.get("lanes") if isinstance(st, dict) else None
    path = _known_lanes_file(acct, printer_id)
    if not lanes or path is None:
        return
    try:
        old = json.loads(path.read_text())
    except (OSError, ValueError):
        old = None
    now = time.time()
    if old and old.get("lanes") == lanes and now - float(old.get("seen_at") or 0) < 60:
        return                                          # the printers tab asks every few seconds
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"lanes": lanes, "seen_at": now}))
        tmp.replace(path)
    except OSError:
        pass


def _known_lanes(acct: Account, printer_id: str) -> dict[str, Any] | None:
    path = _known_lanes_file(acct, printer_id)
    try:
        data = json.loads(path.read_text()) if path else None
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and isinstance(data.get("lanes"), list) else None


@app.get("/api/printers/{printer_id}/lanes")
async def printer_lanes(printer_id: str, acct: Account = Depends(auth)) -> dict[str, Any]:
    """The printer's lanes (slots) for the slot choice: live when it answers, else the last ones seen (`live` false,
    `seen_at` = when). `lanes` is empty for printers without a filament system and before the first status."""
    _printer(acct, printer_id)
    try:
        st = await asyncio.wait_for(status(printer_id, acct), 10)
        return {"lanes": st.get("lanes") or [], "live": True, "seen_at": time.time(), "kind": st.get("kind")}
    except Exception:  # noqa: BLE001 - off, unreachable, phone-only printer in the cloud, bridge offline
        known = _known_lanes(acct, printer_id) or {}
        return {"lanes": known.get("lanes") or [], "live": False, "seen_at": known.get("seen_at"), "kind": "offline"}


def _log_temperatures(printer_id: str, st: dict[str, Any]) -> None:
    heaters = st.get("heaters") or {}
    if not heaters:
        return
    log = TEMP_LOG.setdefault(printer_id, deque(maxlen=TEMP_LOG_SECONDS // 4))
    now = time.time()
    if log and now - log[-1][0] < 4:
        return
    log.append((now, {h: (v.get("actual"), v.get("target")) for h, v in heaters.items() if v.get("actual") is not None}))


# ---------- time-lapse (0.32.0, own servers and bridges) ----------
async def _tl_status(printer_id: str) -> dict[str, Any] | None:
    try:
        return await get_adapter(settings.printer(printer_id)).status()
    except Exception:  # noqa: BLE001
        return None


async def _tl_snapshot(printer_id: str) -> bytes:
    source = await _camera(Account("local", settings), printer_id)
    jpeg = await cam.snapshot(source)
    return await asyncio.to_thread(cam.scale, jpeg, 1280, 82)


async def _tl_state(rec) -> None:
    job = JOBS.get(rec.job)
    if job is not None:
        job["timelapse"] = {"state": rec.state, "frames": rec.frames, "error": rec.error}
    if rec.cloud_job:
        await BRIDGE_CLIENT.event("timelapse.state", {"job": rec.cloud_job, "state": rec.state, "frames": rec.frames,
                                                      "error": rec.error})


async def _tl_upload(rec) -> None:
    await BRIDGE_CLIENT.upload_timelapse(rec.cloud_job, Path(rec.out))


TIMELAPSE = TimelapseRecorder(lambda: settings.work_dir, _tl_status, _tl_snapshot, lambda s: printer_kind(s),
                              on_state=_tl_state, upload=_tl_upload)


# ---------- AI failure detection with the Obico ML API (0.23.0, own servers only) ----------
WATCHER = fw.FailureWatcher(lambda: settings, get_adapter, printer_kind)


@app.get("/api/detect/frame/{token}.jpg")
def detect_frame(token: str) -> Response:
    """A camera frame for the ML API (one-time address, 60 s; the random token is the secret, no key in its logs)."""
    data = WATCHER.frame(token) if not settings.cloud and re.fullmatch(r"[A-Za-z0-9_-]{16,64}", token) else None
    if data is None:
        raise HTTPException(404, "no such frame")
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


class FailureDetectionSettings(BaseModel):
    ml_url: str = Field(..., max_length=300)
    ml_token: str | None = Field(None, max_length=300)        # None = keep
    server_url: str | None = Field(None, max_length=300)
    interval: int = Field(15, ge=5, le=300)
    sensitivity: str = Field("medium", pattern="^(low|medium|high)$")
    action: str = Field("notify", pattern="^(notify|pause)$")


def _watch_home(acct: Account) -> None:
    if acct.cloud or settings.cloud:
        raise HTTPException(409, "failure detection needs your own PocketPrint3D server with camera access")


@app.get("/api/failure-detection/config")
def failure_config(acct: Account = Depends(auth)) -> dict[str, Any]:
    _watch_home(acct)
    cfg = fw.load_config(settings)
    return {"configured": cfg.configured, "ml_url": cfg.ml_url or None, "token_set": bool(cfg.ml_token),
            "server_url": cfg.server_url or None, "interval": cfg.interval, "sensitivity": cfg.sensitivity,
            "action": cfg.action}


def _http_url(u: str) -> str:
    u = u.strip().rstrip("/")
    parts = urlsplit(u)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.query or parts.fragment:
        raise HTTPException(400, f"not an address: {u!r} (e.g. http://192.168.1.10:3333)")
    return u


@app.put("/api/failure-detection/config")
async def failure_config_set(req: FailureDetectionSettings, acct: Account = Depends(auth)) -> dict[str, Any]:
    """Saves after a real test: the ML API has to fetch and check a test image from this server."""
    _watch_home(acct)
    old = fw.load_config(settings)
    cfg = fw.WatchConfig(_http_url(req.ml_url), old.ml_token if req.ml_token is None else req.ml_token.strip(),
                         _http_url(req.server_url) if req.server_url else old.server_url,
                         req.interval, req.sensitivity, req.action)
    if not cfg.server_url:
        raise HTTPException(400, "enter this server's address as the ML API container reaches it (e.g. http://192.168.1.10:8484)")
    from PIL import Image
    buf = __import__("io").BytesIO()
    Image.new("RGB", (320, 240), (90, 90, 90)).save(buf, "JPEG")
    try:
        detections = await WATCHER.detect(cfg, buf.getvalue())
    except RuntimeError as e:
        raise HTTPException(400, str(e))
    fw.save_config(settings, cfg)
    return {**failure_config(acct), "test": {"detections": len(detections)}}


@app.delete("/api/failure-detection/config")
def failure_config_delete(acct: Account = Depends(auth)) -> dict[str, Any]:
    _watch_home(acct)
    fw.save_config(settings, None)
    return {"configured": fw.load_config(settings).configured}


@app.get("/api/printers/{printer_id}/watch/frame")
def watch_frame(printer_id: str, acct: Account = Depends(auth)) -> Response:
    _watch_home(acct)
    _printer(acct, printer_id)
    w = WATCHER.watches.get(printer_id)
    if w is None or w.frame is None:
        raise HTTPException(404, "no frame yet")
    return Response(w.frame, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@app.post("/api/printers/{printer_id}/watch/mute")
async def watch_mute(printer_id: str, acct: Account = Depends(auth)) -> dict[str, Any]:
    """'False alarm': no more alerts for the rest of this print."""
    if _via_bridge(acct, printer_id):
        return await _forward(acct, printer_id, "watch.mute")
    _watch_home(acct)
    _printer(acct, printer_id)
    WATCHER.mute(printer_id)
    return WATCHER.state(printer_id, fw.load_config(settings))


# ---------- printer control (issue #5) ----------
# ---------- power: smart plug through Home Assistant (issue #9) ----------
class PowerSwitch(BaseModel):
    on: bool


class PowerSettings(BaseModel):
    url: str = ""
    token: str | None = None      # None = keep the stored token, "" = remove it
    entity: str = ""
    auto_on: bool | None = None   # 0.46.0: switch on for "Upload and Print" from OrcaSlicer; None = keep


def _power_cfg(acct: "Account", printer_id: str, body: PowerSettings | None = None) -> plug.PowerConfig:
    """Stored settings, or the ones being edited on the web page (token kept unless a new one is given)."""
    _printer(acct, printer_id)
    stored = plug.load(acct.settings.config_dir, printer_id)
    if body is None:
        if stored is None:
            raise HTTPException(404, "no power switch set up for this printer")
        return stored
    token = body.token if body.token is not None else (stored.token if stored else "")
    auto_on = body.auto_on if body.auto_on is not None else bool(stored and stored.auto_on)
    return plug.PowerConfig(url=body.url.strip().rstrip("/"), token=token.strip(), entity=body.entity.strip(),
                            auto_on=auto_on)


async def _power_call(coro_fn):
    try:
        return await coro_fn()
    except plug.PowerError as e:
        raise HTTPException(502, str(e))


@app.get("/api/printers/{printer_id}/power")
async def power_state(printer_id: str, acct: Account = Depends(auth)) -> dict[str, Any]:
    if _via_bridge(acct, printer_id):
        return await _forward(acct, printer_id, "printer.power")
    _local_only(acct)
    _printer(acct, printer_id)
    cfg = plug.load(acct.settings.config_dir, printer_id)
    if cfg is None:
        return {"available": False, "state": None}
    try:
        state = await plug.get_power(cfg).state()
        return {"available": True, "state": state, "error": None}
    except plug.PowerError as e:
        return {"available": True, "state": "unknown", "error": str(e)}


@app.post("/api/printers/{printer_id}/power")
async def power_switch(printer_id: str, req: PowerSwitch, acct: Account = Depends(auth)) -> dict[str, Any]:
    if _via_bridge(acct, printer_id):
        return await _forward(acct, printer_id, "printer.power", on=req.on)
    _local_only(acct)
    cfg = _power_cfg(acct, printer_id)
    if not req.on:
        # never cut the power of a running print - checked here, not only in the app
        try:
            state = (await get_adapter(_printer(acct, printer_id)).status()).get("state")
        except Exception:  # noqa: BLE001 - printer unreachable: it can't be printing
            state = None
        if printer_kind(state) in ("active", "paused"):
            raise HTTPException(409, "the printer is printing - it can't be switched off now")
    await _power_call(lambda: plug.get_power(cfg).turn(req.on))
    return {"ok": True, "state": "on" if req.on else "off"}


@app.get("/api/printers/{printer_id}/power/config")
def power_config(printer_id: str, acct: Account = Depends(auth)) -> dict[str, Any]:
    _local_only(acct)
    _printer(acct, printer_id)
    cfg = plug.load(acct.settings.config_dir, printer_id)
    return {"configured": cfg is not None, "addon": bool(os.environ.get("SUPERVISOR_TOKEN")),
            **(cfg or plug.PowerConfig()).public()}


@app.put("/api/printers/{printer_id}/power/config")
async def set_power_config(printer_id: str, req: PowerSettings, acct: Account = Depends(auth)) -> dict[str, Any]:
    _local_only(acct)
    cfg = _power_cfg(acct, printer_id, req)
    try:
        plug.get_power(cfg)._domain()            # address, token and entity format checked before saving
    except plug.PowerError as e:
        raise HTTPException(400, str(e))
    plug.save(acct.settings.config_dir, printer_id, cfg)
    return power_config(printer_id, acct)


@app.delete("/api/printers/{printer_id}/power/config")
def delete_power_config(printer_id: str, acct: Account = Depends(auth)) -> dict[str, Any]:
    _local_only(acct)
    _printer(acct, printer_id)
    plug.save(acct.settings.config_dir, printer_id, None)
    return power_config(printer_id, acct)


@app.post("/api/printers/{printer_id}/power/test")
async def power_test(printer_id: str, req: PowerSettings, acct: Account = Depends(auth)) -> dict[str, Any]:
    _local_only(acct)
    cfg = _power_cfg(acct, printer_id, req)
    try:
        return {"ok": True, **(await plug.get_power(cfg).test())}
    except plug.PowerError as e:
        return {"ok": False, "error": str(e)}


@app.post("/api/printers/{printer_id}/power/entities")
async def power_entities(printer_id: str, req: PowerSettings, acct: Account = Depends(auth)) -> list[dict[str, Any]]:
    _local_only(acct)
    cfg = _power_cfg(acct, printer_id, req)
    try:
        return await plug.get_power(cfg).entities()
    except plug.PowerError as e:
        raise HTTPException(502, str(e))


@app.get("/api/printers/{printer_id}/controls")
async def printer_controls(printer_id: str, acct: Account = Depends(auth)) -> dict[str, Any]:
    if _via_bridge(acct, printer_id):
        return await _forward(acct, printer_id, "printer.controls")
    _local_only(acct)
    adapter = get_adapter(_printer(acct, printer_id))
    if not hasattr(adapter, "controls"):
        return {"heaters": [], "fans": [], "lights": [], "speed": None, "history": False}
    try:
        return await adapter.controls()
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"printer not reachable: {e}")


class Adjustment(BaseModel):
    kind: str                     # heater | fan | light | speed
    id: str = ""
    value: float | bool
    confirm: bool = False


@app.post("/api/printers/{printer_id}/adjust")
async def adjust(printer_id: str, req: Adjustment, acct: Account = Depends(auth)) -> dict[str, Any]:
    if _via_bridge(acct, printer_id):
        return await _forward(acct, printer_id, "printer.adjust", kind=req.kind, id=req.id, value=req.value,
                              confirm=req.confirm)
    _local_only(acct)
    adapter = get_adapter(_printer(acct, printer_id))
    caps = await printer_controls(printer_id, acct)
    value = req.value
    if req.kind == "heater":
        heater = next((h for h in caps.get("heaters") or [] if h["id"] == req.id), None)
        if heater is None:
            raise HTTPException(400, f"no heater {req.id!r} on this printer")
        if not 0 <= float(value) <= float(heater["max"]):
            raise HTTPException(400, f"{req.id} target must be 0-{heater['max']:g} °C")
    elif req.kind == "fan":
        if not any(f["id"] == req.id for f in caps.get("fans") or []):
            raise HTTPException(400, f"no fan {req.id!r} on this printer")
        if not 0 <= float(value) <= 100:
            raise HTTPException(400, "fan speed must be 0-100 %")
    elif req.kind == "light":
        if not any(li["id"] == req.id for li in caps.get("lights") or []):
            raise HTTPException(400, f"no light {req.id!r} on this printer")
        value = bool(value)
    elif req.kind == "speed":
        sp = caps.get("speed") or {}
        v = int(value)
        if not sp or (sp.get("modes") and v not in sp["modes"]) or \
                (not sp.get("modes") and not sp.get("min", 10) <= v <= sp.get("max", 300)):
            raise HTTPException(400, "speed not supported by this printer")
    else:
        raise HTTPException(400, "kind must be heater, fan, light or speed")
    # NF-05 / issue #5: nothing that could spoil a running print without an explicit confirmation
    risky = req.kind == "heater" or (req.kind == "fan" and float(value) == 0)
    if risky and not req.confirm:
        try:
            state = (await adapter.status()).get("state")
        except Exception:  # noqa: BLE001
            state = None
        if printer_kind(state) in ("active", "paused"):
            raise HTTPException(409, "a print is running - confirm this change (confirm=true)")
    try:
        await adapter.adjust(req.kind, req.id, value)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"printer not reachable: {e}")
    return {"ok": True}


# ---------- filament per slot: load / unload / what is in it (Bambu AMS first) ----------
class FilamentRequest(BaseModel):
    action: str                        # load | unload | set
    slot: int | None = None            # tool number of the slot (AMS tray 0-15, Bambu external spool 254)
    material: str | None = None        # set: one of /filament materials ("PLA", "PETG" …)
    color: str | None = None           # set: "#RRGGBB"
    temp: int | None = Field(default=None, ge=150, le=320)   # load/unload: nozzle °C (default: the slot's material)
    confirm: bool = False


@app.get("/api/printers/{printer_id}/filament")
async def filament_info(printer_id: str, acct: Account = Depends(auth)) -> dict[str, Any]:
    """What the app's filament menu can do for this printer, with its slots and the materials to choose from."""
    if _via_bridge(acct, printer_id):
        return await _forward(acct, printer_id, "printer.filament.info")
    _local_only(acct)
    adapter = get_adapter(_printer(acct, printer_id))
    caps = adapter.filament_caps() if hasattr(adapter, "filament_caps") else {}
    if not caps:
        return {"supported": False, "slots": [], "materials": [], "load": False, "unload": False, "set": False}
    try:
        st = await adapter.status()
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"printer not reachable: {e}")
    slots = list(st.get("lanes") or [])
    if caps.get("external") and st.get("external"):
        slots.append(st["external"])
    return {"supported": True, **caps, "slots": slots, "materials": filament_mod.materials_json(),
            "busy": printer_kind(st.get("state")) in ("active", "paused")}


@app.post("/api/printers/{printer_id}/filament")
async def filament_action(printer_id: str, req: FilamentRequest, acct: Account = Depends(auth)) -> dict[str, Any]:
    """Load / unload filament or set what is in a slot. Loading and unloading heat the nozzle and move filament: never
    while a print runs, and only with confirm=true."""
    if _via_bridge(acct, printer_id):
        return await _forward(acct, printer_id, "printer.filament", **req.model_dump())
    _local_only(acct)
    if req.action not in filament_mod.ACTIONS:
        raise HTTPException(400, f"action must be one of {', '.join(filament_mod.ACTIONS)}")
    adapter = get_adapter(_printer(acct, printer_id))
    caps = adapter.filament_caps() if hasattr(adapter, "filament_caps") else {}
    if not caps.get(req.action):
        raise HTTPException(400, f"this printer can't {req.action} filament from PocketPrint3D")
    if req.action == "set":
        if filament_mod.material(req.material) is None:
            raise HTTPException(400, "choose a material from the list")
        if filament_mod.colour(req.color) is None:
            raise HTTPException(400, "color must be #RRGGBB")
    elif req.action == "load" and req.slot is None:
        raise HTTPException(400, "which slot to load?")
    try:
        st = await adapter.status()
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"printer not reachable: {e}")
    if req.action in ("load", "unload"):
        if printer_kind(st.get("state")) in ("active", "paused"):
            raise HTTPException(409, "a print is running - load or unload filament when it is over")
        if not req.confirm:
            raise HTTPException(409, "loading and unloading heat the nozzle - confirm (confirm=true)")
    if req.slot is not None:
        known = {x.get("tool") for x in (st.get("lanes") or []) + ([st["external"]] if st.get("external") else [])}
        if req.slot not in known:
            raise HTTPException(400, "unknown slot")
    try:
        return {"ok": True, **await adapter.filament(req.action, req.slot, req.material, req.color, req.temp)}
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"printer not reachable: {e}")


# ---------- moving by hand: home, jog, extrude, filament, macros (0.43.0, printshare/motion.py) ----------
class MotionRequest(BaseModel):
    action: str                                          # home | jog | extrude | load | unload | motors_off | macro
    axis: str | None = Field(default=None, max_length=3)  # home: X/Y/Z/XYZ, jog: X/Y/Z
    distance: float | None = None                        # jog / extrude: mm, negative = back / retract
    macro: str | None = Field(default=None, max_length=80)
    temp: int | None = Field(default=None, ge=170, le=300)  # load / unload: nozzle °C …
    material: str | None = Field(default=None, max_length=20)  # … or the material's load temperature
    slot: int | None = Field(default=None, ge=0, le=255)    # load on printers with slots (Bambu AMS / external 254)
    confirm: bool = False


async def _motion_caps(adapter) -> dict[str, Any]:
    if not hasattr(adapter, "motion"):
        return {}
    caps = adapter.motion()
    return (await caps) if asyncio.iscoroutine(caps) else caps


@app.get("/api/printers/{printer_id}/motion")
async def motion_info(printer_id: str, acct: Account = Depends(auth)) -> dict[str, Any]:
    """What can be moved by hand on this printer (the app's "Bedienen" page)."""
    if _via_bridge(acct, printer_id):
        return await _forward(acct, printer_id, "printer.motion.info")
    _local_only(acct)
    adapter = get_adapter(_printer(acct, printer_id))
    try:
        caps = await _motion_caps(adapter)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"printer not reachable: {e}")
    return {"supported": bool(caps), "home": [], "jog": None, "extrude": False, "load": False, "unload": False,
            "filament_temp": False, "load_slots": None, "motors_off": False, "macros": [],
            "materials": filament_mod.materials_json(), **caps}


@app.post("/api/printers/{printer_id}/motion")
async def motion_action(printer_id: str, req: MotionRequest, acct: Account = Depends(auth)) -> dict[str, Any]:
    """Move the printer by hand. Never while a print runs. Filament routines and macros heat or run on their own:
    only with confirm=true."""
    if _via_bridge(acct, printer_id):
        return await _forward(acct, printer_id, "printer.motion", **req.model_dump())
    _local_only(acct)
    adapter = get_adapter(_printer(acct, printer_id))
    axis = (req.axis or "").upper() or None
    try:
        caps = await _motion_caps(adapter)
        motion_mod.check(caps, req.action, axis, req.distance, req.macro, req.slot)
    except motion_mod.MotionError as e:
        raise HTTPException(400, str(e))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"printer not reachable: {e}")
    if req.action in ("load", "unload", "macro") and not req.confirm:
        raise HTTPException(409, "this runs on its own and may heat the nozzle - confirm (confirm=true)")
    temp = req.temp
    if req.action in ("load", "unload") and temp is None:
        m = filament_mod.material(req.material) if req.material else None
        if req.material and m is None:
            raise HTTPException(400, "choose a material from the list")
        temp = m.load_temp if m else motion_mod.DEFAULT_TEMP
    try:
        st = await adapter.status()
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"printer not reachable: {e}")
    if printer_kind(st.get("state")) in ("active", "paused"):
        raise HTTPException(409, "a print is running - move the printer when it is over")
    try:
        return {"ok": True, **await adapter.move(req.action, axis, req.distance, req.macro, temp=temp, slot=req.slot)}
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, str(e) if "refused" in str(e) else f"printer not reachable: {e}")


# ---------- spools by NFC chip and per slot, NFC readers at the printer (0.38.0, printshare/spooltags.py) ----------
_SPOOLTAGS: spooltags_mod.SpoolTags | None = None
_SPOOLTAGS_LOCK = threading.Lock()


def _tags() -> spooltags_mod.SpoolTags:
    """One store: next to the cloud database, or in the home server's config folder (owner "local")."""
    global _SPOOLTAGS
    # endpoints run in parallel threads: the web app asks several printers at once on the first page view
    with _SPOOLTAGS_LOCK:
        if _SPOOLTAGS is None:
            base = Path(settings.cloud_db).parent if settings.cloud else Path(settings.config_dir or ".")
            _SPOOLTAGS = spooltags_mod.SpoolTags(base / "spooltags.db")
    return _SPOOLTAGS


def _tag_call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except spooltags_mod.TagError as e:
        raise HTTPException(400, str(e))


class TagLink(BaseModel):
    spool: int = Field(ge=1)


class SlotSpool(BaseModel):
    spool: int | None = Field(default=None, ge=1)     # None = no spool in this slot


class ReaderScan(BaseModel):
    slot: int = Field(ge=0, le=255)       # tool number of the slot (Bambu external spool: 254)
    uid: str                              # the chip number, hex
    printer: str | None = None            # only with the server's own token (a reader key names its printer)


@app.get("/api/spool-tags")
def spool_tags_list(acct: Account = Depends(auth)) -> list[dict[str, Any]]:
    """All chips linked to a spool."""
    return _tags().links(acct.id)


@app.get("/api/spool-tags/{uid}")
def spool_tag(uid: str, acct: Account = Depends(auth)) -> dict[str, Any]:
    """The spool of a chip - null if the chip isn't linked yet (the app then asks "which spool is this?")."""
    u = _tag_call(spooltags_mod.normalize_uid, uid)
    return {"uid": u, "spool": _tags().spool_for(acct.id, u)}


@app.put("/api/spool-tags/{uid}")
def spool_tag_link(uid: str, req: TagLink, acct: Account = Depends(auth)) -> dict[str, Any]:
    """Link a chip to a spool (a reader that already saw the chip in a slot puts the spool there). The spool number is
    the one of the spool list the app uses: the cloud account's spools or the user's own Spoolman."""
    return _tag_call(_tags().link, acct.id, uid, req.spool)


@app.delete("/api/spool-tags/{uid}")
def spool_tag_unlink(uid: str, acct: Account = Depends(auth)) -> dict[str, Any]:
    return {"deleted": _tag_call(_tags().unlink, acct.id, uid)}


def _cloud_spool(acct: Account, spool: int) -> dict[str, Any]:
    try:
        return SPOOLS.get(acct.id, spool)
    except accounts.AccountError as e:
        raise HTTPException(e.status, str(e))


@app.get("/api/printers/{printer_id}/slot-spools")
def slot_spools(printer_id: str, acct: Account = Depends(auth)) -> dict[str, Any]:
    """Spool per slot ({tool: {spool, source, updated}}) and what NFC readers saw last ({tool: {uid, spool, at}})."""
    _printer(acct, printer_id)
    return {"slots": _tags().slots(acct.id, printer_id), "scans": _tags().scans(acct.id, printer_id)}


@app.put("/api/printers/{printer_id}/slot-spools/{tool}")
async def slot_spool_set(printer_id: str, tool: int, req: SlotSpool, acct: Account = Depends(auth)) -> dict[str, Any]:
    """Put a spool into a slot (or none). With cloud spools the printer's slot gets the spool's material and colour."""
    _printer(acct, printer_id)
    if not 0 <= tool <= 255:
        raise HTTPException(400, "slot must be 0-255")
    _tags().set_slot(acct.id, printer_id, tool, req.spool, "app")
    synced = await _sync_slot(acct, printer_id, tool, req.spool) if req.spool else False
    return {"slots": _tags().slots(acct.id, printer_id), "printer_set": synced}


def _spool_source(acct: Account) -> str:
    """"cloud" or "spoolman" - what spool numbers of this account mean (a home server has only Spoolman)."""
    chosen = spool_source.load(acct.settings.config_dir).get("source")
    if not acct.cloud:
        return "spoolman"
    return chosen if chosen in spool_source.SOURCES else "cloud"


async def _sync_slot(acct: Account, printer_id: str, tool: int, spool: int) -> bool:
    """Tell the printer what is in the slot (Bambu: ams_filament_setting): material and colour from the cloud spools,
    or from the user's Spoolman - read by this home server / bridge, or asked of the bridge the printer sits behind
    (the cloud can't reach a Spoolman at home). Never fails the caller."""
    try:
        if acct.cloud and _spool_source(acct) == "spoolman":
            if not _via_bridge(acct, printer_id):
                return False                                  # printer on the phone's Wi-Fi: the app tells it
            r = await _forward(acct, printer_id, "printer.slot.sync", tool=tool, spool=spool)
            return bool((r or {}).get("printer_set"))
        if acct.cloud:
            if SPOOLS is None:
                return False
            f = _cloud_spool(acct, spool).get("filament") or {}
            material, colour = f.get("material"), f.get("color_hex")
        else:
            url = spool_source.spoolman_url(acct.settings.config_dir)
            if not url:
                return False
            info = await spool_source.fetch_spool(url, spool)
            material, colour = info["material"], info["color"]
        m, col = filament_mod.material(material), filament_mod.colour(colour)
        if m is None or col is None:
            return False
        await filament_action(printer_id, FilamentRequest(action="set", slot=tool, material=m.name, color="#" + col), acct)
        return True
    except Exception:  # noqa: BLE001 - the assignment stands even if the printer can't be told
        return False


class SpoolSourceRequest(BaseModel):
    source: str                          # cloud | spoolman
    spoolman_url: str | None = None      # the user's own Spoolman (home server: stored; cloud: passed to the bridges)


@app.get("/api/spool-source")
def spool_source_get(acct: Account = Depends(auth)) -> dict[str, Any]:
    """Where this account keeps its spools, and whether this server reaches a Spoolman itself (home server / bridge)."""
    url = None if acct.cloud else spool_source.spoolman_url(acct.settings.config_dir)
    return {"source": _spool_source(acct), "spoolman_url": url, "server_reaches_spoolman": bool(url)}


@app.put("/api/spool-source")
async def spool_source_set(req: SpoolSourceRequest, acct: Account = Depends(auth)) -> dict[str, Any]:
    """The app's choice (Settings → Spoolman). A home server stores its Spoolman address; a cloud account passes it to
    its online bridges, so they can tell printers what is in a slot when an NFC reader reports a spool."""
    if req.source not in spool_source.SOURCES:
        raise HTTPException(400, "source must be cloud or spoolman")
    if not acct.cloud and req.source != "spoolman":
        raise HTTPException(400, "a home server keeps spools in Spoolman")
    url = None
    if req.spoolman_url:
        try:
            url = spool_source.check_url(req.spoolman_url)
        except ValueError as e:
            raise HTTPException(400, str(e))
    bridges_set = 0
    if acct.cloud:
        spool_source.save(acct.settings.config_dir, source=req.source)
        if url and BRIDGES is not None:
            for b in BRIDGES.list(acct.id):
                if not HUB.online(b["id"]):
                    continue
                try:
                    await bridge_call(acct, b["id"], "spoolman.config", {"url": url})
                    bridges_set += 1
                except HTTPException:
                    continue                                   # offline or an older bridge
    else:
        spool_source.save(acct.settings.config_dir, source="spoolman", spoolman_url=url)
    return {**spool_source_get(acct), "bridges_set": bridges_set}


@app.post("/api/spool-source/test")
async def spool_source_test(req: SpoolSourceRequest, acct: Account = Depends(auth)) -> dict[str, Any]:
    """Can this server reach that Spoolman? (Web page of an own server; the app tests from the phone.)"""
    if acct.cloud:
        raise HTTPException(409, "the cloud can't reach a Spoolman at home - the app or a bridge tests it")
    try:
        return await spool_source.check(spool_source.check_url(req.spoolman_url or ""))
    except (ValueError, RuntimeError) as e:
        raise HTTPException(400, str(e))


@app.get("/api/printers/{printer_id}/reader-key")
def reader_key_state(printer_id: str, request: Request, acct: Account = Depends(auth)) -> dict[str, Any]:
    """Is an NFC reader set up for this printer? (The key itself is shown only when it is created.)"""
    _printer(acct, printer_id)
    info = _tags().key_info(acct.id, printer_id)
    return {"enabled": info is not None, "url": _public_url(request) + "/api/reader/scan", **(info or {})}


@app.post("/api/printers/{printer_id}/reader-key")
def reader_key_create(printer_id: str, request: Request, acct: Account = Depends(auth)) -> dict[str, Any]:
    """A key for an NFC reader at this printer (ESP32 + PN5180): shown once, an older key stops working."""
    _printer(acct, printer_id)
    return {"enabled": True, "url": _public_url(request) + "/api/reader/scan",
            "key": _tags().create_key(acct.id, printer_id)}


@app.delete("/api/printers/{printer_id}/reader-key")
def reader_key_delete(printer_id: str, acct: Account = Depends(auth)) -> dict[str, Any]:
    return {"deleted": _tags().delete_key(acct.id, printer_id)}


@app.post("/api/reader/scan")
async def reader_scan(req: ReaderScan, request: Request) -> dict[str, Any]:
    """An NFC reader at the printer saw a chip in a slot. Auth: the printer's reader key (Bearer or X-Api-Key), or on a
    home server its token with `printer`. Known chip → the spool now sits in that slot (and the printer is told);
    unknown chip → remembered, the app offers to link it."""
    key = _token(request) or request.headers.get("x-api-key") or ""
    found = _tags().resolve_key(key)
    if found:
        owner, printer_id = found
        if settings.cloud:
            user = ACCOUNTS.user(owner) if ACCOUNTS is not None else None
            if user is None:
                raise HTTPException(403, "invalid reader key")
            acct = _user_account(user, "")
        else:
            acct = Account("local", settings)
    else:
        acct = auth(request)                                # home server token (or a logged-in session)
        if not req.printer:
            raise HTTPException(400, "printer is missing")
        printer_id = req.printer
    _printer(acct, printer_id)
    spool = _tag_call(_tags().scan, acct.id, printer_id, req.slot, req.uid)
    synced = await _sync_slot(acct, printer_id, req.slot, spool) if spool else False
    return {"known": spool is not None, "spool": spool, "printer_set": synced}


@app.get("/api/printers/{printer_id}/temperatures")
async def temperatures(printer_id: str, acct: Account = Depends(auth)) -> dict[str, Any]:
    """Temperature history: from the printer where it keeps one (Moonraker, OctoPrint), else what
    PocketPrint3D saw in the last 30 minutes of status queries."""
    if _via_bridge(acct, printer_id):
        return await _forward(acct, printer_id, "printer.temperatures")
    _local_only(acct)
    adapter = get_adapter(_printer(acct, printer_id))
    if hasattr(adapter, "temperature_history"):
        try:
            return {"series": await adapter.temperature_history(), "source": "printer"}
        except Exception:  # noqa: BLE001 - fall back to our own record
            pass
    now = time.time()
    series: dict[str, list] = {}
    for t, heaters in TEMP_LOG.get(printer_id, ()):
        for h, (actual, target) in heaters.items():
            series.setdefault(h, []).append([round(t - now), actual, target])
    return {"series": series, "source": "printshare"}


# ---------- camera (issue #3, DR-06): the app only talks to PocketPrint3D, also away from home ----------
async def _camera(acct: "Account", printer_id: str) -> cam.Camera:
    printer = _printer(acct, printer_id)
    adapter = get_adapter(printer)
    try:
        source = await cam.source_for(printer, adapter)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"camera not reachable: {e}")
    if source is None:
        raise HTTPException(404, "this printer has no camera")
    return source


@app.get("/api/printers/{printer_id}/camera")
async def camera_info(printer_id: str, acct: Account = Depends(auth)) -> dict[str, Any]:
    if _via_bridge(acct, printer_id):
        info = await _forward(acct, printer_id, "printer.camera")
        return {**info, "stream": False}            # through a bridge: still images only (BRIDGE.md section 11)
    _local_only(acct)
    try:
        return (await _camera(acct, printer_id)).info()
    except HTTPException as e:
        if e.status_code == 404:
            return {"available": False, "stream": False, "snapshot": False, "name": None}
        raise


@app.get("/api/printers/{printer_id}/camera/snapshot")
async def camera_snapshot(printer_id: str, w: int | None = None, acct: Account = Depends(auth)) -> Response:
    """Current camera image; `w` scales it down (thumbnails, mobile data)."""
    if _via_bridge(acct, printer_id):
        shot = await _forward(acct, printer_id, "printer.camera.snapshot", **({"w": w} if w else {}))
        try:
            jpeg = base64.b64decode(shot["jpeg"])
        except (KeyError, TypeError, ValueError):
            raise HTTPException(502, "the bridge sent no picture")
        return Response(jpeg, media_type="image/jpeg", headers={"Cache-Control": "no-store"})
    _local_only(acct)
    source = await _camera(acct, printer_id)
    try:
        jpeg = await cam.snapshot(source)
        if w:
            jpeg = await asyncio.to_thread(cam.scale, jpeg, max(160, min(w, 1920)))
    except cam.CameraError as e:
        raise HTTPException(502, str(e))
    return Response(jpeg, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@app.get("/api/printers/{printer_id}/camera/stream")
async def camera_stream(printer_id: str, acct: Account = Depends(auth)) -> StreamingResponse:
    """Live MJPEG from the printer, passed through (ends when the app closes the view)."""
    _local_only(acct)
    source = await _camera(acct, printer_id)
    try:
        content_type, chunks, close = await cam.open_stream(source)
    except cam.CameraError as e:
        raise HTTPException(502, str(e))

    async def body():
        try:
            async for chunk in chunks:
                yield chunk
        finally:
            await close()

    return StreamingResponse(body(), media_type=content_type, headers={"Cache-Control": "no-store"})


class ControlRequest(BaseModel):
    action: str
    confirm: bool = False


@app.post("/api/printers/{printer_id}/control")
async def control(printer_id: str, req: ControlRequest, acct: Account = Depends(auth)) -> dict[str, Any]:
    if _via_bridge(acct, printer_id):
        return await _forward(acct, printer_id, "printer.control", action=req.action, confirm=req.confirm)
    _local_only(acct)
    printer = _printer(acct, printer_id)
    if req.action not in CONTROL_ACTIONS:
        raise HTTPException(400, f"action must be one of {', '.join(CONTROL_ACTIONS)}")
    if req.action == "cancel" and not req.confirm:
        raise HTTPException(400, "cancelling a print needs confirm=true")
    try:
        await get_adapter(printer).control(req.action)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"{req.action} failed: {e}")
    return {"ok": True, "action": req.action}


# ---------- models ----------
def _uploads(acct: "Account") -> Path:
    return Path(acct.settings.work_dir) / "uploads"


def _resolve_link(acct: "Account", link: str) -> str:
    """Only http(s) links and files uploaded through /api/uploads; never arbitrary server paths."""
    if link.startswith(UPLOAD_PREFIX):
        uid = link[len(UPLOAD_PREFIX):]
        d = _uploads(acct) / uid
        found = [f for f in d.iterdir() if f.is_file()] if re.fullmatch(r"[0-9a-f]{12}", uid) and d.is_dir() else []
        if not found:
            raise HTTPException(404, "uploaded file not found - please choose it again")
        return str(found[0])
    if re.fullmatch(r"manyfold:[A-Za-z0-9_-]{1,64}", link):      # a model of the own Manyfold library (0.21.0)
        return link
    if not link.startswith(("http://", "https://")):
        raise HTTPException(400, "link must be an http(s) URL")
    return link


@app.post("/api/uploads")
async def upload(request: Request, name: str, acct: Account = Depends(auth)) -> dict[str, Any]:
    """Model file from the phone (Files app, share menu); body = raw file content."""
    safe = re.sub(r"[^\w.\- ]+", "_", Path(name).name).strip()
    if not safe.lower().endswith(SLICEABLE):
        raise HTTPException(400, f"unsupported file type - use {', '.join(SLICEABLE)}")
    uid = uuid.uuid4().hex[:12]
    d = _uploads(acct) / uid
    d.mkdir(parents=True)
    size = 0
    limit = settings.limit_upload_mb * 1048576 if acct.cloud else MAX_UPLOAD
    try:
        with open(d / safe, "wb") as fh:
            async for chunk in request.stream():
                size += len(chunk)
                if size > limit:
                    raise HTTPException(413, f"file too large (max {limit // 1048576} MB)")
                fh.write(chunk)
        if size == 0:
            raise HTTPException(400, "empty file")
    except BaseException:
        shutil.rmtree(d, ignore_errors=True)
        raise
    return {"id": uid, "link": UPLOAD_PREFIX + uid, "name": safe, "size": size}


# ---------- "Open in PocketPrint3D" from a CAD program (SolidCraft, 0.48.0) ----------
# The CAD program uploads the model (multipart field `file`, `Authorization: Bearer <key>`) and opens `open_url` in the
# browser: the web app's prepare page, where the user chooses printer, material and quality and confirms the print.
# Key: own server = its access token; cloud = the account's `pp3dk_` key (Settings → Open from a CAD program).
# Errors carry a short `error` code (like Printables' EasyPrint import) besides the usual `detail`.


def _import_error(status: int, code: str, detail: str) -> JSONResponse:
    return JSONResponse({"error": code, "detail": detail}, status_code=status)


def _web_url(request: Request) -> str:
    """The web app's address as the caller reached this server (the cloud's session cookie belongs to that host)."""
    if not settings.cloud:
        from . import bootstrap
        if bootstrap.server_url():
            return bootstrap.server_url().rstrip("/")
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
    return f"{'https' if _https(request) else 'http'}://{host.split(',')[0].strip()}"


def _import_account(request: Request) -> Account | None:
    key = _token(request)
    if not settings.cloud:
        if settings.api_token and not (key and secrets.compare_digest(key, settings.api_token)):
            return None
        return Account("local", settings)
    found = UPLOAD_KEYS.resolve(key) if UPLOAD_KEYS is not None and key else None
    user = ACCOUNTS.user(found[0]) if found and found[1] == IMPORT_ID else None
    return _user_account(user, "") if user else None


@app.post("/api/import")
async def import_model(request: Request) -> Response:
    """A model from a CAD program → an upload of the account + the address of its prepare page."""
    acct = _import_account(request)
    if acct is None:
        return _import_error(401, "invalid-key", "invalid key - create one in PocketPrint3D (Settings → Open from a CAD program)")
    limit = settings.limit_upload_mb * 1048576 if acct.cloud else MAX_UPLOAD
    if int(request.headers.get("content-length") or 0) > limit + 1_000_000:
        return _import_error(413, "file-too-large", f"file too large (max {limit // 1048576} MB)")
    try:
        form = await request.form(max_files=1, max_fields=5)
    except Exception:  # noqa: BLE001 - not a multipart form
        return _import_error(400, "missing-file", "send the model as multipart/form-data, field 'file'")
    upload = form.get("file")
    if upload is None or not hasattr(upload, "read"):
        return _import_error(400, "missing-file", "no file in the upload")
    safe = re.sub(r"[^\w.\- ]+", "_", Path(str(form.get("file_name") or upload.filename or "")).name).strip(" .")[:120]
    if not safe.lower().endswith(SLICEABLE):
        return _import_error(415, "invalid-extension", f"unsupported file type - use {', '.join(SLICEABLE)}")
    uid = uuid.uuid4().hex[:12]
    d = _uploads(acct) / uid
    d.mkdir(parents=True)
    size = 0
    try:
        with open(d / safe, "wb") as fh:
            while chunk := await upload.read(1 << 20):
                size += len(chunk)
                if size > limit:
                    raise ValueError("file-too-large")
                fh.write(chunk)
        if size == 0:
            raise ValueError("missing-file")
    except ValueError as e:
        shutil.rmtree(d, ignore_errors=True)
        if str(e) == "file-too-large":
            return _import_error(413, "file-too-large", f"file too large (max {limit // 1048576} MB)")
        return _import_error(400, "missing-file", "empty file")
    except BaseException:
        shutil.rmtree(d, ignore_errors=True)
        raise
    link = UPLOAD_PREFIX + uid
    return JSONResponse({"open_url": f"{_web_url(request)}/?link={link}", "link": link, "name": safe, "size": size})


@app.get("/api/import-key")
def import_key_state(request: Request, acct: Account = Depends(auth)) -> dict[str, Any]:
    """Is "Open in PocketPrint3D" set up? Own servers use their access token (shown in the app's pairing code)."""
    url = _web_url(request)
    if not acct.cloud:
        return {"enabled": True, "url": url, "server_token": True, "token_required": bool(settings.api_token)}
    info = _upload_keys().info(acct.id, IMPORT_ID)
    return {"enabled": info is not None, "url": url, "server_token": False, **(info or {})}


@app.post("/api/import-key")
def import_key_create(request: Request, acct: Account = Depends(auth)) -> dict[str, Any]:
    """A new key (shown once; an older one stops working). Own servers: their access token."""
    if not acct.cloud:
        return {"enabled": True, "url": _web_url(request), "server_token": True, "key": settings.api_token or ""}
    return {"enabled": True, "url": _web_url(request), "server_token": False, "key": _upload_keys().create(acct.id, IMPORT_ID)}


@app.delete("/api/import-key")
def import_key_delete(acct: Account = Depends(auth)) -> dict[str, Any]:
    if not acct.cloud:
        raise HTTPException(409, "own servers use their access token")
    return {"deleted": _upload_keys().delete(acct.id, IMPORT_ID)}


# ---------- inbox folder (0.49.0, printshare/inbox.py) ----------
# A watched folder on own servers (`/inbox`, e.g. SolidCraft's workspace mounted read-only): new model files there are
# copied into the uploads and listed here; the apps show them on the home screen. Nothing is sliced by itself.
_INBOX: tuple[str, str, Any] | None = None


def _inbox():
    """The inbox of the current settings (rebuilt when the folder or work dir changes; settings can be reloaded)."""
    global _INBOX
    key = (str(settings.inbox_dir), str(settings.work_dir))
    if _INBOX is None or _INBOX[:2] != key:
        _INBOX = (*key, inbox_mod.for_settings(settings))
    return _INBOX[2]


async def _inbox_loop() -> None:
    while True:
        box = _inbox()
        if box is not None:
            try:
                added = await asyncio.to_thread(box.scan)
                for item in added:
                    logging.getLogger(__name__).info("inbox: new model %s", item["path"])
            except Exception:  # noqa: BLE001 - keep watching
                logging.getLogger(__name__).exception("inbox scan failed")
        await asyncio.sleep(inbox_mod.SCAN_S)


@app.get("/api/inbox")
def inbox_list(acct: Account = Depends(auth)) -> dict[str, Any]:
    box = None if acct.cloud else _inbox()
    if box is None or not box.folder.is_dir():
        return {"enabled": False, "items": []}
    items = [{k: i[k] for k in ("id", "name", "path", "size", "modified", "found", "link")} for i in box.items()]
    return {"enabled": True, "items": items}


@app.delete("/api/inbox")
def inbox_clear(acct: Account = Depends(auth)) -> dict[str, Any]:
    box = None if acct.cloud else _inbox()
    if box is None:
        raise HTTPException(404, "no inbox folder on this server")
    return {"removed": box.dismiss(None)}


@app.delete("/api/inbox/{item_id}")
def inbox_dismiss(item_id: str, acct: Account = Depends(auth)) -> dict[str, Any]:
    box = None if acct.cloud else _inbox()
    if box is None:
        raise HTTPException(404, "no inbox folder on this server")
    if not box.dismiss(item_id):
        raise HTTPException(404, "not in the inbox")
    return {"removed": 1}


@app.get("/api/files")
async def files(link: str, acct: Account = Depends(auth)) -> list[dict[str, Any]]:
    local = _resolve_link(acct, link)
    try:
        fetcher = Fetcher(acct.settings.thingiverse_token, manyfold=mf.client_for(acct.settings))
        listed = await asyncio.to_thread(fetcher.list_files, local)
        fl = [f for f in listed if f.sliceable]
    except FetchError as e:
        raise HTTPException(400, str(e))
    return [{"index": i, "name": f.name, "size": f.size} for i, f in enumerate(fl, 1)]


@app.get("/api/inspect")
async def inspect(link: str, file: str | None = None, acct: Account = Depends(auth)) -> dict[str, Any]:
    """Filaments (colours) of a model, so the app can offer a material per colour (MA-04)."""
    local = _resolve_link(acct, link)
    try:
        return await asyncio.to_thread(inspect_model, acct.settings, local, file)
    except FetchError as e:
        raise HTTPException(400, str(e))


# ---------- own OrcaSlicer presets (issue #2) ----------
def _reload_settings() -> None:
    """Printer settings changed from the app: take effect without restarting the container."""
    global settings
    settings = load_settings()


def _profile_error(e: Exception) -> HTTPException:
    return HTTPException(400, str(e))


@app.get("/api/profiles")
async def profiles_list(acct: Account = Depends(auth)) -> list[dict[str, Any]]:
    lib = await asyncio.to_thread(_library)
    return await asyncio.to_thread(user_profiles.list_profiles, acct.settings.config_dir, lib)


@app.post("/api/profiles")
async def profiles_upload(request: Request, filename: str = "profile.json", acct: Account = Depends(auth)) -> list[dict[str, Any]]:
    """A preset exported from OrcaSlicer (JSON) or a preset bundle (zip); raw body."""
    content = await request.body()
    lib = await asyncio.to_thread(_library)
    try:
        return await asyncio.to_thread(user_profiles.store, acct.settings.config_dir, filename, content, lib)
    except user_profiles.ProfileUploadError as e:
        raise _profile_error(e)


# ---------- SpoolmanDB: filament presets for adding spools ----------
_FILAMENT_DB: filament_db.FilamentDb | None = None


def _filament_db() -> filament_db.FilamentDb:
    global _FILAMENT_DB
    if _FILAMENT_DB is None:
        _FILAMENT_DB = filament_db.FilamentDb(Path(settings.work_dir) / "cache")
    return _FILAMENT_DB


@app.get("/api/filament-db/brands")
async def filament_brands(acct: Account = Depends(auth)) -> list[dict[str, Any]]:
    try:
        return await asyncio.to_thread(_filament_db().brand_list)
    except filament_db.FilamentDbError as e:
        raise HTTPException(503, str(e))


@app.get("/api/filament-db/filaments")
async def filament_list(brand: str, diameter: float = 1.75, acct: Account = Depends(auth)) -> list[dict[str, Any]]:
    try:
        return await asyncio.to_thread(_filament_db().filaments, brand, diameter)
    except filament_db.FilamentDbError as e:
        raise HTTPException(404 if "unknown brand" in str(e) else 503, str(e))


class OrcaCloudImport(BaseModel):
    link: str = Field(..., max_length=300)


@app.post("/api/profiles/orca-cloud")
async def profiles_orca_cloud(req: OrcaCloudImport, acct: Account = Depends(auth)) -> dict[str, Any]:
    """Import a bundle shared on cloud.orcaslicer.com (issue #7) - no Orca account needed."""
    lib = await asyncio.to_thread(_library)
    try:
        return await asyncio.to_thread(orca_cloud.import_bundle, acct.settings.config_dir, req.link, lib)
    except orca_cloud.OrcaCloudError as e:
        raise HTTPException(400, str(e))


# ---------- own presets from an Orca Cloud account (issue #7, 0.42.0, printshare/orca_sync.py) ----------
ORCA_SYNC = orca_sync.OrcaSync(lambda: _library(), app.version)


async def _orca_sync_loop() -> None:
    """Pull the presets of every connected account whose own interval has passed (home server: its own; cloud:
    each user's). Checked every 5 min; "only by hand" accounts are never pulled here."""
    await asyncio.sleep(120)
    while True:
        dirs = await asyncio.to_thread(orca_sync.connected_dirs, settings.config_dir, settings.cloud)
        for d in [d for d in dirs if orca_sync.due(d)]:
            try:
                await ORCA_SYNC.sync_once(d)
            except orca_sync.OrcaSyncError as e:
                orca_sync.update(d, last_error=str(e))
            except Exception:  # noqa: BLE001
                logging.getLogger(__name__).exception("Orca Cloud sync failed")
                orca_sync.update(d, last_sync=time.time())   # don't retry a broken account every 5 min
            await asyncio.sleep(2)
        await asyncio.sleep(300)


def _orca_error(e: orca_sync.OrcaSyncError) -> HTTPException:
    return HTTPException(e.status, str(e))


class OrcaClientId(BaseModel):
    client_id: str | None = Field(None, max_length=200)


@app.get("/api/orca-cloud")
def orca_cloud_status(acct: Account = Depends(auth)) -> dict[str, Any]:
    return orca_sync.status(acct.settings.config_dir)


@app.put("/api/orca-cloud")
def orca_cloud_set_id(req: OrcaClientId, acct: Account = Depends(auth)) -> dict[str, Any]:
    """The user's own Orca app ID (client_id); empty = remove. A server-wide ORCA_CLOUD_CLIENT_ID wins."""
    try:
        cid = orca_sync.check_client_id(req.client_id) if (req.client_id or "").strip() else None
    except orca_sync.OrcaSyncError as e:
        raise _orca_error(e)
    st = orca_sync.load(acct.settings.config_dir)
    if cid != st.get("client_id") and (st.get("refresh_token") or st.get("access_token")):
        orca_sync.disconnect(acct.settings.config_dir)     # tokens belong to the old app ID
    orca_sync.update(acct.settings.config_dir, client_id=cid)
    return orca_sync.status(acct.settings.config_dir)


class OrcaSchedule(BaseModel):
    interval_h: int | None = None       # 0 = only by hand, else 1 / 6 / 24
    on_prepare: bool | None = None      # pull first when preparing a print (last sync older than 10 min)


@app.put("/api/orca-cloud/schedule")
def orca_cloud_schedule(req: OrcaSchedule, acct: Account = Depends(auth)) -> dict[str, Any]:
    try:
        orca_sync.set_schedule(acct.settings.config_dir, req.interval_h, req.on_prepare)
    except orca_sync.OrcaSyncError as e:
        raise _orca_error(e)
    return orca_sync.status(acct.settings.config_dir)


@app.post("/api/orca-cloud/connect")
async def orca_cloud_connect(acct: Account = Depends(auth)) -> dict[str, Any]:
    """Start pairing: the user confirms the returned code in Orca Cloud; the server waits for it in the background."""
    try:
        await ORCA_SYNC.start(acct.settings.config_dir)
    except orca_sync.OrcaSyncError as e:
        raise _orca_error(e)
    return orca_sync.status(acct.settings.config_dir)


@app.post("/api/orca-cloud/sync")
async def orca_cloud_sync(acct: Account = Depends(auth)) -> dict[str, Any]:
    try:
        r = await ORCA_SYNC.sync(acct.settings.config_dir)
    except orca_sync.OrcaSyncError as e:
        if e.status >= 500:          # Orca Cloud trouble (a lost pairing records itself)
            orca_sync.update(acct.settings.config_dir, last_error=str(e))
        raise _orca_error(e)
    return {**orca_sync.status(acct.settings.config_dir), "removed": r["removed"]}


@app.delete("/api/orca-cloud")
def orca_cloud_disconnect(remove_presets: bool = False, acct: Account = Depends(auth)) -> dict[str, Any]:
    r = orca_sync.disconnect(acct.settings.config_dir, remove_presets)
    return {**orca_sync.status(acct.settings.config_dir), **r}


@app.delete("/api/profiles/{file}")
def profiles_delete(file: str, acct: Account = Depends(auth)) -> dict[str, Any]:
    try:
        user_profiles.delete(acct.settings.config_dir, file, [p.id for p in acct.settings.printers])
    except user_profiles.ProfileUploadError as e:
        raise _profile_error(e)
    return {"deleted": file}


@app.get("/api/printers/{printer_id}/profile")
def printer_profile(printer_id: str, acct: Account = Depends(auth)) -> dict[str, Any]:
    """Printer preset in use: an uploaded one (`machine_file`), one set by hand in config.yaml
    (`config_file`), or the OrcaSlicer system preset `machine` (+ built-in `machine_preset`)."""
    s = _printer(acct, printer_id).slicing
    uploaded = (user_profiles.read_overlay(acct.settings.config_dir, printer_id).get("slicing") or {}).get("machine_file")
    return {"machine": s.machine, "machine_file": uploaded,
            "config_file": None if uploaded or not s.machine_file else Path(s.machine_file).name,
            "machine_preset": s.machine_preset}


class ProfileAssignment(BaseModel):
    machine_file: str | None = None


@app.put("/api/printers/{printer_id}/profile")
async def set_printer_profile(printer_id: str, req: ProfileAssignment, acct: Account = Depends(auth)) -> dict[str, Any]:
    _printer(acct, printer_id)
    lib = await asyncio.to_thread(_library)
    try:
        await asyncio.to_thread(user_profiles.assign_machine, acct.settings.config_dir, printer_id, req.machine_file, lib)
    except user_profiles.ProfileUploadError as e:
        raise _profile_error(e)
    if acct.cloud:
        acct = _user_account(acct.user, acct.token)      # the printer view now includes the new profile
    else:
        _reload_settings()
        acct = Account("local", settings)
    return printer_profile(printer_id, acct)


@app.get("/api/model-file")
async def model_file(link: str, file: str | None = None, acct: Account = Depends(auth)) -> FileResponse:
    """One file of a model (index as in /api/files), so the app can show it in 3D before slicing (MQ-06).
    Served from the download cache that inspect and slicing use; never re-hosted anywhere else."""
    local = _resolve_link(acct, link)
    try:
        chosen, path = await asyncio.to_thread(fetch_model, acct.settings, local, file)
    except FetchError as e:
        raise HTTPException(400, str(e))
    if path.stat().st_size > MAX_UPLOAD:
        raise HTTPException(413, "model file too large for the 3D view")
    return FileResponse(path, media_type="application/octet-stream", filename=Path(chosen.name).name)


# ---------- search (MQ-05/06) ----------
def _search() -> Search:
    """One search for the server; rebuilt when the Manyfold library is set up or changed (never in the cloud)."""
    global _SEARCH
    library = mf.client_for(settings)
    if _SEARCH is None or _SEARCH.manyfold is not library:
        _SEARCH = Search(settings.thingiverse_token, manyfold=library)
    return _SEARCH


# ---------- own Manyfold library (home servers) ----------
class ManyfoldSettings(BaseModel):
    url: str = Field(..., max_length=300)
    token: str | None = Field(None, max_length=500)            # None = keep the stored one
    client_id: str | None = Field(None, max_length=200)
    client_secret: str | None = Field(None, max_length=500)


def _manyfold_home(acct: Account) -> None:
    if acct.cloud or settings.cloud:
        raise HTTPException(409, "Manyfold works with your own PocketPrint3D server, which can reach it at home")


@app.get("/api/manyfold/config")
def manyfold_config(acct: Account = Depends(auth)) -> dict[str, Any]:
    _manyfold_home(acct)
    cfg = mf.load_config(settings)
    return {"configured": cfg.configured, "url": cfg.url or None, "token_set": bool(cfg.token),
            "client_set": bool(cfg.client_id and cfg.client_secret)}


@app.put("/api/manyfold/config")
async def manyfold_config_set(req: ManyfoldSettings, acct: Account = Depends(auth)) -> dict[str, Any]:
    _manyfold_home(acct)
    url = req.url.strip().rstrip("/")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.query or parts.fragment:
        raise HTTPException(400, "the Manyfold address looks like http://192.168.1.20:3214")
    old = mf.load_config(settings)
    new = mf.ManyfoldConfig(url, old.token if req.token is None else req.token.strip(),
                            old.client_id if req.client_id is None else req.client_id.strip(),
                            old.client_secret if req.client_secret is None else req.client_secret.strip())
    if not new.configured:
        raise HTTPException(400, "enter an API key (Manyfold: your name → API keys) or OAuth app credentials")
    try:
        count = len(await asyncio.to_thread(mf.Manyfold(new).models, True))
    except FetchError as e:
        raise HTTPException(400, f"Manyfold: {e}")
    mf.save_config(settings, new)
    return {"configured": True, "url": url, "models": count}


@app.delete("/api/manyfold/config")
def manyfold_config_delete(acct: Account = Depends(auth)) -> dict[str, Any]:
    _manyfold_home(acct)
    mf.save_config(settings, None)
    return {"configured": mf.load_config(settings).configured}      # config.yaml / environment may still set it


@app.get("/api/manyfold/image/{model_id}/{file_id}")
async def manyfold_image(model_id: str, file_id: str, acct: Account = Depends(auth)) -> Response:
    _manyfold_home(acct)
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", model_id) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", file_id):
        raise HTTPException(400, "invalid id")
    library = mf.client_for(settings)
    if library is None:
        raise HTTPException(404, "Manyfold is not set up")
    try:
        data, mime = await asyncio.to_thread(library.image, model_id, file_id)
    except FetchError as e:
        raise HTTPException(404, str(e))
    return Response(data, media_type=mime, headers={"Cache-Control": "private, max-age=3600"})


def _search_error(e: FetchError) -> HTTPException:
    msg = str(e)
    return HTTPException(404 if "not found" in msg else 502 if "API error" in msg else 400, msg)


@app.get("/api/sources")
def sources(acct: Account = Depends(auth)) -> list[dict[str, Any]]:
    return _search().list_sources()


@app.get("/api/search")
async def search(q: str, source: str = "printables", page: int = 1, sort: str = "relevant", acct: Account = Depends(auth)) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(_search().search, source, q, page, sort)
    except FetchError as e:
        raise _search_error(e)


@app.get("/api/models/{source}/{model_id}")
async def model_detail(source: str, model_id: str, acct: Account = Depends(auth)) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(_search().detail, source, model_id)
    except FetchError as e:
        raise _search_error(e)


# ---------- app flow: slice, review, send ----------
class OptionsModel(BaseModel):
    filament: str | None = None
    process: str | None = None
    bed_type: str | None = None
    supports: str | None = None
    brim: str | None = None
    infill: int | None = None
    infill_pattern: str | None = None            # OrcaSlicer sparse_infill_pattern (see /options infill_patterns)
    walls: int | None = None
    filaments: list[str | None] | None = None   # multicolour: preset per filament of the model
    copies: int | None = None                    # plate: copies, OrcaSlicer arranges them (fewer if they don't fit)
    rotate_x: float | None = None                # plate: tilt in degrees before slicing
    rotate_y: float | None = None
    scale: int | None = None                     # plate: size in percent
    orient: bool | None = None                   # plate: lay flat automatically (None = printer setting)


class JobRequest(BaseModel):
    link: str
    printer: str | None = None
    file: str | None = None
    options: OptionsModel = Field(default_factory=OptionsModel)


def _validate_options(acct: "Account", printer: PrinterConfig, o: OptionsModel) -> JobOptions:
    opts = JobOptions(**o.model_dump())
    try:
        opts.process_overrides()
        opts.check_plate()
    except ValueError as e:
        raise HTTPException(400, str(e))
    if opts.bed_type and opts.bed_type not in PLATES:
        raise HTTPException(400, f"unknown plate {opts.bed_type!r}")
    s = printer.slicing
    try:
        lib = _library() if opts.filament or opts.filaments or opts.process else None
    except ProfileError:
        lib = None
    if lib is not None:                  # old OrcaSlicer names (saved in the apps) -> current ones
        own = set(_own_presets(acct, printer, "filament", lib))
        canon = lambda kind, n: n if not n or n in own else lib.canonical(kind, n)  # noqa: E731
        opts.filament = canon("filament", opts.filament)
        opts.filaments = [canon("filament", f) for f in opts.filaments] if opts.filaments else opts.filaments
        opts.process = canon("process", opts.process)

    def fits(kind: str, name: str) -> bool:        # only looked up for presets other than the configured ones
        lib = _library()
        return name in _own_presets(acct, printer, kind, lib) or name in lib.compatible(kind, s.machine)
    for f in [opts.filament, *(opts.filaments or [])]:
        if f and f != s.filament and not fits("filament", f):
            raise HTTPException(400, f"material {f!r} does not fit {printer.name or printer.id}")
    if opts.filaments and len(opts.filaments) > 16:
        raise HTTPException(400, "at most 16 filaments")
    if opts.process and opts.process != s.process and not fits("process", opts.process):
        raise HTTPException(400, f"quality {opts.process!r} does not fit {printer.name or printer.id}")
    return opts


JOB_TRACK_S = 30


async def _track_printer(owner: str, printer_id: str) -> None:
    try:
        st = await asyncio.wait_for(get_adapter(settings.printer(printer_id)).status(), JOB_TRACK_S / 2)
    except Exception:  # noqa: BLE001 - unknown printer or off: nothing learned
        return
    _track_jobs(owner, printer_id, st)


async def _jobs_track_loop() -> None:
    """Home server: started jobs follow their printer until the print is over (0.33.0); every printer is looked at, so
    prints started elsewhere show up as jobs too (0.40.0)."""
    while True:
        await asyncio.sleep(JOB_TRACK_S)
        pairs = _started_printers() | {("local", p.id) for p in settings.printers}
        await asyncio.gather(*(_track_printer(o, p) for o, p in sorted(pairs)), return_exceptions=True)


async def _jobs_loop() -> None:
    """Mirror the jobs into the job store every few seconds; clean up old ones once an hour."""
    last_prune = 0.0
    while True:
        await asyncio.sleep(JOB_SYNC_S)
        try:
            if time.time() - last_prune > 3600:
                last_prune = time.time()
                await asyncio.to_thread(JOB_STORE.prune, JOBS)
            await asyncio.to_thread(JOB_STORE.sync, JOBS)
        except Exception:  # noqa: BLE001 - never stop saving
            import logging
            logging.getLogger(__name__).exception("job store")


@app.post("/api/jobs")
async def create_job(req: JobRequest, acct: Account = Depends(auth)) -> dict[str, Any]:
    source = _resolve_link(acct, req.link)
    printer = _printer(acct, req.printer)
    opts = await asyncio.to_thread(_validate_options, acct, printer, req.options)
    if acct.cloud:
        # free service: one slicing job at a time per account and a daily limit (docs/CLOUD.md)
        if any(j.get("owner") == acct.id and j["state"] == "slicing" for j in JOBS.values()):
            raise HTTPException(429, "another model of yours is being sliced - please wait until it is done")
        try:
            ACCOUNTS.count_slice(acct.id, settings.limit_slices_per_day)
        except accounts.AccountError as e:
            raise HTTPException(e.status, str(e))
    job = _new_job("prepare", "slicing", req.model_dump(), owner=acct.id)
    job["printer"] = printer.id

    async def worker() -> None:
        try:
            res = await prepare_job(acct.settings, source, printer.id, req.file, opts, out_name=job["id"],
                                    progress=lambda m: job["log"].append(m))
            job.update(state="sliced", result=res.as_dict())
        except Exception as e:  # noqa: BLE001 - report every failure to the phone
            job.update(state="error", error=str(e))

    _spawn(worker())
    return {"job": job["id"]}


@app.get("/api/jobs")
def list_jobs(acct: Account = Depends(auth)) -> list[dict[str, Any]]:
    jobs = sorted((j for j in JOBS.values() if j.get("owner", "local") == acct.id), key=lambda j: j["created"], reverse=True)
    return [{k: j.get(k) for k in ("id", "kind", "state", "error", "created", "printer")}
            | {"link": j["request"].get("link"),
               "file": (j["result"] or {}).get("source_file") or j.get("printer_file"),
               "progress": j.get("progress"),
               "print_time": (j["result"] or {}).get("print_time"),
               "filament_g": (j["result"] or {}).get("filament_g")}
            for j in jobs]


@app.get("/api/jobs/{job_id}")
def job(job_id: str, acct: Account = Depends(auth)) -> dict[str, Any]:
    return _own_job(acct, job_id)


class LaneExpect(BaseModel):
    material: str | None = None
    color: str | None = None


class SendRequest(BaseModel):
    start: bool = True
    confirm: bool = False
    leveling: bool | None = None  # bed leveling before the print; None = printer default
    # lane selection (issue #6): {"<model filament, 1-based>": <printer tool of the lane>}
    lanes: dict[str, int] | None = None
    # Spoolman (0.16.0): spool that the printer's Moonraker books this print on (status "spoolman" not null)
    spool_id: int | None = Field(None, ge=1)
    # time-lapse video of this print (0.32.0): own servers and printers behind a bridge, needs a camera;
    # None = the server's "always" setting (0.40.0)
    timelapse: bool | None = None
    # 0.46.0: a switched-off printer with a smart plug set to auto_on is switched on first (printshare/wake.py);
    # without auto_on this changes nothing. Set for OrcaSlicer's "Upload and Print".
    wake: bool = False
    # 0.50.0: the chosen slots as the app showed them, {"<printer tool>": {"material": "PLA", "color": "#RRGGBB"}}.
    # Checked right before the start (after switching on): a slot that is empty now or holds another material
    # stops the print (job error + `slot_problems`); the colour is not checked.
    expect: dict[str, LaneExpect] | None = None


def _expect(req: "SendRequest") -> dict[int, dict[str, Any]]:
    out: dict[int, dict[str, Any]] = {}
    for key, val in (req.expect or {}).items():
        try:
            tool = int(str(key).lstrip("Tt"))
        except ValueError:
            raise HTTPException(400, f"expect: {key!r} is not a tool number")
        if not 0 <= tool < 64:
            raise HTTPException(400, f"expect: tool {tool} out of range")
        out[tool] = val.model_dump()
    return out


@app.post("/api/jobs/{job_id}/send")
async def send(job_id: str, req: SendRequest, acct: Account = Depends(auth)) -> dict[str, Any]:
    job = _own_job(acct, job_id)
    printer_id = (job.get("result") or {}).get("printer")
    if not (printer_id and _via_bridge(acct, printer_id)):
        _local_only(acct)
    if req.start and not req.confirm:
        raise HTTPException(400, "starting a print needs confirm=true")  # NF-05
    if job["state"] not in ("sliced", "uploaded", "finished", "cancelled"):     # printed before: print it again
        raise HTTPException(409, f"job is {job['state']}, not ready to send")
    if not job.get("result"):
        raise HTTPException(409, "this print was started on the printer - there is no G-code to send")
    result = JobResult(**job["result"])
    via = _via_bridge(acct, result.printer)
    if via:
        # the bridge checks the rest itself (busy printer, lanes, spool) - with the same code as a home server
        job.update(state="sending", error=None)
        params = {"printer": via[1], "job": job_id, "start": req.start, "confirm": req.confirm,
                  "leveling": req.leveling, "lanes": req.lanes, "spool_id": req.spool_id, "timelapse": req.timelapse,
                  "wake": req.wake,
                  "expect": {k: v.model_dump() for k, v in (req.expect or {}).items()} or None}

        async def forward() -> None:
            try:
                r = await HUB.call(via[0], acct.id, "job.send", params)
                job["leveling"] = req.leveling
                # the name the file has on the printer (the bridge names it after the model) - spool bookings match on it
                job["printer_file"] = (r or {}).get("file")
                if req.start and req.timelapse:
                    job["timelapse"] = {"state": "recording", "frames": 0}
                if req.start:
                    job.update(started_at=time.time(), seen_printing=False, progress=None, finished_at=None)
                job.update(state=(r or {}).get("state") or ("started" if req.start else "uploaded"), decision=None)
                _push_activity(job)
            except BridgeError as e:
                job.update(state="sliced", error=f"Sending failed: {e}", decision=None)
                if req.start:
                    _push_send_failed(job, str(e))

        _spawn(forward())
        return {"job": job_id}
    if req.spool_id is not None and _printer(acct, result.printer).type != "moonraker":
        raise HTTPException(400, "spool_id only for Klipper printers with Moonraker's Spoolman link")
    try:
        tools = lane_map.parse_mapping(req.lanes)
    except ValueError as e:
        raise HTTPException(400, str(e))
    expect = _expect(req)
    power = plug.load(acct.settings.config_dir, result.printer) if req.start and req.wake else None
    wake = power is not None and power.auto_on
    if not wake:
        await _start_checks(acct, result.printer, tools, req.start, expect)
    job.update(state="sending", error=None, slot_problems=None)

    async def worker() -> None:
        if wake:
            # switched off: switch on, wait, then the same checks as above - failures end up in the job, not in a reply
            adapter = get_adapter(_printer(acct, result.printer))
            job["waking"] = True
            _push_activity(job)
            try:
                if await wake_mod.wake(adapter.status, printer_kind, lambda: plug.get_power(power).turn(True),
                                       job["log"].append):
                    job["woken"] = True
                job["waking"] = False
                try:
                    await _start_checks(acct, result.printer, tools, req.start, expect, job)
                except HTTPException:
                    problems = [p for p in job.get("slot_problems") or [] if p.get("problem") in ("material", "empty")]
                    if not problems or len(problems) != len(job.get("slot_problems") or []):
                        raise
                    # 0.51.0: the printer is on now - ask the user (notification) instead of giving up right away
                    choice = await _await_decision(job, problems)
                    if choice != "start":
                        if choice == "timeout" and job.get("woken"):
                            with contextlib.suppress(Exception):
                                await plug.get_power(power).turn(False)    # switched on for this print: off again
                                job["log"].append("Nobody answered - the printer was switched off again")
                        raise HTTPException(409, lane_map.describe(problems[0]) + (
                            " - nobody answered within 10 minutes" if choice == "timeout" else " - cancelled"))
                    job["log"].append("Started anyway after the user confirmed the other material")
                    job["slot_problems"] = None
                    await _start_checks(acct, result.printer, tools, req.start, None, job)
            except (wake_mod.WakeError, HTTPException) as e:
                job.update(state="sliced", waking=False, decision=None,
                           error=f"Not started: {e.detail if isinstance(e, HTTPException) else e}")
                _push_send_failed(job, job["error"])
                return
        try:
            await send_job(acct.settings, result, req.start, progress=lambda m: job["log"].append(m),
                           leveling=req.leveling, tools=tools, spool_id=req.spool_id)
            job["leveling"] = req.leveling
            if req.start and _timelapse_wanted(req.timelapse) and not settings.cloud:
                # registered before the job says "started", so whoever sees "started" also sees the recording
                out = job_dir(job) or Path(acct.settings.gcode_dir) / result.printer / job_id
                rec = TIMELAPSE.start(result.printer, job_id, Path(result.gcode).name, out,
                                      cloud_job=(job.get("request") or {}).get("cloud_job"))
                job["timelapse"] = {"state": rec.state, "frames": 0}
            if req.start:
                job.update(started_at=time.time(), seen_printing=False, progress=None, finished_at=None)
            job.update(state="started" if req.start else "uploaded", result=result.as_dict())
            _push_activity(job)
        except Exception as e:  # noqa: BLE001
            # the sliced G-code is still valid: allow another attempt
            job.update(state="sliced", error=f"Sending failed: {e}")
            if req.start:
                _push_send_failed(job, str(e))

    _spawn(worker())
    return {"job": job_id}


async def _start_checks(acct: Account, printer_id: str, tools: dict[int, int], start: bool,
                        expect: dict[int, dict[str, Any]] | None = None, job: dict[str, Any] | None = None) -> None:
    """Before a send: the chosen lanes exist and hold filament (and, 0.50.0, still the material (not the colour) the user
    chose them for), and a start never goes to a busy printer (DR-03)."""
    if tools or expect:
        try:
            st = await get_adapter(_printer(acct, printer_id)).status()
        except Exception as e:  # noqa: BLE001
            raise HTTPException(502, f"printer not reachable: {e}")
        lanes = st.get("lanes") or []
        _remember_lanes(acct, printer_id, st)
        wanted = {tool: {} for tool in tools.values()}
        wanted.update(expect or {})
        problems = lane_map.mismatches(lanes, wanted, start)
        if problems:
            if job is not None:
                job["slot_problems"] = problems
            raise HTTPException(400 if problems[0]["problem"] == "missing" else 409, lane_map.describe(problems[0]))
    if start:
        # an unreachable printer fails in send_job
        try:
            state = (await get_adapter(_printer(acct, printer_id)).status()).get("state")
        except Exception:  # noqa: BLE001
            state = None
        if printer_kind(state) in ("active", "paused"):
            raise HTTPException(409, "printer is busy - wait until the current print has finished")


def _own_job(acct: Account, job_id: str) -> dict[str, Any]:
    """A job of this account (other accounts' jobs don't exist for it)."""
    job = JOBS.get(job_id)
    if job is None or job.get("owner", "local") != acct.id:
        raise HTTPException(404, "unknown job")
    return job


def _job_gcode(acct: "Account", job_id: str) -> tuple[dict[str, Any], Path]:
    job = _own_job(acct, job_id)
    gcode = Path((job.get("result") or {}).get("gcode") or "")
    if not gcode.name or not gcode.is_file():
        raise HTTPException(404, "no G-code for this job (yet)")
    return job, gcode


def _bed(acct: "Account", printer_id: str) -> tuple[float, float] | None:
    try:
        s = acct.settings.printer(printer_id).slicing
        area = (load_user_preset(Path(s.machine_file), None, _library(), "machine") if s.machine_file
                else _library().resolve("machine", s.machine)).get("printable_area")
        return gcode_preview.bed_size(area)
    except Exception:  # noqa: BLE001 - the preview works without the bed outline
        return None


@app.get("/api/jobs/{job_id}/preview")
async def preview(job_id: str, format: int = 1, acct: Account = Depends(auth)) -> dict[str, Any]:
    """Layer data for the G-code viewer (SL-06/07). Apps ask for the format they understand
    (?format=2 adds the filament per line); without it, app builds from before 0.6.0 keep working."""
    job, gcode = _job_gcode(acct, job_id)
    bed = await asyncio.to_thread(_bed, acct, job["result"]["printer"])
    data = await asyncio.to_thread(gcode_preview.build, gcode, bed)
    return gcode_preview.as_version(data, format)


class RelayedRequest(BaseModel):
    start: bool
    file: str                     # the file's name on the printer


@app.post("/api/jobs/{job_id}/relayed")
def job_relayed(job_id: str, req: RelayedRequest, acct: Account = Depends(auth)) -> dict[str, Any]:
    """Cloud: the app sent the G-code to the printer itself (home Wi-Fi) - the job says so and follows the print."""
    job = _own_job(acct, job_id)
    if job["state"] not in ("sliced", "uploaded", "finished", "cancelled") or not job.get("result"):
        raise HTTPException(409, f"job is {job['state']}")
    job["printer_file"] = Path(req.file).name[:200]
    if req.start:
        job.update(state="started", started_at=time.time(), seen_printing=False, progress=None, finished_at=None)
    else:
        job.update(state="uploaded")
    return {"state": job["state"]}


# "always make a time-lapse" (0.40.0, own servers and bridges): prints sent without a choice and prints started elsewhere
TIMELAPSE_CONFIG = "timelapse.yaml"


def _timelapse_always() -> bool:
    if settings.cloud or not settings.config_dir:
        return False
    try:
        import yaml
        data = yaml.safe_load((Path(settings.config_dir) / TIMELAPSE_CONFIG).read_text(encoding="utf-8")) or {}
    except (OSError, ValueError):
        return False
    return isinstance(data, dict) and data.get("always") is True


def _timelapse_wanted(choice: bool | None) -> bool:
    """The app's choice for this print, else the server's setting."""
    return choice if choice is not None else _timelapse_always()


class TimelapseConfig(BaseModel):
    always: bool


@app.get("/api/timelapse/config")
def timelapse_config(acct: Account = Depends(auth)) -> dict[str, Any]:
    _local_only(acct)
    return {"always": _timelapse_always()}


@app.put("/api/timelapse/config")
def timelapse_config_set(req: TimelapseConfig, acct: Account = Depends(auth)) -> dict[str, Any]:
    """Own servers: record every print where the printer has a camera, also prints started elsewhere."""
    _local_only(acct)
    if not settings.config_dir:
        raise HTTPException(409, "this server has no config folder")
    import yaml
    p = Path(settings.config_dir) / TIMELAPSE_CONFIG
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text("# Set from the PocketPrint3D app.\n" + yaml.safe_dump({"always": req.always}), encoding="utf-8")
    tmp.replace(p)
    return {"always": _timelapse_always()}


@app.get("/api/jobs/{job_id}/timelapse")
def job_timelapse(job_id: str, acct: Account = Depends(auth)) -> FileResponse:
    """The time-lapse video of a print (MP4), once it is ready."""
    job = _own_job(acct, job_id)
    d = job_dir(job)
    if d is None and job.get("kind") == jobtrack.EXTERNAL and job.get("printer"):
        d = _external_dir(acct.settings, job)     # recorded before 0.45.1, without `dir`
    video = d / TIMELAPSE_FILE if d else None
    if video is None or not video.is_file():
        raise HTTPException(404, "no time-lapse for this job (yet)")
    name = Path((job.get("result") or {}).get("source_file") or job_id).stem + "-timelapse.mp4"
    return FileResponse(video, media_type="video/mp4", filename=name, content_disposition_type="inline")


@app.get("/api/jobs/{job_id}/gcode")
async def download_gcode(job_id: str, lanes: str | None = None, acct: Account = Depends(auth)) -> FileResponse:
    """The sliced G-code itself (SL-10). `lanes` = the slot mapping as JSON ({"1": 3, …}, like /send): the
    tool numbers are rewritten on a copy - in the cloud the app sends this file to the printer itself."""
    job, gcode = _job_gcode(acct, job_id)
    name = Path((job.get("result") or {}).get("source_file") or gcode.stem).stem + ".gcode"
    if lanes:
        try:
            tools = lane_map.parse_mapping(json.loads(lanes))
        except (ValueError, TypeError, AttributeError) as e:
            raise HTTPException(400, f"lanes: {e}")
        if tools:
            out = Path(acct.settings.work_dir) / "lanes" / job_id / uuid.uuid4().hex[:8]
            gcode = await asyncio.to_thread(lane_map.remap_tools, gcode, tools, out)
            _spawn(_remove_later(out.parent, 600))
    return FileResponse(gcode, media_type="text/x.gcode", filename=name)


async def _remove_later(path: Path, delay_s: float) -> None:
    await asyncio.sleep(delay_s)
    shutil.rmtree(path, ignore_errors=True)


@app.delete("/api/jobs/{job_id}")
def delete_job(job_id: str, acct: Account = Depends(auth)) -> dict[str, Any]:
    job = _own_job(acct, job_id)
    if job["state"] in ("slicing", "sending", "running"):
        raise HTTPException(409, "job is still running")
    JOBS.pop(job_id)
    if job.get("kind") == "prepare" and job.get("printer"):
        shutil.rmtree(Path(acct.settings.gcode_dir) / job["printer"] / job_id, ignore_errors=True)
    return {"deleted": job_id}


# ---------- one-shot (kept for the CLI docs and iOS Shortcuts) ----------
class PrintRequest(BaseModel):
    link: str
    printer: str | None = None
    file: str | None = None
    start: bool = True


@app.post("/api/print")
async def print_(req: PrintRequest, acct: Account = Depends(auth)) -> dict[str, Any]:
    _local_only(acct)
    source = _resolve_link(acct, req.link)
    job = _new_job("oneshot", "running", req.model_dump(), owner=acct.id)

    async def worker() -> None:
        try:
            res = await run_job(acct.settings, source, req.printer, req.file, send=True, start=req.start,
                                progress=lambda m: job["log"].append(m))
            job.update(state="done", result=res.as_dict())
        except Exception as e:  # noqa: BLE001 - report every failure to the phone
            job.update(state="error", error=str(e))

    _spawn(worker())
    return {"job": job["id"]}


# ---------- web app ----------
# The Expo web build (the same app as on the phone, docs/WEB.md): cloud and home servers. The classic page (printshare/web)
# is gone since 0.53.0; /classic sends old bookmarks to /.
WEBAPP_CSP = ("default-src 'self'; "
              # the 3D viewers run in srcdoc iframes (inline module script, three.js from jsdelivr)
              "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
              "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob: https:; font-src 'self' data:; "
              "connect-src 'self' blob: data: https://cdn.jsdelivr.net; frame-src 'self' blob: about:; worker-src 'self' blob:; "
              "object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'")
WEBAPP_HEADERS = {"Content-Security-Policy": WEBAPP_CSP, "X-Frame-Options": "DENY", "X-Content-Type-Options": "nosniff",
                  "Referrer-Policy": "strict-origin-when-cross-origin",
                  "Permissions-Policy": "camera=(), microphone=(), geolocation=(), usb=(), serial=()"}
# Home servers: the browser may also reach the user's own services on the LAN (own Spoolman at http://<ip>:7912)
WEBAPP_HEADERS_HOME = {**WEBAPP_HEADERS, "Content-Security-Policy": WEBAPP_CSP.replace(
    "connect-src 'self' blob: data: https://cdn.jsdelivr.net", "connect-src 'self' blob: data: http: https:")}


def _webapp() -> Path | None:
    """The web app (Expo web build) at /: in the cloud and on home servers. Not on bridge-only containers (no web app in
    that image)."""
    if settings.bridge_only:
        return None
    d = Path(settings.webapp_dir)
    return d if (d / "index.html").is_file() else None


def _webapp_headers() -> dict[str, str]:
    return WEBAPP_HEADERS if settings.cloud else WEBAPP_HEADERS_HOME


def _webapp_index(d: Path) -> HTMLResponse:
    return HTMLResponse((d / "index.html").read_text(encoding="utf-8"),
                        headers={"Cache-Control": "no-cache", **_webapp_headers()})


NO_WEBAPP_PAGE = """<!DOCTYPE html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>PocketPrint3D</title><link rel="icon" href="/static/icons/favicon.png">
<body style="font-family:system-ui,sans-serif;max-width:36rem;margin:3rem auto;padding:0 1rem;line-height:1.5">
<h1>PocketPrint3D</h1>
<p>The server runs, but its web app is not installed here. The Docker image (Unraid, Home Assistant, docker compose)
brings it along; when running from source, build it with <code>cd mobile &amp;&amp; npx expo export --platform web</code>
and point <code>webapp_dir</code> (config.yaml) at the <code>dist</code> folder. The apps work without it.</p>
<p lang="de">Der Server läuft, aber seine Web-App ist hier nicht installiert. Das Docker-Image bringt sie mit; die Apps
funktionieren auch ohne sie.</p></body></html>"""


@app.get("/", response_class=HTMLResponse)
def index(request: Request) -> HTMLResponse:
    if settings.bridge_only and not settings.cloud:
        return bridge_page(request)
    d = _webapp()
    if d is not None:
        return _webapp_index(d)
    return HTMLResponse(NO_WEBAPP_PAGE, headers={"Cache-Control": "no-cache"})


@app.api_route("/classic", methods=["GET", "HEAD"], include_in_schema=False)
def classic_index() -> RedirectResponse:
    """The classic page is retired (0.53.0): everything it had is in the web app now. Old bookmarks land on /."""
    return RedirectResponse("/", status_code=308)


@app.get("/sw.js")
def service_worker() -> FileResponse:
    # the classic page's retired service worker: removes its caches and unregisters itself (0.47.0)
    return FileResponse(WEB / "sw.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"})


# ---------- push notifications + Live Activities (0.51.0, printshare/push, docs/PUSH.md) ----------
_RELAY: "push_relay.Relay | None" = None
_NOTIFIER: "push_notify.Notifier | None" = None
_PUSH_LOCK = threading.Lock()
_MAIN_LOOP: asyncio.AbstractEventLoop | None = None
DECISION_S = 10 * 60          # a job waiting for "check or cancel" (wrong material after switching on) waits this long
DECISIONS: dict[str, tuple[asyncio.Event, dict[str, Any]]] = {}


def _relay() -> "push_relay.Relay | None":
    """The push relay: only PocketPrint3D Cloud has one (it holds the APNs key)."""
    global _RELAY
    if not settings.cloud:
        return None
    with _PUSH_LOCK:
        if _RELAY is None:
            apns = None
            if settings.apns_key and settings.apns_key_id and settings.apns_team_id:
                try:
                    apns = push_apns.APNs(settings.apns_key, settings.apns_key_id, settings.apns_team_id,
                                          settings.apns_topic)
                except (OSError, ValueError) as e:
                    import logging
                    logging.getLogger(__name__).error("APNs key not usable: %s", e)
            _RELAY = push_relay.Relay(Path(settings.cloud_db).parent / "push-relay.db", apns)
    return _RELAY


async def _relay_send(handle: str, secret: str, msg: dict[str, Any]) -> None:
    """Cloud: straight into the relay. Own servers and bridges: over HTTPS to the configured relay."""
    relay = _relay()
    if relay is not None:
        try:
            await relay.send(handle, secret, msg)
        except push_relay.RelayError as e:
            if e.status in (404, 410):
                raise push_notify.RelayGone(e.code) from None
            raise
        return
    if not settings.push_relay or settings.push_relay == "off":
        raise RuntimeError("push notifications are switched off on this server")
    async with httpx.AsyncClient(timeout=15) as client:
        r = await client.post(f"{settings.push_relay}/push/send", json={"handle": handle, "secret": secret, "message": msg},
                              headers={"User-Agent": f"PocketPrint3D/{app.version}"})
    if r.status_code in (404, 410):
        raise push_notify.RelayGone(str(r.status_code))
    if r.status_code != 200:
        raise RuntimeError(f"push relay answered {r.status_code}: {r.text[:120]}")


def _notifier() -> "push_notify.Notifier":
    global _NOTIFIER
    with _PUSH_LOCK:
        if _NOTIFIER is None:
            base = Path(settings.cloud_db).parent if settings.cloud else Path(settings.config_dir or ".")
            _NOTIFIER = push_notify.Notifier(base / "push.db", _relay_send)
    return _NOTIFIER


def _push_enabled() -> bool:
    return not settings.bridge_only and (settings.cloud or settings.push_relay not in ("", "off"))


def _push_run(coro) -> None:
    """Fire and forget from sync code too (endpoints in the thread pool, the job tracker)."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        if _MAIN_LOOP is not None and _MAIN_LOOP.is_running():
            asyncio.run_coroutine_threadsafe(coro, _MAIN_LOOP)
        else:
            coro.close()
        return
    _spawn(coro)


async def _safe(coro) -> None:
    try:
        await coro
    except Exception:  # noqa: BLE001 - a notification never breaks a print
        import logging
        logging.getLogger(__name__).exception("push")


def _printer_name(owner: str, printer_id: str) -> str:
    if owner != "local" and ACCOUNTS is not None:
        row = next((p for p in ACCOUNTS.printers(owner) if p.get("id") == printer_id), None)
        return str((row or {}).get("custom_name") or (row or {}).get("name") or printer_id)
    try:
        return settings.printer(printer_id).name or printer_id
    except KeyError:
        return printer_id


def _job_file(job: dict[str, Any]) -> str:
    name = job.get("printer_file") or Path((job.get("result") or {}).get("gcode") or "").name
    return Path(name).stem if name else ""


def _job_printer(job: dict[str, Any]) -> str:
    return job.get("printer") or (job.get("result") or {}).get("printer") or ""


def _push_event(job: dict[str, Any] | None, event: str, printer: str = "", owner: str | None = None,
                **fields: Any) -> None:
    """Tell the account's phones (when they want it) - from anywhere, never blocking. Events in
    `PICTURE_EVENTS` take a camera picture first when a phone wants pictures (0.54.0)."""
    if not _push_enabled():
        return
    owner = owner or (job or {}).get("owner", "local")
    printer = printer or (_job_printer(job) if job else "")
    if job is not None:
        fields.setdefault("file", _job_file(job))
    name = _printer_name(owner, printer) if printer else ""
    n = _notifier()
    if event in push_notify.PICTURE_EVENTS and printer and n.wants(owner, "snapshots", printer):
        async def with_picture() -> None:
            image = await _push_picture(owner, printer)
            await n.emit(owner, event, job, printer, name, image=image, **fields)
        _push_run(_safe(with_picture()))
        return
    _push_run(_safe(n.emit(owner, event, job, printer, name, **fields)))


# camera pictures for notifications (0.54.0): one-time addresses, the random token is the secret (like the ML frames)
PUSH_IMAGES: dict[str, tuple[float, bytes]] = {}
PUSH_IMAGE_TTL_S, PUSH_IMAGE_MAX = 15 * 60, 40


async def _push_picture(owner: str, printer_id: str) -> str | None:
    """Take a camera picture for a notification; its server-relative address, or None without a camera."""
    try:
        if owner == "local":
            acct = Account("local", settings)
        else:
            user = ACCOUNTS.user(owner) if ACCOUNTS is not None else None
            if user is None:
                return None
            acct = _user_account(user, "")
        res = await asyncio.wait_for(camera_snapshot(printer_id, w=800, acct=acct), 25)
        jpeg = bytes(res.body)
    except Exception:  # noqa: BLE001 - no camera, unreachable, phone-only printer in the cloud: text only
        return None
    now = time.time()
    for tok in [t for t, (at, _) in PUSH_IMAGES.items() if now - at > PUSH_IMAGE_TTL_S]:
        PUSH_IMAGES.pop(tok, None)
    while len(PUSH_IMAGES) >= PUSH_IMAGE_MAX:
        PUSH_IMAGES.pop(next(iter(PUSH_IMAGES)))
    token = secrets.token_urlsafe(24)
    PUSH_IMAGES[token] = (now, jpeg)
    return f"/api/push/image/{token}.jpg"


@app.get("/api/push/image/{token}.jpg")
def push_image(token: str) -> Response:
    """The camera picture of a notification (15 min; no key: the notification extension has none)."""
    item = PUSH_IMAGES.get(token) if re.fullmatch(r"[A-Za-z0-9_-]{16,64}", token) else None
    if item is None or time.time() - item[0] > PUSH_IMAGE_TTL_S:
        raise HTTPException(404, "no such picture")
    return Response(item[1], media_type="image/jpeg", headers={"Cache-Control": "no-store"})


def _push_milestones(job: dict[str, Any], status: dict[str, Any] | None) -> None:
    """First layer done / halfway: a camera picture as a check, only for phones that switched it on."""
    if not status or not _push_enabled():
        return
    owner, printer = job.get("owner", "local"), _job_printer(job)
    layer, progress = status.get("layer"), status.get("progress")
    events = []
    if isinstance(layer, int) and not isinstance(layer, bool) and layer >= 2:
        events.append("first_layer")
    if isinstance(progress, (int, float)) and not isinstance(progress, bool) and progress >= 50:
        events.append("halfway")
    n = _notifier()
    for event in events:
        if not n.sent_already(owner, job["id"], event) and n.wants(owner, "snapshots", printer):
            _push_event(job, event)


def _push_activity(job: dict[str, Any], status: dict[str, Any] | None = None, kind: str | None = None) -> None:
    if not _push_enabled():
        return
    _push_run(_safe(_notifier().activity(job.get("owner", "local"), job, status, kind)))


def _push_job_changed(job: dict[str, Any], before: str | None, status: dict[str, Any] | None = None,
                      kind: str | None = None) -> None:
    """After a job's state or its printer's status changed: notifications for the transitions, Live Activity update."""
    state = job.get("state")
    if state != before and state in ("finished", "cancelled"):
        _push_event(job, state)
    if state == "started" and kind in ("paused", "error") and job.get("push_kind") != kind:
        extra = {}
        if kind == "paused" and status and isinstance(status.get("pause_reason"), dict):       # 0.55.0
            extra = {"pause": status["pause_reason"], "layer": status.get("layer")}
        _push_event(job, kind, once=False, **extra)
    if state == "started":
        job["push_kind"] = kind if kind in ("paused", "error") else None
        if kind not in ("paused", "error"):
            _push_milestones(job, status)
    _push_activity(job, status, kind)


def _push_send_failed(job: dict[str, Any], reason: str) -> None:
    _push_event(job, "send_failed", once=False, reason=reason.removeprefix("Not started: ")[:160])
    _push_activity(job)


def _push_alert(printer_id: str) -> None:
    """AI failure detection raised an alert (home server, bridge)."""
    if settings.bridge and not settings.cloud:
        _push_run(_safe(BRIDGE_CLIENT.event("watch.alert", {"printer": printer_id})))
    job = next((j for j in JOBS.values() if j.get("state") == "started" and _job_printer(j) == printer_id
                and j.get("owner", "local") == "local"), None)
    _push_event(job, "ai_alert", printer=printer_id, owner="local", once=False)


WATCHER.on_alert = _push_alert


class PushDevice(BaseModel):
    handle: str
    secret: str
    key: str                                  # 32 random bytes (base64) - the phone decrypts notifications with it
    platform: str = "ios"
    lang: str = "de"
    name: str = ""
    prefs: dict[str, Any] | None = None


class PushDeviceUpdate(BaseModel):
    prefs: dict[str, Any] | None = None
    lang: str | None = None
    name: str | None = None
    start_handle: str | None = None          # push-to-start of Live Activities ("" removes it)
    start_secret: str | None = None


class PushActivity(BaseModel):
    handle: str
    secret: str
    device: str | None = None


class JobDecision(BaseModel):
    action: str = Field(pattern="^(start|abort)$")
    confirm: bool = False


def _push_or_404() -> "push_notify.Notifier":
    if not _push_enabled():
        raise HTTPException(404, "push notifications are switched off on this server")
    return _notifier()


@app.get("/api/push")
def push_info(acct: Account = Depends(auth)) -> dict[str, Any]:
    """Where the app registers its tokens, and the phones of this account."""
    n = _push_or_404()
    relay = _relay()
    return {"relay": settings.push_relay if relay is None else None, "relay_here": relay is not None,
            "available": relay.available if relay is not None else True,
            "groups": sorted(set(push_notify.GROUPS.values())) + ["activities"],
            "defaults": push_notify.DEFAULT_PREFS, "devices": n.devices(acct.id)}


@app.post("/api/push/devices")
def push_add_device(req: PushDevice, acct: Account = Depends(auth)) -> dict[str, Any]:
    try:
        return _push_or_404().add(acct.id, req.handle, req.secret, req.key, req.name, req.lang, req.platform, req.prefs)
    except push_notify.PushError as e:
        raise HTTPException(400, str(e))


@app.put("/api/push/devices/{device_id}")
def push_update_device(device_id: str, req: PushDeviceUpdate, acct: Account = Depends(auth)) -> dict[str, Any]:
    start = None if req.start_handle is None else (req.start_handle, req.start_secret or "")
    try:
        return _push_or_404().update(acct.id, device_id, req.prefs, req.lang, req.name, start)
    except KeyError:
        raise HTTPException(404, "unknown device")
    except push_notify.PushError as e:
        raise HTTPException(400, str(e))


@app.delete("/api/push/devices/{device_id}")
def push_remove_device(device_id: str, acct: Account = Depends(auth)) -> dict[str, Any]:
    try:
        _push_or_404().remove(acct.id, device_id)
    except KeyError:
        raise HTTPException(404, "unknown device")
    return {"deleted": device_id}


@app.post("/api/push/devices/{device_id}/test")
async def push_test(device_id: str, acct: Account = Depends(auth)) -> dict[str, Any]:
    try:
        ok = await _push_or_404().test(acct.id, device_id)
    except KeyError:
        raise HTTPException(404, "unknown device")
    except push_notify.PushError as e:
        raise HTTPException(410, str(e))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"the push relay is not reachable: {e}")
    return {"sent": ok}


@app.post("/api/jobs/{job_id}/live-activity")
async def job_live_activity(job_id: str, req: PushActivity, acct: Account = Depends(auth)) -> dict[str, Any]:
    """The phone started a Live Activity for this job (or got one by push-to-start): keep it up to date."""
    job = _own_job(acct, job_id)
    n = _push_or_404()
    try:
        n.add_activity(acct.id, job_id, req.handle, req.secret, req.device)
    except push_notify.PushError as e:
        raise HTTPException(400, str(e))
    await _safe(n.activity(acct.id, job))
    return {"state": push_notify.activity_state(job)}


@app.post("/api/jobs/{job_id}/decision")
async def job_decision(job_id: str, req: JobDecision, acct: Account = Depends(auth)) -> dict[str, Any]:
    """A job waits because a slot holds another material than chosen (after switching the printer on): start anyway
    (needs confirm, NF-05) or cancel."""
    job = _own_job(acct, job_id)
    if job.get("state") != "needs_decision":
        raise HTTPException(409, f"job is {job.get('state')}, not waiting for a decision")
    if req.action == "start" and not req.confirm:
        raise HTTPException(400, "starting a print needs confirm=true")
    via = _via_bridge(acct, _job_printer(job))
    if via:
        try:
            await HUB.call(via[0], acct.id, "job.decision", {"job": job_id, "action": req.action, "confirm": req.confirm})
        except BridgeError as e:
            raise HTTPException(502 if e.code != "unknown_method" else 409,
                                "the bridge is too old for this - update it" if e.code == "unknown_method" else str(e))
        job.update(state="sending", decision=None)
        return {"job": job_id, "state": job["state"]}
    waiting = DECISIONS.get(job_id)
    if waiting is None:
        raise HTTPException(409, "the job no longer waits")
    waiting[1]["action"] = req.action
    waiting[0].set()
    return {"job": job_id, "state": "sending"}


async def _await_decision(job: dict[str, Any], problems: list[dict[str, Any]]) -> str:
    """Wait for the user ("start" / "abort"); "timeout" after DECISION_S."""
    ev, holder = asyncio.Event(), {}
    DECISIONS[job["id"]] = (ev, holder)
    job.update(state="needs_decision", slot_problems=problems,
               decision={"until": time.time() + DECISION_S, "problems": problems})
    lang_problem = problems[0]
    _push_event(job, "decision", once=False, problem_data=lang_problem)
    _push_activity(job)
    if settings.bridge and not settings.cloud and (job.get("request") or {}).get("cloud_job"):
        _push_run(_safe(BRIDGE_CLIENT.event("job.decision", {"job": job["request"]["cloud_job"], "problems": problems,
                                                             "until": job["decision"]["until"]})))
    try:
        await asyncio.wait_for(ev.wait(), DECISION_S)
        return holder.get("action") or "abort"
    except asyncio.TimeoutError:
        return "timeout"
    finally:
        DECISIONS.pop(job["id"], None)
        job["decision"] = None
        if job.get("state") == "needs_decision":
            job["state"] = "sending"


@app.post("/push/register")
def push_register(request: Request, body: dict[str, Any]) -> dict[str, Any]:
    """Relay (cloud): an APNs token → handle + secret. No login: the phone registers before it knows any server."""
    relay = _relay()
    if relay is None:
        raise HTTPException(404, "no push relay here")
    try:
        return relay.register(str(body.get("token") or ""), str(body.get("kind") or "device"),
                              str(body.get("env") or "production"), str(body.get("platform") or "ios"),
                              _client_ip(request) or "")
    except push_relay.RelayError as e:
        raise HTTPException(e.status, {"error": e.code, "message": str(e)})


@app.post("/push/send")
async def push_send(body: dict[str, Any]) -> dict[str, Any]:
    """Relay (cloud): any PocketPrint3D server sends a message through a handle it got from the phone."""
    relay = _relay()
    if relay is None:
        raise HTTPException(404, "no push relay here")
    msg = body.get("message")
    if not isinstance(msg, dict):
        raise HTTPException(400, {"error": "invalid", "message": "message is missing"})
    try:
        return await relay.send(str(body.get("handle") or ""), str(body.get("secret") or ""), msg)
    except push_relay.RelayError as e:
        raise HTTPException(e.status, {"error": e.code, "message": str(e)})


@app.post("/push/unregister")
def push_unregister(body: dict[str, Any]) -> dict[str, Any]:
    relay = _relay()
    if relay is None:
        raise HTTPException(404, "no push relay here")
    try:
        relay.remove(str(body.get("handle") or ""), str(body.get("secret") or ""))
    except push_relay.RelayError as e:
        raise HTTPException(e.status, {"error": e.code})
    return {"deleted": True}



# Web app (cloud): its files, and index.html for the app's own routes (/printers, /job/…). Answered only where no route
# matched (404), so every API route - also ones added later - wins. Hashed bundles may be cached for long; index.html never.
def _webapp_response(path: str) -> Response | None:
    d = _webapp()
    if d is None or path.startswith(("api/", "static/", "spoolman/")):
        return None
    target = (d / path).resolve()
    if path and target.is_file() and target.is_relative_to(d.resolve()):
        cache = "public, max-age=31536000, immutable" if path.startswith("_expo/static/") else "public, max-age=3600"
        return FileResponse(target, headers={"Cache-Control": cache, **_webapp_headers()})
    if "." in path.rsplit("/", 1)[-1]:
        return None                                      # a missing file, not an app route
    return _webapp_index(d)


@app.exception_handler(StarletteHTTPException)
async def _http_errors(request: Request, exc: StarletteHTTPException) -> Response:
    if exc.status_code == 404 and request.method in ("GET", "HEAD") and exc.detail == "Not Found":
        page = _webapp_response(request.url.path.lstrip("/"))
        if page is not None:
            return page
    return await http_exception_handler(request, exc)
