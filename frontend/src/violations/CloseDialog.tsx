import { useState } from "react"
import { Loader2, ShieldCheck } from "lucide-react"
import { Button } from "@/components/ui/button"
import { InlineError } from "@/components/Feedback"
import Modal from "@/components/Modal"
import { formatDate, formatTime, violationLabel } from "@/lib/formatters"
import { severityLabel, statusLabel, overdueText, isOverdue } from "@/violations/lifecycle"
import type { Violation, ViolationClosePayload } from "@/types"

/**
 * Closing a violation: a named actor, an action in words, and whatever they checked.
 *
 * The dialog is deliberately not a confirm button. "Resolved" with no sentence is the state the
 * lifecycle exists to make impossible, so the action is a required field and the submit stays
 * disabled until it says something. The server refuses the same request, which is what makes
 * this a rule rather than a hint.
 */
export default function CloseDialog({
  violation,
  pending,
  error,
  onDismiss,
  onSubmit,
}: {
  violation: Violation | null
  pending: boolean
  error: unknown
  onDismiss: () => void
  onSubmit: (payload: ViolationClosePayload) => void
}) {
  const [action, setAction] = useState("")
  const [evidence, setEvidence] = useState("")
  const [reason, setReason] = useState("")
  const trimmed = action.trim()
  const ready = trimmed.length >= 3

  function reset() {
    setAction("")
    setEvidence("")
    setReason("")
  }

  return (
    <Modal
      open={violation !== null}
      onClose={() => {
        reset()
        onDismiss()
      }}
      title={`إغلاق الحدث EVT-${String(violation?.id ?? "").padStart(5, "0")}`}
      description={
        violation
          ? `${violationLabel(violation.violation_type)} · ${formatDate(violation.timestamp)} ${formatTime(violation.timestamp)} · ${statusLabel(violation)}${isOverdue(violation) ? ` · ${overdueText(violation)}` : ""}`
          : "توثيق الإجراء الذي أُغلق به الحدث"
      }
    >
      <form
        className="space-y-4"
        onSubmit={(event) => {
          event.preventDefault()
          if (!ready || pending) return
          onSubmit({
            action: trimmed,
            evidence: evidence.trim() || null,
            reason: reason.trim() || null,
          })
        }}
      >
        {violation?.severity && (
          <p className="text-[11px] text-muted-foreground">
            درجة الخطورة: {severityLabel(violation)}
            {violation.responsible_role_label
              ? ` · المسؤول الحالي: ${violation.responsible_role_label}`
              : ""}
          </p>
        )}
        <div>
          <label className="field-label" htmlFor="close-action">
            ما الذي تم عمله؟ (مطلوب)
          </label>
          <textarea
            id="close-action"
            className="field min-h-24"
            value={action}
            onChange={(event) => setAction(event.target.value)}
            placeholder="مثال: أُوقف العامل وأُحضرت خوذة بديلة، وتأكد المشرف من ارتدائها"
            maxLength={500}
            required
            aria-describedby="close-action-help"
          />
          <p id="close-action-help" className="mt-1 text-[10px] text-muted-foreground">
            الإغلاق بدون إجراء مكتوب مرفوض من الخادم، لأن السجل بلا إجراء لا يمكن تدقيقه.
          </p>
        </div>
        <div>
          <label className="field-label" htmlFor="close-evidence">
            ما الذي تحققت منه؟ (اختياري)
          </label>
          <input
            id="close-evidence"
            className="field"
            value={evidence}
            onChange={(event) => setEvidence(event.target.value)}
            placeholder="مثال: إعادة فحص الكاميرا بعد خمس دقائق"
            maxLength={1000}
          />
        </div>
        <div>
          <label className="field-label" htmlFor="close-reason">
            سبب الإغلاق أو تأخره (اختياري)
          </label>
          <input
            id="close-reason"
            className="field"
            value={reason}
            onChange={(event) => setReason(event.target.value)}
            maxLength={500}
          />
        </div>
        {error ? <InlineError error={error} /> : null}
        <div className="flex flex-wrap items-center justify-end gap-3">
          <Button
            type="button"
            variant="ghost"
            onClick={() => {
              reset()
              onDismiss()
            }}
          >
            إلغاء
          </Button>
          <Button type="submit" disabled={!ready || pending}>
            {pending ? <Loader2 /> : <ShieldCheck />}
            إغلاق الحدث
          </Button>
        </div>
      </form>
    </Modal>
  )
}
