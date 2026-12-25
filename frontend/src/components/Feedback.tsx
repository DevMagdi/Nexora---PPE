import { useEffect, useState, type ReactNode } from "react"
import { AlertTriangle, Inbox, Loader2, RefreshCw } from "lucide-react"
import { Button } from "@/components/ui/button"
import { getErrorMessage } from "@/lib/utils"

export function Loading({ label = "جارٍ تحميل البيانات…" }: { label?: string }) {
  // A free instance sleeps when nobody is using it, and the first request after that can take
  // most of a minute. Silence for that long reads as a dead screen, so after a few seconds the
  // same spinner says why it is waiting. It is a hint, not an error, and it goes away with the
  // spinner the moment the data arrives.
  const [slow, setSlow] = useState(false)
  useEffect(() => {
    const timer = setTimeout(() => setSlow(true), 5_000)
    return () => clearTimeout(timer)
  }, [])
  return (
    <div role="status" className="empty-state">
      <Loader2 />
      <p>{label}</p>
      {slow && (
        <p className="mt-2 max-w-xs text-[10px] leading-relaxed text-muted-foreground">
          الخادم يستيقظ من سكونه، وقد يستغرق أول طلب حتى دقيقة. الصفحة ستُكمل من تلقاء نفسها.
        </p>
      )}
    </div>
  )
}
export function Empty({
  title,
  description,
  action,
  icon,
}: {
  title: string
  description: string
  action?: ReactNode
  icon?: ReactNode
}) {
  return (
    <div className="empty-state">
      <span className="empty-state-icon" aria-hidden="true">
        {icon ?? <Inbox />}
      </span>
      <h3>{title}</h3>
      <p>{description}</p>
      {action}
    </div>
  )
}
export function ErrorPanel({
  error,
  retry,
  title = "تعذّر تحميل البيانات",
  description,
}: {
  error: unknown
  retry?: () => void
  /** What failed, in the operator's words. A render that threw is not a failed request. */
  title?: string
  /** Said under the reason when the screen can say what is still working. */
  description?: string
}) {
  return (
    <div role="alert" className="empty-state">
      <span className="empty-state-icon" aria-hidden="true">
        <AlertTriangle className="!text-destructive" />
      </span>
      <h3>{title}</h3>
      <p>{getErrorMessage(error)}</p>
      {description && (
        <p className="mt-1 max-w-md text-[10px] leading-relaxed text-muted-foreground">
          {description}
        </p>
      )}
      {retry && (
        <Button variant="outline" size="sm" onClick={retry}>
          <RefreshCw />
          إعادة المحاولة
        </Button>
      )}
    </div>
  )
}
/**
 * A failed read that belongs to one block of a working screen.
 *
 * The distinction from `ErrorPanel` is the whole point: a section that failed says so where it
 * stood, and the sections beside it keep their data. A screen that threw its neighbours away
 * over one dead endpoint is how a supervisor's queue disappeared behind a camera-list error.
 */
export function SectionError({
  title,
  error,
  retry,
  retryLabel = "إعادة المحاولة",
}: {
  title: string
  error?: unknown
  retry?: () => void
  retryLabel?: string
}) {
  return (
    <div role="alert" className="notice notice-error">
      <p className="text-xs font-medium text-foreground">{title}</p>
      {error ? <p className="mt-1 text-[10px] leading-relaxed">{getErrorMessage(error)}</p> : null}
      {retry && (
        <Button variant="outline" size="sm" className="mt-3" onClick={retry}>
          <RefreshCw />
          {retryLabel}
        </Button>
      )}
    </div>
  )
}
export function InlineError({ error }: { error: unknown }) {
  return error ? (
    <p role="alert" className="notice notice-error">
      {getErrorMessage(error)}
    </p>
  ) : null
}
