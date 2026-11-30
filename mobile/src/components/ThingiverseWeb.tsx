// thingiverse.com inside the app. Thingiverse's API answers our server with Cloudflare's bot check (HTTP 403 since
// November 2026) and their support didn't help, so the website runs in the user's own WebView - a real browser that
// passes the check like any visitor. Downloads the user starts there are caught (Android's WebView can't save files)
// and handed to the app: first loaded natively with the WebView's cookies (WebData.downloadAsync), else fetched by
// the page itself (`grab`, also for blob: links) and passed over in base64 chunks.
import { Directory, File, Paths } from "expo-file-system";
import { forwardRef, useImperativeHandle, useRef } from "react";
import { Linking } from "react-native";
import { WebView } from "react-native-webview";

import { isThingiverseDownload, MAX_DOWNLOAD, THINGIVERSE_HOME } from "@/lib/webModel";

export { THINGIVERSE_HOME };

// URL changes by pushState (single-page site) + the browser's user agent for native downloads
const WATCH = `(function(){
  var last = "";
  function post(m){ window.ReactNativeWebView.postMessage(JSON.stringify(m)); }
  function tell(){ if (location.href !== last) { last = location.href; post({type: "url", url: last}); } }
  ["pushState", "replaceState"].forEach(function(k){ var o = history[k];
    history[k] = function(){ var r = o.apply(this, arguments); tell(); return r; }; });
  addEventListener("popstate", tell); tell();
  post({type: "ua", ua: navigator.userAgent});
  window.__pp3dGrab = function(id, url, max){
    fetch(url, {credentials: "include"}).then(function(r){
      if (!r.ok) throw new Error("HTTP " + r.status);
      var cd = r.headers.get("content-disposition") || "", ct = r.headers.get("content-type") || "";
      var m = cd.match(/filename\\*\\s*=\\s*UTF-8''([^;]+)/i) || cd.match(/filename\\s*=\\s*"?([^";]+)"?/i);
      var name = m ? decodeURIComponent(m[1].trim()) : "";
      if (!name && url.indexOf("blob:") !== 0) name = decodeURIComponent((r.url || url).split(/[?#]/)[0].split("/").pop() || "");
      if (!name) { var a = document.querySelector('a[href="' + url + '"]'); name = (a && a.getAttribute("download")) || ""; }
      return r.arrayBuffer().then(function(buf){
        if (buf.byteLength > max) throw new Error("too large");
        var b = new Uint8Array(buf), step = 3 * 196608;
        post({type: "dl", id: id, phase: "start", name: name, contentType: ct, size: b.length});
        for (var i = 0; i < b.length; i += step) {
          var part = b.subarray(i, i + step), s = "";
          for (var j = 0; j < part.length; j += 8192) s += String.fromCharCode.apply(null, part.subarray(j, j + 8192));
          post({type: "dl", id: id, phase: "chunk", data: btoa(s)});
        }
        post({type: "dl", id: id, phase: "end"});
      });
    }).catch(function(e){ post({type: "dl", id: id, phase: "error", message: String(e && e.message || e)}); });
  };
})(); true;`;

export type Grabbed = { uri: string; name: string; contentType: string; size: number };
export type ThingiverseWebHandle = {
  goBack(): void; goForward(): void; reload(): void; open(url: string): void;
  /** Let the page itself fetch the file (its cookies, its browser) and write it to the phone's cache. */
  grab(url: string): Promise<Grabbed>;
  userAgent(): string | null;
};
export type NavState = { url: string; canGoBack: boolean; canGoForward: boolean };

type Pending = { resolve: (g: Grabbed) => void; reject: (e: Error) => void; file?: File; meta?: Omit<Grabbed, "uri"> };

export const ThingiverseWeb = forwardRef<ThingiverseWebHandle, {
  start?: string; onNav: (s: Partial<NavState>) => void; onDownload: (url: string) => void;
}>(function ThingiverseWeb({ start, onNav, onDownload }, ref) {
  const web = useRef<WebView>(null);
  const ua = useRef<string | null>(null);
  const pending = useRef(new Map<string, Pending>());

  useImperativeHandle(ref, () => ({
    goBack: () => web.current?.goBack(), goForward: () => web.current?.goForward(), reload: () => web.current?.reload(),
    open: url => web.current?.injectJavaScript(`location.href = ${JSON.stringify(url)}; true;`),
    userAgent: () => ua.current,
    grab: url => new Promise<Grabbed>((resolve, reject) => {
      const id = Math.random().toString(36).slice(2);
      pending.current.set(id, { resolve, reject });
      setTimeout(() => {
        const p = pending.current.get(id);
        if (p) { pending.current.delete(id); p.reject(new Error("timeout")); }
      }, 5 * 60 * 1000);
      web.current?.injectJavaScript(
        `window.__pp3dGrab && window.__pp3dGrab(${JSON.stringify(id)}, ${JSON.stringify(url)}, ${MAX_DOWNLOAD}); true;`);
    }),
  }), []);

  const onDl = (m: { id: string; phase: string; name?: string; contentType?: string; size?: number; data?: string; message?: string }) => {
    const p = pending.current.get(m.id);
    if (!p) return;
    try {
      if (m.phase === "start") {
        const dir = new Directory(Paths.cache, "web-download", String(Date.now()));
        dir.create({ intermediates: true });
        p.file = new File(dir, "download.part");
        p.file.create();
        p.meta = { name: m.name ?? "", contentType: m.contentType ?? "", size: m.size ?? 0 };
      } else if (m.phase === "chunk" && p.file && m.data) {
        p.file.write(m.data, { encoding: "base64", append: true });
      } else if (m.phase === "end" && p.file && p.meta) {
        pending.current.delete(m.id);
        p.resolve({ uri: p.file.uri, ...p.meta });
      } else if (m.phase === "error") {
        pending.current.delete(m.id);
        p.reject(new Error(m.message || "download failed"));
      }
    } catch (e) {
      pending.current.delete(m.id);
      p.reject(e instanceof Error ? e : new Error(String(e)));
    }
  };

  return (
    <WebView ref={web} source={{ uri: start || THINGIVERSE_HOME }} style={{ flex: 1 }}
      // a login and Cloudflare's clearance cookie must survive app restarts
      incognito={false} sharedCookiesEnabled thirdPartyCookiesEnabled domStorageEnabled cacheEnabled
      allowsBackForwardNavigationGestures pullToRefreshEnabled
      injectedJavaScript={WATCH}
      onNavigationStateChange={e => onNav({ url: e.url, canGoBack: e.canGoBack, canGoForward: e.canGoForward })}
      onMessage={e => {
        try {
          const m = JSON.parse(e.nativeEvent.data);
          if (m?.type === "url" && typeof m.url === "string") onNav({ url: m.url });
          else if (m?.type === "ua" && typeof m.ua === "string") ua.current = m.ua;
          else if (m?.type === "dl" && typeof m.id === "string") onDl(m);
        } catch { /* not ours */ }
      }}
      onShouldStartLoadWithRequest={req => {
        if (/^(mailto|tel):/i.test(req.url)) {
          Linking.openURL(req.url).catch(() => {});
          return false;
        }
        if (isThingiverseDownload(req.url)) {
          onDownload(req.url);
          return false;
        }
        return true;
      }}
      onFileDownload={e => onDownload(e.nativeEvent.downloadUrl)}
      onOpenWindow={e => {
        const u = e.nativeEvent.targetUrl;
        if (isThingiverseDownload(u)) onDownload(u);
        else web.current?.injectJavaScript(`location.href = ${JSON.stringify(u)}; true;`);
      }} />
  );
});
