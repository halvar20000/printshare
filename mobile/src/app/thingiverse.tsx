// thingiverse.com in the app. Thingiverse's API blocks our servers with Cloudflare's bot check (HTTP 403 since
// November 2026), so the user's own WebView loads the website and the file; the app takes the download over and goes
// to the prepare screen with it (uploaded to the server like a file from the phone). A zip ("Download all files") is
// unpacked on the phone; several model files → the user picks one.
import Ionicons from "@expo/vector-icons/Ionicons";
import { Directory, File } from "expo-file-system";
import { Stack, useLocalSearchParams, useRouter } from "expo-router";
import { useCallback, useEffect, useRef, useState } from "react";
import { ActivityIndicator, Alert, Linking, Platform, Pressable, Text, View } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";

import WebData from "../../modules/web-data/src/WebDataModule";
import { ThingiverseWeb, type NavState, type ThingiverseWebHandle } from "@/components/ThingiverseWeb";
import { Button, PickerSheet, tap } from "@/components/ui";
import { useApp } from "@/lib/app";
import {
  isArchive, isSliceable, MAX_DOWNLOAD, modelsInZip, sniffExtension, thingiverseThingId, thingiverseZipUrl,
  type ModelEntry,
} from "@/lib/webModel";
import { getItem, setItem } from "@/lib/storage";
import { space, useColors } from "@/lib/theme";

const HINT_KEY = "ps_thingiverse_hint_seen";
type Local = { uri: string; name: string; contentType: string };

function NavButton({ icon, label, enabled, onPress }: {
  icon: "chevron-back" | "chevron-forward"; label: string; enabled: boolean; onPress: () => void;
}) {
  const c = useColors();
  return (
    <Pressable onPress={() => { tap(); onPress(); }} disabled={!enabled} accessibilityRole="button" accessibilityLabel={label}
      hitSlop={8} style={{ padding: 8, opacity: enabled ? 1 : 0.3 }}>
      <Ionicons name={icon} size={26} color={c.accent} />
    </Pressable>
  );
}

export default function ThingiverseScreen() {
  const { t } = useApp();
  const c = useColors();
  const router = useRouter();
  const params = useLocalSearchParams<{ url?: string }>();
  const start = typeof params.url === "string" && /^https:\/\/(www\.)?thingiverse\.com\//.test(params.url) ? params.url : undefined;
  const web = useRef<ThingiverseWebHandle>(null);
  const [nav, setNav] = useState<NavState>({ url: "", canGoBack: false, canGoForward: false });
  const [hint, setHint] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [choices, setChoices] = useState<{ dir: Directory; models: ModelEntry[] } | null>(null);
  const [key, setKey] = useState(0);
  const thingId = thingiverseThingId(nav.url);
  const working = useRef(false);

  useEffect(() => { getItem(HINT_KEY).then(v => setHint(v !== "1")); }, []);
  const closeHint = () => { setHint(false); setItem(HINT_KEY, "1"); };

  const prepare = useCallback((uri: string, name: string) =>
    router.push({ pathname: "/prepare", params: { fileUri: uri, fileName: name } }), [router]);

  /** 1. native download with the WebView's cookies, 2. the page fetches it itself. HTML = a challenge/login page. */
  const load = async (url: string): Promise<Local> => {
    let problem = "";
    if (!url.startsWith("blob:") && Platform.OS === "android") {
      try {
        const d = await WebData.downloadAsync(url, web.current?.userAgent() ?? null, nav.url || null, MAX_DOWNLOAD);
        if (d.uri && !/text\/html/i.test(d.contentType)) return { uri: d.uri, name: d.name ?? "", contentType: d.contentType };
        problem = d.uri ? "HTML" : `HTTP ${d.status}`;
      } catch (e) { problem = e instanceof Error ? e.message : String(e); }
    }
    try {
      const g = await web.current!.grab(url);
      if (/text\/html/i.test(g.contentType)) throw new Error("HTML");
      return g;
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      throw new Error(problem ? `${problem} / ${msg}` : msg);
    }
  };

  /** The downloaded file → one model file (renamed to its real name) or a choice from a zip. */
  const take = async (got: Local) => {
    const file = new File(got.uri);
    const head = file.bytesSync().subarray(0, 4096);
    let name = got.name;
    if (!isArchive(name, head) && !isSliceable(name)) {
      const ext = sniffExtension(file.bytesSync());
      if (!ext) throw new Error(t("thingiverseNoModels"));
      name = `${(name || "model").replace(/\.[^.]*$/, "") || "model"}${ext}`;
    }
    if (!isArchive(name, head)) {
      const target = new File(file.parentDirectory, name);
      if (target.uri !== file.uri) { if (target.exists) target.delete(); await file.move(target); }
      prepare(target.uri, name);
      return;
    }
    setBusy(t("thingiverseUnpacking"));
    await new Promise(r => setTimeout(r, 50));     // let the hint render before the (synchronous) unzip
    const models = modelsInZip(file.bytesSync());
    const dir = file.parentDirectory;
    try { file.delete(); } catch { /* cache */ }
    if (!models.length) throw new Error(t("thingiverseNoModels"));
    if (models.length === 1) { prepare(write(dir, models[0]), models[0].name); return; }
    setChoices({ dir, models });
  };

  const write = (dir: Directory, m: ModelEntry) => {
    const sub = new Directory(dir, String(Date.now()));
    sub.create({ intermediates: true });
    const f = new File(sub, m.name.replace(/[^\w.\- ]+/g, "_") || "model.stl");
    f.write(m.data);
    return f.uri;
  };

  const onDownload = async (url: string) => {
    if (working.current) return;
    working.current = true;
    setBusy(t("thingiverseDownloading"));
    try {
      await take(await load(url));
    } catch (e) {
      const error = e instanceof Error ? e.message : String(e);
      const page = nav.url || "https://www.thingiverse.com/";
      Alert.alert(t("thingiverseFailed"), t("thingiverseFailedSub", { error }), [
        { text: t("cancelBtn"), style: "cancel" },
        { text: t("thingiverseOpenBrowser"), onPress: () => Linking.openURL(page).catch(() => {}) },
      ]);
    } finally {
      working.current = false;
      setBusy(null);
    }
  };

  const logout = async () => {
    try { await WebData.clearAsync(); } catch { /* web build */ }
    setNav({ url: "", canGoBack: false, canGoForward: false });
    setKey(k => k + 1);
  };
  const reload = useCallback(() => web.current?.reload(), []);
  const menu = () => {
    tap();
    if (Platform.OS === "web") return;
    Alert.alert("Thingiverse", undefined, [
      { text: t("webReload"), onPress: reload },
      { text: t("thingiverseOpenBrowser"), onPress: () => Linking.openURL(nav.url || "https://www.thingiverse.com/").catch(() => {}) },
      { text: t("thingiverseLogout"), style: "destructive", onPress: () =>
        Alert.alert(t("thingiverseLogout"), t("thingiverseLogoutConfirm"), [
          { text: t("cancelBtn"), style: "cancel" },
          { text: t("thingiverseLogout"), style: "destructive", onPress: logout },
        ]) },
      { text: t("cancelBtn"), style: "cancel" },
    ]);
  };

  return (
    <SafeAreaView edges={["bottom"]} style={{ flex: 1, backgroundColor: c.bg }}>
      <Stack.Screen options={{ title: "Thingiverse", headerRight: () => (
        <Pressable onPress={menu} accessibilityRole="button" accessibilityLabel={t("printablesMenu")} hitSlop={10}>
          <Ionicons name="ellipsis-horizontal-circle" size={26} color={c.accent} />
        </Pressable>
      ) }} />
      {hint ? (
        <Pressable onPress={closeHint} accessibilityRole="button" accessibilityLabel={t("thingiverseWebHint")}
          style={{ flexDirection: "row", alignItems: "flex-start", backgroundColor: c.card, padding: 12,
            borderBottomWidth: 1, borderColor: c.line }}>
          <Ionicons name="information-circle-outline" size={20} color={c.accent} style={{ marginRight: 8, marginTop: 1 }} />
          <Text style={{ color: c.text, fontSize: 14, lineHeight: 19, flex: 1 }}>{t("thingiverseWebHint")}</Text>
          <Ionicons name="close" size={20} color={c.sub} style={{ marginLeft: 8 }} />
        </Pressable>
      ) : null}
      <ThingiverseWeb key={key} ref={web} start={start} onNav={s => setNav(n => ({ ...n, ...s }))} onDownload={onDownload} />
      {busy ? (
        <View style={{ flexDirection: "row", alignItems: "center", backgroundColor: c.card, padding: 12,
          borderTopWidth: 1, borderColor: c.line }}>
          <ActivityIndicator color={c.accent} style={{ marginRight: 10 }} />
          <Text style={{ color: c.text, fontSize: 14 }}>{busy}</Text>
        </View>
      ) : null}
      <View style={{ flexDirection: "row", alignItems: "center", paddingHorizontal: space / 2, paddingVertical: 8,
        borderTopWidth: 1, borderColor: c.line, backgroundColor: c.card, gap: 4 }}>
        <NavButton icon="chevron-back" label={t("webBack")} enabled={nav.canGoBack} onPress={() => web.current?.goBack()} />
        <NavButton icon="chevron-forward" label={t("webForward")} enabled={nav.canGoForward} onPress={() => web.current?.goForward()} />
        <Button title={t("printablesPrintThis")} icon="print-outline" disabled={!!busy}
          onPress={() => thingId ? onDownload(thingiverseZipUrl(thingId)) : Alert.alert("Thingiverse", t("thingiverseNoThing"))}
          style={{ flex: 1, marginLeft: 6, opacity: thingId ? 1 : 0.6 }} />
      </View>
      <PickerSheet visible={!!choices} title={t("thingiverseChoose")} value={null}
        choices={(choices?.models ?? []).map((m, i) => ({
          value: String(i), label: m.name, sub: `${m.path.includes("/") ? m.path.slice(0, m.path.lastIndexOf("/")) + " · " : ""}${(m.data.length / 1048576).toFixed(1)} MB`,
        }))}
        onPick={v => {
          const m = choices?.models[Number(v)];
          const dir = choices?.dir;
          setChoices(null);
          if (m && dir) prepare(write(dir, m), m.name);
        }}
        onClose={() => setChoices(null)} searchLabel={t("searchPlaceholder")} closeLabel={t("cancelBtn")} />
    </SafeAreaView>
  );
}
