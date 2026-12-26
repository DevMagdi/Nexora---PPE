import { AlertTriangle, Loader2, RefreshCw, ScrollText, ShieldCheck, ShieldX } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Empty, InlineError } from "@/components/Feedback"
import { formatDate, formatTime, num } from "@/lib/formatters"
import {
  actionsPresent,
  actorsPresent,
  detailsSummary,
  filterEntries,
  filtersActive,
  rowsLabel,
  type AuditFilters,
} from "@/audit/filters"
import type { AuditChainVerdict, AuditLogEntry } from "@/types"

/**
 * The audit trail, as a screen.
 *
 * Two things an auditor needs and the console did not have: the record itself, and the
 * verifier's verdict on whether the record is intact. Both are shown together, because a trail
 * nobody has verified and a trail that verifies are different claims and the screen must not
 * blur them.
 *
 * The screen is deliberately read-only. There is no delete, no edit and no "acknowledge": the
 * table is append-only in the database, and a console that offered a control the database
 * refuses would be the same broken promise as a close button on a closed row.
 */
export default function AuditLogView({
  entries,
  scope,
  note,
  filters,
  onFilters,
  actorNames,
  verdict,
  verdictPending,
  verdictError,
  verdictRetrying,
  verdictRetryNote,
  onRetryVerdict,
  loadingOlder,
  hasMore,
  onLoadOlder,
}: {
  entries: AuditLogEntry[]
  scope: "site" | "installation" | null
  note: string | null
  filters: AuditFilters
  onFilters: (next: AuditFilters) => void
  actorNames: Record<number, string>
  verdict: AuditChainVerdict | null
  verdictPending: boolean
  verdictError: unknown
  /** A walk is in flight. */
  verdictRetrying: boolean
  /** What the last retry established, when it was answered from the cache. */
  verdictRetryNote: string | null
  onRetryVerdict: () => void
  loadingOlder: boolean
  hasMore: boolean
  onLoadOlder: () => void
}) {
  const shown = filterEntries(entries, filters)
  const actors = actorsPresent(entries)
  const actions = actionsPresent(entries)
  const actorLabel = (id: number | null) => {
    if (id === null) return "بلا فاعل معروف"
    return actorNames[id] ?? `#${id}`
  }

  return (
    <div className="space-y-6">
      <section className="panel overflow-hidden">
        <div className="panel-header">
          <div>
            <h2>سلسلة الأختام</h2>
            <p>
              كل صف في السجل يحمل ختمًا يغطي محتواه وختم الصف الذي قبله. الفحص يمشي على السلسلة
              ويقارن طولها بالمرساة الخارجية، لأن حذف أحدث الصفوف يترك سلسلة أقصر تُفحص من بدايتها
              كأنها سليمة.
            </p>
          </div>
        </div>
        <div className="space-y-3 px-6 py-5">
          {verdictPending && (
            <p role="status" className="flex items-center gap-2 text-xs text-muted-foreground">
              <Loader2 className="size-4 animate-spin" />
              جارٍ فحص السلسلة…
            </p>
          )}
          {verdictError ? (
            <div className="space-y-2">
              <InlineError error={verdictError} />
              <p className="text-[10px] leading-relaxed text-muted-foreground">
                السجل أدناه معروض كما هو، لكن هذه الشاشة لا تملك حكمًا على سلامته الآن.
              </p>
              <Button variant="outline" size="sm" onClick={onRetryVerdict}>
                إعادة الفحص
              </Button>
            </div>
          ) : null}
          {verdict ? (
            <Verdict
              verdict={verdict}
              onRetry={onRetryVerdict}
              retrying={verdictRetrying}
              retryNote={verdictRetryNote}
            />
          ) : null}
          <p className="text-[10px] leading-relaxed text-muted-foreground">
            <strong className="text-foreground">لماذا السجل غير قابل للتعديل:</strong> الخادم لا
            يخدم هذه الشاشة إلا بعد أن يتحقق عند التشغيل من أن دور قاعدة البيانات الذي يخدم الطلبات
            لا يملك تعديل أو حذف صفوف سجل التدقيق. التركيب الذي يملك فيه ذلك لا يبدأ من الأصل.
          </p>
        </div>
      </section>

      <section className="panel overflow-hidden">
        <div className="flex flex-wrap items-end justify-between gap-5 border-b border-border px-6 py-5">
          <div>
            <h2 className="text-sm font-semibold text-foreground">سجل التدقيق</h2>
            <p className="mt-1 text-[10px] leading-relaxed text-muted-foreground">
              الأحدث أولًا.{" "}
              {scope === "site"
                ? "هذا الحساب يقرأ سجل موقعه فقط، والصفوف العامة على مستوى التركيب لا تُعرض له."
                : scope === "installation"
                  ? "هذا الحساب يقرأ سجل التركيب كله."
                  : "نطاق القراءة لم يصل مع الاستجابة، فالشاشة لا تدّعي أي نطاق."}{" "}
              {note ?? ""}
            </p>
          </div>
          <span className="text-[11px] text-muted-foreground">
            {filtersActive(filters)
              ? `المعروض: ${rowsLabel(shown.length)} · المحمّل: ${rowsLabel(entries.length)}`
              : `المحمّل: ${rowsLabel(entries.length)}`}
          </span>
        </div>
        <div className="flex flex-wrap items-end gap-3 border-b border-border px-6 py-4">
          <div>
            <label className="field-label" htmlFor="audit-actor">
              الفاعل
            </label>
            <select
              id="audit-actor"
              className="field !w-auto min-w-40"
              value={filters.actor}
              onChange={(event) => onFilters({ ...filters, actor: event.target.value })}
            >
              <option value="">كل الفاعلين</option>
              {actors.map((id) => (
                <option key={String(id)} value={id === null ? "" : String(id)}>
                  {actorLabel(id)}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="field-label" htmlFor="audit-action">
              الإجراء
            </label>
            <input
              id="audit-action"
              className="field !w-auto min-w-44"
              list="audit-actions"
              value={filters.action}
              onChange={(event) => onFilters({ ...filters, action: event.target.value })}
              placeholder="مثال: violation."
            />
            <datalist id="audit-actions">
              {actions.map((action) => (
                <option key={action} value={action} />
              ))}
            </datalist>
          </div>
          <div>
            <label className="field-label" htmlFor="audit-from">
              من يوم
            </label>
            <input
              id="audit-from"
              type="date"
              className="field !w-auto"
              value={filters.from}
              onChange={(event) => onFilters({ ...filters, from: event.target.value })}
            />
          </div>
          <div>
            <label className="field-label" htmlFor="audit-to">
              إلى يوم
            </label>
            <input
              id="audit-to"
              type="date"
              className="field !w-auto"
              value={filters.to}
              onChange={(event) => onFilters({ ...filters, to: event.target.value })}
            />
          </div>
          {filtersActive(filters) && (
            <Button
              variant="ghost"
              size="sm"
              onClick={() => onFilters({ actor: "", action: "", from: "", to: "" })}
            >
              مسح التصفية
            </Button>
          )}
        </div>
        {shown.length ? (
          <div className="overflow-x-auto">
            <table className="event-table">
              <thead>
                <tr>
                  <th scope="col">الوقت</th>
                  <th scope="col">الفاعل</th>
                  <th scope="col">الإجراء</th>
                  <th scope="col">الهدف</th>
                  <th scope="col">التفاصيل</th>
                </tr>
              </thead>
              <tbody>
                {shown.map((entry) => (
                  <tr key={entry.id}>
                    <td>
                      <div>{formatTime(entry.created_at)}</div>
                      <div className="mt-1 text-[10px] text-muted-foreground">
                        {formatDate(entry.created_at)}
                      </div>
                      <span className="latin mt-1 block text-[9px] tracking-wide text-muted-foreground">
                        #{entry.id}
                      </span>
                    </td>
                    <td className="text-[11px]">{actorLabel(entry.actor_user_id)}</td>
                    <td className="latin text-[11px]" dir="ltr">
                      {entry.action}
                    </td>
                    <td className="text-[11px]">
                      {entry.target_type ? (
                        <>
                          <span className="latin" dir="ltr">
                            {entry.target_type}
                          </span>
                          {entry.target_id ? (
                            <span className="latin mt-1 block text-[10px] text-muted-foreground">
                              #{entry.target_id}
                            </span>
                          ) : null}
                        </>
                      ) : (
                        <span className="text-muted-foreground">—</span>
                      )}
                    </td>
                    <td className="max-w-md text-[10px] leading-relaxed text-muted-foreground">
                      {detailsSummary(entry.details) || "—"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : entries.length ? (
          <Empty
            icon={<ScrollText />}
            title="لا صف يطابق التصفية"
            description="التصفية تعمل على الصفوف المحمّلة فقط. حمّل صفوفًا أقدم أو امسح التصفية."
          />
        ) : (
          <Empty
            icon={<ScrollText />}
            title="لا توجد صفوف في السجل"
            description="لم يُسجَّل أي حدث بعد في نطاق هذا الحساب. لا يعني السجل الفارغ أن أحدًا لم يحاول الدخول."
          />
        )}
        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border px-6 py-4 text-xs text-muted-foreground">
          <span>
            {entries.length ? `أحدث صف محمّل #${entries[0]?.id ?? ""}` : "لا صفوف"} · التصفية على
            المحمّل فقط
          </span>
          {hasMore ? (
            <Button variant="outline" size="sm" disabled={loadingOlder} onClick={onLoadOlder}>
              {loadingOlder ? <Loader2 /> : <ScrollText />}
              تحميل صفوف أقدم
            </Button>
          ) : (
            <span>وصلت إلى بداية السجل في نطاق هذا الحساب</span>
          )}
        </div>
      </section>
    </div>
  )
}

/**
 * What the verifier established, in Arabic, from the code it sent.
 *
 * The English `reason` is the verifier's own sentence and stays on the panel as the technical
 * detail; it is not the verdict. A sentence of English in the middle of this panel is what an
 * operator notices first, and a translated headline that quietly widened the claim would be
 * worse than the English was.
 */
const VERDICT_SENTENCES: Record<string, string> = {
  intact: "كل صف مختوم يطابق ختمه، وروابط السلسلة متصلة من أول ختم.",
  intact_legacy_prefix:
    "السلسلة سليمة. الصفوف التي قبل أول ختم ليست مختومة، وهي فترة ما قبل السلسلة.",
  broken: "الفحص وجد انقطاعًا في السلسلة عند الصف المذكور أدناه.",
  tail_intact: "الصفوف المقروءة مختومة ومطابقة، والروابط بينها متصلة.",
  nothing_verified: "لم يُفحص أي صف مختوم: كل ما قرأه الفحص بلا ختم، فلا شيء يثبت سلامة السجل.",
  seal_mismatch: "محتوى صف لا يطابق ختمه.",
  link_mismatch: "ختم الصف لا يطابق ختم الصف الذي قبله: صف أُزيل أو أُدخل.",
  unsealed_after_sealed: "صف بلا ختم بعد صف مختوم: الختم أُزيل.",
  rows_missing: "السجل أقصر من مرساته: صفوف مختومة اختفت.",
  anchor_mismatch: "ختم الموضع الذي تُثبته المرساة لا يطابقها: صفوف أُزيلت أو تغيّر المفتاح.",
}

/**
 * The verifier's verdict, with the three things that keep it from being read too widely: what it
 * established, how many sealed rows it actually hashed, and whether that was the whole trail.
 *
 * `tail_anchored` is read, not assumed: a checkpoint can exist and still say nothing about the
 * rows this check read, and a panel that printed "the tail is anchored" whenever a checkpoint
 * row existed claimed an anchor the verifier had just declined to confirm.
 */
function Verdict({
  verdict,
  onRetry,
  retrying,
  retryNote,
}: {
  verdict: AuditChainVerdict
  onRetry: () => void
  retrying: boolean
  retryNote: string | null
}) {
  const unverified = verdict.code === "nothing_verified"
  const tone = verdict.ok ? "text-success" : unverified ? "text-foreground" : "text-destructive"
  const headline = verdict.ok ? "السلسلة سليمة" : unverified ? "لم يُتحقق من شيء" : "السلسلة مكسورة"
  // The anchor covers its own position and nothing after it. Saying "the tail is anchored"
  // over a checkpoint that sits ten rows back is the sentence an auditor counts rows against.
  const anchorLine = verdict.tail_anchored
    ? verdict.rows_since_anchor > 0
      ? `المرساة #${verdict.checkpoint?.id ?? ""} تُثبت الصفوف حتى موضعها: ${num(verdict.checkpoint?.row_count ?? 0)} صفًا مختومًا حتى ${formatDate(verdict.checkpoint?.at ?? "")} ${formatTime(verdict.checkpoint?.at ?? "")}. ${num(verdict.rows_since_anchor)} صفًا مختومًا بعدها ما زال غير مُثبَّت حتى تشغيل المرساة التالي.`
      : `المرساة #${verdict.checkpoint?.id ?? ""} تُثبت السجل كله: ${num(verdict.checkpoint?.row_count ?? 0)} صفًا مختومًا، ولا صف مختوم بعدها.`
    : verdict.checkpoint
      ? `المرساة #${verdict.checkpoint.id} تغطي ${num(verdict.checkpoint.row_count)} صفًا، لكنها لا تُثبت الصفوف التي قرأها هذا الفحص: هي أقدم منها.`
      : "لا توجد مرساة: ذيل السلسلة غير مُثبَّت، وحذف أحدث الصفوف لا يُرى."
  return (
    <div className="space-y-2">
      <p className={`flex items-center gap-2 text-sm font-semibold ${tone}`}>
        {verdict.ok ? (
          <ShieldCheck className="size-5" />
        ) : unverified ? (
          <AlertTriangle className="size-5" />
        ) : (
          <ShieldX className="size-5" />
        )}
        {headline}
      </p>
      <p className="text-[11px] leading-relaxed text-foreground">
        {VERDICT_SENTENCES[verdict.code] ?? "الفحص انتهى إلى نتيجة لا تعرفها هذه الشاشة."}
      </p>
      {!verdict.complete && (
        <p className="flex items-start gap-2 text-[11px] leading-relaxed text-muted-foreground">
          <AlertTriangle className="mt-0.5 size-4 shrink-0" />
          فُحص آخر {num(verdict.checked_rows)} صفًا من {num(verdict.total_rows)}، منها{" "}
          {num(verdict.sealed_checked)} صفًا مختومًا. الصفوف الأقدم لم تُقرأ في هذا الفحص، فالحكم لا
          يشملها.
        </p>
      )}
      <p className="text-[10px] leading-relaxed text-muted-foreground">{anchorLine}</p>
      <p className="text-[10px] leading-relaxed text-muted-foreground">
        هذا الحكم على سجل التركيب كله، لا على صفوف موقعك وحدها.
        {verdict.unsealed
          ? ` ${num(verdict.unsealed)} صفًا بلا ختم قبل أول ختم، وهي فترة ما قبل السلسلة.`
          : ""}
      </p>
      <p className="text-[10px] text-muted-foreground">
        {verdict.complete ? "الحكم على السلسلة كاملة" : "الحكم على الجزء المفحوص"} · حُسب في{" "}
        {formatDate(verdict.computed_at)} {formatTime(verdict.computed_at)}
        {verdict.cached ? " · نتيجة محفوظة من الفحص السابق" : ""}
      </p>
      <p className="text-[10px] leading-relaxed text-muted-foreground" dir="ltr">
        {verdict.reason}
      </p>
      <div className="pt-1">
        <Button variant="outline" size="sm" disabled={retrying} onClick={onRetry}>
          {retrying ? <Loader2 /> : <RefreshCw />}
          إعادة الفحص الآن
        </Button>
        {/* The floor is ten seconds between walks. A retry inside it is answered with the
            verdict above, and the button says so rather than letting a reused answer pass for a
            fresh one. */}
        {retryNote ? (
          <p role="status" className="mt-2 text-[10px] leading-relaxed text-muted-foreground">
            {retryNote}
          </p>
        ) : null}
      </div>
    </div>
  )
}
