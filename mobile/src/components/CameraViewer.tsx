// Full-screen camera (lib/cameraPage.ts) in a WebView: zoom, double tap, drag and the landscape button live in the page.
import { WebView } from "react-native-webview";

export function CameraViewer({ html, onClose }: { html: string; onClose: () => void }) {
  return (
    <WebView source={{ html }} originWhitelist={["*"]} mixedContentMode="always" javaScriptEnabled
      scrollEnabled={false} bounces={false} setBuiltInZoomControls={false} allowsInlineMediaPlayback
      style={{ flex: 1, backgroundColor: "#000" }} containerStyle={{ backgroundColor: "#000" }}
      onMessage={e => {
        try {
          if ((JSON.parse(e.nativeEvent.data) as { type?: string }).type === "close") onClose();
        } catch { /* not ours */ }
      }} />
  );
}
