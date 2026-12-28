// Slicing progress -> review -> explicit confirmation -> print / upload (spec 5, NF-05, DR-03).
import Ionicons from "@expo/vector-icons/Ionicons";
import * as Haptics from "expo-haptics";
import { useKeepAwake } from "expo-keep-awake";
import { useFocusEffect, useLocalSearchParams, useRouter } from "expo-router";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ActivityIndicator, Alert, Platform, Pressable, Switch, Text, View } from "react-native";

import { PauseList } from "@/components/pause";
import { Banner, Button, Card, Divider, Empty, PickerSheet, Row, Screen, Section, Stat, tap } from "@/components/ui";
import { errorText, friendlyError, isExternal, WEB_APP, type Job, type KnownLanes, type Printer, type PrinterKind, type PrinterStatus,
  type SlotProblem } from "@/lib/api";
import { useApp } from "@/lib/app";
import type { SendStep } from "@/lib/lan";
import { NoAddressError, printerFileName, printerStatus, relayJob, viaServer } from "@/lib/printerAccess";
import { getItem, setItem } from "@/lib/storage";
import { ago, infillName, jobName, plateName, printTime, shortName } from "@/lib/format";
import { defaultSlots, fits, slots } from "@/lib/lanes";
import { addBooking, CLOUD_SPOOLS, loadLastSpools, loadSlotSpools, loadSpoolmanUrl, openSpoolman, saveLastSpools, spoolLabel, type Spool } from "@/lib/spoolman";
import { cancelScan, identifyChip, nfcStatus, scanChip } from "@/lib/nfc";
import { tagLabel, type OpenPrintTag } from "@/lib/openprinttag";
import { plateSummary } from "@/lib/plate";
import { loadTimelapseAlways } from "@/lib/timelapse";
import { translateLog, type T } from "@/lib/i18n";
import { useColors } from "@/lib/theme";

const BUSY: PrinterKind[] = ["active", "paused"];

function changedValues(t: T, o: Record<string, string>): string[] {
  const out: string[] = [];
  if (o.enable_support === "0") out.push(`${t("supports")}: ${t("supOff")}`);
  else if (o.enable_support === "1") out.push(`${t("supports")}: ${t(o.support_type?.startsWith("tree") ? "supTree" : "supNormal")}`);
  const brim = ({ auto_brim: "brimAuto", no_brim: "brimOff", outer_only: "brimOuter" } as const)[o.brim_type as "auto_brim"];
  if (brim) out.push(`${t("brim")}: ${t(brim)}`);
  if (o.sparse_infill_density) out.push(`${t("infill")}: ${o.sparse_infill_density.replace("%", " %")}`);
  if (o.sparse_infill_pattern) out.push(`${t("infillPattern")}: ${infillName(t, o.sparse_infill_pattern)}`);
  if (o.wall_loops) out.push(`${t("walls")}: ${o.wall_loops}`);
  return out;
}

function confirmAsync(title: string, ok: string, cancel: string, message?: string): Promise<boolean> {
  if (Platform.OS === "web") return Promise.resolve(globalThis.confirm?.(message ? `${title}\n\n${message}` : title) ?? true);
  return new Promise(resolve => Alert.alert(title, message, [
    { text: cancel, style: "cancel", onPress: () => resolve(false) },
    { text: ok, onPress: () => resolve(true) },
  ], { cancelable: true, onDismiss: () => resolve(false) }));
}

export default function JobScreen() {
  const { id, slots: slotsParam } = useLocalSearchParams<{ id: string; slots?: string }>();
  const { api, server, t } = useApp();
  const cloud = !!server?.cloud;
  const [printerList, setPrinterList] = useState<Printer[]>([]);
  // cloud: the app sends the G-code itself - the server's job stays "sliced", this remembers what happened
  const [relayed, setRelayed] = useState<"started" | "uploaded" | null>(null);
  const [relay, setRelay] = useState<{ step: SendStep; part: number } | null>(null);
  const c = useColors();
  const router = useRouter();
  const [job, setJob] = useState<Job | null>(null);
  const [loadError, setLoadError] = useState("");
  const [actionError, setActionError] = useState("");
  /** server 0.50.0: the slots last seen while the printer is off; "switch on and print" is running */
  const [known, setKnown] = useState<KnownLanes | null>(null);
  const [waking, setWaking] = useState(false);
  const [sending, setSending] = useState<"print" | "upload" | null>(null);
  const [printerNames, setPrinterNames] = useState<Record<string, string>>({});
  const [levelingDefault, setLevelingDefault] = useState<Record<string, boolean | null>>({});
  const [leveling, setLeveling] = useState<boolean | null>(null);
  // time-lapse (server 0.32.0): only where the server/bridge reaches the camera; starts as the "always make a
  // time-lapse" setting says (off unless set, 0.40.0)
  const [timelapse, setTimelapse] = useState(false);
  const timelapseDefaulted = useRef(false);
  const [again, setAgain] = useState(false);
  const [pstatus, setPstatus] = useState<PrinterStatus | "offline" | null>(null);
  const [showLog, setShowLog] = useState(false);
  const [elapsed, setElapsed] = useState(0);
  const [startedAt] = useState(() => Date.now());

  const working = job?.state === "slicing" || job?.state === "running" || job?.state === "sending";
  useKeepAwake(working ? "job" : undefined, { suppressDeactivateWarnings: true });

  const load = useCallback(async () => {
    if (!api) return null;
    try {
      const j = await api.job(id);
      setJob(j);
      setLoadError("");
      return j;
    } catch (e) {
      setLoadError((e as Error).message);
      return null;
    }
  }, [api, id]);

  // poll while the server is working
  useEffect(() => {
    let alive = true, timer: ReturnType<typeof setTimeout>;
    const tick = async () => {
      const j = await load();
      if (!alive) return;
      if (!j || ["slicing", "running", "sending"].includes(j.state)) timer = setTimeout(tick, 1000);
    };
    tick();
    return () => { alive = false; clearTimeout(timer); };
  }, [load, sending]);

  useEffect(() => {
    if (!working) return;
    const iv = setInterval(() => setElapsed(Math.round((Date.now() - startedAt) / 1000)), 1000);
    return () => clearInterval(iv);
  }, [working, startedAt]);

  useEffect(() => {
    api?.printers().then(ps => {
      setPrinterList(ps);
      setPrinterNames(Object.fromEntries(ps.map(p => [p.id, p.name])));
      setLevelingDefault(Object.fromEntries(ps.map(p => [p.id, p.leveling ?? null])));
    }).catch(() => {});
  }, [api]);

  // DR-03: is the printer free?
  const printerId = job?.result?.printer ?? job?.printer;

  // DO-01: bed leveling per print, only for printers that can switch it; last choice per printer
  const canLevel = printerId != null && levelingDefault[printerId] != null;
  useEffect(() => {
    if (!printerId || !canLevel) return;
    getItem(`ps_level_${printerId}`).then(v => setLeveling(v === "1" ? true : v === "0" ? false : null));
  }, [printerId, canLevel]);
  const levelingOn = canLevel ? (leveling ?? levelingDefault[printerId!] ?? true) : null;
  const changeLeveling = (v: boolean) => {
    tap();
    setLeveling(v);
    if (printerId) setItem(`ps_level_${printerId}`, v ? "1" : "0");
  };
  const printerObj = printerList.find(p => p.id === printerId);
  // a camera the server (own server or bridge) can record from
  const camCapable = !!(server && printerObj && viaServer(server, printerObj));
  const [camFound, setCamFound] = useState(false);
  useEffect(() => {
    if (!api || !camCapable || !printerObj) return;
    let alive = true;
    api.cameraInfo(printerObj.id).then(i => { if (alive) setCamFound(!!i.available); }).catch(() => { if (alive) setCamFound(false); });
    return () => { alive = false; };
  }, [api, camCapable, printerObj]);
  const hasCam = camCapable && camFound;
  useEffect(() => {
    if (!hasCam || !server || timelapseDefaulted.current) return;
    timelapseDefaulted.current = true;
    loadTimelapseAlways(server).then(setTimelapse).catch(() => {});
  }, [hasCam, server]);
  // follow a running print (→ finished / cancelled) and its time-lapse until the video is ready
  const jobId = job?.id;
  const tlState = job?.timelapse?.state;
  const following = job?.state === "started" || tlState === "recording" || tlState === "rendering";
  // server 0.51.0: a job waiting for the user's decision changes on its own (answered elsewhere, 10 min timeout)
  const deciding = job?.state === "needs_decision" && !sending;
  useEffect(() => {
    if (!api || !jobId || !deciding) return;
    const iv = setInterval(() => { api.job(jobId).then(setJob).catch(() => {}); }, 5000);
    return () => clearInterval(iv);
  }, [api, jobId, deciding]);
  useEffect(() => {
    if (!api || !jobId || !following) return;
    const iv = setInterval(() => { api.job(jobId).then(setJob).catch(() => {}); }, 15000);
    return () => clearInterval(iv);
  }, [api, jobId, following]);
  const refreshPrinter = useCallback(() => {
    if (!api || !server || !printerId) return;
    if (cloud && !printerObj) return;               // printer list not loaded yet
    (cloud ? printerStatus(api, server, printerObj!) : api.status(printerId))
      .then(setPstatus).catch(() => {
        setPstatus("offline");
        // switched off: the slots the server saw last (server 0.50.0, own server or bridge printer)
        if (!cloud || printerObj?.bridge) api.knownLanes(printerId).then(k => { if (k) setKnown(k); });
      });
  }, [api, server, cloud, printerId, printerObj]);
  useEffect(() => {
    if (job?.state !== "sliced" && job?.state !== "uploaded") return;
    refreshPrinter();
    const iv = setInterval(refreshPrinter, 10000);
    return () => clearInterval(iv);
  }, [job?.state, refreshPrinter]);

  // Lane selection (issue #6): which slot of the printer prints each filament of the model;
  // the slots chosen while preparing (issue #12) are the default, changeable without re-slicing.
  const printerLanes = useMemo(() => slots(pstatus && pstatus !== "offline" ? pstatus.lanes
    : pstatus === "offline" ? known?.lanes ?? [] : []), [pstatus, known]);
  const usingKnownLanes = pstatus === "offline" && printerLanes.length > 0;
  /** the server reaches the printer (own server / bridge) and its plug may switch it on (auto_on, server 0.50.0) */
  const canWake = !!(server && printerObj?.power && printerObj.auto_on && viaServer(server, printerObj));
  const wakeNeeded = pstatus === "offline" && canWake;
  const colours = useMemo(() => {
    const r = job?.result;
    if (!r) return [];
    return r.filaments && r.filaments.length > 1 ? r.filaments
      : [{ index: 1, color: null as string | null, preset: r.profiles?.filament ?? "", grams: r.filament_g }];
  }, [job?.result]);
  const [laneChoice, setLaneChoice] = useState<Record<number, number>>(() => {
    try { return slotsParam ? JSON.parse(slotsParam) : {}; } catch { return {}; }
  });
  const [laneSheet, setLaneSheet] = useState<number | null>(null);
  const laneFor = useMemo(() => {
    const known = Object.fromEntries(Object.entries(laneChoice)
      .filter(([, tool]) => printerLanes.some(l => l.tool === tool)).map(([k, v]) => [Number(k), v]));
    return defaultSlots(colours, printerLanes, known);
  }, [colours, printerLanes, laneChoice]);
  const laneWarnings = useMemo(() => {
    const out: { text: string; blocking: boolean }[] = [];
    for (const c of colours) {
      const lane = printerLanes.find(l => l.tool === laneFor[c.index]);
      if (!lane) continue;
      const what = colours.length > 1 ? t("colorN", { n: c.index }) : t("lane");
      if (!lane.loaded) out.push({ text: t("laneEmptyWarn", { what, lane: lane.slot }), blocking: true });
      else if (!fits(c.preset, lane)) {
        out.push({ text: t("laneMaterialWarn", { what, want: shortName(c.preset), lane: lane.slot, have: lane.material ?? "" }),
          blocking: false });
      }
    }
    return out;
  }, [colours, printerLanes, laneFor, t]);

  // Spoolman (MA-07): spool per colour, enough filament left? The app books the use after the print unless the
  // printer's Moonraker does it itself (status.spoolman); with AFC the spools belong to the slots.
  const [smUrl, setSmUrl] = useState<string | null>(null);
  const [spools, setSpools] = useState<Spool[] | null>(null);
  const [smError, setSmError] = useState("");
  const [spoolChoice, setSpoolChoice] = useState<Record<number, number | null>>({});
  const [lastSpools, setLastSpools] = useState<Record<string, number>>({});
  const [spoolSheet, setSpoolSheet] = useState<number | null>(null);
  const reviewing = job?.state === "sliced" || job?.state === "uploaded";
  useEffect(() => {
    if (server) loadSpoolmanUrl(server).then(setSmUrl);
  }, [server]);
  const [slotSpools, setSlotSpools] = useState<Record<string, number>>({});
  useEffect(() => {
    if (server && printerId) {
      loadLastSpools(server, printerId).then(setLastSpools);
      loadSlotSpools(server, printerId, api).then(setSlotSpools);
    }
  }, [server, printerId, api]);
  // reloaded whenever the screen comes back (e.g. after adding a spool for a scanned tag)
  useFocusEffect(useCallback(() => {
    if (!smUrl || !reviewing || !server) return;
    openSpoolman(server, smUrl).spools().then(list => { setSpools(list); setSmError(""); })
      .catch(e => setSmError(errorText(t, e)));
  }, [smUrl, reviewing, server, t]));
  const tracker = pstatus && pstatus !== "offline" ? pstatus.spoolman ?? null : null;
  const printerBooks = !!tracker?.connected;               // Moonraker books the filament itself
  const afcSpools = printerBooks && printerLanes.length > 0; // ... on the spools AFC assigned to the slots
  const spoolFor = useMemo(() => {
    const out: Record<number, number | null> = {};
    for (const col of colours) {
      const lane = printerLanes.find(l => l.tool === laneFor[col.index]);
      let id: number | null;
      if (afcSpools) id = lane?.spool_id ?? null;
      else if (col.index in spoolChoice) id = spoolChoice[col.index];
      // the spool assigned to the chosen slot (filament menu) comes first, then what AFC / Moonraker / the last print say
      // no slots reported (Centauri without CANVAS, Prusa …): the printer's one slot is tool 0 (NFC reader / control page)
      else id = lane?.spool_id ?? (lane?.tool != null ? slotSpools[String(lane.tool)]
                                   : !printerLanes.length && colours.length === 1 ? slotSpools["0"] : undefined)
        ?? (printerBooks ? tracker?.spool_id : null) ?? lastSpools[String(col.index)] ?? null;
      out[col.index] = id != null && spools && !spools.some(s => s.id === id) ? null : id;
    }
    return out;
  }, [colours, printerLanes, laneFor, afcSpools, spoolChoice, printerBooks, tracker, lastSpools, slotSpools, spools]);
  // OpenPrintTag: hold the phone to the spool -> the matching spool for the colour that fits the tag best
  const hasNfc = useMemo(() => nfcStatus() !== "none", []);
  const [scanning, setScanning] = useState(false);
  const [nfcMsg, setNfcMsg] = useState<{ kind: "ok" | "warn"; text: string; tag?: OpenPrintTag } | null>(null);
  // a chip without a link (sticker, Bambu tag, blank OpenPrintTag): "which spool is this?" - linked once, known after
  const [linkUid, setLinkUid] = useState<string | null>(null);
  const chooseForNfc = (sp: Spool, material: string | null) => {
    // the colour whose material fits the spool, else the first one
    const fitting = colours.filter(col => fits(col.preset, { material } as Parameters<typeof fits>[1]));
    const target = (fitting.length ? fitting : colours)[0];
    if (target) setSpoolChoice(prev => ({ ...prev, [target.index]: sp.id }));
  };
  const pickByNfc = async () => {
    if (!spools) return;
    tap();
    setScanning(true); setNfcMsg(null);
    try {
      const chip = await scanChip(t);
      const sp = await identifyChip(api, chip, spools);
      if (!sp) {
        if (chip.tag) setNfcMsg({ kind: "warn", text: t("nfcNoMatch", { tag: tagLabel(chip.tag) }), tag: chip.tag });
        if (api && spools.length) setLinkUid(chip.uid);             // link it now to a spool of the list
        return;
      }
      chooseForNfc(sp, sp.material ?? chip.tag?.materialType ?? null);
      setNfcMsg({ kind: "ok", text: chip.tag ? t("nfcMatched", { spool: spoolLabel(sp), tag: tagLabel(chip.tag) })
        : t("nfcLinkedChip", { spool: spoolLabel(sp) }) });
    } catch (e) {
      if ((e as Error).message) setNfcMsg({ kind: "warn", text: (e as Error).message });
    } finally {
      setScanning(false);
    }
  };
  const spoolById = (id: number | null | undefined) => (id != null ? spools?.find(s => s.id === id) : undefined);
  const spoolWarnings = useMemo(() => {
    const out: string[] = [];
    for (const col of colours) {
      const sp = spools?.find(s => s.id === spoolFor[col.index]);
      if (!sp) continue;
      const what = colours.length > 1 ? t("colorN", { n: col.index }) : t("spool");
      if (sp.remaining_g != null && col.grams != null && sp.remaining_g < col.grams) {
        out.push(t("spoolTooLittle", { what, spool: spoolLabel(sp), have: Math.floor(sp.remaining_g), need: col.grams.toFixed(1) }));
      }
      if (!fits(col.preset, { material: sp.material } as Parameters<typeof fits>[1])) {
        out.push(t("spoolMaterialWarn", { what, want: shortName(col.preset), have: sp.material ?? "" }));
      }
    }
    return out;
  }, [colours, spools, spoolFor, t]);
  // Moonraker without AFC tracks one active spool: set it for a single-colour print
  const activeSpool = printerBooks && !afcSpools && colours.length === 1 ? spoolFor[colours[0].index] ?? undefined : undefined;

  /** After a started print: remember the choice; the app books the filament once the print is over. */
  const afterStart = async (fileName: string) => {
    if (!server || !printerId || !smUrl || !spools) return;
    const chosen = Object.fromEntries(Object.entries(spoolFor).filter(([, v]) => v != null)) as Record<string, number>;
    if (!afcSpools) await saveLastSpools(server, printerId, chosen);
    if (printerBooks) return;
    const uses = colours.flatMap(col => {
      const sp = spoolById(spoolFor[col.index]);
      return sp && col.grams ? [{ spool: sp.id, grams: col.grams, label: spoolLabel(sp) }] : [];
    });
    await addBooking(server, { printer: printerId, printerName: printerNames[printerId] ?? printerId, file: fileName, uses },
      api, job?.id);
  };

  const send = async (start: boolean) => {
    if (!api || !job) return;
    const pname = printerNames[printerId ?? ""] ?? printerId ?? "";
    // the safety check (NF-05) sits on the button: plate empty, material loaded, then start
    const material = shortName(job.result?.profiles?.filament) || t("filament");
    const wake = start && wakeNeeded;
    if (start && !(await confirmAsync(t("confirmStartPlateQ", { printer: pname, material }), t(wake ? "wakePrint" : "start"),
      t("cancelBtn"), wake ? t("wakeConfirmMsg") : undefined))) return;
    setActionError("");
    setSending(start ? "print" : "upload");
    if (cloud && server && printerObj && !printerObj.bridge) {
      // the phone is on the home Wi-Fi: G-code from the cloud (slots already mapped) -> straight to the printer
      try {
        const fileName = printerFileName(job.result?.source_file, job.id);
        await relayJob(api, server, printerObj, job.id, fileName,
          printerLanes.length ? laneFor : undefined, {
            start, leveling: start && levelingOn != null ? levelingOn : undefined,
            spoolId: start ? activeSpool : undefined,
            onStep: step => setRelay({ step, part: 0 }), onProgress: part => setRelay(r => ({ step: r?.step ?? "upload", part })) });
        setRelayed(start ? "started" : "uploaded");
        setAgain(false);
        api.markRelayed(job.id, start, fileName).then(() => api.job(job.id)).then(setJob).catch(() => {});
        if (start) await afterStart(fileName).catch(() => {});
        if (Platform.OS !== "web") Haptics.notificationAsync(Haptics.NotificationFeedbackType.Success).catch(() => {});
      } catch (e) {
        setActionError(e instanceof NoAddressError ? t("needLanAddress") : `${t("errRelay")} ${errorText(t, e)}`);
      } finally {
        setRelay(null);
        setSending(null);
        refreshPrinter();
      }
      return;
    }
    // the chosen slots' material as shown: another material stops the start (server 0.50.0), the colour doesn't count
    const expect: Record<string, { material: string | null }> = {};
    if (printerLanes.length) {
      for (const tool of new Set(Object.values(laneFor))) {
        const l = printerLanes.find(x => x.tool === tool);
        if (l) expect[String(tool)] = { material: l.loaded ? l.material : null };
      }
    }
    setWaking(wake);
    try {
      await api.send(job.id, start, start && levelingOn != null ? levelingOn : undefined,
        printerLanes.length ? laneFor : undefined, start ? activeSpool : undefined, hasCam && timelapse, { wake, expect });
      await followSend(job.id, wake, start);
    } catch (e) {
      setActionError((e as Error).message);
      refreshPrinter();
    } finally {
      setSending(null);
      setWaking(false);
    }
  };

  /** After /send (and after a decision): follow the job until it is no longer "sending", then say how it ended.
   *  `needs_decision` (server 0.51.0) stops here: the card on the screen asks the user. */
  const followSend = async (jobId: string, wake: boolean, start: boolean) => {
    if (!api) return;
    let j: Job | null = null;
    // switching on: up to 10 min boot + filament system (the server's wake timeout)
    for (let i = 0; i < (wake ? 900 : 600); i++) {
      await new Promise(r => setTimeout(r, 1000));
      j = await api.job(jobId);
      if (wake) setJob(j);                                  // the banner follows the server's log
      if (j.state !== "sending") break;
    }
    if (j) setJob(j);
    setAgain(false);
    if (j?.state === "needs_decision") return;
    if (j?.slot_problems?.length) {
      setActionError(t("slotNotStarted", { reason: slotProblemText(j.slot_problems[0]) }));
      setKnown(null);
      refreshPrinter();
    } else if (j?.error) setActionError(friendlyError(t, 0, j.error));
    else if (start && j?.state === "started") {
      await afterStart(j.printer_file || (j.result?.gcode ?? "").split("/").pop() || printerFileName(j.result?.source_file, j.id))
        .catch(() => {});
    }
    if (!j?.error && Platform.OS !== "web") Haptics.notificationAsync(Haptics.NotificationFeedbackType.Success).catch(() => {});
  };

  /** Server 0.51.0: the printer is on but a slot holds another material - print anyway (confirmed) or not. */
  const decide = async (start: boolean) => {
    if (!api || !job) return;
    if (start && !(await confirmAsync(t("decisionStartQ"), t("decisionStart"), t("cancelBtn"), t("decisionStartMsg")))) return;
    setActionError("");
    setSending(start ? "print" : null);
    try {
      setJob(await api.decide(job.id, start));
      await followSend(job.id, true, start);
    } catch (e) {
      setActionError(errorText(t, e));
      api.job(job.id).then(setJob).catch(() => {});
    } finally {
      setSending(null);
    }
  };

  /** Server 0.50.0: one slot that didn't fit any more, in the user's words. */
  const slotProblemText = (p: SlotProblem) => {
    const slot = printerLanes.find(l => l.tool === p.tool)?.slot ?? `T${p.tool}`;
    if (p.problem === "missing") return t("slotProblemMissing", { slot });
    if (p.problem === "empty") return t("slotProblemEmpty", { slot });
    return t("slotProblemMaterial", { slot, found: p.found ?? "–", expected: p.expected ?? "–" });
  };
  /** what the server does while switching the printer on (its log lines are English) */
  const wakeStep = (log: string[]) => {
    const last = log[log.length - 1] ?? "";
    return last.includes("waiting a moment") ? t("wakeSettling") : last.includes("switching it on") ? t("wakeWaiting")
      : t("wakeSwitchingOn");
  };

  const editSettings = () => {
    if (!job) return;
    const r = job.request;
    router.replace({ pathname: "/prepare", params: {
      link: r.link,
      fileName: r.link.startsWith("upload:") ? job.result?.source_file ?? undefined : undefined,
      edit: JSON.stringify({ printer: r.printer ?? job.printer, file: r.file, options: r.options,
        name: job.result?.source_file, slots: printerLanes.length ? laneFor : undefined }),
    } });
  };

  const del = async () => {
    if (!api || !job) return;
    if (!(await confirmAsync(t("deleteJobQ"), t("del"), t("cancelBtn")))) return;
    try {
      await api.deleteJob(job.id);
      router.back();
    } catch (e) {
      setActionError((e as Error).message);
    }
  };

  if (!job) {
    return (
      <View style={{ flex: 1, backgroundColor: c.bg, justifyContent: "center" }}>
        {loadError ? <Empty icon="cloud-offline-outline" title={loadError}>
          <Button title={t("tryAgain")} kind="secondary" onPress={load} />
        </Empty> : <ActivityIndicator color={c.accent} size="large" />}
      </View>
    );
  }

  const r = job.result;
  // started on the printer (OrcaSlicer straight to the printer …, server 0.40.0): nothing to send again
  const external = isExternal(job);
  const name = jobName(r?.source_file ?? job.printer_file, job.request.link);

  // ---------- slicing ----------
  if (job.state === "slicing" || job.state === "running") {
    const last = job.log.length ? translateLog(t, job.log[job.log.length - 1]) : t("slicing");
    return (
      <Screen footer={<Button kind="secondary" title={t("keepRunning")} onPress={() => router.back()} />}>
        <View style={{ alignItems: "center", paddingVertical: 40 }}>
          <ActivityIndicator size="large" color={c.accent} />
          <Text style={{ color: c.text, fontSize: 22, fontWeight: "700", marginTop: 20 }}>{t("slicing")}</Text>
          <Text style={{ color: c.sub, fontSize: 15, marginTop: 6, textAlign: "center" }}>{name}</Text>
          <Text style={{ color: c.sub, fontSize: 15, marginTop: 18 }}>{last}</Text>
          <Text style={{ color: c.sub, fontSize: 13, marginTop: 4 }}>{elapsed} s · {t("slicingSub")}</Text>
        </View>
        <Card style={{ padding: 16 }}>
          {job.log.map((l, i) => (
            <View key={i} style={{ flexDirection: "row", alignItems: "center", paddingVertical: 4 }}>
              <Ionicons name={i < job.log.length - 1 ? "checkmark-circle" : "ellipse-outline"} size={18}
                color={i < job.log.length - 1 ? c.ok : c.accent} style={{ marginRight: 10 }} />
              <Text style={{ color: c.text, fontSize: 15, flex: 1 }}>{translateLog(t, l)}</Text>
            </View>
          ))}
        </Card>
      </Screen>
    );
  }

  // ---------- error (SL-04) ----------
  if (job.state === "error") {
    return (
      <Screen footer={<>
        <Button title={t("editSettings")} icon="options-outline" onPress={editSettings} />
        <Button kind="plain" title={t("deleteJob")} onPress={del} />
      </>}>
        <Empty icon="alert-circle-outline" title={t("errorTitle")} sub={friendlyError(t, 0, job.error ?? "")} />
        <Pressable onPress={() => { tap(); setShowLog(v => !v); }} style={{ alignSelf: "center" }}>
          <Text style={{ color: c.accent, fontSize: 15 }}>{t("showDetails")}</Text>
        </Pressable>
        {showLog ? <Card style={{ padding: 14, marginTop: 12 }}>
          <Text style={{ color: c.sub, fontSize: 13, fontFamily: Platform.select({ ios: "Menlo", default: "monospace" }) }}>
            {[...job.log, job.error].filter(Boolean).join("\n")}
          </Text>
        </Card> : null}
      </Screen>
    );
  }

  const timelapseInfo = job.timelapse ? (
    job.timelapse.state === "ready" ? (
      <Button title={t("timelapseWatch")} icon="film-outline" style={{ marginTop: 16, alignSelf: "stretch" }}
        onPress={() => router.push({ pathname: "/timelapse/[id]", params: { id: job.id, name } })} />
    ) : (
      <Text style={{ color: job.timelapse.state === "failed" ? c.danger : c.sub, fontSize: 14, marginTop: 12, textAlign: "center" }}>
        {job.timelapse.state === "recording" ? t("timelapseRecording", { n: job.timelapse.frames })
          : job.timelapse.state === "rendering" ? t("timelapseRendering")
          : t("timelapseFailed", { error: job.timelapse.error ?? "" })}
      </Text>
    )
  ) : null;
  const cameraButton = !cloud || printerObj?.bridge ? <Button kind="secondary" title={t("camera")} icon="videocam-outline"
    onPress={() => printerId && router.push({ pathname: "/camera/[id]", params: { id: printerId, name: printerNames[printerId] } })} /> : null;

  // ---------- started on the printer itself (server 0.40.0): status, progress, camera, time-lapse ----------
  if (external) {
    const finished = job.state === "finished";
    const cancelled = job.state === "cancelled";
    const pct = job.state === "started" && job.progress != null ? Math.min(Math.max(job.progress, 0), 100) : null;
    return (
      <Screen footer={<>
        <Button title={t("toPrinter")} icon="print-outline" onPress={() => router.navigate("/printers")} />
        {cameraButton}
      </>}>
        <View style={{ alignItems: "center", paddingVertical: 20 }}>
          <Ionicons name={cancelled ? "close-circle" : finished ? "checkmark-circle" : "print"} size={64}
            color={cancelled ? c.warn : finished ? c.ok : c.accent} />
          <Text style={{ color: c.text, fontSize: 22, fontWeight: "700", marginTop: 10 }}>
            {t(finished ? "finishedTitle" : cancelled ? "cancelledTitle" : "jobExternal")}</Text>
          <Text style={{ color: c.sub, fontSize: 15, marginTop: 6, textAlign: "center" }}>{t("jobExternalSub")}</Text>
          {timelapseInfo}
        </View>
        {actionError ? <Banner kind="error" text={actionError} /> : null}
        {pct != null ? (
          <Card style={{ padding: 16, marginBottom: 16 }}>
            <View style={{ flexDirection: "row", justifyContent: "space-between" }}>
              <Text style={{ color: c.text, fontSize: 16 }}>{t("jobProgress")}</Text>
              <Text style={{ color: c.sub, fontSize: 16 }}>{Math.round(pct)} %</Text>
            </View>
            <View style={{ height: 6, borderRadius: 3, backgroundColor: c.track, marginTop: 10, overflow: "hidden" }}>
              <View style={{ width: `${pct}%`, height: 6, backgroundColor: c.accent }} />
            </View>
          </Card>
        ) : null}
        <PauseList pauses={job.pauses} />
        <Section title={t("details")}>
          <Row label={t("printer")} value={printerNames[printerId ?? ""] ?? printerId ?? "–"} />
          <Divider />
          <Row label={t("file")} sub={name} />
        </Section>
        <Button kind="plain" title={t("deleteJob")} onPress={del} style={{ marginTop: 4 }} />
      </Screen>
    );
  }

  // ---------- review / sent ----------
  const p = r?.profiles ?? {};
  const changed = changedValues(t, r?.overrides ?? {});
  // plate options only from servers that know them (0.14.0 reports copies_requested)
  const arranged = r && "copies_requested" in r ? plateSummary(t, job.request.options, r.copies) : "";
  const fewer = r?.copies_requested && r.copies != null && r.copies < r.copies_requested
    ? t("copiesFit", { n: r.copies, m: r.copies_requested }) : null;
  const pname = printerNames[printerId ?? ""] ?? printerId ?? "";
  // the print is over (server 0.33.0 follows it): show the result, "print again" brings the review back
  const over = job.state === "finished" || job.state === "cancelled";
  const done = !again && (job.state === "started" || over || relayed === "started");
  const uploaded = job.state === "uploaded" || relayed === "uploaded";
  const kind = pstatus === "offline" ? "offline" : pstatus?.kind;
  const busy = !!kind && BUSY.includes(kind as PrinterKind);
  const canPrint = !busy && (kind !== "offline" || canWake) && !sending && job.state !== "sending"
    && job.state !== "needs_decision"
    && !laneWarnings.some(w => w.blocking);
  const laneLabel = (tool?: number) => {
    const l = printerLanes.find(x => x.tool === tool);
    if (!l) return "–";
    return [l.slot, l.loaded ? l.material : t("laneEmpty")].filter(Boolean).join(" · ");
  };

  // web app: the browser can't reach a printer on the home network - print it from the phone, through a bridge,
  // or take the G-code along
  const webLan = WEB_APP && cloud && !!printerObj && !printerObj.bridge;
  const downloadGcode = async () => {
    if (!api || !job) return;
    const { url } = await api.gcodeDownload(job.id, printerLanes.length ? laneFor : undefined);
    globalThis.open?.(url, "_blank");
  };

  const footer = done ? (
    <>
      {over ? <Button title={t("printAgain")} icon="refresh" onPress={() => { setRelayed(null); setAgain(true); }} />
        : <Button title={t("toPrinter")} icon="print-outline" onPress={() => router.navigate("/printers")} />}
      {cameraButton}
      <Button kind="secondary" title={t("newModel")} onPress={() => router.navigate("/")} />
    </>
  ) : webLan ? (
    <>
      <Button title={t("gcodeDownload")} icon="download-outline" onPress={downloadGcode} />
      <Button kind="secondary" title={t("bridgesTitle")} icon="git-network-outline" onPress={() => router.push("/bridges")} />
    </>
  ) : (
    <>
      <Button title={t(wakeNeeded ? "wakePrint" : "print")} icon={wakeNeeded ? "power" : "play"} onPress={() => send(true)}
        disabled={!canPrint}
        loading={sending === "print" || job.state === "sending"} />
      {!uploaded ? (
        <Button kind="secondary" title={t("uploadOnly")} icon="cloud-upload-outline" onPress={() => send(false)}
          disabled={!!sending || job.state === "sending"} loading={sending === "upload"} />
      ) : null}
    </>
  );

  return (
    <Screen footer={footer}>
      {done || uploaded ? (
        <View style={{ alignItems: "center", paddingVertical: 20 }}>
          <Ionicons name={job.state === "cancelled" ? "close-circle" : done ? "checkmark-circle" : "cloud-done"} size={64}
            color={job.state === "cancelled" ? c.warn : c.ok} />
          <Text style={{ color: c.text, fontSize: 22, fontWeight: "700", marginTop: 10 }}>
            {t(job.state === "finished" ? "finishedTitle" : job.state === "cancelled" ? "cancelledTitle" : done ? "startedTitle" : "uploadedTitle")}</Text>
          <Text style={{ color: c.sub, fontSize: 15, marginTop: 6, textAlign: "center" }}>
            {t(job.state === "finished" ? "finishedSub" : job.state === "cancelled" ? "cancelledSub" : done ? "startedSub" : "uploadedSub")}</Text>
          {timelapseInfo}
        </View>
      ) : (
        <Text style={{ color: c.text, fontSize: 28, fontWeight: "800", marginBottom: 4 }}>{t("reviewTitle")}</Text>
      )}
      <Text style={{ color: c.sub, fontSize: 15, marginBottom: 16 }} numberOfLines={2}>{name}</Text>
      {done ? <PauseList pauses={job.pauses} /> : null}

      {actionError ? <Banner kind="error" text={actionError} /> : null}
      {waking || (job.state === "sending" && wakeNeeded) ? <Banner kind="info" icon="power" text={wakeStep(job.log)} /> : null}
      {job.state === "needs_decision" ? (
        <Card style={{ padding: 16, marginBottom: 12 }}>
          <Text style={{ color: c.text, fontSize: 17, fontWeight: "600" }}>{t("decisionTitle")}</Text>
          <Text style={{ color: c.sub, fontSize: 14, marginTop: 6, marginBottom: 12 }}>
            {t("decisionSub", {
              reason: (job.decision?.problems ?? job.slot_problems ?? []).slice(0, 1).map(slotProblemText)[0] ?? "–",
              time: job.decision?.until ? new Date(job.decision.until * 1000).toLocaleTimeString(t.lang,
                { hour: "2-digit", minute: "2-digit" }) : "–" })}
          </Text>
          <Button title={t("decisionStart")} icon="play" onPress={() => decide(true)} loading={sending === "print"}
            disabled={!!sending} />
          <Button kind="secondary" title={t("decisionAbort")} onPress={() => decide(false)} disabled={!!sending}
            style={{ marginTop: 8 }} />
        </Card>
      ) : null}
      {relay ? <Banner kind="info" icon="wifi-outline" text={relay.step === "upload"
        ? t("relayUpload", { pct: Math.round(relay.part * 100) }) : t(relay.step === "download" ? "relayDownload" : "relayStart")} /> : null}

      <View style={{ flexDirection: "row", gap: 10, marginBottom: 22 }}>
        <Stat label={t("printTime")} value={printTime(r?.print_time)} />
        <Stat label={t("filament")} value={r?.filament_g != null ? `${r.filament_g.toFixed(1)} g` : "–"}
          sub={r?.filament_m != null ? `${r.filament_m} m` : undefined} />
        <Stat label={t("layers")} value={r?.layers != null ? String(r.layers) : "–"} />
      </View>

      <Button kind="secondary" title={t("showPreview")} icon="layers-outline" style={{ marginBottom: 22 }}
        onPress={() => router.push({ pathname: "/preview/[id]", params: { id: job.id } })} />

      {!done && usingKnownLanes ? (
        <Banner kind="info" icon="time-outline"
          text={t("knownSlotsHint", { ago: known?.seen_at ? ago(t, known.seen_at) : "–" })} />
      ) : null}
      {!done && printerLanes.length ? (
        <Section title={t("lanes")} footer={t("lanesHint")}>
          {colours.map((col, i) => {
            const lane = printerLanes.find(l => l.tool === laneFor[col.index]);
            return (
              <View key={col.index}>
                {i ? <Divider /> : null}
                <Row label={colours.length > 1 ? t("colorN", { n: col.index }) : t("lane")}
                  sub={shortName(col.preset)} value={laneLabel(laneFor[col.index])}
                  onPress={() => setLaneSheet(col.index)}
                  right={<View style={{ flexDirection: "row", marginLeft: 8, gap: 4 }}>
                    {col.color ? <View style={{ width: 14, height: 14, borderRadius: 7, backgroundColor: col.color,
                      borderWidth: 1, borderColor: c.line }} /> : null}
                    <View style={{ width: 22, height: 22, borderRadius: 11, backgroundColor: lane?.color || c.track,
                      borderWidth: 1, borderColor: c.line }} />
                  </View>} />
              </View>
            );
          })}
        </Section>
      ) : null}
      {fewer ? <Banner kind="warn" text={fewer} /> : null}
      {!done ? laneWarnings.map(w => <Banner key={w.text} kind={w.blocking ? "error" : "warn"} text={w.text} />) : null}
      {laneSheet != null ? (
        <PickerSheet visible title={colours.length > 1 ? t("colorN", { n: laneSheet }) : t("lane")}
          choices={printerLanes.map(l => ({ value: String(l.tool), label: laneLabel(l.tool ?? undefined),
            sub: [l.filament, l.in_toolhead ? t("laneInToolhead") : null, `T${l.tool}`].filter(Boolean).join(" · ") }))}
          value={laneFor[laneSheet] != null ? String(laneFor[laneSheet]) : null}
          onPick={v => setLaneChoice(p => ({ ...p, [laneSheet]: Number(v) }))}
          onClose={() => setLaneSheet(null)} searchLabel={t("search")} closeLabel="OK" />
      ) : null}

      {!done && smUrl && (spools || smError) ? (
        smError ? <Banner kind="warn" icon="disc-outline" text={smError} />
        : printerBooks && !afcSpools && colours.length > 1 ? <Banner kind="info" icon="disc-outline" text={t("spoolsMultiPrinter")} />
        : (
          <Section title={t("spools")} footer={t(afcSpools ? "spoolsHintAfc" : printerBooks ? "spoolsHintPrinter" : "spoolsHint")}>
            {hasNfc && !afcSpools ? (
              <>
                {scanning
                  ? <Row icon="close-circle-outline" label={t("nfcHold")} sub={t("nfcCancel")} onPress={() => { tap(); cancelScan(); }} />
                  : <Row icon="radio-outline" label={t("nfcPick")} onPress={pickByNfc} />}
                <Divider />
              </>
            ) : null}
            {colours.map((col, i) => {
              const sp = spoolById(spoolFor[col.index]);
              return (
                <View key={col.index}>
                  {i ? <Divider /> : null}
                  <Row label={colours.length > 1 ? t("colorN", { n: col.index }) : t("spool")}
                    sub={sp ? [sp.material, sp.remaining_g != null ? t("spoolLeft", { g: Math.round(sp.remaining_g) }) : null]
                      .filter(Boolean).join(" · ") : undefined}
                    value={sp ? spoolLabel(sp) : t("noSpool")}
                    onPress={afcSpools ? undefined : () => setSpoolSheet(col.index)}
                    right={<View style={{ width: 22, height: 22, borderRadius: 11, backgroundColor: sp?.color || c.track,
                      marginLeft: 8, borderWidth: 1, borderColor: c.line }} />} />
                </View>
              );
            })}
          </Section>
        )
      ) : null}
      {!done && nfcMsg ? <Banner kind={nfcMsg.kind} icon="radio-outline" text={nfcMsg.text} /> : null}
      {!done && nfcMsg?.tag && smUrl === CLOUD_SPOOLS ? (
        <Button kind="secondary" title={t("nfcAdd")} icon="add" style={{ marginBottom: 14 }}
          onPress={() => router.push({ pathname: "/spool/[id]", params: { id: "new", tag: JSON.stringify({ ...nfcMsg.tag, main: undefined, aux: undefined }) } })} />
      ) : null}
      {!done ? spoolWarnings.map(w => <Banner key={w} kind="warn" icon="disc-outline" text={w} />) : null}
      {linkUid && spools ? (
        <PickerSheet visible title={t("nfcWhichSpool")} value={null} searchLabel={t("search")} closeLabel="OK"
          choices={spools.map(s => ({ value: String(s.id), label: spoolLabel(s), group: s.material ?? undefined,
            sub: s.remaining_g != null ? t("spoolLeft", { g: Math.round(s.remaining_g) }) : undefined }))}
          onPick={async v => {
            const sp = spools.find(s => String(s.id) === v);
            const uid = linkUid;
            setLinkUid(null);
            if (!sp || !api || !uid) return;
            try {
              await api.linkSpoolTag(uid, sp.id);
              chooseForNfc(sp, sp.material);
              setNfcMsg({ kind: "ok", text: t("nfcLinkedNow", { spool: spoolLabel(sp) }) });
            } catch (e) {
              setNfcMsg({ kind: "warn", text: errorText(t, e) });
            }
          }}
          onClose={() => setLinkUid(null)} />
      ) : null}
      {spoolSheet != null && spools ? (
        <PickerSheet visible title={colours.length > 1 ? t("colorN", { n: spoolSheet }) : t("spool")}
          choices={[{ value: "none", label: t("noSpool"), sub: t("noSpoolSub") }, ...spools.map(s => ({
            value: String(s.id), label: spoolLabel(s), group: s.material ?? undefined,
            sub: [s.material, s.remaining_g != null ? t("spoolLeft", { g: Math.round(s.remaining_g) }) : null, s.location]
              .filter(Boolean).join(" · ") }))]}
          value={spoolFor[spoolSheet] != null ? String(spoolFor[spoolSheet]) : "none"}
          onPick={v => setSpoolChoice(p => ({ ...p, [spoolSheet]: v === "none" ? null : Number(v) }))}
          onClose={() => setSpoolSheet(null)} searchLabel={t("search")} closeLabel="OK" />
      ) : null}

      {r?.filaments && r.filaments.length > 1 ? (
        <Section title={t("colors")}>
          {r.filaments.map((f, i) => (
            <View key={f.index}>
              {i ? <Divider /> : null}
              <Row label={t("colorN", { n: f.index })} sub={shortName(f.preset)}
                value={f.grams != null ? `${f.grams.toFixed(1)} g` : "–"}
                right={<View style={{ width: 22, height: 22, borderRadius: 11, backgroundColor: f.color ?? c.track,
                  marginLeft: 10, borderWidth: 1, borderColor: c.line }} />} />
            </View>
          ))}
        </Section>
      ) : null}

      <Section title={t("details")}>
        <Row label={t("printer")} value={pname} />
        <Divider />
        <Row label={t("material")} value={shortName(p.filament)} />
        <Divider />
        <Row label={t("quality")} value={shortName(p.process)} />
        <Divider />
        <Row label={t("plate")} value={plateName(t, p.bed_type)} />
        <Divider />
        <Row label={t("changed")} sub={changed.length ? changed.join(" · ") : t("changedNone")} />
        {arranged ? <><Divider /><Row label={t("arrange")} sub={arranged} /></> : null}
      </Section>

      {!done ? (
        <>
          {busy ? <Banner kind="warn" text={t("printerBusy", { printer: pname })} /> : null}
          {webLan ? <Banner kind="info" icon="phone-portrait-outline" text={t("webLanJob", { printer: pname })} />
            : kind === "offline" ? (canWake ? <Banner kind="info" icon="power" text={t("wakeOfflineHint", { printer: pname })} />
              : <Banner kind="error" text={t("printerOffline", { printer: pname })} />) : null}
          {levelingOn != null ? (
            <Card style={{ padding: 16, flexDirection: "row", alignItems: "center", marginTop: 10 }}>
              <View style={{ flex: 1 }}>
                <Text style={{ color: c.text, fontSize: 16, lineHeight: 22 }}>{t("leveling")}</Text>
                <Text style={{ color: c.sub, fontSize: 13, marginTop: 2 }}>{t("levelingSub")}</Text>
              </View>
              <Switch value={levelingOn} onValueChange={changeLeveling} trackColor={{ true: c.accent, false: c.track }}
                accessibilityLabel={t("leveling")} />
            </Card>
          ) : null}
          {hasCam ? (
            <Card style={{ padding: 16, flexDirection: "row", alignItems: "center", marginTop: 10 }}>
              <View style={{ flex: 1 }}>
                <Text style={{ color: c.text, fontSize: 16, lineHeight: 22 }}>{t("timelapse")}</Text>
                <Text style={{ color: c.sub, fontSize: 13, marginTop: 2 }}>{t("timelapseSub")}</Text>
              </View>
              <Switch value={timelapse} onValueChange={v => { tap(); setTimelapse(v); }} trackColor={{ true: c.accent, false: c.track }}
                accessibilityLabel={t("timelapse")} />
            </Card>
          ) : null}
          <Button kind="plain" title={t("editSettings")} icon="options-outline" onPress={editSettings} style={{ marginTop: 12 }} />
        </>
      ) : null}
      <Button kind="plain" title={t("deleteJob")} onPress={del} style={{ marginTop: 4 }} />
    </Screen>
  );
}

