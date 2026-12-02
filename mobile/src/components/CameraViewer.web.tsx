// Web app: the full-screen camera page in an iframe; it says {type: "close"} through postMessage.
import { useEffect, useRef } from "react";

export function CameraViewer({ html, onClose }: { html: string; onClose: () => void }) {
  const ref = useRef<HTMLIFrameElement>(null);
  useEffect(() => {
    const listen = (e: MessageEvent) => {
      if (e.source !== ref.current?.contentWindow) return;
      try {
        if ((JSON.parse(e.data) as { type?: string }).type === "close") onClose();
      } catch { /* not ours */ }
    };
    window.addEventListener("message", listen);
    return () => window.removeEventListener("message", listen);
  }, [onClose]);
  return <iframe ref={ref} srcDoc={html} title="camera"
    style={{ flex: 1, border: 0, width: "100%", height: "100%", background: "#000" }} />;
}
