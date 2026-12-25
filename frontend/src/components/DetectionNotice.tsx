import { Button } from "@/components/ui/button"
import { detectionLabel, detectionSentence, type DetectionGate } from "@/lib/detection"

/**
 * Why a detection control is off, in the operator's words, beside the control itself.
 *
 * A control that is disabled for a stated reason reads as a working product with a limitation;
 * one that fails after a click reads as a broken product. That is the whole difference this
 * component makes, so it is never hidden and never a tooltip: it stands where the work would
 * have started.
 */
export default function DetectionNotice({
  gate,
  action,
  onRetry,
}: {
  gate: DetectionGate
  action: "analyse" | "start"
  onRetry?: () => void
}) {
  // "checking" is a moment, not a state of the deployment: the controls are already off and the
  // button says why, so a notice that appears and vanishes on every load would only add noise.
  if (gate.state === "on" || gate.state === "checking") return null
  const off = gate.state === "off"
  return (
    <div role="status" className={off ? "notice" : "notice notice-error"}>
      <p className="text-xs font-medium text-foreground">{detectionLabel(gate)}</p>
      <p className="mt-1 text-[11px] leading-relaxed">{detectionSentence(gate, action)}</p>
      {!off && onRetry && (
        <Button variant="outline" size="sm" className="mt-3" onClick={onRetry}>
          إعادة المحاولة
        </Button>
      )}
    </div>
  )
}
