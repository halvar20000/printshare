// Web build: thingiverse.com refuses to be shown in an iframe - open it in a new tab, the downloaded file can then be
// dropped on the home screen.
import { forwardRef, useImperativeHandle } from "react";
import { Linking, Text, View } from "react-native";

import { THINGIVERSE_HOME } from "@/lib/webModel";

export { THINGIVERSE_HOME };
export type Grabbed = { uri: string; name: string; contentType: string; size: number };
export type ThingiverseWebHandle = {
  goBack(): void; goForward(): void; reload(): void; open(url: string): void;
  grab(url: string): Promise<Grabbed>; userAgent(): string | null;
};
export type NavState = { url: string; canGoBack: boolean; canGoForward: boolean };

export const ThingiverseWeb = forwardRef<ThingiverseWebHandle, {
  start?: string; onNav: (s: Partial<NavState>) => void; onDownload: (url: string) => void;
}>(function ThingiverseWeb({ start }, ref) {
  useImperativeHandle(ref, () => ({
    goBack() {}, goForward() {}, reload() {}, open() {}, userAgent: () => null,
    grab: () => Promise.reject(new Error("not available in the web build")),
  }), []);
  return (
    <View style={{ flex: 1, alignItems: "center", justifyContent: "center", padding: 24 }}>
      <Text style={{ color: "#888", textAlign: "center" }} onPress={() => Linking.openURL(start || THINGIVERSE_HOME)}>
        thingiverse.com (only in the Android app)
      </Text>
    </View>
  );
});
