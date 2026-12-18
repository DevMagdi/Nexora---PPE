import { useMutation, useQuery } from "@tanstack/react-query"
import { useEffect, useState } from "react"
import { CalendarDays, Loader2, Printer } from "lucide-react"
import { Empty, ErrorPanel, Loading } from "@/components/Feedback"
import { Button } from "@/components/ui/button"
import { getShiftReport, getShifts } from "@/lib/api"
import { formatDayLabel, recordedViolations, violationCount } from "@/lib/formatters"
import { getErrorMessage } from "@/lib/utils"
import type { ShiftReport, Site } from "@/types"

function today(): string {
  // The report is a calendar day in the site's own timezone, so the default is the local
  // date the supervisor is standing in, not a UTC date that can be a day off.
  const now = new Date()
  const month = `${now.getMonth() + 1}`.padStart(2, "0")
  const day = `${now.getDate()}`.padStart(2, "0")
  return `${now.getFullYear()}-${month}-${day}`
}

export default function ReportsPage({ sites }: { sites: Site[] }) {
  const [siteId, setSiteId] = useState<string>(sites[0] ? String(sites[0].id) : "")
  const [day, setDay] = useState<string>(today())
  // The screen opens on the shift the site is in, not on a fixed one: a report that is empty
  // at the wrong hour reads as "no violations" and costs the operator's trust.
  const [shift, setShift] = useState<string>("morning")
  const [shiftTouched, setShiftTouched] = useState(false)
  const [report, setReport] = useState<ShiftReport | null>(null)
  const [error, setError] = useState<string | null>(null)

  const shifts = useQuery({ queryKey: ["shifts"], queryFn: getShifts })

  useEffect(() => {
    if (shiftTouched) return
    const current = (shifts.data ?? []).find((item) => item.is_current)
    if (current) setShift(current.key)
  }, [shifts.data, shiftTouched])

  const run = useMutation({
    mutationFn: () => getShiftReport(Number(siteId), day, shift),
    onSuccess: (data) => {
      setError(null)
      setReport(data)
    },
    onError: (err) => setError(getErrorMessage(err)),
  })

  return (
    <div className="space-y-6">
      <section className="panel p-6 print:hidden">
        <div className="flex flex-wrap items-end gap-3">
          <div className="min-w-[200px] flex-1">
            <label className="field-label" htmlFor="report-site">
              الموقع
            </label>
            <select
              id="report-site"
              className="field"
              value={siteId}
              onChange={(event) => setSiteId(event.target.value)}
            >
              {sites.map((site) => (
                <option key={site.id} value={site.id}>
                  {site.name}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="field-label" htmlFor="report-day">
              اليوم
            </label>
            <div className="relative">
              <div className="field flex items-center justify-between gap-2">
                <span>{formatDayLabel(day)}</span>
                <CalendarDays
                  className="size-4 shrink-0 text-muted-foreground"
                  aria-hidden="true"
                />
              </div>
              {/* The real control sits invisibly on top so the picker still opens; what is
                  read on screen is the Arabic day, not the browser's 12/19/2026. */}
              <input
                id="report-day"
                type="date"
                aria-label="اليوم"
                className="absolute inset-0 h-full w-full cursor-pointer opacity-0"
                value={day}
                onChange={(event) => setDay(event.target.value)}
              />
            </div>
          </div>
          <div className="min-w-[200px]">
            <label className="field-label" htmlFor="report-shift">
              الوردية
            </label>
            <select
              id="report-shift"
              className="field"
              value={shift}
              onChange={(event) => {
                setShiftTouched(true)
                setShift(event.target.value)
              }}
            >
              {(shifts.data ?? [{ key: "morning", label: "الوردية الصباحية" }]).map((item) => (
                <option key={item.key} value={item.key}>
                  {item.label}
                </option>
              ))}
            </select>
          </div>
          <Button onClick={() => run.mutate()} disabled={!siteId || run.isPending}>
            {run.isPending && <Loader2 />}
            عرض التقرير
          </Button>
          {report && (
            <Button variant="outline" onClick={() => window.print()}>
              <Printer />
              طباعة أو حفظ PDF
            </Button>
          )}
        </div>
        <p className="mt-3 text-[11px] text-muted-foreground">
          التقرير يعرض كل مخالفة بالمكان والوقت وصورة الدليل، ويعرض كذلك الكاميرات التي لم تكن ترى
          في الوردية. النظام لا يتعرّف على هوية الأشخاص، ولا يدّعي ذلك في التقرير.
        </p>
      </section>

      {error && <p className="notice notice-error print:hidden">{error}</p>}
      {run.isPending && <Loading />}
      {!report && !run.isPending && !error && (
        <Empty title="لا تقرير بعد" description="اختر الموقع واليوم والوردية ثم اعرض التقرير." />
      )}
      {run.isError && <ErrorPanel error={run.error} retry={() => run.mutate()} />}

      {report && (
        <article className="panel report-sheet p-8" id="shift-report">
          <header className="border-b border-border pb-5">
            <div className="eyebrow latin" dir="ltr">
              MANTIQ / SHIFT REPORT
            </div>
            <h2 className="mt-1 text-lg">تقرير وردية — {report.site}</h2>
            <div className="mt-3 grid gap-2 text-xs text-muted-foreground sm:grid-cols-2">
              <p>{report.shift}</p>
              <p>{report.day_label}</p>
              <p>{report.window}</p>
              <p>أُنشئ: {report.generated_at}</p>
              <p className="font-medium text-foreground">{recordedViolations(report.total)}</p>
            </div>
          </header>

          {(report.by_rule.length > 0 || report.by_zone.length > 0) && (
            <section className="mt-5 grid gap-4 sm:grid-cols-2">
              <div>
                <h3 className="text-xs font-medium">حسب نوع المخالفة</h3>
                <ul className="mt-2 space-y-1 text-[11px] text-muted-foreground">
                  {report.by_rule.map((row) => (
                    <li key={row.label} className="flex max-w-[240px] justify-between gap-3">
                      <span>{row.label}</span>
                      <span className="latin">{row.count}</span>
                    </li>
                  ))}
                </ul>
              </div>
              <div>
                <h3 className="text-xs font-medium">حسب المنطقة</h3>
                <ul className="mt-2 space-y-1 text-[11px] text-muted-foreground">
                  {report.by_zone.map((row) => (
                    <li key={row.label} className="flex max-w-[240px] justify-between gap-3">
                      <span>{row.label}</span>
                      <span className="latin">{row.count}</span>
                    </li>
                  ))}
                </ul>
              </div>
            </section>
          )}

          <section className="mt-6">
            <h3 className="text-xs font-medium">المخالفات</h3>
            {report.lines.length === 0 ? (
              <p className="mt-2 text-[11px] text-muted-foreground">
                لا مخالفات مسجّلة في هذه الوردية.
              </p>
            ) : (
              <div className="mt-2 overflow-x-auto">
                <table className="w-full text-[11px]">
                  <thead>
                    <tr className="text-muted-foreground">
                      <th className="p-2 text-start font-medium">الوقت</th>
                      <th className="p-2 text-start font-medium">الكاميرا</th>
                      <th className="p-2 text-start font-medium">المنطقة</th>
                      <th className="p-2 text-start font-medium">الحالة</th>
                      <th className="p-2 text-start font-medium">الثقة</th>
                      <th className="p-2 text-start font-medium">الدليل</th>
                    </tr>
                  </thead>
                  <tbody>
                    {report.lines.map((line, index) => (
                      <tr key={`${line.evidence}-${index}`} className="border-t border-border">
                        <td className="p-2">{line.time}</td>
                        <td className="p-2">{line.camera}</td>
                        <td className="p-2">{line.zone}</td>
                        <td className="p-2">{line.rule}</td>
                        <td className="p-2 latin" dir="ltr">
                          {line.confidence}
                        </td>
                        <td className="p-2 latin" dir="ltr">
                          {line.evidence}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          <section className="mt-6">
            <h3 className="text-xs font-medium">تغطية الكاميرات في الوردية</h3>
            <ul className="mt-2 space-y-2 text-[11px]">
              {report.coverage.map((row) => (
                <li key={row.camera}>
                  <span className="font-medium">{row.camera}</span>
                  <span className="text-muted-foreground"> — {violationCount(row.violations)}</span>
                  {row.notes.map((note) => (
                    <p key={note} className="mt-1 text-muted-foreground">
                      {note}
                    </p>
                  ))}
                </li>
              ))}
              {report.coverage.length === 0 && (
                <li className="text-muted-foreground">لا كاميرات مسجّلة على هذا الموقع.</li>
              )}
            </ul>
          </section>

          <section className="mt-6 border-t border-border pt-4">
            <h3 className="text-xs font-medium">ملاحظات التقرير</h3>
            <ul className="mt-2 space-y-1 text-[11px] text-muted-foreground">
              {report.notes.map((note) => (
                <li key={note}>{note}</li>
              ))}
            </ul>
          </section>
        </article>
      )}
    </div>
  )
}
