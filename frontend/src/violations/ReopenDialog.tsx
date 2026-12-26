import { useState } from "react"
import { Loader2, RotateCcw } from "lucide-react"
import { Button } from "@/components/ui/button"
import { InlineError } from "@/components/Feedback"
import Modal from "@/components/Modal"
import { formatDate, formatTime, violationLabel } from "@/lib/formatters"
import { statusLabel } from "@/violations/lifecycle"
import { MIN_REOPEN_REASON, closureCyclesText, reopenReady } from "@/violations/reopen"
import type { Violation, ViolationReopenPayload } from "@/types"

/**
 * Reopening a closed violation: a reason, in words.
 *
 * The product already tells the operator to do this - a second closure of the same row is
 * refused with "reopen it before closing it again" - so this is the door that sentence points
 * at. It is not a confirm button: the server refuses a reason shorter than three characters,
 * because a reopen says the closure was wrong or incomplete, and a row that went backwards for
 * no stated reason is worse than the closure it lifted.
 *
 * The dialog also shows the closure it is about to lift, so the person reopening can see what
 * they are sending back to the queue without going to look for it first.
 */
export default function ReopenDialog({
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
  onSubmit: (payload: ViolationReopenPayload) => void
}) {
  const [reason, setReason] = useState("")
  const trimmed = reason.trim()
  const ready = reopenReady(reason)

  function reset() {
    setReason("")
  }

  return (
    <Modal
      open={violation !== null}
      onClose={() => {
        reset()
        onDismiss()
      }}
      title={`إعادة فتح الحدث EVT-${String(violation?.id ?? "").padStart(5, "0")}`}
      description={
        violation
          ? `${violationLabel(violation.violation_type)} · ${formatDate(violation.timestamp)} ${formatTime(violation.timestamp)} · ${statusLabel(violation)}`
          : "إعادة الحدث إلى قائمة العمل مع تسجيل السبب"
      }
    >
      <form
        className="space-y-4"
        onSubmit={(event) => {
          event.preventDefault()
          if (!ready || pending) return
          onSubmit({ reason: trimmed })
        }}
      >
        {violation?.action_taken && (
          <div className="rounded-lg border border-border bg-muted/40 p-3">
            <p className="text-[11px] font-medium text-foreground">الإغلاق الذي سيُرفع</p>
            <p className="mt-1 text-[11px] leading-relaxed text-muted-foreground">
              {violation.action_taken}
            </p>
            {violation.closed_by_name || violation.closed_by ? (
              <p className="mt-1 text-[10px] text-muted-foreground">
                أغلقه {violation.closed_by_name ?? `#${violation.closed_by}`}
                {violation.resolved_at
                  ? ` · ${formatDate(violation.resolved_at)} ${formatTime(violation.resolved_at)}`
                  : ""}
              </p>
            ) : null}
            {violation.closure_evidence ? (
              <p className="mt-1 text-[10px] text-muted-foreground">
                ما تم التحقق منه: {violation.closure_evidence}
              </p>
            ) : null}
            {closureCyclesText(violation) ? (
              <p className="mt-1 text-[10px] text-muted-foreground">
                {closureCyclesText(violation)} قبل هذا.
              </p>
            ) : null}
          </div>
        )}
        <div>
          <label className="field-label" htmlFor="reopen-reason">
            لماذا يُعاد فتحه؟ (مطلوب)
          </label>
          <textarea
            id="reopen-reason"
            className="field min-h-24"
            value={reason}
            onChange={(event) => setReason(event.target.value)}
            placeholder="مثال: الإجراء المكتوب لا يطابق ما تحقق منه المشرف، والعامل ما زال بلا خوذة في الكاميرا الثانية"
            maxLength={500}
            required
            aria-describedby="reopen-reason-help"
          />
          <p id="reopen-reason-help" className="mt-1 text-[10px] text-muted-foreground">
            الإغلاق السابق يبقى في سجل الحدث، ولا يُحذف. السبب المكوَّن من أقل من{" "}
            {MIN_REOPEN_REASON} أحرف يرفضه الخادم.
          </p>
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
            {pending ? <Loader2 /> : <RotateCcw />}
            إعادة فتح الحدث
          </Button>
        </div>
      </form>
    </Modal>
  )
}
