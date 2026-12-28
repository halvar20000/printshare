// Why a print is paused (server 0.55.0, Klipper/COSMOS): box above "Resume" on the printer card, and the list of a
// print's pauses on the job screen.
import Ionicons from "@expo/vector-icons/Ionicons";
import { Text, View } from "react-native";

import { Card } from "@/components/ui";
import type { Job, PauseReason } from "@/lib/api";
import { useApp } from "@/lib/app";
import { useColors } from "@/lib/theme";

type T = ReturnType<typeof useApp>["t"];

const TITLES = { tangle: "pauseTangle", cover: "pauseCover", runout: "pauseRunout", error: "pauseError" } as const;
const HINTS = { tangle: "pauseTangleHint", cover: "pauseCoverHint", runout: "pauseRunoutHint" } as const;

export const pauseTitle = (t: T, code: string | null | undefined) =>
  t(TITLES[code as keyof typeof TITLES] ?? "pauseUnknown");

/** "Slot 2 · PLA", null without a slot. */
export function pauseSlot(r: { lane?: string | null; material?: string | null }): string | null {
  if (!r.lane) return null;
  const n = r.lane.match(/(\d+)$/);
  return [n ? `Slot ${n[1]}` : r.lane, r.material].filter(Boolean).join(" · ");
}

export function PauseInfo({ reason }: { reason: PauseReason }) {
  const { t } = useApp();
  const c = useColors();
  const hint = HINTS[reason.code as keyof typeof HINTS];
  const slot = pauseSlot(reason);
  return (
    <View style={{ marginTop: 14, borderRadius: 12, borderWidth: 2, borderColor: c.warn, padding: 12 }}>
      <View style={{ flexDirection: "row", alignItems: "center" }}>
        <Ionicons name="warning" size={20} color={c.warn} style={{ marginRight: 8 }} />
        <Text style={{ color: c.text, fontSize: 16, fontWeight: "700", flex: 1 }}>{pauseTitle(t, reason.code)}</Text>
        {slot ? <Text style={{ color: c.sub, fontSize: 14 }}>{slot}</Text> : null}
      </View>
      {hint || reason.text ? (
        <Text style={{ color: c.text, fontSize: 14, marginTop: 6 }}>{hint ? t(hint) : reason.text}</Text>
      ) : null}
    </View>
  );
}

export function PauseList({ pauses }: { pauses: Job["pauses"] }) {
  const { t } = useApp();
  const c = useColors();
  if (!pauses?.length) return null;
  return (
    <Card style={{ padding: 16, marginBottom: 16 }}>
      <Text style={{ color: c.text, fontSize: 16, fontWeight: "600", marginBottom: 6 }}>{t("pausesTitle")}</Text>
      {[...pauses].reverse().map(p => (
        <View key={p.at} style={{ paddingVertical: 6 }}>
          <Text style={{ color: c.text, fontSize: 15 }}>{pauseTitle(t, p.code)}</Text>
          <Text style={{ color: c.sub, fontSize: 13, marginTop: 2 }}>
            {[new Date(p.at * 1000).toLocaleTimeString(t.lang, { hour: "2-digit", minute: "2-digit" }),
              p.layer != null ? `${t("layer")} ${p.layer}` : null, pauseSlot(p)].filter(Boolean).join(" · ")}</Text>
          {p.code === "error" && p.text ? <Text style={{ color: c.sub, fontSize: 13 }}>{p.text}</Text> : null}
        </View>
      ))}
    </Card>
  );
}
