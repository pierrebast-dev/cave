import { Badge } from "@/components/ui/badge";
import { CONFIDENCE_COLORS, CONFIDENCE_LABELS } from "@/lib/graphTheme";
import type { Confidence } from "@/types/entity";

/** Confidence as text + colour dot (never colour alone). */
export function ConfidenceBadge({ confidence }: { confidence: Confidence }) {
  const color = CONFIDENCE_COLORS[confidence];
  return (
    <Badge
      variant="outline"
      className="gap-1.5 border-current/30 px-1.5 py-0 text-[11px] font-medium"
      style={{ color }}
      title={`Confidence: ${CONFIDENCE_LABELS[confidence]}`}
    >
      <span
        className="size-1.5 rounded-full"
        style={confidence === "speculative" ? { border: `1px dashed ${color}` } : { backgroundColor: color }}
        aria-hidden
      />
      {CONFIDENCE_LABELS[confidence]}
    </Badge>
  );
}
