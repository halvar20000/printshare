# CLAUDE.md — PocketPrint3D, formerly PrintShare (project "3dprinting from Smartphone")

Handover from the Claude Cowork session of 2026-09-26. Read this first, then
`docs/ROADMAP.md` (status vs. requirements) and
`Mobile Print-App – Softwareanforderungen.md` (full requirements spec by Dominique, German).

## What this is
A self-hosted "Bambu Handy for everyone else": send a Printables/Thingiverse link
from the phone → the server downloads the model, slices it with the OrcaSlicer
command line, uploads the G-code to the printer and starts it.
Open source (MIT), personal use first, documented on YouTube later.

- GitHub: https://github.com/halvar20000/printshare (public, branch `main`, first commit 168359d)
- This folder is the working copy on Unraid: `/mnt/user/AI/Projects/3dprintinghandy`
  (seen from the Mac as `/Volumes/AI/Projects/3dprintinghandy`). The old copy in
  `~/Developer/3dprintinghandy` on the Mac is obsolete.

## People and hardware
- **Thomas** (owner, GitHub `halvar20000`): Elegoo Centauri Carbon with **stock firmware**
  → adapter `elegoo_sdcp`. Also 2× Bambu P1S (not in scope, they have Bambu Handy).
  Unraid server "Tower" 192.168.86.230, Tailscale (`tower`), iPhone 14 Pro + Galaxy S24 Ultra.
- **Dominique** (Thomas' son, co-developer, author of the requirements spec): Centauri Carbon
  with **OpenCentauri COSMOS** firmware (Klipper + Moonraker + Mainsail on port 80), plans
  CANVAS (4 lanes via AFC). Runs his own Unraid; installs his own container.
- Communicate with Thomas in the language he writes; for dense technical topics prefer German.
  Give copy-paste-ready commands (he pastes into a plain-text editor first).

## Architecture (P0, implemented)
```
phone ─link─▶ printshare container (Unraid, port 8484) ─▶ Printables GraphQL / Thingiverse API
                   │ OrcaSlicer 2.4.2 CLI (AppImage extracted to /opt/orca)
                   └▶ elegoo_sdcp (pycentauri)  |  moonraker (HTTP /server/files/upload)
```
| File | Purpose |
|---|---|
| `printshare/fetch.py` | parse links, list model files, download (Printables GraphQL `ModelFiles` + `GetDownloadLink`, Thingiverse API w/ token, direct URL, local path for CLI) |
| `printshare/profiles.py` | index OrcaSlicer system presets (JSON from the source tag since 2.5, see below) (shared `ProfileLibrary.cached`), flatten `inherits` + `include`, `compatible()` presets per machine |
| `printshare/slicer.py` | build machine/process/filament JSON, run Orca CLI, extract G-code + estimates |
| `printshare/config.py` | `config.yaml` model, `cosmos` machine preset, bed type, `JobOptions` (per-job material/quality/plate/supports/brim/infill/walls) |
| `printshare/printers/elegoo.py` | stock CC via pycentauri (upload HTTP :80 `/uploadFile/upload` 1 MB chunks, WS :3030 start/status) |
| `printshare/printers/moonraker.py` | Klipper/COSMOS: tries configured URL, then :7125 |
| `printshare/pipeline.py` | `prepare_job` (download + slice, queue via `max_parallel_slices`) → `send_job`; `run_job` = both |
| `printshare/api.py` | FastAPI: app flow `/api/jobs` → review → `/send` (confirm required), options, printer control, PWA files |
| `printshare/web/` | only `sw.js` (unregisters the retired PWA worker) and `icons/` (`scripts/make_icons.py`); the classic PWA was removed in 0.53.0, the web app is the Expo build (docs/WEB.md) |
| `printshare/cli.py` | `printshare print|files|status|presets|printers|serve` |
| `tests/` | fake SDCP printer + fake Moonraker (aiohttp); `test_api.py` app flow; preset tests need `ORCA_PROFILES`; real slicing needs `ORCA_ROOT` |

## Hard-won findings (do not re-learn these)
1. Orca CLI rejects flattened presets unless `"from": "system"` → otherwise
   "process not compatible with printer", exit 239/-17.
2. Orca CLI defaults `curr_bed_type` to Cool Plate (35 °C bed for PLA). We set it
   explicitly (`bed_type`, default "Textured PEI Plate" → 60 °C).
3. `--allow-newer-file` takes NO value (with "1" Orca treats "1" as a file).
4. Orca writes `00000.log` into its CWD → subprocess runs with `cwd=work`.
5. Output: `--export-3mf result.3mf` + `--outputdir`; plain `plate_1.gcode` also appears.
   The CLI writes **no thumbnails** headless (checked 2026-10-02: no blocks at all) → since 0.20.0
   `printshare/thumbnails.py` adds them after slicing (see "Thumbnails" below).
6. Orca CLI *does* have `--arrange 1` and `--orient` (spec PL-04 says it doesn't — it does, v2.4.2).
7. COSMOS ≥ 26.07 e-stops on stock Elegoo start G-code (`M729`, `M8213`). `machine_preset: cosmos`
   replaces start/end with `SET_PRINT_STATS_INFO TOTAL_LAYER=…` + `PRINT_START EXTRUDER=[nozzle_temperature_initial_layer]
   BED=[bed_temperature_initial_layer_single] CHAMBER=[chamber_temperature] TOOL={initial_tool}` / `PRINT_END`,
   and (from Dominique's COSMOS AFC profile, 2026-09-29) the tool change `T[next_extruder] PURGE_LENGTH=[flush_length]`
   instead of Elegoo's CANVAS `M6211`, ramming/parking moves 0, pause `PAUSE`. Dominique's profile used the
   legacy placeholders `[first_layer_temperature]`/`[first_layer_bed_temperature]`; we keep the Orca names.
   Preferred long-term: official COSMOS Orca profile (https://cloud.orcaslicer.com/b/3fad3c38f25f)
   exported as JSON → `machine_file:`. Up to 0.5.0 `machine_preset: cosmos` only swapped start/end (no `TOOL=`,
   Elegoo `M6211`/`M600` left in place, #6); since 0.6.0 it carries the AFC values above, so the built-in preset
   and Dominique's AFC COSMOS preset as `machine_file` (verified on the printer 2026-09-29, see below) give the
   same start/tool-change/pause code.
8. Stock CC upload port is **80**, not 3030 as some docs claim (pycentauri verified live).
   Thomas' CC (192.168.86.144, FW V0.3.0-o) did NOT push Attributes (MainboardID) even when
   idle → adapter now gets it via unicast UDP discovery (`M99999` to host:3000) unless
   `mainboard_id` is set in config. Broadcast discovery doesn't work from bridged containers.
9. Running slicing on the event loop froze the web server → fixed with `asyncio.to_thread`.
10. Relevant Orca preset names: machine `Elegoo Centauri Carbon 0.4 nozzle`,
    process `0.20mm Standard @Elegoo CC 0.4 nozzle`, filament `Elegoo PLA @ECC`.
11. CC1 FW V0.3.0-o acknowledges an SDCP start (Cmd 128, Ack 0) sent right after the upload but
    silently drops it. `elegoo.py` waits until the file is listed (Cmd 258), then checks that the
    printer leaves its resting state and retries once. Resting = IDLE 0, STOPPED 8, COMPLETED 9 — after a
    print the CC stays in COMPLETED, so "not idle" is no proof of a new start (bug seen live 2026-09-28).

## Verified so far (sandbox, 2026-09-26)
- 6/6 tests green (`ORCA_ROOT=/path/to/squashfs-root pytest -q`).
- Live Printables download + slice: Benchy → 34m52s / 11.4 g (COSMOS), 3MF input works.
- API end-to-end against fake Moonraker; web server stays responsive while slicing.
- 2026-09-26 on Unraid (after reboot): container runs; API job Benchy `start:false` → 35m32s / 11.49 g,
  `3dbenchy.gcode` (2.6 MB, 240 layers) arrived on Thomas' CC via SDCP. **NOT yet verified:** a real
  started print (SDCP), anything on COSMOS.

## First real print (reported by Thomas 2026-09-28)
- Thomas printed something on 2026-09-27 and it worked (Centauri Carbon, stock firmware / SDCP).
  Details of the path used (app / web / CLI) not recorded yet.

## First COSMOS print (Dominique, 2026-09-29)
- Centauri Carbon with COSMOS + CANVAS (AFC, 4 lanes), Moonraker `http://192.168.0.95`, Unraid template container
  `PrintShare`. Benchy sliced by PrintShare, **started from the iOS app** (local Xcode dev build, iPhone 14 Pro,
  iOS 27, built from a2614f0 = before 0.5.0): AFC unloaded the lane in the toolhead (T1), loaded T0, print runs
  as intended. No problems seen so far.
- Machine preset: Dominique's Orca user preset *"AFC COSMOS - Elegoo Centauri Carbon 0.4 nozzle - Cosmos AFC"*
  (`inherits: Elegoo Centauri Carbon 0.4 nozzle`, `single_extruder_multi_material = 1`, 4 lanes) as
  `machine_file: "/config/profiles/AFC COSMOS - Elegoo Centauri Carbon 0.4 nozzle - Cosmos AFC.json"`, no
  `machine_preset`. Its start code: `M104 S0` / `M140 S0` / `SET_PRINT_STATS_INFO TOTAL_LAYER=[total_layer_count]` /
  `PRINT_START EXTRUDER=[first_layer_temperature] BED=[first_layer_bed_temperature] CHAMBER=[chamber_temperature]
  TOOL={initial_tool}`; tool change `T[next_extruder] PURGE_LENGTH=[flush_length]` + `; FLUSH_START … ; FLUSH_END`;
  pause `PAUSE`; end `PRINT_END`.
- AFC's `PRINT_START` evaluates `TOOL=`: no separate `T0` needed. Orca only writes `T<n>` after `PRINT_START`
  when several filaments are used; with one filament the lane comes from `TOOL={initial_tool}` alone (always 0 =
  lane 1 until lane selection exists, #6). The CLI slices a 4-lane SEMM preset with a single filament fine.
- Result identical to the system preset: 240 layers, 34m52s, 11.36 g, `0.20mm Standard @Elegoo CC 0.4 nozzle`,
  `Elegoo PLA @ECC`, Textured PEI, 210/60 °C.
- Compared with a G-code from the Orca desktop (same presets, 2 colours): some process/filament values differ
  (flow ratio 1 vs 0.98, fan_min_speed 100 vs 50, gap fill nowhere vs everywhere, inner wall/travel accel …).
  Not a flattening bug: `ProfileLibrary` against the Mac's Orca 2.4.2 bundle gives exactly PrintShare's values;
  the other desktop had different (online-updated) Elegoo system profiles.
- Where Orca keeps user presets: `~/Library/Application Support/OrcaSlicer/user/default/` without login,
  `user/<uuid>/` when logged in to Orca Cloud (then synced; idea for automatic import: #7).
- Manual `machine_file` needs the "managed" mode off: empty *Printer IP address* in the Unraid template,
  otherwise `config.yaml` is regenerated on every start. The CLI (`docker exec … printshare print`) reads
  `config.yaml` on every call; the server only at start → restart the container after editing. Too complex
  for users → #2 (upload button, keep uploaded profile in managed mode).

## iOS dev build findings (2026-09-29)
- iOS 27 SDK: apps crash at launch without the UIScene life cycle
  (`UIApplicationEvaluateRuntimeIssueForNoSceneLifecycleAdoption`); the Expo SDK 57 template (≤ 57.0.27) lacks
  it → `mobile/plugins/with-scene-lifecycle.js` (PR #1). Open `ios/PrintShare.xcworkspace`, not the
  `.xcodeproj` ("No such module 'Expo'"); `pod install` needs `LANG=en_US.UTF-8`; after `expo prebuild` set the
  team again for PrintShare + ShareExtension.
- Pairing command: the Unraid template names the container `PrintShare` (docker exec is case-sensitive),
  compose / `docker run` use `printshare` → app + docs show both (PR #1).

## Open issues (GitHub, checked 2026-10-11)
- #2 profile upload, #3 camera, #4 G-code preview, #5 printer control, #6 AFC lane selection, #9 power via HA,
  #10 pairing QR in the web UI, #12 slots before slicing, #16 Printables in the app: all **closed** 2026-10-06.
- Still open: #7 Orca Cloud profile sync (account sync built in 0.42.0-0.45.0, waits for an own client_id) ·
  #21 question: route the app's Spoolman access through the server instead of directly? ·
  #24 set slots on Klipper/AFC (COSMOS + CANVAS): material, colour and spool to the AFC lane ·
  #25 Centauri stock firmware (SDCP) + CANVAS: read and set slots · #26 set slots for printers the phone reaches
  directly (cloud without a bridge) · #27 slots for other multicolour systems (Prusa MMU3/XL via PrusaLink, Happy Hare,
  OctoPrint) · #28 own server behind a reverse proxy (Nginx) with a sub-path and a login in front ·
  #30 Android: delete printer profiles by selection, not only by long press.

## Current state of the Unraid install (2026-09-26 evening)
- `docker build` is GREEN on Unraid (image `printshare:0.1`, Orca 2.4.2 `--help` runs). Needed extra
  libs (libSM/ICE/secret/wayland…) — Dockerfile now fails the build listing all missing libs (ldd check).
- Install = `bash scripts/unraid-install.sh cc-thomas` (as root on the host). Copies the gitignored
  `config.yaml` from the project folder (token, printer 192.168.86.144, mainboard_id) to
  `/mnt/user/appdata/printshare/` on first run. `APPDATA` in the script is the config location.
- Container RUNNING since the reboot (config in /mnt/user/appdata/printshare). Earlier the script hung at `mkdir -p /mnt/user/appdata/...` because Unraid's
  `shfs` (/mnt/user) had been deadlocked since 2026-09-21 (smbd + `find /mnt/user/.thumbnails -delete`;
  every create at /mnt/user top level hangs in D state; hetzner-cls backups hung too).
  Logs saved to `/boot/logs/shfs-hang-2026-09-26/`. Fixed by reboot 2026-09-26 19:36 UTC.
- Array itself is fine (all disks DISK_OK; slot 29 DISK_NP_DSBL = empty parity2 slot, normal).
- This claude-agent container has no Docker socket and only sees `/mnt/user/AI`; it CAN reach the
  LAN (printer 192.168.86.144, host 192.168.86.230).

## Smartphone app — native (decided 2026-09-27)
- Thomas wants a **native app for iOS + Android for public use** (user-friendly). Dominique has the Apple
  developer account. Built with **Expo SDK 57 / React Native** in `mobile/` (expo-router, `src/app/`),
  see `mobile/README.md`. Builds via EAS (`eas build`, `eas submit` → TestFlight); no Mac needed.
  Bundle id `io.github.halvar20000.printshare`, URL scheme `printshare://`.
- Share menu via `expo-share-intent` (iOS share extension + Android intent filters; needs a dev build, not Expo Go).
- Pairing: `docker exec printshare printshare pair --url http://<ip>:8484` shows a QR code
  (`printshare://connect?url=…&token=…`); the app scans it (expo-camera) and stores it in SecureStore.
- Server additions for the app: `GET /api/info`, `POST /api/uploads?name=` (raw body, links as `upload:<id>`,
  never raw paths), status `kind`, start refused with 409 while the printer is busy (DR-03).
- Verified here: tsc, expo lint, expo-doctor, `expo export` for ios/android/web; web build clicked through
  with puppeteer against a mock API. NOT yet run on a real device (needs an EAS dev build).
- Always check the SDK-versioned Expo docs before touching Expo APIs (see `mobile/AGENTS.md`).

## PWA (2026-09-26, kept as browser fallback)
- Thomas first chose a PWA: iPhone + Android, no Apple account, deployable from here.
  App-MVP (spec phase 2) implemented: share/paste link → options → slice → review (time, g, layers,
  changed values) → "plate empty" checkbox → Print / Upload only; jobs list; printer tab with
  pause/resume/cancel. UI checked with headless Chromium (puppeteer-core) at 390×844, light + dark.
- Install/share need HTTPS: `tailscale serve --bg --https=8443 http://127.0.0.1:8484` on the host.
- NOT yet verified on real phones or with real slicing through the new flow (Orca can't run in the
  claude-agent container: its glibc is too old → test slicing only inside the Docker image).

## Distribution (2026-09-27)
- Image `ghcr.io/halvar20000/printshare` (:latest + :<pyproject version>), amd64 + arm64, built by
  `.github/workflows/docker.yml` on native runners (tests first). Dockerfile picks the Orca AppImage by
  `TARGETARCH` and carries `io.hass.*` labels. The GHCR package must be set to **public** once.
- First start (`printshare serve` → `printshare/bootstrap.py`): printer from Unraid env (`PRINTER_*`) or
  HA `/data/options.json` → config.yaml regenerated each start ("managed"); no printer in the form →
  hand-written config.yaml untouched. Token kept/generated; log shows token + pairing QR
  (`PRINTSHARE_URL` / HA `server_url`, HA falls back to the supervisor network info).
- Unraid: `unraid/printshare.xml` (install via templates-user curl). HA: `repository.yaml` +
  `homeassistant/printshare/` (addon_config → /config, /data = add-on data). HA version must equal the
  pyproject version (test enforces it) and bump both for HA to offer an update.
- The HA supervisor reads every `config.{yaml,json}` in the repo as an add-on → example config is
  `config-example.yaml`; `tests/test_bootstrap.py` guards against stray ones.
- Empty env vars never clear the token (Unraid passes unused fields as empty strings).

## Model search (2026-09-27, spec MQ-05/06)
- `printshare/search.py` (adapters `PrintablesSource`, `ThingiverseSource`), API `/api/sources`, `/api/search`,
  `/api/models/{source}/{id}`; app tab `discover.tsx` + `model/[source]/[id].tsx`.
- Printables GraphQL (introspection disabled, found by probing): `searchPrints2(query, limit, offset,
  ordering: best_match|popular|makes_count|rating|latest)` → `totalCount`, `items{…premium price…}`;
  `latest` ignores the query. `print(id)` has `summary description images nozzleDiameters layerHeights
  materials weight printDuration stls`. Paid (`price`) / `premium` models are filtered out.
- Printables images: original can be 6+ MB; thumbnails at
  `<dir>/thumbs/{cover|inside}/{WxH}/<orig ext>/<stem>.jpg` (list 320x240 cover, detail 1280x960 inside).
- Thingiverse verified live 2026-09-28 on Tower (0.3.0, token set, app type "Web App", app URL = GitHub
  repo): search, details (33 images, license, stats), file list, download + slice of a thing file.
  Search hits carry no download count (only the detail call does).
- Tower now runs the Unraid-template container (0.3.0, printer id `centauri-carbon`); its API token is
  in /mnt/user/appdata/printshare/config.yaml, the project-folder config.yaml is stale.

## App releases (2026-09-28)
- EAS project `@halvar20000/printshare` (ID 29ebeeac-4fb7-451c-b335-cdacaf3a8afd, Expo account
  halvar20000). Token for CLI builds: `.expo-token` in the project root (gitignored) →
  `EXPO_TOKEN=$(cat ../.expo-token) npx eas-cli@latest build -p android --profile production --non-interactive`.
- Android upload key generated and stored by EAS (Play App Signing holds the app key). versionCode is
  remote/auto-incremented; first Play build: 0.1.0 (2), `releases/printshare-0.1.0-2.aab` (gitignored).
- Thomas has a Play developer account (3 apps published before). PrintShare 0.1.0 (2) is in
  **Play internal testing** since 2026-09-28. Before public release: privacy policy URL, data safety,
  store listing (DE/EN, screenshots, 1024×500 graphic), and a demo mode or server access for the review.
- iOS not built yet (Dominique's Apple developer account; `eas build -p ios`).

## Home / away addresses (2026-09-28)
- App `Server` has `url` (home) + optional `remoteUrl` (Tailscale). `Api` probes both via `/api/info`
  (4 s, first answer wins), caches per server, re-probes on app foreground (`resetRoutes`) and after a
  network error; only GETs are retried on the other address (never a print start / job creation).
- Pairing link `printshare://connect?url=…&token=…&remote=…`; server env `PRINTSHARE_REMOTE_URL`,
  HA option `remote_url`, CLI `printshare pair --remote-url`. Tested in the web build with an
  unreachable home IP (10.255.255.1): connects via away address in ~2 s.

## PrusaLink + OctoPrint adapters (2026-09-28, 0.4.0)
- `printers/prusalink.py`: PrusaLink v1 (spec: prusa3d/Prusa-Link-Web spec/openapi.yaml). Digest auth user
  `maker` + password from the printer screen (or X-Api-Key on old firmware). Upload `PUT
  /api/v1/files/<storage>/<name>` with `Print-After-Upload: ?1`, `Overwrite: ?1`; storage from
  `/api/v1/storage` (MK4: usb); status `/api/v1/status` + `/api/v1/job`; pause/resume `PUT
  /api/v1/job/<id>/pause|resume`, stop `DELETE /api/v1/job/<id>`. Orca 2.4.2 Prusa presets write plain
  G-code (no binary_gcode) and declare `host_type: prusalink`.
- `printers/octoprint.py`: API key; `POST /api/files/local` multipart select/print; `effectivePrint`
  false → error; `GET /api/job` + `/api/printer` (409 = printer not connected → state offline).
- Adapters normalise states (standby/printing/paused/complete/cancelled/error/attention/offline) for
  `api.printer_kind`. Only tested against fakes (`tests/fakes.py`) – no real Prusa/OctoPrint yet.
- Safety: prusalink/octoprint require an explicit Orca `printer_profile` (never the CC default); missing
  process/filament come from the machine preset's `default_print_profile` / `default_filament_profile`
  (`config._machine_defaults`). Unraid template profile fields now default to empty.

## Leveling switch + G-code preview (2026-09-28, 0.5.0)
- Leveling: `adapter.send(..., leveling=None|bool)`; only `LEVELING_TYPES = ("elegoo_sdcp",)` honour it
  (pycentauri `start_print(auto_leveling=…)` → SDCP `Calibration_switch`). `/api/printers` returns
  `leveling` (default, or null = no switch in the app); `/send` takes `leveling`; CLI `--no-leveling`.
- Preview: `printshare/gcode_preview.py` parses G0-G3 (arcs linearised), G90/91, M82/83, G92, Orca
  `;LAYER_CHANGE`/`;Z:`/`;TYPE:`; output ints in 1/20 mm, collinear points merged (no distance filter –
  it ate corners), prime line attached to layer 1, bounds without `Custom` (start code). Cached as
  `<gcode>.preview.json`; GZip middleware. Synthetic 300-layer 4.5 MB G-code → 0.95 MB JSON in 0.4 s.
  Not yet checked against a real Orca G-code from the CC — do that on Tower after the update.

## Multicolour groundwork (2026-09-29, 0.6.0) – for Dominique's COSMOS + AFC
- `printshare/model_info.py`: colours of 3MF projects – Orca/Bambu `Metadata/project_settings.config`
  (JSON `filament_colour`) + `model_settings.config` (object/part `extruder`), PrusaSlicer
  `Slic3r_PE.config` (quoted `;`-lists, `extruder_colour` wins if set) + `Slic3r_PE_model.config`;
  `paint_color`/`mmu_segmentation` on triangles = painted → all filaments used. `/api/inspect`.
- `pipeline.fetch_model`: download cache `work_dir/cache/<sha1>` (24 h) used by inspect + slicing, and since 0.10.1 by
  `GET /api/model-file?link=&file=` (the file itself, for the 3D view of the native iOS app).
- Orca CLI (source v2.4.2 OrcaSlicer.cpp): `--load-filaments "f1;f2"` replaces the project's filaments
  **by position**; the 3MF's per-object/painted assignments stay. Slicer writes one preset per model
  colour with `filament_colour` = model colour; `JobOptions.filaments` = preset per colour (None = default).
  Orca recognises its 3MFs by `<metadata name="Application">OrcaSlicer-…` (or BambuStudio-…).
- The stock Centauri profile's `change_filament_gcode` is Elegoo's CANVAS `M6211 T…` + `T[next_extruder]`;
  the `cosmos` preset now uses the AFC tool change from Dominique's profile (see finding 7).
  Still open for AFC: lane data from Moonraker (MA-02) and choosing lanes (`SET_MAP`).
- Lane mapping is planned printer-side (AFC `SET_MAP LANE=… MAP=T…`, CANVAS slot_map), not by rewriting G-code.
  pycentauri 0.9.1: CANVAS status/control only for the CC2 protocol; CC1 `slot_map` format undocumented.
- Preview v2: paths `[type, tool, x…]`, `filament_colors` from the G-code footer (`filament_colour`
  before `extruder_colour`); old cached v1 previews are rebuilt. App: colour/line-type switch, outline
  so white filament is visible.
- CI job `integration` runs all tests inside the built amd64 image (real Orca) before tags are set;
  `test_slice_two_colour_3mf_for_centauri` checks T1 + M6211 + grams per colour with the real Orca.

## Real OrcaSlicer inside this claude-agent container (2026-09-29)
- The container's glibc (Debian 12) is too old for Orca, but an Ubuntu 24.04 rootfs + proot works:
  `/tmp/u24` = ubuntu-base 24.04 + the Dockerfile's apt packages (needed `mknod` /dev/null etc. for apt),
  Orca AppImage extracted on the host into `/tmp/u24/opt/orca`, venv `/venv`; `/tmp/proot` (static, from
  proot.gitlab.io) provides /proc (chroot alone fails: Orca needs /proc/self/exe). Run all tests:
  `/tmp/proot -r /tmp/u24 -b /proc -b /dev -b /sys -b <project>:/src -w /src /bin/bash -c
  'ORCA_ROOT=/opt/orca LANG=C.UTF-8 /venv/bin/python -m pytest -q -p no:cacheprovider tests'`.
  /tmp is not persistent – rebuild it when needed (~10 min).
- Orca crashes (SIGSEGV, no output) on hand-written 3MFs that claim to be Orca/Bambu projects
  (`Application` metadata) but lack its project structure; plain 3MFs are fine. Test projects are
  therefore made by Orca itself (`--load-filament-ids 1,2 --slice 1 --export-3mf`), see `_two_colour_3mf`.
- Verified with the real Orca 2.4.2 (75/75 tests): two-colour project → CC stock `T1` + `M6211`,
  COSMOS `T1 PURGE_LENGTH=` without M6211 + `TOOL=0`, grams per colour, preview colours.

## Own printer profile from the app (issue #2, 2026-09-30, 0.7.0)
- `printshare/user_profiles.py`: upload (JSON or zip/.orca_printer bundle, 5 MB), kind detection, check that
  `inherits` resolves in Orca 2.4.2, `print_host`/`printer_agent` stripped, stored as
  `<config dir>/profiles/<kind>-<name>.json`. Assignment per printer in `<config dir>/printers.d/<id>.yaml`
  (`slicing: {machine_file: <file>, machine: <system base>}`), applied by `config.load_settings` on every
  start → survives the regenerated managed `config.yaml`. `Settings.config_dir` = folder of config.yaml.
- `SlicingConfig`: `machine_preset` is dropped when `machine_file` already has `PRINT_START` (Dominique's point).
- API `/api/profiles` (GET/POST/DELETE), `/api/printers/<id>/profile` (GET/PUT); PUT reloads `api.settings`
  (no restart). App: Settings → printer → `printer/[id].tsx` (upload, choose, standard, long-press delete).
- Real Orca test `test_uploaded_afc_cosmos_preset_slices` with Dominique's preset (`tests/data/afc_cosmos_machine.json`,
  host removed): his legacy placeholders `[first_layer_temperature]` expand fine (EXTRUDER=210 … TOOL=0).
- Since 0.13.0 uploaded process/filament presets are offered too (see "Own quality/material presets" below).

## Lane selection for AFC (issue #6, 2026-09-30, 0.8.0)
- AFC (now `AFCProject/AFC-Klipper-Add-On`): `AFC` object lists `lanes`, `current_load`; each lane is its own
  Klipper object (`AFC_stepper lane1`, `AFC_lane …`, prefix varies) with `map` ("T0"), `load`, `prep`,
  `tool_loaded`, `material`, `color`, `filament_name`, `weight`, `status`. `moonraker._lanes()`:
  `/printer/objects/list` → query `AFC` + lane objects → `status.lanes` (`[]` without AFC).
- Lane choice is made on the review screen, after slicing: `/send` takes `lanes {"<model filament>": <tool>}`;
  `printshare/lanes.py` rewrites a copy of the G-code at send time (`T<n>` at line start, `TOOL=<n>`,
  `M6211 … T<n>`; comments/settings dump untouched). The sliced G-code stays as it is (change lanes without
  re-slicing). AFC's own map (`SET_MAP`) is deliberately not touched. Start refused (409) on an empty lane,
  400 if no lane has that tool.
- App: section "Spuren" (default: loaded lane with the profile's material and the closest colour, else T<n-1>),
  red warning + print blocked for an empty lane, yellow for a material mismatch; printers tab shows lane chips.
- Verified with the real Orca: remap on a COSMOS two-colour G-code (TOOL=2, `T3 PURGE_LENGTH=`).
- Real AFC data from Dominique's COSMOS (AFC 1.2.1, recorded 2026-09-30, `tests/data/cosmos_afc_moonraker.json`):
  Moonraker on port 80 (7125 closed); lanes `CANVAS_1`…`CANVAS_4`; each lane exists as `AFC_lane <n>` (has the
  data), `AFC_stepper <n>` and `AFC_canvas_lane <n>`, and the unit is also `AFC_canvas CANVAS_1` → take exactly
  one object per lane (`AFC_lane`, fallback `AFC_stepper`; bug fixed in 0.9.1: 13 entries instead of 4).
  The tool map is not in lane order (CANVAS_1→T3, CANVAS_2→T1, CANVAS_3→T2, CANVAS_4→T0) – always use `map`.
  Empty lane: `material: null`, `color: ""`, `prep/load: false`, `filament_status: "Not Ready"`.

## Camera in the app (issue #3, 2026-09-30, 0.9.0)
- `printshare/camera.py` + `adapter.camera() -> Camera(stream_url, snapshot_url, headers, auth)`:
  CC1 MJPEG `http://<ip>:3031/video` (verified live on Thomas' CC: 640×360 frames ≈30 KB, ~10 fps ≈ 300 KB/s,
  no snapshot URL → first frame SOI…EOI); Moonraker `/server/webcams/list` (first enabled; WebRTC services →
  snapshot only); OctoPrint `/api/settings` webcam (127.0.0.1/localhost URLs rewritten to the Pi's host);
  PrusaLink `/api/v1/cameras` + `/api/v1/cameras/snap` (digest auth).
- API `/api/printers/<id>/camera` (info), `/camera/snapshot?w=` (Pillow scaling, `no-store`),
  `/camera/stream` (MJPEG passthrough via StreamingResponse; `?token=` for image views without headers).
- App: `components/camera.tsx` (two image slots take turns → no flicker, one download per frame, only while
  focused), printers tab thumbnail (5 s), `camera/[id].tsx` fullscreen Live (WebView `<img>` MJPEG) / Still;
  away (route "remote") defaults to still images. `react-native-webview` added (native → new app build).

## Printer control (issue #5, 2026-09-30, 0.10.0)
- Adapters: `controls()` → `{"heaters": [{id, max}], "fans": [{id}], "lights": [{id}], "speed": {"modes"} |
  {"min","max"} | null, "history": bool}`, `adjust(kind, id, value)`, status adds `heaters` {id:{actual,target}},
  `fans` {id: %}, `lights` {id: bool}, `speed` (%).
- CC1 (SDCP Cmd 403 via pycentauri, `enable_control=True`): TempTargetNozzle/Hotbed/Box, TargetFanSpeed
  ModelFan/AuxiliaryFan/BoxFan, LightStatus.SecondLight, PrintSpeedPct modes 50/100/130/160 (Silent/Normal/
  Sport/Ludicrous). Status read live on Thomas' CC; **setting values not yet tried on the real printer.**
- Moonraker: objects discovered (`extruder`, `heater_bed`, `heater_generic *chamber*` or a chamber
  `temperature_sensor` = display only, `fan` via M106/M107 (PWM `int(pct*255/100+0.5)`), `fan_generic` via
  SET_FAN_SPEED, `led/neopixel/dotstar` via SET_LED, M220), max temps from `configfile.settings`, history from
  `/server/temperature_store`. Dominique's COSMOS objects: fan, fan_generic aux_fan/case_fan, led case/hotend,
  temperature_sensor chamber. OctoPrint: tool/bed/command endpoints, `?history=true`. PrusaLink: read only.
- API: `/api/printers/<id>/controls|adjust|temperatures`; adjust validates against controls; heater changes
  and fan → 0 while printing need `confirm: true` (else 409). No printer history → server logs status temps
  (`TEMP_LOG`, 30 min, polled by the app every 3 s while the screen is open).
- App: `control/[id].tsx` (button "Steuerung" on the printers tab), `components/tempchart.tsx` (react-native-svg);
  confirms during a print and for high targets (nozzle ≥ 260, bed ≥ 100). Pure JS → no new native build needed
  beyond the regular release.

## Pairing code in the web UI (issue #10, 2026-09-30, 0.10.2)
- `GET /api/pairing?url=&remote=` (auth): `link`, `svg` (segno, `omitsize` → viewBox), `url`, `remote_url`, `token`,
  `configured`, `warnings` (`localhost` for loopback hosts, `ingress` for HA ingress). Address: query >
  `bootstrap.server_url()` (PRINTSHARE_URL / HA server_url / supervisor IP) > `request.base_url`; away address:
  query > `bootstrap.remote_url()`. URLs checked with `urlsplit` (scheme, host, numeric port, no query).
- PWA settings card "App verbinden": editable addresses (re-fetch after 500 ms), QR hidden until "anzeigen",
  a stale code is cleared on an error. PR #11 (Dominique, 0.10.1): `GET /api/model-file` for the iOS 3D view.

## Printer profile in the web UI (2026-09-30, 0.10.3)
- PWA settings card "Druckerprofil": one select per printer (standard / uploaded machine presets, PUT on change),
  upload (`POST /api/profiles?filename=` raw body, then PUT for the chosen printer when a machine preset came back),
  list of uploaded presets (kind, based on, own start code, used by) with delete (confirm; the server refuses
  profiles in use). Same flow as the app's `printer/[id].tsx`; checked with Chromium against a mocked API.

## Slots before slicing (issue #12, 2026-09-30, 0.11.0) + web profile upload (PR #13, 0.10.3)
- App `lib/lanes.ts` (rules from Dominique's Swift app `iDomi94/printshare-ios`, `LanePlan.swift`): `slots()` = lanes
  with a tool in physical order, "Slot N" from the trailing number of the id (ids if numbers are missing/repeat);
  `presetForLane()` = preset starting with the lane's `filament`, else last choice, else standard, else first preset
  of that material; `defaultSlots()` = loaded slot with the closest colour (fitting material first after slicing),
  each slot once if possible, single colour → slot in the toolhead. `prepare.tsx` shows slot + material rows per
  colour when the printer reports lanes; a manual material is dropped when the slot changes. Slots go to the job
  screen as the `slots` route param (not stored); `job/[id].tsx` uses them as default; edit → prepare keeps them.
- Web UI: slot selects on the review page (`loadSlots`/`checkSlots`, same rules in JS), choice kept per job after
  "upload only", empty slot blocks "Print", other material = yellow hint. Checked against the real server with the
  fake Moonraker fed Dominique's recorded AFC data (G-code remapped `TOOL=1`, `T1`, `T0`).
- Dominique writes a separate native iOS app in Swift (`iDomi94/printshare-ios`, outside this session's GitHub
  scope); decision Expo vs. Swift for iOS still open. He is a collaborator on the repo since 2026-09-30.

## Printer power through Home Assistant (issue #9, 2026-09-30, 0.12.0)
- `printshare/power/` (`PowerConfig`, `load/save` in `printers.d/<id>.yaml` under `power:` via
  `user_profiles.write_overlay` (0600, atomic), `homeassistant.py`: `GET /api/`, `/api/states[/<e>]`,
  `POST /api/services/<domain>/turn_on|off`; domains switch/light/input_boolean, entity checked with
  `[a-z_]+\.[a-z0-9_]+` (goes into the URL). Add-on: `homeassistant_api: true`, empty URL + `SUPERVISOR_TOKEN` →
  `http://supervisor/core/api`.
- API `/api/printers/<id>/power` (GET state, POST {on}: off → 409 while active/paused, checked via adapter status),
  `/power/config` (GET public incl. `token_set`/`addon`, PUT with token None = keep, DELETE), `/power/test`,
  `/power/entities`; `/api/printers` has `power: bool`. Tests: `tests/test_power.py` + `FakeHomeAssistant`.
- Web: Settings card "Stromversorgung" (datalist entity picker), printer tab Einschalten (offline) / Ausschalten.
  App: printers tab "Einschalten" while offline → "Drucker startet …" for 2 min, then a hint + button again;
  control screen section "Stromversorgung" (off with confirm, locked while printing). Not yet tried with a real plug.

## Own quality/material presets + Orca Cloud status (issue #7, 2026-09-30, 0.13.0)
- `user_profiles.user_presets(config_dir, kind)` (uploaded `process-*/filament-*.json` by `name`),
  `resolve_preset()` (uploaded → `load_user_preset` + name/type/instantiation, else system `lib.resolve`),
  `compatible_user_presets()` (no printer list or one of the printer's machines incl. its uploaded printer preset).
  Used by `slicer.build_presets`, `api._defaults`, `/options` (own first + `own: {materials, processes}`) and
  `_validate_options` (lazy: the library is only loaded for non-configured presets). Real Orca test:
  `test_slice_with_own_process_and_filament_presets` (205 °C, wall_loops 4 in the G-code).
- App: pickers group own presets as "Eigene Profile"; Settings → printer lists uploaded quality/material presets
  (long press = delete). Web: optgroup "Eigene Profile", own qualities marked ★.
- **Orca Cloud share links work without any account (0.18.0, 2026-10-02):** found in the cloud.orcaslicer.com web app
  (`/assets/index-*.js`): `GET https://api.orcaslicer.com/api/v1/bundles/share/<sharing token>` is open and returns
  `shared_profiles[].content` = full user presets (`"type": "printer"|"process"|"filament"`, `inherits`). `explore` and
  `/sync` need auth (401). `printshare/orca_cloud.py` (only `cloud.orcaslicer.com/b/<code>` links, fixed API host, 5 MB,
  200 presets, in-bundle `inherits` merged, unusable presets skipped) → `user_profiles.store_presets`; `POST
  /api/profiles/orca-cloud`; app `printer/[id].tsx` + web card. **Bug found with the real Orca:** the CLI rejects
  `"type": "printer"` ("unknown config type printer", exit 251) → stored/loaded presets get `type = kind`. Checked live with
  the public COSMOS bundle `/b/3fad3c38f25f` (8 printer presets, all import + slice; fixture
  `tests/data/orca_cloud_cosmos_bundle.json`). Orca Cloud has only Public and Private bundles - private ones open only for
  whitelisted logged-in users ("Only whitelisted users can access this private bundle link"), no link-only mode → import
  is for public bundles; texts say so since build 24.
- **Orca Cloud account sync built (0.42.0, 2026-10-07)**, waiting for an own client_id: `printshare/orca_sync.py` (device flow
  form-encoded - checked against the real API's error answers: JSON body → invalid_request, unknown id → invalid_client;
  rotating refresh tokens under a lock, saved before use; full `sync/pull` every 6 h in `_orca_sync_loop` for every
  connected config dir incl. cloud users; presets through `user_profiles.store_presets`, vanished ones removed unless in
  `printers.d` use). client_id = env `ORCA_CLOUD_CLIENT_ID` or entered by the user (app `orca-account.tsx`, Settings →
  Erweitert and the printer page; since 0.44.3 also the PWA settings card "Orca-Cloud-Konto", checked with Chromium against a
  simulated Orca Cloud); never in the source. Since 0.45.0 a schedule per account (`interval_h` 0/1/6/24, default 6, loop checks
  every 5 min; `on_prepare`: `/options` without `process` syncs first when the last sync is > 10 min old, waits ≤ 8 s,
  `OrcaSync.sync_once` joins a running sync). 0.44.4: Orca Cloud sends `compatible_printers` as Orca's text form
  `"A";"B"` → `user_profiles.printer_list` (before, synced filament presets were missing from the prepare screen). Thomas wanted to test with Bambuddy's public client_id (entered
  by hand in the app, test only) - a real pairing with a real account has not been run yet.
- **Before 0.42.0 the Orca Cloud *account* sync was blocked:** it needs a `client_id` registered with the Orca Cloud team and their
  (non-public) "External App Pairing" guide; no self-service registration found (2026-09-30). Details of the flow
  (device code, `sync:read`, rotating refresh token, Cloudflare UA) are in issue #7. Plan once we have it: store
  the pulled presets as `profiles/` files (kind prefix) so everything above works unchanged.

## Copies, tilt, size on the plate (2026-09-30, 0.14.0, Dominique's "Stufe 1")
- Job options `copies` (1-50), `rotate_x`/`rotate_y` (degrees), `scale` (%), `orient`; result `copies_requested` /
  `copies`. Concept for a later free placement editor: project file `analysen/konzept-anordnen-duplizieren-drehen.md`.
- OrcaSlicer 2.4.2 CLI findings (checked with the real binary): `--rotate-x/-y` and `--scale` > 1 **segfault**
  (`PartPlate::check_outside` → `Plater::build_volume()` is null headless) as soon as the object reaches below the
  bed, i.e. almost always → `printshare/transform.py` turns/scales STL/OBJ vertices or the 3MF `<build><item>`
  transforms itself (each item about its own centre, lifted to z = 0; other 3MF bytes untouched). `--rotate`
  (Z) is useless: `--arrange 1` turns objects back to their smallest footprint. `--repetitions N` only works for
  Orca/Bambu projects ("can not set repetitions when slice all" otherwise, the plate is reset to 0 for other
  files) → other files are passed N times as input. Too many copies: Orca puts what fits on plate 1 (and the rest
  on plates we don't slice); with `--repetitions` it bisects to the largest count that fits. Count = objects in
  `result.3mf` `Metadata/slice_info.config` of the plate ÷ objects per copy.
- The claude-agent container is now Ubuntu 24.04: Orca runs directly after `apt-get install` of the Dockerfile's
  libraries (no proot needed); `ORCA_ROOT=<extracted AppImage> pytest` → 142 tests green.
- Web: card "Auf der Platte" (Anzahl, Größe, Lage = one select for tilt/auto), review row + yellow hint when fewer
  fit. Expo app: same section on `prepare.tsx` (`lib/plate.ts`), row + banner on `job/[id].tsx`.

## Product decisions (Thomas, 2026-09-30)
- **Cloud service** planned, run by Thomas on **Hetzner** (EU): slicing, search, accounts in the cloud; the **phone app
  relays G-code to the printer on the home Wi-Fi** (nothing to install at home); remote access needs a **bridge**
  with an outgoing connection: free where something runs already (HA/NAS/Docker server, Klipper/COSMOS plugin, later
  an old Android phone), otherwise a Pi Zero 2 W image (~35 EUR), maybe an ESP32 stick (~10 EUR) later.
  Tunnels (Cloudflare/Tailscale) to the printer rejected for normal users: printers have no auth, setup too hard.
- **Everything free**, no subscriptions → the cloud needs limits (slices/day, model size, G-code cleanup, parallel jobs).
- **Printables stays as it is** (server downloads for the user); in the cloud: clean User-Agent, rate limits, per-user
  cache; phone download only as a fallback if Printables ever blocks.
- **Self-hosted stays** (Unraid, Home Assistant, Docker): same software as the cloud, cloud mode on top; the local
  server can later act as the bridge.
- **iOS = Dominique's Swift app** (`iDomi94/printshare-ios`, suggested move to halvar20000); **Android = the Expo app**
  in `mobile/`. The server API is the shared contract → **`docs/API.md`** (keep it in sync: every new endpoint
  goes into it in the same commit; changes additive only). Cloud concept with steps, Hetzner, legal: **`docs/CLOUD.md`**.

## Product principle (Thomas, 2026-10-02): simple by default, powerful when you want it
- The apps are for people who want the ease of Bambu Handy (non-technical users) - with much more under the hood.
- Every feature is checked: does it add a step, field or technical term for a beginner? Then it is automatic, or
  optional and default off, grouped under an "advanced" area (own server, Manyfold, AI failure detection, own Spoolman,
  profile uploads, plugins/bridge). Beginners never need to install anything; remote access/bridge is an optional,
  guided step later.
- Biggest open beginner hurdles (2026-10-02): typing the printer's IP address (→ automatic discovery on the Wi-Fi:
  Centauri UDP broadcast, mDNS for Klipper/PrusaLink/OctoPrint), OctoPrint API key (→ OctoPrint's app-key approval
  flow), long printer-model list, many advanced rows in the settings, first start (cloud should be the obvious default).

## Name: PocketPrint3D (decided 2026-09-30)
- "PrintShare" sounded like paper printing (an established paper-printing app has that name) and "share" doesn't
  describe the app. New brand **PocketPrint3D** ("the 3D printer in your pocket"); domain **pocketprint3d.com**
  (registered by Thomas at Hetzner, 2026-09-30; .app/.de/.eu were free too).
- Only the **visible** name changed (apps, web page, README, docs, HA add-on/repository display name, Unraid overview,
  Printables User-Agent). **Kept on purpose:** Python package / CLI `printshare`, repo `halvar20000/printshare`,
  image `ghcr.io/halvar20000/printshare`, HA slug `printshare`, Unraid container name `PrintShare`
  (`docker exec PrintShare …`), Android package `io.github.halvar20000.printshare` (can't change after Play),
  EAS slug, deep link `printshare://`, `/api/info` `"name": "PrintShare"` (API contract). The CHANGELOG history keeps the old name.

## Website pocketprint3d.com (2026-09-30)
- `site/` (static, EN + `/de/` + `/fr/`, `/privacy/`, `/impressum/`) published by `.github/workflows/pages.yml` to GitHub Pages;
  the workflow refuses to publish while `[TODO` placeholders exist. Pages source must be "GitHub Actions"
  (Thomas enables it once in the repo settings, custom domain pocketprint3d.com, Enforce HTTPS).
- DNS in Hetzner **konsoleH** (ns1.your-server.de / ns.second-ns.com / ns3.second-ns.de; no DNS API there):
  4× A + 4× AAAA GitHub Pages, `www` CNAME halvar20000.github.io, no MX (no mail yet), `v=spf1 -all`, DMARC reject.
  Reference zone file: `dns/pocketprint3d.com.zone`. konsoleH turns `MX 0 .` into `0.pocketprint3d.com` – don't use it.
- Thomas lives in **France** (Kembs) → imprint = French "mentions légales" (LCEN: editor, contact, host), privacy
  authority CNIL. Privacy policy is a draft describing the self-hosted setup; extend it before a cloud service starts.
- Pages per language (2026-10-10): homepage `/`, `/de/`, `/fr/`; help `/help/`, `/de/hilfe/`, `/fr/aide/`; bridge guide
  `/bridge/`, `/de/bruecke/`, `/fr/pont/` (EN/DE/FR language links on every page). All languages list the control page,
  the "switch off VPN/Tailscale on the phone" hint for printer/bridge search, and the Pi camera of the bridge image.

## Cloud server on Hetzner (2026-09-30)
- Hetzner Console project `pocketprint3d` (Cloud API token `.hetzner-token`, scoped to that project; SSH key
  `.secrets/hetzner_ed25519`, user `deploy`). Server `pocketprint3d-1` CX33 nbg1 (49.13.172.173) with backups,
  firewall `pocketprint3d-web`, DNS zone `pocketprint3d.com` managed via the Cloud API (`/v1/zones/1588152/rrsets`;
  the zone is the migrated konsoleH zone, name servers stay ns1.your-server.de & co.).
- `https://api.pocketprint3d.com`: Caddy (Let's Encrypt) → `ghcr.io/halvar20000/printshare:latest`, auto-pulled every
  10 min; setup files and details in `deploy/cloud/`. Runs the single-household server (0 printers) – the cloud mode
  (accounts, multi-user, limits) is the next development step (docs/CLOUD.md, order of work #2).
- Prices checked live 2026-09-30: CX33 10.19 €, CAX21 12.59 € gross/month (older estimates in docs/CLOUD.md were low).

## Cloud mode, stage 1 (2026-09-30, 0.15.0)
- `settings.cloud` (config `cloud: true` or env `PRINTSHARE_CLOUD=1`); `printshare/cloud/accounts.py` (SQLite
  `cloud_db`, default /data/cloud.db: users, login_codes, sessions, printers, usage; codes + session tokens stored as
  SHA-256; rate limits 3 codes/address/15 min, 10/IP/hour, 5 attempts, 10 min TTL) and `cloud/mail.py`
  (`BrevoMailer` via `https://api.brevo.com/v3/smtp/email`, sender no-reply@pocketprint3d.com; `LogMailer` for tests).
- `api.Account` per request (`auth` returns it): home server = `Account("local", settings)`, cloud user = a
  `dataclasses.replace(settings, …)` view with the user's printers (from the DB, via `config.printer_from_config`)
  and own dirs `config/users/<id>`, `work/users/<id>` (uploads + download cache per user), `gcode/users/<id>`.
  Every endpoint takes `acct: Account = Depends(auth)`; jobs carry `owner`; `_local_only(acct)` → 409 for
  status/control/camera/power/adjust/send/print in the cloud (the app relays at home). Operator token in the cloud =
  `Account("admin")`: only `/api/admin/stats`.
- Limits: `limit_slices_per_day` (30), one slicing job per account, `limit_upload_mb` (100). Tests `tests/test_cloud.py`.
- **Live on api.pocketprint3d.com since 2026-10-01** (`secrets.env` on the server: PRINTSHARE_CLOUD=1,
  PRINTSHARE_MAIL=brevo, BREVO_API_KEY; key also in /root/brevo/key and `.secrets/brevo-api-key` on Tower).
  Brevo account "pocketprint3d" (free, 300 mails/day), domain authenticated (brevo-code TXT, DKIM CNAMEs
  brevo1/brevo2._domainkey, our DMARC p=reject kept), sender no-reply@pocketprint3d.com, API key IP-locked to the
  server (49.13.172.173, 2a01:4f8:1c1f:8852::1) - call Brevo's API from the server, not from Tower.
- Thingiverse in the cloud since 2026-10-02: own Thingiverse app for the cloud, its **App Token** (32 hex characters; the
  64-character Client Secret gives 401) as `THINGIVERSE_TOKEN` in `/opt/pocketprint3d/secrets.env` (copy in
  `.secrets/thingiverse-cloud-token` on Tower). Without it `/api/sources` reports Thingiverse unavailable and the app hides
  the Printables/Thingiverse switch.
  End-to-end test 2026-10-01: code mail arrived in the inbox, login, printer added, cube sliced on the server (2 s).
  Thomas' account exists (thomasherbrig@ipomme.fr, printer "centauri-carbon").
- Not yet: web page login, app login + LAN relay (Android: me, iOS: Dominique per docs/API.md), job persistence
  (jobs are still in memory), monitoring.

## Cloud stage 2 in the Android app (2026-10-01)
- `mobile/src/lib/lan/`: the app talks to printers on the home Wi-Fi itself. `sdcp.ts` (Centauri: WebSocket :3030,
  status via Cmd 0 - the CC answers without MainboardID and sends it along, checked live; upload POST :80
  /uploadFile/upload in 1 MB multipart chunks with `md5.ts`; start Cmd 128 after waiting for Cmd 258 listing + the
  dropped-start retry; pause/stop/resume 129/130/131), `moonraker.ts` (status incl. AFC lanes, upload with print=true,
  pause/resume/cancel; tries the address, then :7125), `io.ts` (web/node: fetch/FormData) + `io.native.ts`
  (expo-file-system `File.downloadFileAsync` with the session header, `file.upload` multipart from disk).
- `lib/printerAccess.ts`: home server → server API; cloud → LAN (`printerStatus`, `printerControl`, `relayJob` =
  `GET /api/jobs/{id}/gcode?lanes=…` then upload+start). Printer addresses only on the phone (`ps_lan_<email>`).
- Screens: connect (Cloud e-mail code | own server), settings (account, slices today, logout, delete account,
  printers), `cloud-printer/[id]` (name, type Centauri/Klipper, COSMOS, Wi-Fi address + connection test), printers
  tab + prepare + job screen use LAN in the cloud (camera/control screen hidden there for now).
- `EXPO_PUBLIC_CLOUD_URL` overrides the cloud address at build time (tests only).
- Infill pattern (PR #15, server 0.15.2) in the Android app too: prepare → "Weitere Einstellungen" → Füllmuster
  (PickerSheet with `t.table.infillNames`, schematic tile `components/infill.tsx`, not to scale); sent as
  `infill_pattern` only when it differs from the quality profile's; review lists it under changed values.
- True-scale infill preview (`InfillPreview`, 30 mm at 160 dp/inch): spacing = directions × line width / density
  (rectilinear 1, grid 2, triangles/cubic 3, honeycomb edge 1.1547·w/ρ), line width `defaults.infill_line_width`
  (fallback 0.45 mm). 3D view before slicing: prepare → "3D-Ansicht" → `model3d.tsx`; file from
  `/api/model-file` (max 40 MB), three.js 0.170 from jsdelivr in a WebView (`components/Model3D.tsx`, iframe on web,
  page in `lib/viewer3d.ts`) - STL, OBJ, 3MF; needs internet for the three.js files. Checked in the web build with
  STL + OBJ (30 × 30 × 20 mm ring); 3MF not yet tried.
- Tests: node against the simulated printers (3-chunk upload, dropped start retried, AFC lanes), read-only against the
  real CC (status in 141 ms), whole UI flow in the web build against the real server in cloud mode (login → printer →
  relay → "Druck gestartet").
- **First real cloud upload 2026-10-01** (Android build 14, Thomas away from home): sliced on api.pocketprint3d.com,
  "Nur hochladen" → the phone sent `cableclip.gcode` (0.90 MB, 75 layers) over Tailscale (Tower is the subnet router for
  192.168.86.0/24) to the CC at 192.168.86.144 - listed by the printer (Cmd 258), printer stayed idle. A real started
  print through the cloud is still open (do it at home, no camera in cloud mode yet).

## Infill pattern per print (2026-10-01, 0.15.2, Dominique)
- Job option `infill_pattern` → `sparse_infill_pattern`, validated against `config.INFILL_PATTERNS` (the 26 values of
  Orca 2.4.2 `PrintConfig.cpp`). `/options` lists them (`infill_patterns`) and gives `defaults.infill_pattern` +
  `defaults.infill_line_width` (mm, for the iOS app's true-to-scale preview). The Elegoo CC presets still say
  `zig-zag`, which Orca reads as `rectilinear` → reported as `rectilinear`. Web: select "Füllmuster".
  Expo app not done yet.

## PrusaLink + OctoPrint through the cloud (2026-10-01, server 0.15.3)
- App: `lan/prusalink.ts` (HTTP digest user `maker`, MD5, qop=auth or RFC 2069, learns the nonce on the first 401;
  X-Api-Key on old firmware; upload `PUT /api/v1/files/<storage>/<name>` with `Print-After-Upload`, storage from
  `/api/v1/storage`, FAT-safe names), `lan/octoprint.ts` (X-Api-Key, multipart `/api/files/local` select/print,
  `effectivePrint` checked, 409 = not connected). `io` got `put()` + extra headers. Access per printer
  `{address, password?, apiKey?}` (`loadAccess`/`saveAccess`, old string entries converted) - only on the phone.
- `cloud-printer/[id]`: 4 types, printer model picker from `GET /api/machines` (`ProfileLibrary.machines()`, ~1000,
  grouped by vendor; required for Prusa/OctoPrint), password / API key fields. Tested with node against the fakes
  (digest with/without qop, wrong password, OctoPrint not connected) and the web UI flow; **no real Prusa/OctoPrint yet**.
- Server fixes found with the real Orca: Prusa/CORE One presets choose printers by `compatible_printers_condition`
  (`printer_notes=~/.*MK4S.*/ and nozzle_diameter[0]==0.4 [and printer_notes!~/.*HF_NOZZLE.*/]`) → evaluated by
  `profiles.condition_matches` (fullmatch, DOTALL; unknown syntax = not offered). Before that the MK4S quality list
  was EMPTY and **every Prusa slice failed** (CLI: "process not compatible with printer", exit 239, even though the
  condition matches) → `slicer.build_presets` turns a condition into `compatible_printers=[machine]`.
  `compatible()` also appends OrcaFilamentLibrary (`Generic PETG @System`, …: no printer list, no condition).
  Default slicing checked with the real Orca: Prusa MK4/MK4S/MINI/MK3S/XL/CORE One, Ender-3 V2, Kobra 2
  (no "MK3.9" machine in Orca 2.4.2).

## Spoolman (spec MA-07, 2026-10-01, server 0.16.0)
- The app talks to Spoolman directly (address per server/account on the phone, `ps_spoolman_<key>`); API checked in
  Spoolman's published OpenAPI (donkie.github.io/Spoolman): `GET /api/v1/info`, `GET /api/v1/spool?allow_archived=false`,
  `PUT /api/v1/spool/{id}/use {"use_weight": g}`; default port 7912 (tried when no port is given).
- Moonraker's own link (moonraker.readthedocs.io "Spoolman"): `GET /server/spoolman/status` (404 = not configured) →
  status `spoolman {connected, spool_id}`; `POST /server/spoolman/spool_id {"spool_id"}` = active spool, Moonraker then
  books itself. Server: `/send` `spool_id` (moonraker only), `send_job(spool_id=)` → `adapter.set_spool`; lanes carry
  AFC's `spool_id` (Dominique's recorded data: all `null`, no Spoolman there).
- App `lib/spoolman.ts`: client, last spool per printer, bookings (`ps_bookings_<key>`, max 20) settled by
  `settleBookings` on every printers-tab refresh with the pure `judge()` (done → book; stopped/error → ask with the
  printed share; vanished after seen ≥ 99 % → book; not seen within 20 min / 3 days offline → ask); booked spools are
  removed one by one (no double booking on retry). Review screen: section "Spulen" + warnings; `components/bookings.tsx`
  (decision card on the printers tab and `app/spoolman.tsx`); Settings → Spoolman.
- Tested: node against `tests/fakes.py` `FakeSpoolman` + FakeMoonraker (incl. active spool on send), web build flow
  (choose spool → material warning → print → simulated CC finishes → 3.7 g booked once; decision card books 30 %).
  Real Spoolman 0.27.0 on Tower (http://192.168.86.230:7912, Thomas, 44 spools) read fine 2026-10-02 (nothing booked yet);
  empty spools (0 g, not archived) are listed last, the picker groups by material. The CC1's file name after COMPLETED is assumed to stay (else the app asks).

## Spools in the cloud (2026-10-02, server 0.17.0)
- `printshare/cloud/spools.py`: table `spools` in the cloud DB (per-user `num`, `used_weight`, `archived`, JSON `data` with
  `filament{name,vendor,material,color_hex,density,diameter,weight}` + initial/spool weight, location, comment; ON DELETE
  CASCADE with the user). API `/spoolman/api/v1/info|spool|spool/{id}|spool/{id}/use` (GET/use = Spoolman's shapes; POST/
  PATCH = own simple shape), 500 per account, 404 on home servers, `spools` count in `/api/admin/stats`.
- App: `openSpoolman(server, url)` - stored `cloud` = `<server.url>/spoolman` with the session token; Settings → Spoolman
  has the choice "In der Cloud" / "Eigener Spoolman" (cloud accounts only); `app/spools.tsx` + `app/spool/[id].tsx`.
  Web build flow tested (add, copy with 40 g, print, 3.7 g booked on the server).
- Privacy policy (`site/privacy/`) got the cloud section 6 (DE binding + EN) on 2026-10-02 - Thomas to review.
- Open: export/import in Spoolman's format, automatic G-code/upload cleanup (BE-05).
- SpoolmanDB presets (0.19.0): `printshare/filament_db.py` (daily download of the 4.6 MB `filaments.json` to
  `<work_dir>/cache/spoolmandb-filaments.json`, condensed 8120 → 4707 entries; brand names as in the DB, e.g. `ELEGOO`,
  `eSun`), `/api/filament-db/brands|filaments`; app spool form "Aus Datenbank wählen" (PickerSheet brand → filament,
  grouped by material). Web build checked live (ELEGOO → Red PLA → #EA140E, 1000 g, spool 154 g, density 1.26).

## MakerWorld, light version (2026-10-02, server 0.17.1)
- Probed 2026-10-02: `GET https://makerworld.com/api/v1/design-service/design/<id>` answers JSON without login (also with our
  own UA `PocketPrint3D/0.1`; 404 for missing models). Search (`/api/v1/search-service/select/design2`, web search page) and
  the file endpoint (`/design-service/instance/<id>/f3mf`) sit behind Cloudflare's bot check (HTTP 403 "Just a moment…");
  `/design/<id>/model?type=download` → `{"error":"Please log in to download models."}`. No public API. Decision (Thomas):
  no search, no server download, no user credentials - model page + "open in MakerWorld", the 3MF comes back by sharing.
- Server: `fetch.MAKERWORLD_LINK` → source `makerworld`, `list_files` raises `MAKERWORLD_NO_DOWNLOAD` (400);
  `search.MakerWorldSource` (`searchable = False`, not in `/api/sources`): images = cover + `designExtension.design_pictures`,
  `variants` from `instances` (title, weight, `prediction` s → hours, filament types/colours, `needAms`), `download: "external"`.
- App: `format.makerWorldId()`; home + share menu open `model/makerworld/<id>`; model page: info banner, variants, only the
  "Auf MakerWorld öffnen" button. Web build checked with the live MakerWorld data. A real MakerWorld 3MF (Bambu Studio project)
  has not been sliced through PocketPrint3D yet.

## 3D G-code preview (issue #4, 2026-10-02, app only)
- `lib/gcode3d.ts`: three.js page (same jsdelivr three@0.170 as the model view) - `setData(preview)` once, `view({layer,
  mode, colors, hidden})` on every change. All layers in ONE `LineSegments` buffer (positions + vertex colours, G-code
  x/y/z → three.js x/z/-y, centred on the bed); the slider only sets `drawRange` (no rebuild); the current layer is a
  second geometry using `subarray` views (no copy) in full colour, the layers below dimmed via the material colour
  (#8a8a8a multiplies the vertex colours). Rebuild only when mode/colours/hidden types change.
- `components/Viewer3D(.web).tsx`: generic WebView/iframe bridge, `calls=[{name, arg}]` re-sent when `arg` changes
  (identity). Preview screen: switch "2D (Schicht) | 3D", same slider/legend/colour mode; the ScrollView doesn't scroll in
  3D (gestures belong to the viewer). Lines, not extrusion tubes (data size). Needs internet for three.js like the
  model view. Checked in the web build with a real Orca G-code (cone on a ring, 153 layers; slider, hidden infill).

## Printables website in the app (issue #16, 2026-10-02, like Dominique's iOS 0.7.90)
- `app/printables.tsx` + `components/PrintablesWeb(.web).tsx`: printables.com in a WebView, the user logs in on the site
  (no API/OAuth for third parties; Prusa terms Art. 2.4 forbid passing the password). Persistent: `incognito={false}`,
  `sharedCookiesEnabled`, `thirdPartyCookiesEnabled`, `domStorageEnabled`. URL changes by pushState are reported by an
  injected script (history.pushState/replaceState/popstate → postMessage) besides `onNavigationStateChange`.
  "Mit PocketPrint3D drucken" when the URL is `printables.com/(xx/)?model/<id>` → `model/printables/<id>`. Android has no
  `onFileDownload` → downloads stopped in `onShouldStartLoadWithRequest` (files.printables.com, model file extensions);
  `target=_blank` via `onOpenWindow` in the same view; mailto/tel to the system. Google login is blocked in WebViews.
- Logout needs native code: local Expo module `mobile/modules/web-data` (`WebData.clearAsync()`: Android
  `CookieManager.removeAllCookies` + `flush` + `WebStorage.deleteAllData` on the main queue; iOS `WKWebsiteDataStore`).
  Created with `create-expo-module --local` (non-interactive), autolinked from `modules/`. Native → new app build.
- **Checked 2026-10-02 (Thomas, Galaxy S24 Ultra):** login with e-mail + password works in the app's WebView.
  The login survives an app restart, and the site's Download button opens the app's model page (no system download).

## OpenPrintTag NFC spools (2026-10-02, app only, Android)
- Spec read from specs.openprinttag.org (Docsify: `nfc_data_format.md`, `nfc_technical_details.md`,
  `fff_material_types.md`): NFC-V/ISO 15693 (ICODE SLIX2, 80×4 B), CC (E1/E2, 8-byte CC when byte 2 = 0) → NDEF TLV
  (0x03) → MIME record `application/vnd.openprinttag` → payload = CBOR meta {0 main_offset, 1 size, 2 aux_offset, 3 size}
  + main (8 class, 9 type enum, 10 material_name, 11 brand, 16/17 nominal/actual net g, 18 empty spool g, 19 colour RGB(A)
  bytes, 29 density, 30 diameter, 34/35 print °C, 37/38 bed °C, 52 abbreviation …) + aux (0 consumed_weight, 4
  storage_location, often an indefinite map; fresh = zeros).
- Native module `mobile/modules/nfc-tag` (own Expo module, read only: `enableReaderMode(FLAG_READER_NFC_V)`, Get System
  Info 0x2B, Read Single Block 0x20; `status()`, `readAsync(timeoutMs)` → {uid, data base64, blockSize},
  `cancelAsync()`; NFC permission + `uses-feature required=false`). `react-native-nfc-manager` avoided (legacy module).
- `lib/openprinttag.ts` (CBOR decoder + parser), `lib/nfc.ts` (`scanSpool`, `matchSpool`: same material required, brand
  +3, name +2, colour ±; ties → remaining weight closest to the tag; score ≥ 2). Spool form "Von NFC-Tag lesen"; review
  screen "Spule per NFC wählen" (+ "Als neue Spule anlegen" with cloud spools, `spool/new?tag=`).
- Tests: tags generated per spec by `mobile/scripts/test-data/make_openprinttag_tags.py` (cbor2), parser + matching in
  node. **Not yet with a real tag** (needs a Prusament spool or a blank OpenPrintTag). Writing (consumed weight after the
  print, workgroup rules) not done.

## Thumbnails for the printer screen (2026-10-02, server 0.20.0)
- Sizes/formats from the printer preset: CC `thumbnails: ["144x144"]` + `thumbnails_format: PNG`; Prusa MK4S
  `16x16/QOI, 313x173/QOI, 440x240/QOI, 480x240/QOI, 640x480/PNG`; presets without any (e.g. Voron) get 32x32 + 300x300 PNG.
- `thumbnails.py`: isometric picture of the toolpaths from `gcode_preview.parse` (outer/overhang walls, top/bottom
  surfaces, support, brim/skirt; 45° turned, 30° elevation; depth-sorted per layer, light from the +x side, every other
  layer 7 % darker), drawn with Pillow (no GPU), fitted into each size; PNG/JPG via Pillow, QOI with an own encoder
  (Pillow 12 reads QOI but can't write it; checked pixel-exact against Pillow's reader). Blocks `; thumbnail[_QOI|_JPG]
  begin WxH len` (78 chars per line) in `; THUMBNAIL_BLOCK_START/END` after `; HEADER_BLOCK_END`; never twice; any
  error → G-code unchanged. Called in `Slicer.slice` right after copying the G-code. **Not yet seen on a real printer
  screen** (CC1, Prusa).

## Manyfold library (2026-10-02, server 0.21.0)
- API v0 OpenAPI read from manyfold.floppy.org.uk/api/v0/openapi.json (try.manyfold.app unreachable from here): JSON-LD,
  `Accept: application/vnd.manyfold.v0+json`; `/models?page&order` (25 per page, `view.next`), `/models/{id}`
  (`hasPart` with `encodingFormat`, `preview_file`, `spdx:license.licenseId`, `keywords`, `caption`),
  `/models/{id}/model_files/{id}` (`contentUrl`, `filename`); auth bearer API key (Manyfold ≥ 0.132) or OAuth client
  credentials (`/oauth/token`, scope "public read"); even public lists need auth. No search parameter.
- `printshare/manyfold.py` (client, model list cached 5 min, never follows URLs outside the configured base,
  `file_name()` adds the extension from the MIME type, config overlay `<config dir>/manyfold.yaml` 0600, `client_for()`
  = None in the cloud), `search.ManyfoldSource` (word match on names, details of the page's hits in parallel for the
  preview image), `fetch` (`manyfold:<id>` links and the library's own web URLs), API config + image proxy, Unraid
  template fields. App: Settings → "Eigene Modell-Bibliothek" (own servers only), `api.imageUrl()` for server-relative
  images, prepare uses `link`. Tested against a simulated Manyfold (tests/test_manyfold.py, also over HTTP in the web
  build). **Not yet against a real Manyfold.**

## klipper_estimator (2026-10-02, server 0.22.0)
- Annex-Engineering/klipper_estimator v3.7.3 (MIT), static binaries: `klipper_estimator_linux` (amd64, sha256 6e7e3a4f…dafb),
  `klipper_estimator_rpi` (**32-bit armv7**, da6c2bed…f79d) - the Dockerfile keeps it on arm64 only if it runs there.
  Installed to `/opt/klipper_estimator/klipper_estimator` (env `KLIPPER_ESTIMATOR` overrides).
- It reads `GET /printer/objects/query?configfile=settings` (needs the full Klipper settings incl.
  `extruder.instantaneous_corner_velocity`); `--config_moonraker_cache_file` keeps the limits (215 B JSON) and
  `--config_moonraker_ignore_error` uses them while the printer is off; **without a cache and printer off it exits 1 and
  leaves the file untouched** (no fallback to its 100 mm/s defaults). `post-process` rewrites `M73 P… R…`, the
  `; estimated printing time` comment (which `_parse_estimates` reads) and adds "; Processed by klipper_estimator", which
  Moonraker's own `[analysis]` component recognises (users may enable that printer-side too).
- `printshare/klipper_time.py`, called in `Slicer.slice` after the thumbnails: Moonraker printers with an address only
  (cloud printers have none), the adapter's URL candidates (configured, then :7125), cache in
  `<config dir>/klipper_estimator/<printer>.json`. Example: cone 9m16s (Orca) → 8m33s with 500 mm/s / 20000 mm/s².

## AI failure detection with the Obico ML API (2026-10-02, server 0.23.0)
- Obico's own REST API needs OAuth app registration with Obico (support@obico.io) and only knows printers with its
  plugin → not used. Instead the **ML API** alone (`ml_api` service of obico-server, `docker compose up -d ml_api`,
  port 3333, ~4 GB RAM, optional `ML_API_TOKEN`; same approach as Bambuddy): `GET /p/?img=<url>` → `{"detections":
  [[label, confidence, [x, y, w, h]]]}`; it fetches the image itself → our server must be reachable from it.
- `printshare/failure_watch.py` (own scoring, no Obico code: sum of "failure"/"spaghetti" confidences per frame, EMA
  α=2/13, 12 warm-up frames per print, thresholds low .75 / medium .55 / high .38; actions notify|pause), frames scaled
  to 640 px and offered once under `/api/detect/frame/<token>.jpg` (60 s); `WATCHER` started via FastAPI lifespan (not in
  the cloud); config `<config dir>/failure_detection.yaml` (0600) or env; PUT config runs a real test frame.
- App: `components/watch.tsx` on the printer card (chip / red alert box with frame, "Fehlalarm", "Pausieren"),
  `app/failure-detection.tsx`. Web build tested end-to-end with a fake ML API fetching frames over HTTP and FakeMoonraker
  (alert, pause, false alarm). **Not yet with the real ml_api / a real failed print.** No push notifications yet.

## Beginner audit steps 1 + 2 (2026-10-02, Android app)
- `docs/BEGINNER-AUDIT.md`. Step 1 (build 30): welcome screen (cloud sign-up first, own server as a small link), first-printer
  card, plate check inside the "Drucken" confirmation, `errorText()` translates LAN/new server errors, plainer wording,
  settings group advanced things under "Erweitert".
- Step 2: printers found on the Wi-Fi. `mobile/modules/lan-discovery` (Kotlin: `wifiAddressAsync` via ConnectivityManager
  LinkProperties, `udpProbeAsync` = DatagramSocket broadcast; iOS stub, web stub with `globalThis.__lanDiscovery` for tests),
  `lib/lan/discover.ts` (platform-independent): SDCP `M99999` → UDP 3000 (255.255.255.255 + subnet broadcast); HTTP probe of
  the /24 (24 workers, 1.5 s): Moonraker `/server/info` on 80 then 7125 (+ `/printer/objects/list`: a `*cosmos*` macro =
  COSMOS, `/printer/info` hostname), PrusaLink `/api/v1/info` 401 digest realm "Printer API", OctoPrint web page.
  Real network from this container (2026-10-02): Thomas' CC answered in 2.5 s (`Data.Name/MachineName/BrandName/MainboardIP/
  FirmwareVersion`), whole /24 scanned in 12.9 s, no false positives. Node test against the fakes (all four types).
  **Confirmed on a real phone 2026-10-04** (Thomas, Galaxy S24 Ultra, app build 38): the Centauri was found in ~2 s.

## Bridge concept (2026-10-02)
- Decision (Thomas asked: OctoPrint or own?): **own bridge = the existing server package in bridge mode** (OctoPrint & co.
  are one-printer/one-brand; no open platform drives SDCP + Bambu LAN + Klipper + PrusaLink + OctoPrint). Full concept:
  **`docs/BRIDGE.md`** (pairing code, outgoing WSS with a fixed method list, cloud forwards the existing printer endpoints,
  secrets end-to-end with the bridge's X25519 key, slim image without Orca, Bambu adapter on the bridge). Nothing built yet.
- Thomas' Bambu P1S found on the LAN 2026-10-02: 192.168.86.20 and .53 (ports 8883 + 990, TLS certs "BBL CA", CN = serial
  `01P0…`); no SSDP answer to unicast M-SEARCH from this container.
- **Step 2 (cloud side) done, server 0.24.0:** `cloud/bridges.py` (tables `bridges`, `bridge_pairings`, `bridge_pair_fails`;
  8-char codes from an alphabet without 0/O/1/I, 10 min; tokens `pp3db_…` stored hashed, the fresh token kept in the pairing
  row only until the bridge polls it; re-pairing replaces the token/owner; max 10 per account), `cloud/hub.py` (`BridgeHub`:
  one socket per bridge, hello → welcome, `call()` with per-method timeouts and the fixed METHODS list, events
  `printer.state`/`printers.changed` cached, close codes 4401/4426/4400/4000/4001, MIN_VERSION 0.24.0). `websockets` is now
  a dependency (uvicorn's WebSocket support + the bridge client later). Tests run a real uvicorn in a thread with a
  `websockets` fake bridge (`tests/test_bridges.py`). Caddy proxies WebSockets without extra config.
- **Step 3 (bridge mode of the server) done, 0.25.0:** `printshare/bridge/` - `client.py` (`BridgeClient`: identity +
  X25519 keys in `<config dir>/bridge.yaml` 0600, pairing (code in the log + `GET /api/bridge`), WSS loop with backoff,
  4401/4001 → forget token and pair again, 4426 → wait 1 h; `download_gcode` only from the cloud's job endpoint),
  `dispatch.py` (methods call the server's own endpoint functions with `Account("local")`, so all checks are the same;
  HTTPException → error codes), `registry.py` (`printers-added.yaml` 0600, merged by `load_settings`, config.yaml ids win),
  `discovery.py` (Python port of the app's rules; `lan_subnet` / PRINTSHARE_LAN_SUBNET for Docker bridge networks),
  `seal.py` ("pp3d-seal-v1" = X25519 + HKDF-SHA256 + ChaCha20-Poly1305, chosen over libsodium sealed boxes because
  CryptoKit/@noble have the parts). Switch: config `bridge: true`, env PRINTSHARE_BRIDGE=1 (Unraid template field
  "Connect to PocketPrint3D Cloud") or `POST /api/bridge`. New deps: `cryptography`. Test: home server as a subprocess
  against the in-process cloud and fake printers (pair → online → status/pause → job.send → sealed printer.add/remove →
  removed from the app → new code).
- **Step 4 (cloud forwarding) done, 0.26.0:** `PrinterConfig.bridge/remote/custom_name`; `api._sync_bridge_printers` (hub
  `on_printers` on hello + `printers.changed`: rows per account with `bridge`, `remote`; ids = remote id or `<id>-<bridge4>`;
  a name changed in the app stays; rows of vanished printers removed; `Accounts.delete_bridge_printers` on bridge removal
  and when another account pairs it); `_via_bridge()` + `_forward()` at the top of status/control/controls/adjust/
  temperatures/camera/camera snapshot/power/watch mute and in `/send` (spawns `job.send`, 15 min, progress → job log);
  `/api/bridges/{id}/discover|printers`, `PUT /api/printers/{id}/bridge-access`. New bridge method `printer.camera`
  (0.25.0 bridges answer unknown_method for it). Camera through a bridge: snapshots only (`stream: false`).
- **Step 5 (Android app) done:** Settings (cloud) → Erweitert → "Unterwegs drucken" (`app/bridges.tsx`: code entry with
  auto-dash, list of bridges online/offline with their printers, "Drucker über die Brücke hinzufügen", remove);
  `lib/printerAccess.viaServer()` = own server or `printer.bridge` → status/control/send through the server API instead of
  the Wi-Fi; printers tab shows "über Brücke", control + camera buttons for bridge printers; `cloud-printer/[id].tsx`
  with `?bridge=` (search via `POST /api/bridges/{id}/discover`, secrets sealed with `lib/seal.ts` = @noble/curves x25519 +
  @noble/hashes hkdf/sha256 + @noble/ciphers chacha20poly1305, random from `expo-crypto` getRandomBytes; JS→Python unseal
  checked). New deps: expo-crypto (native → new build), @noble/*. Default bridge name: PRINTSHARE_NAME or host name, but
  "PocketPrint3D Server" for Docker container ids. Web-build flow checked: pair → printer card → pause → add printer via
  bridge → slice → print (1.5 MB G-code arrived at the simulated Voron with print=true).
- **Step 6 (packaging) done, 0.27.0:** `printshare bridge` (= serve with PRINTSHARE_BRIDGE=1); `Dockerfile.bridge`
  (python:3.12-slim, no Orca, CMD bridge) built by the `bridge`/`bridge-publish` jobs of docker.yml (native amd64 + arm64,
  smoke test: `/api/bridge` enabled) → `ghcr.io/halvar20000/printshare-bridge` (**set the GHCR package to public once**,
  like the main image); `config._machine_defaults` skips when the Orca profiles dir is missing (bridge image);
  `bootstrap.apply_addon_options` (HA `cloud_bridge`, `lan_subnet`, name "Home Assistant"); start banner says bridge mode
  is on; web page card "Unterwegs drucken" (switch, big code, state, "Mit anderem Konto koppeln"); README section 6;
  `deploy/bridge/docker-compose.yml` (host network for the printer search).

## First real bridge test (Thomas, 2026-10-02)
- Tower (Unraid container 0.26.0, `PRINTSHARE_BRIDGE=true`) paired with Thomas' cloud account from the Android app
  (aab 32); the cloud log showed `bridge … connected (0.26.0, 2 printers)`. **Works, including the camera** (snapshots
  through the bridge), tested far away from home over mobile data. **A print started through the bridge works too** (Thomas,
  2026-10-02). Still open: Bambu.

## Web app (2026-10-02, server 0.28.0) – docs/WEB.md
- Thomas: the platform belongs on the desktop too, same account; later all prints through PocketPrint3D for spool management.
  Plan: 1 web app (done here), 2 spool bookings in the account (bridge books), 3 "send from OrcaSlicer" (OctoPrint-compatible
  upload per printer), 4 the same web app on home servers.
- The Expo app exported for the web (`EXPO_PUBLIC_WEB_SAME_ORIGIN=1` → `WEB_APP`, `CLOUD_URL = location.origin`), built in
  the Dockerfile's `webapp` stage (node:22, `--platform=$BUILDPLATFORM`) into `/opt/webapp`; `api.py` serves it at `/` in
  cloud mode (`_webapp()`, catch-all route registered last; `settings.webapp_dir`). Caddy: `api.pocketprint3d.com,
  app.pocketprint3d.com` same site block. **DNS record `app` (A/AAAA → 49.13.172.173) must exist.**
- Session cookie `pp3d_session` (HttpOnly, Secure, SameSite=Strict) via `login {cookie: true}`; cookie-authenticated
  changes need `X-Requested-With: pocketprint3d` (`authHeaders()` in the app). CSP etc. in `WEBAPP_HEADERS`.
- Web specifics: drag & drop on the home screen, "Nur Handy" printers (no LAN from the browser: `WebLanError`) with G-code
  download + bridge hint, no own-server mode, wider column ≥ 1100 px (`useContentWidth`).
- **Step 2 (spool bookings in the account) done, 0.29.0:** `cloud/bookings.py` (table `bookings`, `judge()` = Python port of the
  app's rules, `observe()` books finished prints on the cloud spools, used ones removed one by one), API `/api/bookings`
  (+ `/observe`, `/{id}/resolve`, DELETE), cloud loop every 60 s asks bridges for printers with waiting bookings. App
  (`lib/spoolman.ts`): `inAccount()` = cloud account + cloud spools → `addBooking/loadBookings/settleBookings/resolveBooking`
  use the API, else the phone's local bookings (own Spoolman) as before; web app doesn't report "Nur Handy" printers.
  Bridge sends: `job.printer_file` = the file's name on the printer (bug found in the web test: bookings used the server's
  job file name and never matched). Web texts for desktop (`*Web` keys: welcome, login intro, first printer → bridge, about).
- **Jobs survive restarts, 0.30.0:** `printshare/jobstore.py` mirrors the in-memory `JOBS` into SQLite (`jobs.db` next to
  `cloud_db`, or `<work_dir>/jobs.db` on home servers): `_jobs_loop` syncs changed jobs every 2 s (hash per job, deletes
  removed ones), lifespan exit syncs once more, `load()` at import marks interrupted slicing/running → error,
  sending → sliced. `prune()` (on every new job + hourly): 50 per owner (was 50 for the whole server!), 14 days, removes the
  job's own G-code folder `<gcode>/<printer>/<job id>`. Still not cleaned: uploads and the download cache per user.
- **Step 3 (send from OrcaSlicer) done, 0.31.0:** `cloud/upload_keys.py` (`pp3do_…` per printer, hashed, replaced on renew,
  deleted with the printer), `/octoprint/api/version` + `/octoprint/api/files/local` (multipart via python-multipart, new
  dependency) → job (`_gcode_result`: estimates + `gcode_info.orca_settings()` reading Orca's footer
  `printer_settings_id/print_settings_id/filament_settings_id/filament_colour`), `print=true` + bridge printer →
  `_orca_print` (send + booking on `Bookings.last_spool`). Job state `uploading` (interrupted → error). Fixture
  `tests/data/orca_cone.gcode` = real Orca 2.4.2 G-code with the middle cut out. App `app/orca-upload/[id].tsx`. Not yet
  tried with the OrcaSlicer desktop app itself.
- **Time-lapse (variant A), 0.32.0:** Thomas: off by default, start with A (own pictures per layer), parking/smooth (B) and the
  printer's own CC time-lapse (C) later. `printshare/timelapse.py` (`TimelapseRecorder`: active recordings in
  `<work_dir>/timelapse/active.json` saved after every picture - a test caught that saving every 10th lost pictures on a
  restart; picture per layer or every 30 s; end = done/stopped/another file, unreachable up to 6 h waits; `render()` with
  the static ffmpeg of `imageio-ffmpeg` (new dependency, amd64 + arm64 wheels, ~76 MB binary)). Home/bridge: `send()`
  starts it before marking the job started (test race), video in `job_dir()` (now always a job-own folder, fallback
  `<gcode parent>/<job id>`), bridge → `timelapse.state` events (every 5th picture) + upload to
  `/api/bridge/jobs/{job}/timelapse`; `GET /api/jobs/{id}/timelapse`. App: switch on the review screen (camera reachable via
  server: `viaServer` + `cameraInfo`), status/"Zeitraffer ansehen" after start, `app/timelapse/[id].tsx` with
  `components/VideoPlayer(.web).tsx` (WebView `<video>` - no new native module). Checked end to end in the web build with a
  bridge and the fake camera; **not yet with a real printer camera**.
- **Jobs follow their print, 0.33.0** (Thomas: job stayed "started" after a finished bridge print): `printshare/jobtrack.py`
  (`track()` like the bookings' `judge()`; states `finished`/`cancelled`; a stale finished/cancelled of the previous run of
  the same file within 10 min of `started_at` is ignored - added to `bookings.judge` too), `_track_jobs()` fed by the home
  loop (`_jobs_track_loop`, 30 s), the cloud loop (`_check_bridge_bookings` now also covers started jobs) and
  `/api/observe` (app, Wi-Fi printers, every 30 s from the printers tab); `/api/jobs/{id}/relayed` for the phone's own sends.
  App: badges Druckt/Gedruckt/Abgebrochen, result screen + "Erneut drucken", job screen polls while started.
- Web 404 handling: the web app is served from the 404 handler (`_http_errors`, only for "Not Found" outside api/ static/
  spoolman/), not a catch-all route - routes added later (tests, harnesses) win.
- Harness note (old): test routes added after import end up behind the catch-all → move `/{path:path}` to the end (done in
  /tmp/cloudtest/run_web.py, /tmp/bridgetest/home.py).

## Web app on home servers (2026-11-01, server 0.47.0)
- Thomas noticed Tower's page lacked what the cloud web app has (STL upload, cameras …): home servers served the classic
  page, the Expo web build in `/opt/webapp` was only used in cloud mode. Now `/` = web app everywhere (classic page at
  `/classic`, `PRINTSHARE_CLASSIC_WEB=1` = old behaviour). Login: `POST /api/auth/token` → HttpOnly cookie with
  HMAC(token) (not Secure on plain http - else the LAN browser drops it); app `webStart()` in `lib/api.ts` decides by
  `GET /api/server`. Start log link `http://<server>:8484/#token=…`; expo-router writes its start URL back once after
  mounting → the token is stripped again after 0.5/1.5/4 s. Classic service worker retired (`sw.js` unregisters itself).
- Checked in Chromium against a local home server with Thomas' real CC (COSMOS) + P1S .53: login (wrong token → error),
  cookie survives reload, printers with status/AMS slots, Centauri camera picture, control page, settings, STL file →
  prepare screen. Slicing not tried there (no Orca in the claude-agent container) - covered by the image's CI tests.
- Found on the way: an all-digit Bambu access code in a hand-written config.yaml came in as int (crash) → coerced to str;
  `_tags()` created the spool DB twice when the web app asked several printers at once ("database is locked") → lock.

## Ready-made Raspberry Pi bridge image (2026-10-03, server 0.34.0)
- Thomas: "simple setup" = write the image to an SD card, plug in LAN + power, done. `pi-image/stage-pp3d` = pi-gen custom
  stage after stage0-2 (Raspberry Pi OS Lite 64-bit trixie): docker.io, avahi, unattended-upgrades; bridge image
  preloaded as `files/bridge-image.tar` (saved by the workflow, gitignored); `pocketprint3d-firstboot.service` (docker
  load, token, `pocketprint3d-start` with host network + `PRINTSHARE_PORT=80`), `pocketprint3d-update.timer` (nightly
  pull), `pocketprint3d-code`. Host name `pocketprint3d`, user `pp3d` locked (no password), SSH off - never ship a
  default password. pi-gen refuses `disable-first-boot-user-rename` without a password → the first-boot user
  wizard stays (console only, doesn't block the bridge). The action's `increase-runner-disk-size` fails on arm64 runners (apt exit 100). `.github/workflows/pi-image.yml` (manual or tag `pi-image-v*`, usimd/pi-gen-action@v1 on
  ubuntu-24.04-arm) → release `pi-image-v<version>` with `pocketprint3d-bridge-pi.img.xz` (+ .sha256), linked from the
  site as `releases/latest/download/…`. Needs the bridge image of that version on GHCR first.
- Pair by tap: `PRINTSHARE_BRIDGE_ONLY=1` (Dockerfile.bridge) → `/api/bridge/hello` (no token), `/api/bridge/local-code`
  (LAN client, no proxy headers, Host = IP/localhost/*.local/hostname, no CORS; rules in docs/BRIDGE.md 5a), status page
  `/bridge` = `/`. App `discoverBridges()` (ports 80 + 8484, pocketprint3d.local) → bridges screen "Im WLAN gefunden"
  (native only). Tested: unit tests + node against a real bridge-only server and the local cloud (found → code →
  paired → online, account masked). **Not yet built in CI, not yet booted on a real Pi** (Thomas' Pi 3B).

## Bambu Lab adapter (2026-10-04, server 0.35.0/0.35.1)
- `printers/bambu.py` (`bambu_lan`): one paho-mqtt connection per printer (`link()`, P1 sends deltas → `merge()` by id,
  pushall once on connect), `status_from()` (gcode_state, mc_percent, mc_remaining_time min, layer_num, subtask_name as
  file), AMS trays as lanes (ids A1..A4, B1.., tool = unit*4+tray, `tray_exist_bits`, `tray_now`), controls via
  gcode_line (M104/M140/M106 P1-3), `ledctrl` chamber_light, `print_speed` 1-4 = 50/100/124/166 %. Send: G-code wrapped
  in a minimal `.gcode.3mf` (`wrap_3mf`: plate_1.gcode + md5 + slice_info), FTPS upload (implicit TLS :990; **the
  printer never answers the TLS shutdown of the data channel → own `storbinary` without unwrap**, else timeout although
  the file arrived), start `project_file` with `url file:///sdcard/<name>`, `ams_mapping` from the app's lanes
  (`maps_tools` → pipeline doesn't rewrite T codes), `subtask_name` = G-code stem (job tracking matches). Serial from the
  TLS cert CN (`read_serial`), model from the serial prefix (01P = P1S …) → machine preset. Bridge discovery: port 8883
  + cert issuer "BBL CA" (also answers in cloud mode). App: type "Bambu Lab (LAN-Modus)" only via a bridge, access code
  field, model prefilled from discovery.
- **Verified live 2026-10-04** on Thomas' P1S .53 (FW 01.09.01.00, LAN-only + developer mode): discovery, status, AMS,
  upload, and a **real print** (20 mm cube, PLA from tray 2 via ams_mapping [1], 50 layers, ~13 min incl. heat/levelling;
  job tracking → finished). Second P1S .20 (FW 01.08.01.00, cloud mode, BigTreeTech Panda Touch, Thomas won't update it):
  status/AMS and the chamber light work in cloud mode, but the **print start is ignored without LAN-only mode** (Thomas had
  to switch .20 to LAN mode, then it printed; FW 01.08.01.00 has no developer mode - LAN-only alone is enough there). → 0.35.2: `send` waits up to 45 s for gcode_state PREPARE/RUNNING (or a
  "fail" reply to project_file) and else raises a clear "switch on LAN-only mode" error instead of a silent "started".
- Camera (0.35.2): `grab_frame()` = TLS to port 6000, login `<IIII 0x40,0x3000,0,0>` + "bblp" + access code (32 bytes each,
  zero-padded), frames = 16-byte header (size LE) + JPEG; cached 2 s; `Camera(grab=…)` in camera.py (stills only). P1S .53:
  1280x720, ~85 KB, ~2.5 s. P1S .20 refused port 6000: its camera has been broken for a while (Thomas) - not our bug.
- **Through the app 2026-10-04** (Android build 39/40, Tower 0.35.0 as bridge, `PRINTSHARE_LAN_SUBNET=192.168.86.0/24` added
  by hand - old Unraid templates don't get new fields): both P1S added via the bridge, a print from the app (cloud slicing
  → bridge → P1S .53) worked perfectly. Without the LAN setting the bridge (Docker bridge network 172.17.0.6) found
  nothing → 0.35.1: the app sends its Wi-Fi subnet as a hint, SDCP runs in parallel, discover timeout 60 s.
- Local Orca in this container needs the /tmp/u24 rootfs via proot for slicing (missing WebKitGTK libs on the host).

## Own camera per printer (2026-10-04, server 0.36.0)
- Thomas: the camera of P1S .20 is broken → an IP camera (RTSP) instead. `PrinterConfig.camera_url` (rtsp(s)/http(s),
  `camera.check_url`); `camera.source_for(printer, adapter)` = own camera first, else the adapter's (used by the camera
  endpoints, time-lapse, failure detection, bridge). RTSP: one frame per request with the imageio-ffmpeg binary
  (`-rtsp_transport tcp`, cached 2 s, passwords masked in errors); HTTP: MJPEG stream if the URL looks like one, else a
  snapshot address. Bridge printers: `camera_url` goes in the sealed secrets (`registry.build`, "" removes); app field
  "Eigene Kamera" in `cloud-printer/[id]` for bridge printers + "Eigene Kamera entfernen". Own servers: `camera_url:` in
  config.yaml. **Tested with a real camera 2026-10-04:** Thomas' Eufy cam (RTSP `rtsp://user:pass@192.168.86.154/live0`, URL in
  `.secrets/camera-p1s-20-url`; its IP had moved from .141, and the first login was wrong → 401) → 1920x1080, ~180 KB,
  2-3 s per picture.
  ESP32-CAM (AI Thinker, for P1S .20 because its own camera cable was found unplugged at the AP board): ESPHome firmware built
  here (`pip install esphome` in /tmp/esphvenv, py3.11 → ESPHome 2026.6.5; the first `compile` fails on a 60 s uv timeout,
  the 2nd works) without secrets - Wi-Fi via Improv on web.esphome.io; `esp32_camera` + `esp32_camera_web_server` (8080
  stream, 8081 snapshot), `wifi: output_power: 8.5dB` (at full power it browned out/rebooted on connect), `web_server` :80
  for logs. Files `releases/esp32cam-p1s-links*.{bin,yaml}`. At 192.168.86.193: `http://IP:8081/` 1024x768 ~27 KB in 0.25 s.
  Thomas' Home Assistant (192.168.86.173) ESPHome add-on couldn't build: no DNS inside HA.
- **Pi camera in the bridge image** (2026-10-06, Thomas: test bridge + camera on the same Pi 4): `pi-image/stage-pp3d/01-camera`
  installs mediamtx v1.21.1 (arm64 tarball checksum-checked against the release's checksums.sha256 in pi-image.yml) as
  `pocketprint3d-camera.service` (user `mediamtx`, group video), config `/etc/pocketprint3d-camera/mediamtx.yml`: only
  RTSP/TCP :8554, path `cam` = rpiCamera 1640x1232 @15 fps (full FOV of V2/OV5647), `sourceOnDemand: true` (no camera,
  no cost), no password (LAN). Own camera address: `rtsp://<Pi IP>:8554/cam`. A separate camera image was built first
  and dropped for this. For Thomas' P1S .20 (camera cable torn): Pi 4 + Pi Camera V2 in the MakerWorld holder (1740878).
  **Verified 2026-10-06** on Thomas' Pi 4 (image pi-image-v0.36.1, 772 MB): bridge at 192.168.86.94 (pairing), camera at
  `rtsp://192.168.86.94:8554/cam` → 1640x1232, ~112 KB, 4-6 s per picture through ffmpeg (camera opened on demand).
  The app found the Pi bridge on the Wi-Fi only with **Tailscale switched off** on the phone (the same discovery code run here
  found it in 6 s) - the website help has the "switch off VPN/Tailscale" hint since 2026-10-10; **still todo in the app
  texts** (`mobile/src/lib/i18n.ts`, "no bridge found" / "no printer found").
- 0.36.1: own camera address option `#rotate=90|180|270` (fragment, never sent to the camera; `Camera.rotate`, Pillow
  transpose in `camera.snapshot`, a turned camera reports `stream: false`). For the ESP32-CAM mounted on its side in .20. Several Eufy cams on the LAN answer RTSP OPTIONS on 554 (.10/.123/.154/.191) - never send camera
  credentials to unconfirmed hosts.
  Also Thomas' Wyze cam with the official Wyze RTSP firmware (LIVE555, digest auth before any path check, `rtsp://user:pass@
  192.168.86.220/live`, URL in `.secrets/camera-wyze-url`): 1920x1080, ~70 KB, ~2 s. Test pictures show people → delete them.
  **End to end 2026-10-04:** app build 41 + Tower 0.36.0: the Wyze set as own camera of P1S .20 in the app → its picture shows on
  the printers tab (through the bridge).

## Bambu without a bridge in the Android app (2026-10-05, app build 42)
- Native module `mobile/modules/bambu-lan`: protocol code in plain Java (`BambuCore.java`: cert CN/issuer, probe of a host
  list (port 8883 + "BBL CA", 32 threads, /24 in ~5 s), `wrap3mf` (plate_1.gcode + md5 + slice_info from the G-code footer),
  own FTPS client: implicit TLS :990, PASV to the control host, **data socket = `createSocket(raw, host, 990, true)` so the
  control channel's TLS session is resumed**, no TLS close on the data channel; `BambuMqtt.java` = Eclipse Paho 1.2.5
  (gradle dep), subscribe/pushall on a separate thread - **a blocking subscribe inside Paho's connectComplete callback
  deadlocks (no message ever arrived)**). `BambuLanModule.kt` only passes calls through (events onMessage/onState); iOS/web
  stubs reject. Java core tested with the JDK from `.tools/jdk-17` (was `/mnt/user/AI/tools/jdk-17`) against P1S .53 (probe found .20 + .53,
  MQTT report incl. AMS, upload 2 s, wrong code detected) - javac needs `-encoding UTF-8`.
- JS: `lib/lan/bambuState.ts` (pure port of status_from/lanes/merge/ams_mapping, node-tested with the recorded P1S report),
  `lib/lan/bambu.ts` (`BambuPrinter`: one connection per host kept open - `close()` is a no-op; upload via `file.uri`, start
  with project_file, waits up to 45 s for PREPARE/RUNNING else a "switch on LAN-only mode" error). `relayJob` sends no lanes
  to the server for Bambu (no G-code rewrite) but `opts.tools` → ams_mapping. Discovery: `deps.bambu` = `BambuLan.probeAsync`.
  Printer type `bambu_lan` offered without a bridge on Android only. **Not yet tried on a real phone.**

## Filament menu (2026-10-06, server 0.37.0, app build 43)
- `printshare/filament.py`: materials with Bambu generic `tray_info_idx` (read from Orca's BBL "Generic … @base": PLA GFL99,
  PLA Silk GFL96, PLA-CF GFL98, PETG GFG99, PETG-CF GFG98, ABS GFB99, ASA GFB98, TPU GFU99, PA GFN99, PA-CF GFN98, PC GFC99,
  PVA GFS99), temp range + load temperature. Bambu adapter: `filament_caps()`, `filament(action, slot, material, colour,
  temp)`: `ams_filament_setting` (ams_id = tool//4, tray_id = tool%4; external spool ams_id 255 / tray_id 254; colour
  "RRGGBBFF") and `ams_change_filament` (target 0-15 / 254 external, 255 = unload; curr_temp = tar_temp = material's load
  temperature). Status has `external` (vt_tray). API `GET/POST /api/printers/{id}/filament` (load/unload refused while
  printing and without confirm), bridge methods `printer.filament.info` / `printer.filament`. App: `filament/[id].tsx`
  (slots with colour dot, Load/Unload/Edit, material picker + colour swatches/hex), row "Filament" in the control screen
  (only when the server answers `supported`).
- **Live 2026-10-06:** `set` on P1S .53 tray 2 → PLA red, the printer replied `result: success`, the report showed GFL99 /
  E02020FF / 190-240. P1S generic PLA range is 190-240, PETG 220-270 (as the printer reports its own trays). Load/unload not
  yet tried on the real printer. Klipper/AFC next.
- **Spool per slot** (app only, 2026-10-07): filament screen → "Spule" per slot: scan an OpenPrintTag (`scanSpool` +
  `matchSpool`) or pick from the spool list (own Spoolman or cloud spools); stored on the phone (`ps_slotspools_<server>_<printer>`,
  `setSlotSpool`: a spool sits in one slot only) and the slot is set to the spool's material/colour on the printer. The
  print screen (`job/[id].tsx` `spoolFor`) proposes the chosen slot's spool (after AFC's own `spool_id`) and books it.
  Neither the AMS nor the Centauri can read OpenPrintTag (AMS: only Bambu's signed MIFARE Classic tags) - the phone reads
  the tag. Not tried with a real tag (Thomas has none yet); not in the web app (no NFC) beyond picking from the list.
- **Chips linked to spools, server-side slots, NFC readers (0.38.0):** `printshare/spooltags.py` (SQLite `spooltags.db`
  next to the cloud DB / in the home config dir; owner = user id or "local"): `spool_tags` (UID → spool, several chips per
  spool), `slot_spools` (moved from the phone; one slot per spool), `reader_scans` (last chip per slot; an unknown chip
  shows in the app as "assign a spool"), `reader_keys` (`pp3dr_`, hashed). API in docs/API.md; `_sync_slot` tells a Bambu
  printer the cloud spool's material/colour (bridge printers through `filament_action`). Android NFC module now also reads
  NFC-A (NTAG stickers, Bambu MIFARE tags: UID only) besides NFC-V; `scanChip` + `identifyChip` (server link first, then
  OpenPrintTag content); unknown chip → "which spool is this?" (job screen, filament screen); spool form → "NFC-Chip
  verknüpfen"; filament screen → section "NFC-Leser am Drucker" (key + URL). Phone-local slot storage stays as fallback
  for older servers. Next (step 3, waiting for Thomas' PN5180 modules): ESP32 + PN5180 firmware posting `/api/reader/scan`.
- **Cloud spools or Spoolman - the user's choice (0.39.0, public project):** `printshare/spool_source.py` (`spools.yaml`
  in the account's / server's config dir: `source` cloud|spoolman, `spoolman_url`; env `PRINTSHARE_SPOOLMAN_URL` wins on
  home servers/bridges; `fetch_spool` tries the address, then :7912). `GET/PUT /api/spool-source`; the app's Settings →
  Spoolman sends the choice (cloud: the URL goes to online bridges via `spoolman.config`). `_sync_slot`: cloud source →
  cloud spool; Spoolman in the cloud → `printer.slot.sync` on the printer's bridge (a cloud server can't reach a home
  Spoolman); home → own Spoolman. Phone-reached printers: the app sets the slot (`setSlotSpool` returns `printerSet`).
  Import Spoolman → cloud in the app (`lib/spoolman.importToCloud`: mapping `ps_spoolimport_<key>` so a rerun skips copied
  spools, relinks chips + slots, then offers to switch). Not yet tried against Thomas' real Spoolman (44 spools).

## Prints started elsewhere + time-lapse "always" (2026-10-06, server 0.40.0, Dominique)
- `jobtrack.external()`: a printer seen printing a file no job of the account stands for → job `kind: "external"`
  (`result: null`, `printer_file`, `progress`), then followed like any started job. Not external: a started job with the
  same file, any `sending`/`uploading` job of the printer, an own start not yet seen printing (< 20 min, names may differ).
  Fed by `_track_jobs`: home loop now polls **all** printers every 30 s (`_track_printer`, 15 s timeout, in parallel),
  cloud loop every printer on an online bridge (`_bridge_printers`), app `/api/observe`. `send`/`relayed` → 409 for them.
- `GET|PUT /api/timelapse/config {"always"}` (`<config dir>/timelapse.yaml`, own servers/bridges); `/send` `timelapse`
  null = this setting (bridge `job.send` passes null on); external prints are recorded with "always" when `_camera` finds
  one (`_external_timelapse`). Not in the cloud: external prints on bridge printers get no time-lapse yet.
- Android app (2026-10-07): jobs list shows `progress` and a printer icon for external jobs, own job screen for them
  (status, progress, printer, file, camera, time-lapse, no "print again"); Settings → "Zeitraffer immer erstellen"
  (`lib/timelapse.ts`: phone copy `ps_timelapse_always_<server>`, own server via `/api/timelapse/config`, 404 = older
  server hint); the review switch starts on with it, and a print start always sends `timelapse` true/false. Same as iOS 0.9.3.

## App settings on the web page (2026-10-07, server 0.41.0, Dominique)
- The PWA settings got the cards the app had alone: time-lapse "always" (`/api/timelapse/config`), Spoolman address
  (`/api/spool-source`; new `POST /api/spool-source/test` = connection test from the server, saving needs it to pass,
  cloud 409), NFC reader key per printer (`/reader-key`, key shown once), Manyfold, AI failure detection. Each card hides
  itself when its endpoint fails (older server). Cloud-only things (account, bridges, cloud spools, phone-side printer
  addresses/passwords) stay in the app: the PWA only runs on own servers. Checked with Chromium against fake
  Moonraker + FakeSpoolman.

## Moving by hand (2026-10-07, server 0.43.0)
- Thomas: one page per printer with everything (load/unload, homing, axes …). The control page (`control/[id].tsx`) got
  `components/MotionPanel.tsx`: home buttons, jog pad (X/Y cross + Z, step selector), extrude/retract (hint + "heat to
  220 °C" below 170 °C), load/unload, motors off, Klipper macros. Server `printshare/motion.py` + adapters `motion()` /
  `move()`, API `GET/POST /api/printers/{id}/motion`, bridge `printer.motion(.info)`.
- **Centauri CC1 stock SDCP:** found in the printer's own web page (`http://<CC>/`, Angular chunk `590.*.js`):
  Cmd 401 `{"Axis": "X"|"Y"|"Z", "Step": ±mm}` (steps 0.1/1/10/100), Cmd 402 `{"Axis": "X"|"Y"|"Z"|"XYZ"}` (home), only when
  `CurrentStatus` has no 1 (printing). Full Cmd list there: 0, 1, 64, 128-131, 134/135 (blackout), 192, 255, 257-260,
  320-323, 386, 387, 401-403. **No load/unload/extrude in the CC1 protocol** (only on its screen).
- Bambu: gcode_line like Bambu Studio (`M211 S / M211 X1 Y1 Z1 / M1002 push_ref_mode / G91 / G1 … / M1002 pop_ref_mode /
  M211 R`), home `G28`, extrude `M83 / G0 E`, motors `M18`, unload = AMS change 255. COSMOS: UNLOAD_FILAMENT macro, no
  LOAD_FILAMENT (its load is screen-driven).
- **Live 2026-10-07 (checked with the printers' cameras, Thomas present):** Centauri .144: home XYZ acked (head was already
  at home, no visible move), X +10 / −10 clearly moved and back. P1S .53: after a print `home_flag & 7 == 0` (not homed) →
  a jog is answered "success" but nothing moves (soft limits) → the adapter now refuses jogs until homed; `G28` homed in
  48 s (`home_flag & 7 == 7`), then X +10 / −10 moved and back. Not tried yet: Z, extrude, unload, motors off, COSMOS.
- **Load / unload everywhere (0.44.0, Thomas: "heat the nozzle, then load or unload - above all for the CC"):** material
  picker in the app → `load_temp`. Centauri: no SDCP command → `motion.filament_gcode()` (M104/M109, M83, load E90 F240 /
  unload E10, E-20 F2400, E-80 F1200, M104 S0) as `pp3d-filament-<action>.gcode`, uploaded and started like a print
  without levelling (`jobtrack.external` ignores the prefix → no job, no time-lapse). **Does NOT work on the stock CC
  (Thomas' CC, FW V0.3.0-o, 2026-10-08) → removed in 0.44.2** (`load/unload: False`, filament stays on the printer's
  screen). Tried from here by SDCP upload+start, Thomas watching: 0.44.0 (G1 E90), 0.44.1 (≤ 25 mm steps), test A
  (G28, Z100, park X202 Y264.5, pure G1 E5 ×6), test B (G28, Z100, mid-bed, G1 X±40 E8 ×4: head moved, state
  "printing", ~0.5 mm came out), test C (Orca header + `M6211 A1 L200 T0 Q220 R220 S220`, Elegoo's own start-code
  command: heated, then "completed", extruder never turned). The firmware reports `TotalExtrusion` parsed from the file
  but `CurrentExtrusion` stays 0. Elegoo's screen load: head to the rear right, 260 °C, "insert filament", "hold the
  filament", done. **Inconclusive:** right after switching to COSMOS (26.09.0, same IP, Moonraker :80, no AFC) the
  extruder rattled and nothing came out - a hard blockage in the toolhead (filament couldn't be pushed through by hand
  at 250 °C with the extruder motor off), cleared by Thomas 2026-10-08 by repeating the screen load at 250 °C until it
  suddenly went through. **First Benchy on Thomas' COSMOS CC printed successfully 2026-10-08**, started from the
  PocketPrint3D app on his phone, sliced with an uploaded COSMOS profile. It was most likely there during the stock tests
  too (test B: 32 mm commanded, ~0.5 mm out), so stock load/unload by file may work after all - retest only if someone
  with a stock CC asks for it. Thomas' CC now runs COSMOS (load/unload via its LOAD_FILAMENT / UNLOAD_FILAMENT macros). The rest of the stock checklist worked
  2026-10-08 (heaters, fans, light, speed modes, Z/Y jog, thumbnail on the screen, pause/resume/cancel, job tracking). Klipper: `M109 S<t>` + its
  LOAD/UNLOAD_FILAMENT macro, else the same G-code as a script. Bambu: load with a slot (`load_slots`) / unload through
  `ams_change_filament` with the temperature. **The Centauri file approach is not tried on the real printer yet.**

## NFC reader firmware (step 3, 2026-10-13) – docs/NFC-READER.md
- Thomas got two PN5180 modules; first reader for the Centauri (the P1S have the AMS reader). His board: ESP32-S3-DevKitC-1
  clone N16R8 ("RCB@1048", UART + USB sockets) - GPIO 35-37 = PSRAM.
- `firmware/nfc-reader/` (PlatformIO 6.1 from /tmp/esphvenv, espressif32@6.9.0, Arduino): atrappmann/PN5180 Library 1.5
  from the PlatformIO registry has **only ISO 15693** → own ISO 14443A UID reader `src/iso14443a.h` (WUPA, cascade
  anticollision/select, CRC on/off via CRC_RX_CONFIG / 0x19) - written from the standard, **not yet tried with a chip**.
  WiFiManager portal "PocketPrint3D-NFC" (Wi-Fi, reader URL, key, slot; BOOT 3 s = again), POST with Bearer key, ISRG
  X1+X2 roots (`src/certs.h`), status page on :80, RGB LED (green known / yellow unknown / red error). UIDs in Android's
  order (15693 as received = LSB first, 14443A UID0 first). Merged images for web.esphome.io: `build.sh` (S3 header 8 MB:
  its partition table ends at 8 MB).
- App: `components/SpoolReader.tsx` on the control page for printers without the filament menu (slot 0: spool in the
  printer, unknown chip → link, reader key); the job screen proposes slot 0's spool when the printer reports no lanes.

## OrcaSlicer straight to the server, printer switched on for the print (2026-10-29, server 0.46.0, Dominique)
- Dominique: Orca always sends to PocketPrint3D; "Upload and Print" on a switched-off printer → plug on, wait, start.
  Analysis: project file `analysen/konzept-druck-puffern-drucker-aus.md`.
- Per printer `/orca/<printer id>` (own server: server token as API key; cloud: the printer's `pp3do_` key) speaks both
  of Orca's dialects: host type Octo/Klipper (`/api/version`, `/api/files/local`) and Orca 2.4.2's **Moonraker printer
  agent** (read in `src/slic3r/Utils/MoonrakerPrinterAgent.cpp` v2.4.2: `/server/info`, filament sync = `GET
  /server/database/item?namespace=lane_data` (AFC's layout, `lane` = tool number), then Happy Hare `objects/query?mmu`;
  "Send" = `/server/files/upload print=false`; "Print" = the same + `POST /printer/gcode/script SDCARD_PRINT_FILE
  FILENAME=…`; the agent's websocket is compiled out). lane_data: the printer's own if it has one, else our `status.lanes`,
  cached in `<config dir>/orca-lanes/` → Orca syncs the lanes while the printer is off.
- `printshare/wake.py` + `/send` `wake`: only with `power.auto_on` (default off, checkbox on the web page's power card):
  plug on, poll status every 5 s up to 10 min, +20 s settle (AFC/AMS), then the normal lane/busy checks; the job stays
  `sending` (a restart → `sliced`, never started later). Bridges get `wake` through `job.send`. Also fixed: Moonraker's
  `print_started: false` (Klippy not ready) no longer reports "started". Tested with fakes only (FakeMoonraker started
  after the HA plug was switched); **not yet with a real Orca, plug or COSMOS**, and Orca's printer agent with a path in
  the host address is untested (its `join_url` keeps the path).
- **0.53.3 (2026-11-22, Dominique's first real try):** Orca 2.4.2 strips scheme + path from print_host before the Moonraker
  agent uses it (`MachineObject::dev_id_from_address`, DeviceManager.cpp) → it called `<server>/server/info`, got the web
  app's HTML, "Invalid JSON response", no filament sync. The Moonraker endpoints now also live at the root; the printer
  comes from the key (cloud `pp3do_`; own server token = the only printer, else `<token>:<printer id>`). Orca lanes now
  from `status.lanes` (AFC's own `lane_data` listed loaded T1 as empty), Klipper `print_stats.message` → job `error` on a
  printer error. That print itself stopped on the COSMOS with "Communication timeout during homing" (Z probe), not ours.
- **0.53.4 (2026-11-23):** Dominique uses **Orca 2.5's Moonraker host** ("Upload and Print", `src/slic3r/Utils/Moonraker.cpp`),
  which reads the upload answer at the top level (`item.path`, `print_started`; real Moonraker has no `result` envelope
  there) and calls `/server/files/roots` first. With our envelope it fell back to the raw name (`60°`, `PLA+`) and
  posted `/printer/print/start` → 400 "not found" although our `print=true` upload had started the print. Fixed + roots
  route + a repeated start of an already started file = "ok" (`job["orca_start"]` set before the job leaves `sliced`).
  Orca 2.5's agent websocket (`/websocket`) still gets 403 (no live status in Orca's Device tab).

## One web page (2026-11-11, server 0.53.0, Dominique)
- The classic page's last own settings moved into the Expo app: smart plug per printer (`app/power/[id].tsx`, from
  printer settings), pairing QR (`app/pair-app.tsx`, `react-native-svg` `SvgXml` with the server's segno SVG) and the
  server's bridge mode (`app/server-bridge.tsx`, polls `/api/bridge` every 3 s), the latter two under Settings → Erweitert
  (own server). `printshare/web` keeps only `sw.js` + icons; `/classic` → 308 `/`; `classic_web` removed. Checked in
  Chromium against a local home server with FakeHomeAssistant (entity list, test, save) and an unreachable cloud.

## Open in PocketPrint3D from SolidCraft (2026-11-02, server 0.48.0)
- SolidCraft (Rust CAD, now `tangency-labs/solidcraft`, ~13k stars) has "Open with EasyPrint" (`crates/engine/src/easyprint.rs`
  + host HTTP code) and "Send to Slicer" (`slicers.rs`), both community contributions. Thomas wants SolidCraft to print via
  PocketPrint3D without saving/uploading by hand. Plan: ask upstream first, build it in a fork, PR upstream; keep the fork
  (daily rebase, own files) only if they refuse. **Issue posted from Thomas' account: tangency-labs/solidcraft#10980**
  (offers a generic "Open in web slicer" target as fallback). Their #2304 (LAN slicer folder) excludes print hosts.
- Our side: `POST /api/import` (multipart `file`, Bearer key; errors `{"error": code}` like EasyPrint) → upload +
  `open_url` = `<web host>/?link=upload:<id>`; keys `GET/POST/DELETE /api/import-key` (own server = its token, cloud =
  `pp3dk_` account key in the `upload_keys` table under printer id `@import`). App/web: Settings → "Open from a CAD
  program" (`import-key.tsx`); `?link=` survives the login (`takeSharedSearch`). Browser-tested on a local home server.

## Inbox folder + SolidCraft MCP (2026-11-02, server 0.49.0)
- Thomas runs SolidCraft as an Unraid container (`SolidCraft`, http://192.168.86.230:8781, v0.29.0, not the official
  nginx-only `solidcraft-web` image): MCP over HTTP at `/mcp` (Bearer token from `/data/mcp-token` in the container, copy in
  `.secrets/solidcraft-token`). Its only volume: host `/mnt/user/appdata/your-cad-service` → `/data`; MCP `export` writes to
  `/data/files/<project>/` (needs `project_select` first) although the start log says workspace `/workspace`. Connected to Claude Code on the Mac (`claude mcp add --transport http
  -s user solidcraft …`); 24 tools (execute, batch, export, save, screenshot, skill_reference …).
- `printshare/inbox.py`: watched folder (`inbox_dir`, default `/inbox` if it exists, env `PRINTSHARE_INBOX`, `off`); scan
  every 5 s (subfolders ≤ 4 deep, hidden skipped, no symlinks), a file counts after two equal scans and ≥ 3 s age, then it is
  copied into the uploads (`upload:<id>`); first run = baseline (existing files not offered); changed files offered again;
  state `<work_dir>/inbox.json`, 30 entries. API `GET|DELETE /api/inbox`, `DELETE /api/inbox/{id}`; not in the cloud/bridge-only.
  App/web home screen card "Neu im Eingangsordner" (polls every 5 s while focused). Unraid template field "Inbox folder" (ro).
- Plan for Thomas: mount `/mnt/user/appdata/your-cad-service/files` (not the parent: it holds the MCP token) read-only as
  PrintShare's `/inbox`. **Verified on Tower 2026-11-02** (0.49.0): cubes exported through MCP (`files/test/wuerfel*.stl`)
  showed up in the app. The baseline is taken once per `inbox.json`: Thomas first had an empty folder at `/inbox`, so
  after switching the mount to `files` the older cube was listed too (harmless). Live-checked with a local server +
  web build in Chromium (card, tap → prepare); not yet on Tower with the real SolidCraft export.

## Thingiverse website in the Android app (2026-11-30, app only)
- Since ~Nov 2026 `api.thingiverse.com` (and www) answer our servers with Cloudflare's bot check (403 "Just a moment…",
  with or without token, also with our own UA); Thingiverse support didn't help. Don't work around the check server-side.
- `app/thingiverse.tsx` + `components/ThingiverseWeb.tsx`: thingiverse.com in a WebView (real browser passes the check);
  downloads caught in `onShouldStartLoadWithRequest`/`onOpenWindow` (`lib/webModel.isThingiverseDownload`: `download:<id>`,
  `thing:<id>/zip`, cdn non-images, model extensions, blob:), loaded by `WebData.downloadAsync` (new native fn in
  `modules/web-data`, Android: HttpURLConnection with the WebView's CookieManager cookies + UA, redirects by hand), fallback
  the page's own `fetch` in base64 chunks. Zips unpacked on the phone with `fflate` (`modelsInZip`), several models → picker,
  then `/prepare` with `fileUri`. "Mit PocketPrint3D drucken" = the thing's `/zip`. Discover tab card (Android only).
  **Not yet tried on a phone** (needs a new native build); Thingiverse's real download URLs not verified from here.

## Push notifications + Live Activities (2026-11-11, server 0.51.0, Dominique) – docs/PUSH.md
- Concept: project file `analysen/konzept-benachrichtigungen-live-activity.md`. `printshare/push/`: `relay.py` (cloud only:
  APNs token → `pp3dp_` handle + secret, `/push/register|send|unregister`), `apns.py` (HTTP/2 via `h2`, ES256 JWT from the
  .p8 in env `PRINTSHARE_APNS_*`), `notify.py` (every server: phones in `push.db`, prefs per group, texts DE/EN encrypted
  with the phone's ChaCha20-Poly1305 key → relay sees no content; Live Activity state = numbers only, throttled 5 %/2 min).
  Home servers send to `PRINTSHARE_PUSH_RELAY` (default the cloud, `off`). Phone-reached printers get no pushes.
- "Switch on and print" with another material/empty slot → job `needs_decision` (10 min, notification `SLOT_CHECK`),
  `POST /api/jobs/{id}/decision` start (confirm) / abort; timeout → plug off again. Bridges forward it (`job.decision`
  event + method), `job.send` timeout 30 min.
- **Not verified:** no real APNs key set yet, nothing sent to a real iPhone (APNs only against a fake).
## Live Activity with more information (2026-11-23, server 0.54.0, Dominique)
- Concept: project file `analysen/konzept-live-activity-erweitert.md`. Content state + `h` (heating), `tn/tnt/tb/tbt/tc`
  (°C); updates on any visible change (2 %, one of 24 layer pictures, heating) at most every 60 s, refresh 10 min.
  The iOS app renders the 24 "printed up to layer X" pictures itself into the App Group (no pictures through APNs).
- Pref `snapshots` (off): `first_layer` / `halfway` notifications and `finished` with a camera picture
  (`/api/push/image/<token>.jpg`, 15 min, no auth; the decrypted alert carries `image` + `device`).

## OrcaSlicer 2.5.0 (2026-11-11, server 0.52.0, Dominique asked)
- **The 2.5 AppImage has no JSON system presets any more**: `resources/profiles/<Vendor>.opc` = own binary format
  (magic `ZCRO`), only cover PNGs in the vendor folders. The JSON files are still in the source tag
  (`resources/profiles/<Vendor>/{machine,process,filament}/…`, sub-folders like `machine/ECC/`) → Dockerfile stage
  `orca-profiles` (sparse git clone of tag `v${ORCA_VERSION}`) copies them into `/opt/orca/resources/profiles/<Vendor>/`
  next to the .opc files; Orca itself keeps working (checked: identical results). `ORCA_VERSION` is a global ARG.
- ~750 filament presets renamed (e.g. `Prusa Generic PLA @MK4S` → `Generic PLA @Prusa MK4S`, `Bambu PLA Basic @BBL X1C`
  for the P1S → `… @BBL P1S 0.4 nozzle` by default), old names in `renamed_from` ("a;b") → `ProfileLibrary.canonical()`,
  used by `resolve()` (also for `inherits`) and `_validate_options`. 1194 machines (+194), 3259 processes, 7637 filaments.
- `enable_arc_fitting` changed bool → enum (we don't set it). CLI options we use are unchanged; infill list unchanged.
- 2.5 counts the purge of colour changes in `filament used [g]` without a prime tower (2.4.2: 0) → copies test checks the
  per-copy increment. `_parse_estimates` used only the first filament for the total on multicolour prints (fixed in 0.52.0, sums).
- Benchy, standard profiles, 2.4.2 → 2.5.0: CC stock 35m32s/11.49 g → 35m10s/11.96 g, COSMOS 34m52s/11.36 → 33m49s/11.37,
  P1S 31m15s/11.29 → 32m03s/11.29, MK4S 1h03m59s/11.43 → 40m16s/11.42. Full suite with the real 2.5: 299 passed.
- Testing here: this container is Debian 12 again (glibc 2.36, Orca 2.5 needs 2.38) → Ubuntu 24.04 rootfs + proot in the
  scratchpad (`proot -0` for apt). docker.yml: `publish`/`bridge-publish` only on main, so `gh workflow run docker.yml
  --ref <branch>` builds and runs the integration tests without touching `:latest`.
- **`include` (fixed in 0.54.1, 2026-11-28):** 2.5 moved the Bambu machine G-code (start/end/layer change/filament change/
  time-lapse) into `"<printer> template <key>"` presets listed in `include`; 1551 BBL/Prusa filaments include
  `fdm_filament_template_*` (variant arrays). Orca (PresetBundle.cpp): parent → each include in order → own keys.
  `ProfileLibrary.resolve` ignored `include` → every Bambu print got fdm_machine_common's generic start code (`G29`,
  purge line, fixed `M109 S205`, no other nozzle temperature) - Thomas' P1S .53 printed a PETG Benchy at 205 °C as
  spaghetti (FAILED at layer 182). Diagnosis: read the job's `.gcode.3mf` from the printer over FTPS (read-only).

## Local Android builds on Tower (2026-10-01)
- The EAS free queue can take hours → `bash scripts/android-build-local.sh releases/pocketprint3d-0.1.0-<n>.aab`
  (`eas build --local`, ~15 min first time). JDK 17 + Android SDK (platform 36, build-tools 36.0.0, NDK 27.1.12297006,
  CMake 3.22.1) in `<project>/.tools/` (gitignored, 3.3 GB; the old `/mnt/user/AI/tools/` was gone by 2026-11-30 and was
  reinstalled here: Adoptium JDK 17 tarball + Android cmdline-tools → `sdkmanager --licenses` + the packages above);
  Gradle cache + EAS work dir in /tmp (rebuilt if lost). The JDK in `.tools/jdk-17` also serves the Bambu Java tests.
- Same EAS upload key (SHA256 EF:EB:B4:82:…:07:37, checked against cloud build 14) and the remote versionCode
  counter (first local build = 17; queued cloud build 16 cancelled). Name the file after the versionCode in the log
  ("Incremented versionCode from … to …").

## Next steps (updated 2026-10-11)
Done since the first handover: Unraid install + first prints on both printers (stock SDCP 2026-09-27, COSMOS
2026-09-29), Thomas' CC now runs COSMOS (first Benchy from the app 2026-10-08), cloud + bridge + Bambu live.
1. iOS: decision Expo vs. Dominique's Swift app (`iDomi94/printshare-ios`), then a TestFlight build.
2. Android: Play release beyond internal testing (privacy policy URL, data safety, store listing, demo access for review);
   VPN/Tailscale hint in the app's search texts.
3. Open slot issues #24-#27 (AFC lane write, CANVAS on stock firmware, phone-reached printers, MMU3/Happy Hare),
   then #28 (reverse proxy), #30, #21; #7 waits for an Orca Cloud client_id.
4. Not yet tried for real: OpenPrintTag tag, Manyfold, Obico ML API, Pi bridge image on a Pi 3B (Pi 4 works), Bambu without a
   bridge on a phone, Bambu load/unload, Centauri stock load/unload (only if a stock CC user asks), thumbnails on a Prusa screen,
   OrcaSlicer desktop "send to PocketPrint3D", a real Prusa/OctoPrint printer.
5. Unraid Community Applications submission (needs `ca_profile.xml`, template polish, forum support thread, then
   ca.unraid.net/submit) - planned 2026-09-27, not done yet.
6. Then work down `docs/ROADMAP.md`.

## Conventions
- Python ≥ 3.10, English code/comments/docs; user-facing texts German first later (NF-11).
- Keep printer and model-source integrations as swappable adapters (NF-08).
- Pin OrcaSlicer version (`ORCA_VERSION` build arg, 2.5.0 since 0.52.0); upgrade only after reference-model tests.
- Never start a print without explicit confirmation from the user (NF-05) — web page currently
  has "Print" and "Upload only"; the app must add a confirmation step.
- Printables: only on the user's behalf, one model at a time, never re-host files.
- Commit trailer used so far: `Co-Authored-By: Claude <noreply@anthropic.com>`.
