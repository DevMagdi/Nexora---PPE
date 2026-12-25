import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { Laptop, ShieldCheck } from "lucide-react"
import Modal from "@/components/Modal"
import { Empty, InlineError, Loading } from "@/components/Feedback"
import { Button } from "@/components/ui/button"
import { getSessions, revokeSession } from "@/lib/api"
import { formatDate, formatTime } from "@/lib/formatters"

/**
 * The devices this account is signed in on, with the one each person actually uses marked.
 *
 * Revoking one cuts that device only: the access and media tokens minted for it stop being
 * accepted on its next request, and every other session keeps working. That is the point of
 * the list - signing out a lost phone should not sign out the control room.
 */
export default function SessionsPanel({ open, onClose }: { open: boolean; onClose: () => void }) {
  const client = useQueryClient()
  const sessions = useQuery({
    queryKey: ["sessions"],
    queryFn: getSessions,
    enabled: open,
  })
  const revoke = useMutation({
    mutationFn: revokeSession,
    onSuccess: () => client.invalidateQueries({ queryKey: ["sessions"] }),
  })

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="الجلسات النشطة"
      description="كل جهاز مسجّل الدخول على هذا الحساب، وآخر مرة استُخدم."
    >
      <div className="space-y-3">
        {sessions.isPending && <Loading label="جارٍ تحميل الجلسات…" />}
        {sessions.isError && <InlineError error={sessions.error} />}
        {sessions.data?.length === 0 && (
          <Empty title="لا توجد جلسات أخرى." description="سجّل الدخول من جهاز آخر لتظهر هنا." />
        )}
        {sessions.data?.map((session) => (
          <div
            key={session.id}
            className="flex items-center justify-between gap-3 rounded-lg border border-border px-3 py-2"
          >
            <span className="flex min-w-0 items-center gap-2 text-xs">
              {session.current ? (
                <ShieldCheck className="size-4 shrink-0 text-primary" />
              ) : (
                <Laptop className="size-4 shrink-0 text-muted-foreground" />
              )}
              <span className="min-w-0">
                <span className="block truncate">
                  {session.current ? "هذا الجهاز" : (session.user_agent ?? "جهاز غير معروف")}
                </span>
                <span className="block text-[11px] text-muted-foreground">
                  آخر استخدام {formatDate(session.last_seen_at)} ·{" "}
                  {formatTime(session.last_seen_at)}
                </span>
              </span>
            </span>
            <Button
              variant="ghost"
              size="sm"
              disabled={revoke.isPending}
              onClick={() => revoke.mutate(session.id)}
            >
              {session.current ? "خروج من هذا الجهاز" : "قطع الجلسة"}
            </Button>
          </div>
        ))}
        <InlineError error={revoke.error} />
        <p className="text-[11px] leading-[1.9] text-muted-foreground">
          قطع الجلسة يوقف كل رموز ذلك الجهاز عند أول طلب بعده، بما فيها روابط الصور. الجلسات الأخرى
          لا تتأثر.
        </p>
      </div>
    </Modal>
  )
}
