# Changelog

## 0.55.0
- Klipper printers with COSMOS (Centauri Carbon + CANVAS): a paused print says why - filament tangled, front cover fell
  off, out of filament or an AFC error, with the layer and the slot. Shown in the notification, on the printer card and
  in the iPhone's Live Activity (app 0.9.23). Paused by hand or an unknown reason: "Print paused" as before.
- Every print keeps a list of its pauses (time, layer, reason, slot), so a spool that keeps tangling stands out.
- With a bridge, the bridge needs this version too.

## 0.54.3
- 3MF projects from Bambu Studio / MakerWorld slice again when they carry a setting outside OrcaSlicer's allowed
  range (seen: `raft_first_layer_expansion = -1`, error "Param values in 3mf/config error", exit 238). The value is
  set to the nearest allowed one in a copy of the project and the slice is repeated.

## 0.54.2
- Camera in full screen (web app and Android app): tap the camera picture. Pinch or mouse wheel to zoom, double-tap
  for a close-up at that spot (again = back), drag while zoomed; the rotate button turns the picture to landscape, a
  single tap hides the buttons. Cameras mounted turned (`#rotate=90`) stay the right way round. Same as iOS 0.9.21.

## 0.54.1
- Bambu Lab printers (P1S, P1P, X1, A1 …) print properly again. Since the switch to OrcaSlicer 2.5 (0.52.0) their own
  start code was missing: the server used a generic one that heated the nozzle to a fixed 205 °C, skipped Bambu's
  levelling/purge sequence and printed PETG and other hot materials as spaghetti. Orca 2.5 keeps that code in
  separate template presets (`include`), which are now merged like Orca does. Other printers were not affected.

## 0.54.0
- Live Activity on the iPhone with more information: nozzle, bed and chamber temperature, a "heating up" phase before
  the first layer, and updates whenever something visible changes (at most once a minute) instead of every 5 %. The
  app shows the print up to the current layer as a picture.
- New, off by default: a camera picture as a check when the first layer is done, at half time and when the print is
  finished (Settings → Notifications → "Camera pictures").

## 0.53.4
- "Upload and Print" from OrcaSlicer 2.5 (Moonraker host) no longer reports an error although the print started. The
  answer to the upload now has Moonraker's own shape, so Orca sees the stored file name (special characters like `°`
  or `+` become `_`) and that the print already runs, and doesn't try to start it a second time.
- Orca's list of storage folders (`/server/files/roots`) gets a proper answer instead of the web page.
- A second start request for a file whose print is already starting answers "ok" and never starts it twice.

## 0.53.3
- OrcaSlicer's filament sync through PocketPrint3D works now. Orca's Klipper/Moonraker connection drops the path of the
  host address, so `http://<server>:8484/orca/<printer>` never reached PocketPrint3D (Orca showed "Invalid JSON
  response"). Enter just `http://<server>:8484` as the host in OrcaSlicer; the API key names the printer: the server's
  token alone when the server has one printer, otherwise `<token>:<printer id>` (cloud: the printer's own key as before).
- The slots Orca syncs come from AFC's lane objects, as in the apps. AFC's own list for Orca can be out of date (a loaded
  slot showed as empty).
- A print that ends in a printer error now shows the printer's reason on the job (Klipper/COSMOS, e.g. "Error during
  homing probe: Communication timeout during homing") instead of only "cancelled".

## 0.53.2
- Web app and Android app: the printers page shows every printer at once with "Checking the status …" and fills in each
  status as it arrives. Before, a switched-off printer kept the whole page empty until its status request timed out
  (same as the iPhone app since 0.9.6).

## 0.53.1
- iPhone: a print OrcaSlicer starts through PocketPrint3D ("Upload and Print") now shows its Live Activity on the lock
  screen, like prints started from the app. Before, it only got the notification at the end.

## 0.53.0
- One web page instead of two: the last settings of the classic page are in the web app (and the Android app) now -
  smart plug through Home Assistant incl. "switch on when needed" (printer settings → Smart plug), the QR code to
  connect another phone and "Print from anywhere" (this server as a bridge to PocketPrint3D Cloud), both under
  Settings → Advanced. The classic page is gone: `/classic` opens the web app, `PRINTSHARE_CLASSIC_WEB` has no effect
  any more.

## 0.52.1
- The web app (and the Android app) can do what 0.50.0 brought: choose slots while the printer is off (last seen
  slots), "Switch on and print" for printers whose smart plug may switch them on, and a clear message when a slot holds
  another material than chosen. When the printer waits for an answer (0.51.0), the job screen asks "Print anyway" /
  "Don't print".

## 0.52.0
- Slicing with **OrcaSlicer 2.5.0** (was 2.4.2): about 1200 printer models (about 190 new, e.g. Bambu Lab H2C and
  A2L), new filament profiles, faster slicing.
- Presets OrcaSlicer 2.5 renamed (about 750 filament presets, e.g. "Prusa Generic PLA @MK4S" → "Generic PLA @Prusa MK4S")
  keep working under their old names: saved choices, config.yaml and uploaded presets based on them are mapped to the
  new name.
- Multicolour prints: the grams now include the filament purged at every colour change (CANVAS/AFC purge too; 2.4.2
  counted nothing for it without a prime tower), so spool bookings come closer to what the printer really uses.
- Fixed: the total filament of a multicolour print showed the first colour only.
- Print times and filament can differ a little from 2.4.2 (newer profiles). Benchy with the standard profiles:
  Centauri 35m32s → 35m10s, COSMOS 34m52s → 33m49s, P1S 31m15s → 32m03s, Prusa MK4S 1h04m → 40m16s.

## 0.51.0
- Push notifications for the apps: print finished or cancelled, paused, printer error, AI failure alert, print not
  started. They go through the push relay of PocketPrint3D Cloud (also for your own server); the texts are encrypted
  on your server and only your phone can read them. Live Activity updates (lock screen, Dynamic Island) for prints.
- "Switch on and print": when a slot holds another material after switching on, the print waits 10 minutes and the app
  asks "check or cancel" instead of giving up right away. Nobody answers → not started, the printer is switched off again.

## 0.50.0
- Print on a switched-off printer from the app: with a smart plug set to "switch on when needed", "switch on and print"
  switches the printer on, waits until it is ready (also its filament system) and then starts - like OrcaSlicer's
  "Upload and Print".
- Slots can be chosen while the printer is off: the server remembers the last slots (AFC/AMS lanes) it saw
  (`GET /api/printers/{id}/lanes`).
- Before the start the chosen slots are checked again: is a slot empty now, or holds another material than when you
  chose it, the print is not started and the app says which slot doesn't fit. Another colour is fine.

## 0.49.1
- Slots (AFC lanes) show up again on COSMOS 26.10.0: its newer AFC reports a lane's tool as a list (`map: ["T3"]`)
  instead of `"T3"`, so every lane had no tool and the apps offered no slot to print with. Both forms are read now; a
  lane mapped to several tools uses the one in use (`current_map`), else the lowest. Same fix in the Android app's
  direct Wi-Fi connection.

## 0.49.0
- Inbox folder: new model files (STL/3MF/OBJ/STEP) in a folder you mount as `/inbox` show up on the home screen of the
  app and the web app under "New in the inbox folder" - e.g. the export folder of SolidCraft or another CAD program,
  so a part designed there (also by an AI assistant through SolidCraft's MCP server) is one tap away from the print
  preparation. Nothing is sliced or printed by itself. Unraid: new optional field "Inbox folder" (read only).
  `PRINTSHARE_INBOX=off` switches it off, another path moves it. Own servers only.
- The print preparation shows the file name of an uploaded model instead of `upload:<id>`.

## 0.48.0
- "Open in PocketPrint3D" from CAD programs (first: SolidCraft, once they add it): the CAD program uploads the part to
  `POST /api/import` and opens the print preparation in the browser - no saving and uploading by hand. Settings →
  "Open from a CAD program" shows the address and key (own server: its access token; cloud: a personal key).
- The web app keeps a model link it was opened with while you log in, and opens it right after the login.

## 0.47.0
- The server's own web page is now the full PocketPrint3D web app - the same as on app.pocketprint3d.com and in the
  Android app: upload STL/3MF/OBJ/STEP files (also by drag and drop), camera, printer control, filament, 3D views,
  spools, time-lapse. Log in once with the server's access token; the browser stays logged in. The start log shows
  a link that logs in by itself.
- The classic page is still there at `/classic` (Settings → "Classic web page"), for the settings the web app doesn't
  have yet (smart plug, pairing code for the app). `PRINTSHARE_CLASSIC_WEB=1` puts it back at `/`.
- An all-digit Bambu access code written by hand into config.yaml works now (it was read as a number).
- Fixed a rare "database is locked" error when several printers were asked at the same time.

## 0.46.0
- OrcaSlicer can send straight to PocketPrint3D: every printer has its own address `http://<server>:8484/orca/<printer>`
  (API key = the server's token), usable as "Octo/Klipper" or as a Moonraker printer in OrcaSlicer 2.4. "Upload" puts
  the print into the app, "Upload and Print" starts it.
- OrcaSlicer's filament sync works through it, including the AFC/CANVAS lanes - also while the printer is switched off
  (the last known lanes are kept).
- New on the web page's power card: "Switch on for Upload and Print from OrcaSlicer". If the printer is off, its
  Home Assistant plug is switched on, the server waits until the printer is ready (at most 10 minutes), checks the
  lanes and that it is free, then starts. Off by default - nobody checks the build plate.
- A Klipper printer that accepted the file but didn't start it is no longer shown as "started".

## 0.45.1
- Time-lapse of a print started elsewhere ("always make a time-lapse"): the video could not be played or saved
  in the apps (the server answered "no time-lapse"). Fixed, also for videos recorded before.

## 0.45.0
- Orca Cloud account: choose how often the server fetches your presets (every hour, every 6 hours, daily or only by
  hand), on the web page and in the Android app. Preparing a print fetches new presets first when the last sync is
  older than 10 minutes (can be switched off).

## 0.44.4
- Orca Cloud account: own filament and quality presets made for your printer now show up when preparing a print.
  Orca Cloud sends their printer list as text, which wasn't recognised, so they were hidden.

## 0.44.3
- The server's web page can pair with an Orca Cloud account too (Settings → "Orca-Cloud-Konto"): enter the Orca app
  ID, confirm the code in Orca Cloud, sync now or unpair - the same as in the app.

## 0.44.2
- Centauri Carbon (stock firmware): no load / unload buttons any more. Tried on a real printer: the firmware only heats
  the nozzle for it and doesn't move the filament - load and unload on the printer's screen (with COSMOS/Klipper it
  works through the printer's macros). Klipper: the plain load/unload G-code moves in steps of at most 25 mm.

## 0.44.1
- Centauri Carbon (stock firmware): loading and unloading filament now really moves the filament. The printer only
  heated before: its firmware drops extrude moves longer than 50 mm, so they are now split into short steps.

## 0.44.0
- Load and unload filament from the app on every printer: choose the material, the nozzle heats to its temperature,
  then the filament is pulled in or out. On the Centauri Carbon this runs as a short job on the printer.
- Bambu: moving an axis is refused until the printer is homed (the printer ignored it silently before).

## 0.43.1
- Orca Cloud account: quality presets (Orca Cloud calls them "print") are taken over too instead of being skipped
  when they carry no other hint of their kind.

## 0.43.0
- Move the printer by hand from the app: home, jog X/Y/Z, extrude and retract, load and unload filament, motors off and
  the printer's own macros (Klipper) - never while a print runs. The Centauri Carbon (stock firmware) can home and
  move its axes; filament on it stays on its screen.

## 0.42.0
- Orca Cloud account: pair once, and your own OrcaSlicer printer, quality and material presets are taken over
  automatically (every 6 hours, read only). Needs an Orca app ID (client_id), entered in the app or set as
  `ORCA_CLOUD_CLIENT_ID` on the server.

## 0.41.0
- The server's web page shows the settings that were only in the app so far: time-lapse "always", Spoolman address
  (with a connection test from the server), NFC reader key per printer, Manyfold library and AI failure detection.

## 0.40.0
- Prints started elsewhere (e.g. sent from OrcaSlicer straight to the printer) now show up in the app's job list and
  are followed until they finish.
- Time-lapse "always": record every print where the printer has a camera, including prints started elsewhere (setting
  in the app; own servers and bridges).

## 0.39.0
- Choose where your spools live: in the PocketPrint3D cloud or in your own Spoolman. The server and your bridges follow
  the choice, so NFC readers and slot assignments work with both.
- Copy all spools from your Spoolman into the cloud with one tap (chip links and slot assignments move along).
- Home servers and bridges can read spools from Spoolman (`PRINTSHARE_SPOOLMAN_URL` or set from the app) and tell the
  printer what is in a slot.

## 0.38.0
- Spools by NFC chip: link any chip (sticker, Bambu spool tag, OpenPrintTag) to a spool once - from then on the app
  recognises the spool when you hold the phone to it.
- Spool per slot is kept on the server (shared by the app, the web app and NFC readers).
- NFC reader at the printer: a reader in the spool holder can report which spool sits in which slot (key per printer).

## 0.37.0
- Filament menu for Bambu Lab printers: load and unload filament, and set what is in each AMS tray and on the external
  spool (material and colour) - from the app, also through a bridge.

## 0.36.1
- Own camera: add `#rotate=90` (or 180, 270) to the camera address to turn the picture - for a camera mounted on its side.

## 0.36.0
- Own camera per printer: use an IP camera (RTSP, e.g. Tapo or Reolink) or a webcam address instead of the printer's
  built-in camera - for the picture in the app, time-lapse and failure detection. In the app for printers behind a
  bridge (sent encrypted to it), on your own server as `camera_url` in config.yaml.

## 0.35.2
- Bambu Lab: camera pictures (P1S/P1P/A1) on the printers tab, full screen and for time-lapse.
- Bambu Lab: a print the printer doesn't take (e.g. without LAN-only mode) now shows a clear message instead of
  "started".

## 0.35.1
- Printer search through a bridge: finds printers also when the server runs in Docker's bridge network without the
  "LAN for the printer search" setting (the app tells it the home Wi-Fi), and is faster.

## 0.35.0
- Bambu Lab printers (P1S, P1P, X1, A1) in LAN-only mode with developer mode: status, AMS trays as slots (choose the
  tray per colour), pause/resume/cancel, temperatures, fans, light, speed, and printing (upload + start). Your server or
  bridge finds them on the network; enter the access code shown on the printer. Camera follows later.

## 0.34.0
- Ready-made Raspberry Pi image for the bridge: write it to an SD card, plug in the network cable and power - the app
  finds the bridge on your Wi-Fi and connects it with one tap (Settings → Advanced → Print from anywhere → "Found on
  your Wi-Fi"). No default password, no SSH. Guide: https://pocketprint3d.com/bridge/
- Bridge containers show a status page with the pairing code at their own address (only on the home network).

## 0.33.0
- Jobs follow their print: "Printing" → "Printed" or "Cancelled" when the printer is done, instead of staying on
  "Started". Printed jobs can be printed again. Also for prints the phone sends on the Wi-Fi.
- Spool bookings: a "finished" shown by the printer right after the start (the previous run of the same file) is no longer
  taken as the end of the new print.

## 0.32.0
- Time-lapse: switch on "Record a time-lapse" before printing (off by default) and your server takes one camera picture
  per layer (every 30 s for printers without layer information) and makes a short MP4 when the print is over - watch and
  download it in the app or browser. Works on your own server and through a bridge (the video goes to your cloud job).
  Needs the printer's camera.

## 0.31.0
- PocketPrint3D Cloud: send from OrcaSlicer on your computer. Add PocketPrint3D as a physical printer (host type
  Octo/Klipper) with the address and key from the app (printer → "Send from OrcaSlicer"). The G-code shows up as a job
  with print time, filament and preview; "Upload and print" starts it right away on printers behind a bridge and books
  the spool used last.

## 0.30.0
- Jobs survive a restart or an update: sliced models stay in the job list and can still be sent. A job that was being
  sliced or sent at that moment says so. Old jobs clean up after themselves: at most 50 (per account in the cloud), none
  older than 14 days, with their G-code.

## 0.29.0
- PocketPrint3D Cloud: spool bookings live in the account. With spools kept in the cloud, the used filament is booked when
  the print finishes - also for prints started in the browser, and for printers behind a bridge even when no app is
  open. Web app texts for the desktop.

## 0.28.0
- PocketPrint3D Cloud in the browser: app.pocketprint3d.com is the same app as on the phone, with the same account -
  search, prepare, slice, preview, spools, and printing through a bridge. Drop a model file onto the page to start.
  (Self-hosted servers: no change.)

## 0.27.0
- Print from anywhere: new add-on option "Connect to PocketPrint3D Cloud" (bridge mode). The add-on's web page shows the
  pairing code and the connection under Settings → Print from anywhere.
- New slim image `ghcr.io/halvar20000/printshare-bridge` for people who only want the bridge (no slicing at home).

## 0.26.0
- PocketPrint3D Cloud: printers of a connected bridge show up in the account by themselves, and status, pause/resume/
  cancel, temperatures, fans/light, camera pictures, power and sending a print go through the bridge - from anywhere.
  Printers can also be found and added at home through the bridge.

## 0.25.0
- Bridge mode: your PocketPrint3D server can connect to a free PocketPrint3D Cloud account, so the app reaches your
  printers from anywhere - only an outgoing connection, no port forwarding. Switch it on (Unraid: "Connect to
  PocketPrint3D Cloud"), enter the pairing code from the log in the app. Printer passwords and keys added through the
  app are encrypted for your server only; the cloud can't read them. (The app side follows in the next app version.)

## 0.24.0
- PocketPrint3D Cloud: groundwork for bridges at home (docs/BRIDGE.md) - pairing with a code, bridge tokens and the
  connection the bridge keeps open to the cloud. Nothing changes for self-hosted servers yet; the bridge mode itself
  comes in the next versions.

## 0.23.0
- AI failure detection with Obico's ML API (runs as its own container): while printing, camera pictures are checked;
  a likely failure shows in the app with the picture and can pause the print automatically. Works for every printer
  with a camera, also the Centauri Carbon with stock firmware. Set up in the app (Settings → AI failure detection).

## 0.22.0
- Exact print times for Klipper printers (e.g. COSMOS): after slicing, klipper_estimator recalculates the time with the
  printer's own speed and acceleration limits (often 10–20 % closer than OrcaSlicer) and corrects the progress lines,
  so Mainsail/Fluidd show the right remaining time too. Works while the printer is off once it was reached once.

## 0.21.0
- Your own Manyfold model library as a search source in the app ("Entdecken" → Manyfold): search, model pages with
  pictures, print like a Printables model. Set it up in the app (Settings → Manyfold) or with MANYFOLD_URL / MANYFOLD_TOKEN.

## 0.20.0
- Preview images in the G-code: the printer's screen (file list, print screen) shows a picture of the sliced model in
  the sizes and formats the printer profile asks for (PNG, QOI for Prusa, JPG). OrcaSlicer's command line made none.

## 0.19.0
- Filament presets from SpoolmanDB (open filament database, 67 brands) for adding spools in the app: brand → filament
  fills in name, material, colour, weight and spool weight.

## 0.18.1
- Orca Cloud import: only public bundles can be read without an Orca account (private ones only open for whitelisted,
  logged-in Orca users) - texts and the error message say so and point to exporting the presets in OrcaSlicer.

## 0.18.0
- Import OrcaSlicer profiles from an Orca Cloud share link (cloud.orcaslicer.com/b/…) – web page "Druckerprofil" card and
  app; no Orca account needed. Printer presets with `"type": "printer"` (as Orca Cloud stores them) now slice.

## 0.17.1
- MakerWorld links: the app shows the model page (pictures, creator, licence, variants) with a button to MakerWorld.
  MakerWorld only allows downloads with your own account - download the 3MF there and share it with PocketPrint3D.

## 0.17.0
- Cloud mode only: spools per account in Spoolman's API shapes (`/spoolman/api/v1/…`), for app users without a Spoolman
  at home. The self-hosted add-on is unchanged (use your own Spoolman there).

## 0.16.0
- Spoolman (for the apps): the printer status tells whether Klipper's Moonraker books the used filament in Spoolman
  itself, and AFC lanes report their spool; "send" can set Moonraker's active spool. The Android app chooses the
  spool per colour, warns when too little is left and books the filament after the print.

## 0.15.3
- Prusa printers: the quality list was empty and slicing failed ("process not compatible with printer"); both fixed
  (Prusa's presets choose their printers by condition).
- Materials also offer OrcaSlicer's printer-independent library (Generic PETG, Polymaker, eSUN, …).
- `GET /api/machines`: all OrcaSlicer printer models, for the app's model choice (Prusa, OctoPrint printers in the cloud).

## 0.15.2
- Infill pattern per print (grid, gyroid, honeycomb, …): new choice "Füllmuster" on the web page.

## 0.15.1
- The G-code download can rewrite the tool numbers for chosen AFC slots (used by the app with PocketPrint3D Cloud,
  where the phone sends the print to the printer itself).

## 0.15.0
- Groundwork for the hosted PocketPrint3D service (cloud mode, off by default): login with an e-mail code,
  separate printers, profiles, uploads and jobs per account, limits for the free service. Nothing changes for
  your own server (Unraid, Home Assistant, Docker).

## 0.14.0
- Plate options when preparing a print: **several copies** (as many as fit are arranged on the plate; the review
  says if fewer fit), **tilt** the model by 90° steps onto another side, **size** in percent and **lay flat
  automatically** per print. Works for STL, 3MF (also multicolour projects) and OBJ.

## 0.13.1
- New name: **PocketPrint3D** (formerly PrintShare) – the app, web page and add-on show the new name. Nothing
  changes for existing installations: same add-on, image, settings and pairing.

## 0.13.0
- Your own OrcaSlicer quality and material profiles: upload them like a printer profile (app: Settings →
  printer, or the web page); they appear first under "Own profiles" when preparing a print and are used for
  slicing (based on the bundled OrcaSlicer 2.4.2 profiles). Groundwork for syncing profiles from Orca Cloud.

## 0.12.0
- Switch the printer on and off through a smart plug in Home Assistant: set it up on the web page
  (Settings → "Power"), then "Switch on" appears in the app and the printer tab while the printer is off.
  Switching off asks first and is refused while a print is running. As add-on PrintShare now asks for
  access to the Home Assistant API (`homeassistant_api`), so no address or token has to be entered.

## 0.11.0
- AFC units (e.g. CANVAS on COSMOS): choose the **slot** for each colour already when preparing; the material
  profile for slicing follows the filament in that slot (can still be changed). Slots are shown in their physical
  order as "Slot 1–4" instead of "CANVAS_4 (T0)". The web page can choose the slots before sending, too.

## 0.10.3
- Upload your own OrcaSlicer printer profile on the web page too (Settings → "Printer profile"): upload a
  JSON or preset bundle for a printer, switch each printer between its standard and an uploaded profile, delete
  profiles that are no longer used.

## 0.10.2
- Connect the app without the command line: the web page (Settings → "Connect the app") shows the pairing
  QR code, the address and the token. Addresses can be edited there; the code stays hidden until you tap
  "Show QR code" because it contains the token.

## 0.10.1
- The app can show a model file in 3D before slicing (`/api/model-file`, served from the download cache).

## 0.10.0
- Printer control in the app: set nozzle/bed/chamber temperatures (with PLA/PETG presets and cool down),
  temperature history chart, fans, light and print speed. Changes that could spoil a running print ask
  for confirmation first. Centauri Carbon, Klipper/Moonraker and OctoPrint; PrusaLink shows temperatures.

## 0.9.1
- AFC lanes: each lane is shown once (AFC 1.2 has several objects per lane and a unit with the same
  name as the first lane) – checked with data from a real COSMOS + CANVAS printer.

## 0.9.0
- Printer camera in the app: thumbnail on the printers tab, fullscreen live view or still images; the
  image comes through PrintShare, so it also works away from home. Centauri Carbon, Klipper webcams,
  OctoPrint and PrusaLink cameras.

## 0.8.0
- Lane selection for AFC (e.g. CANVAS on COSMOS): the app shows the printer's lanes and lets you choose a lane
  per colour before printing, without re-slicing; an empty lane blocks the start.

## 0.7.0
- Upload your own OrcaSlicer printer profile in the app (Settings → printer). It is checked, used right away
  and kept when the add-on regenerates its configuration.

## 0.6.0
- Multicolour groundwork: colours of 3MF projects are detected, the app lets you choose a material per colour,
  slicing uses one filament per colour, filament use per colour and a colour preview.
- Model downloads are cached for a day (colour check and slicing download once).

## 0.5.0
- G-code preview in the app: every layer from above, coloured by line type, with a layer slider.
- Bed leveling on/off per print (Elegoo Centauri Carbon stock firmware).
- Download the sliced G-code (`/api/jobs/<id>/gcode`).

## 0.4.0
- New printers: Prusa via PrusaLink (MK4/MK4S, MK3.9, CORE One, MINI, XL) and any printer driven by OctoPrint.
  Set `printer_profile` to the OrcaSlicer printer name; quality and filament use that printer's defaults.

## 0.3.1
- Elegoo Centauri Carbon (stock firmware): prints now really start. The printer acknowledged a start sent
  right after the upload but ignored it; PrintShare now waits for the file, checks that the print runs and retries.
- Optional address away from home (`remote_url`, e.g. Tailscale), included in the pairing QR code; the app
  switches between home and away automatically.

## 0.3.0
- Model search for the app: Printables (and Thingiverse with an app token), model details with images,
  license and the author's recommended settings.

## 0.2.0
- First Home Assistant add-on release: printers configured in the add-on options, pairing QR code in the log.
- Native iOS/Android app support: file uploads, pairing, printer-busy check before starting a print.
