import { CheckCheck, Eye, FileClock, Image, Loader2, RotateCcw } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Empty } from "@/components/Feedback"
import { formatDate, formatTime, violationLabel } from "@/lib/formatters"
import {
  isOverdue,
  ownerLabel,
  overdueText,
  statusLabel,
  statusOf,
  escalationText,
  statusTone,
  zoneText,
} from "@/violations/lifecycle"
import type { Camera, Violation } from "@/types"
import { reopenReasonText, reopenTrailText } from "@/violations/reopen"

export default function EventTable({
  items,
  cameras,
  canOperate,
  pendingId,
  onAcknowledge,
  onClose,
  onReopen,
  onEvidence,
}: {
  items: Violation[]
  cameras: Camera[]
  canOperate: boolean
  pendingId?: number
  onAcknowledge: (id: number) => void
  onClose: (item: Violation) => void
  onReopen: (item: Violation) => void
  onEvidence: (item: Violation) => void
}) {
  if (!items.length)
    return (
      <Empty
        icon={<FileClock />}
        title="لا توجد أحداث في هذه الفترة"
        description="ستظهر المخالفات الصناعية هنا بعد رصد دليل مستمر من الكاميرات. لا تعني القائمة الفارغة قياس نسبة الالتزام."
      />
    )
  return (
    <div className="overflow-x-auto">
      <table className="event-table">
        <thead>
          <tr>
            <th scope="col">الحدث</th>
            <th scope="col">المصدر</th>
            <th scope="col">التوقيت</th>
            <th scope="col">الثقة</th>
            <th scope="col">الحالة</th>
            <th scope="col">المسؤول</th>
            <th scope="col">الإجراء</th>
          </tr>
        </thead>
        <tbody>
          {items.map((item) => (
            <tr key={item.id}>
              <td>
                <div className="flex items-center gap-3">
                  <span
                    className={`h-7 w-0.5 rounded-full ${item.is_resolved ? "bg-success" : "bg-destructive"}`}
                  />
                  <div className="font-medium text-foreground">
                    {violationLabel(item.violation_type)}
                    <span className="latin mt-1 block text-[9px] tracking-wide text-muted-foreground">
                      EVT-{String(item.id).padStart(5, "0")}
                    </span>
                  </div>
                </div>
              </td>
              <td>
                {cameras.find((camera) => camera.id === item.camera_id)?.name ??
                  `كاميرا ${item.camera_id}`}
                {zoneText(item) && (
                  <span className="mt-1 block text-[10px] text-muted-foreground">
                    المنطقة: {zoneText(item)}
                  </span>
                )}
              </td>
              <td>
                <div>{formatTime(item.timestamp)}</div>
                <div className="mt-1 text-[10px] text-muted-foreground">
                  {formatDate(item.timestamp)}
                </div>
              </td>
              <td className="latin text-muted-foreground">{Math.round(item.confidence * 100)}%</td>
              <td>
                <span className={`badge ${statusTone(item)}`}>
                  <span className="status-dot" />
                  {statusLabel(item)}
                </span>
                {isOverdue(item) && (
                  <span className="mt-1 block text-[10px] font-medium text-destructive">
                    {overdueText(item)}
                  </span>
                )}
                {reopenTrailText(item) && (
                  <span className="mt-1 block text-[10px] text-muted-foreground">
                    {reopenTrailText(item)}
                  </span>
                )}
                {reopenReasonText(item) && (
                  <span className="mt-0.5 block text-[10px] text-muted-foreground">
                    {reopenReasonText(item)}
                  </span>
                )}
              </td>
              <td className="text-[11px]">
                {ownerLabel(item)}
                {escalationText(item) && (
                  <span className="mt-1 block text-[10px] text-destructive">
                    {escalationText(item)}
                  </span>
                )}
                {item.due_at && statusOf(item) !== "closed" && (
                  <span className="mt-1 block text-[10px] text-muted-foreground">
                    الموعد {formatTime(item.due_at)}
                  </span>
                )}
              </td>
              <td>
                <div className="flex gap-1">
                  <Button
                    variant="ghost"
                    size="icon"
                    disabled={!item.frame_url}
                    onClick={() => onEvidence(item)}
                    aria-label={`عرض دليل الحدث ${item.id}`}
                  >
                    <Image />
                  </Button>
                  {canOperate && statusOf(item) === "open" && (
                    <Button
                      variant="ghost"
                      size="sm"
                      disabled={pendingId !== undefined}
                      onClick={() => onAcknowledge(item.id)}
                      aria-label={`استلام الحدث ${item.id}`}
                    >
                      {pendingId === item.id ? <Loader2 /> : <Eye />}
                      استلام
                    </Button>
                  )}
                  {/* A closed row cannot be closed again: the server refuses a second closure
                      with 409 and tells the operator to reopen first. So the control a closed
                      row carries is the reopen, not a second إغلاق. Both hang off the server's
                      own `closeable`, the same answer the close route checks, so the button and
                      the API cannot disagree about who may do it. */}
                  {item.closeable && statusOf(item) === "closed" && (
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() => onReopen(item)}
                      aria-label={`إعادة فتح الحدث ${item.id}`}
                    >
                      <RotateCcw />
                      إعادة فتح
                    </Button>
                  )}
                  {item.closeable && statusOf(item) !== "closed" && (
                    <Button variant="outline" size="sm" onClick={() => onClose(item)}>
                      <CheckCheck />
                      إغلاق
                    </Button>
                  )}
                </div>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
