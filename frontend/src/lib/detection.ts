import type { DetectionState } from "@/types"

/**
 * What the console knows about this deployment's detector, in the states a control must tell
 * apart.
 *
 * Two of these are about the deployment and two are about the read itself, and the difference
 * matters: "off" is a fact about the server that a customer can be told plainly, while
 * "checking" and "unknown" mean the console has no answer yet. A control that guesses either
 * way is the defect this exists to remove - offered work that answers 503 after the click.
 */
export type DetectionGate =
  | { state: "on" }
  | { state: "off"; reason: string | null }
  | { state: "checking" }
  | { state: "unknown" }

export function detectionGate(
  report: { detection?: DetectionState } | undefined,
  pending: boolean,
  failed: boolean,
): DetectionGate {
  if (report?.detection) {
    return report.detection.enabled
      ? { state: "on" }
      : { state: "off", reason: report.detection.reason ?? null }
  }
  if (pending) return { state: "checking" }
  if (failed) return { state: "unknown" }
  // A report that arrived without the field is an older API, not a deployment without a
  // detector: the console keeps the controls on rather than switching a working feature off.
  return { state: "on" }
}

/** Whether a control that starts detection work may be offered at all. */
export function gateAllows(gate: DetectionGate): boolean {
  return gate.state === "on"
}

/**
 * The sentence that sits beside a control which is off, in Arabic, saying what is missing and
 * what happens when it arrives.
 *
 * The server's own reason is English and names its internals; the operator reads the console's
 * words, and the reason is carried in the text only when the server sent one in the same
 * sentence the rest of the product uses.
 */
export function detectionSentence(gate: DetectionGate, action: "analyse" | "start"): string {
  if (gate.state === "off")
    return action === "analyse"
      ? "تحليل الصور والفيديو يحتاج محرك الرصد، وهو غير مُفعَّل على هذا الخادم. لن يُرفع ملف ولن يُحلَّل شيء الآن، وعند تثبيت المحرك يعود هذا الزر للعمل على الفور بنفس القواعد والوزن المعتمد."
      : "تشغيل المصدر يحتاج محرك الرصد، وهو غير مُفعَّل على هذا الخادم. لن يبدأ أي بث الآن، وعند تثبيت المحرك يعود التشغيل للعمل على الفور بنفس إعدادات المصادر."
  if (gate.state === "checking")
    return "جارٍ التحقق من محرك الرصد على هذا الخادم قبل عرض هذا الإجراء…"
  return "تعذّر التحقق من محرك الرصد على هذا الخادم، فلا يُعرض إجراء قد يفشل بعد تنفيذه. أعد المحاولة."
}

/** The one-word state a control carries in its own label, so the reason is not the only signal. */
export function detectionLabel(gate: DetectionGate): string | null {
  if (gate.state === "off") return "الرصد غير مُفعَّل"
  if (gate.state === "checking") return "جارٍ التحقق"
  if (gate.state === "unknown") return "حالة الرصد غير معروفة"
  return null
}
