// Printer camera (issue #3): live MJPEG through the PocketPrint3D server, or still images. Tapping the picture opens
// it over the whole screen with zoom and a landscape button (2026-12-02, lib/cameraPage.ts).
import Ionicons from "@expo/vector-icons/Ionicons";
import { Stack, useLocalSearchParams } from "expo-router";
import { StatusBar } from "expo-status-bar";
import { useCallback, useEffect, useMemo, useState } from "react";
import { BackHandler, Platform, Pressable, Text, View, useWindowDimensions } from "react-native";
import { Image } from "expo-image";
import { WebView } from "react-native-webview";

import { CameraImage } from "@/components/camera";
import { CameraViewer } from "@/components/CameraViewer";
import { cameraPage } from "@/lib/cameraPage";
import { Segmented } from "@/components/ui";
import type { CameraInfo } from "@/lib/api";
import { useApp } from "@/lib/app";
import { space } from "@/lib/theme";

type Mode = "live" | "still";

function LiveStream({ uri }: { uri: string }) {
  if (Platform.OS === "web") {
    // browsers show MJPEG in an <img> directly
    return <Image source={{ uri }} contentFit="contain" style={{ flex: 1 }} />;
  }
  const html = `<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1">
<style>html,body{margin:0;height:100%;background:#000}img{width:100%;height:100%;object-fit:contain}</style></head>
<body><img src="${uri.replace(/"/g, "&quot;")}"></body></html>`;
  return (
    <WebView source={{ html }} originWhitelist={["*"]} mixedContentMode="always" scrollEnabled={false}
      style={{ flex: 1, backgroundColor: "#000" }} containerStyle={{ backgroundColor: "#000" }}
      allowsInlineMediaPlayback javaScriptEnabled={false} />
  );
}

export default function CameraScreen() {
  const { id, name } = useLocalSearchParams<{ id: string; name?: string }>();
  const { api, t } = useApp();
  const { width } = useWindowDimensions();
  const [info, setInfo] = useState<CameraInfo | null>(null);
  const [modePref, setModePref] = useState<Mode | null>(null);
  const [streamUri, setStreamUri] = useState<string | null>(null);

  useEffect(() => {
    if (!api) return;
    let alive = true;
    api.cameraInfo(id).then(i => { if (alive) setInfo(i); }).catch(() => { if (alive) setInfo(null); });
    // the MJPEG view can't send headers, so its URL carries the token
    api.cameraSource(id, "stream", undefined, true).then(s => { if (alive) setStreamUri(s.uri); }).catch(() => {});
    return () => { alive = false; };
  }, [api, id]);

  // away from home (Tailscale) still images by default: live is ~300 KB/s
  const away = api?.route() === "remote";
  const mode: Mode = modePref ?? (info?.stream && !away ? "live" : "still");
  const h = Math.min(width, 900) * 9 / 16;

  // full screen: one page with zoom; stills at full resolution at home (worth it when zoomed in)
  const [full, setFull] = useState(false);
  const [stillUri, setStillUri] = useState<string | null>(null);
  useEffect(() => {
    if (!full || !api || mode === "live") return;
    let alive = true;
    api.cameraSource(id, "snapshot", away ? 1280 : undefined, true)
      .then(s => { if (alive) setStillUri(s.uri); }).catch(() => {});
    return () => { alive = false; };
  }, [full, api, id, mode, away]);
  const pageUrl = mode === "live" ? streamUri : stillUri;
  const html = useMemo(() => full && pageUrl ? cameraPage({
    url: pageUrl, live: mode === "live", intervalMs: away ? 3000 : 1000, title: name ?? t("camera"),
    texts: { offline: t("cameraOffline"), exit: t("cameraExitFullscreen"), rotate: t("cameraRotate"),
      hint: t("cameraZoomHint") },
  }) : null, [full, pageUrl, mode, away, name, t]);
  const close = useCallback(() => setFull(false), []);
  useEffect(() => {
    if (!full) return;
    const sub = BackHandler.addEventListener("hardwareBackPress", () => { setFull(false); return true; });
    return () => sub.remove();
  }, [full]);

  if (full) {
    return (
      <View style={{ flex: 1, backgroundColor: "#000" }}>
        <Stack.Screen options={{ headerShown: false }} />
        <StatusBar hidden />
        {html ? <CameraViewer html={html} onClose={close} /> : null}
      </View>
    );
  }

  return (
    <View style={{ flex: 1, backgroundColor: "#000" }}>
      <Stack.Screen options={{ headerShown: true, title: name ?? t("camera"), headerStyle: { backgroundColor: "#000" },
        headerTintColor: "#fff", headerTitleStyle: { color: "#fff" },
        headerRight: () => (
          <Pressable onPress={() => setFull(true)} accessibilityRole="button" accessibilityLabel={t("cameraFullscreen")}
            hitSlop={10}>
            <Ionicons name="expand-outline" size={22} color="#fff" />
          </Pressable>
        ) }} />
      {info?.stream ? (
        <View style={{ padding: space }}>
          <Segmented<Mode> values={["live", "still"]} value={mode} onChange={setModePref}
            labels={{ live: t("cameraLive"), still: t("cameraStill") }} />
        </View>
      ) : null}
      <View style={{ flex: 1, justifyContent: "center" }}>
        <View style={{ width: "100%", maxWidth: 900, height: h, alignSelf: "center" }}>
          {mode === "live" && streamUri ? <LiveStream uri={streamUri} />
            : <CameraImage printer={id} width={away ? 960 : 1280} intervalMs={away ? 3000 : 1000}
                contentFit="contain" style={{ flex: 1 }} />}
          {/* over the picture (the live WebView would take the tap): opens full screen */}
          <Pressable onPress={() => setFull(true)} accessibilityRole="button" accessibilityLabel={t("cameraFullscreen")}
            style={{ position: "absolute", top: 0, left: 0, right: 0, bottom: 0, alignItems: "flex-end",
              justifyContent: "flex-end", padding: 8 }}>
            <View style={{ backgroundColor: "rgba(0,0,0,0.5)", borderRadius: 16, padding: 6 }}>
              <Ionicons name="expand-outline" size={16} color="#fff" />
            </View>
          </Pressable>
        </View>
      </View>
      {info?.stream ? (
        <Text style={{ color: "#9A9AA2", fontSize: 12, textAlign: "center", padding: space }}>{t("cameraDataHint")}</Text>
      ) : null}
    </View>
  );
}
