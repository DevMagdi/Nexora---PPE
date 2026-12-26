import { useState } from "react"
import { Bell, Laptop, LogOut, Menu, RefreshCw, Volume2, VolumeX } from "lucide-react"
import SessionsPanel from "@/auth/SessionsPanel"
import { Button } from "@/components/ui/button"
import { setAudioEnabled, useAudioEnabled } from "@/alerts/useAlertAudio"
import { canDo } from "@/lib/capabilities"
import { useQuery } from "@tanstack/react-query"
import { num, openAlerts, tabLabel } from "@/lib/formatters"
import { getRoles } from "@/lib/api"
import { normaliseRoles, roleLabel } from "@/dashboard/userRoles"
import type { MeResponse, TabKey } from "@/types"

export default function Topbar({
  tab,
  user,
  connection,
  refreshing,
  openEvents,
  onMenu,
  onRefresh,
  onEvents,
  onLogout,
}: {
  tab: TabKey
  user: MeResponse
  /**
   * One of three states, read from the readiness probe: the server answers, the server answers
   * but the database does not, or nothing answers. The bar and the cards read the same probe,
   * so a screen can never say "connected" above a card that says "cannot reach the server".
   */
  connection: "pending" | "connected" | "waiting" | "unreachable"
  refreshing: boolean
  openEvents?: number
  onMenu: () => void
  onRefresh: () => void
  onEvents: () => void
  onLogout: () => void
}) {
  // One cached request shared with the users screen: react-query keys it the same way, so the
  // top bar costs no extra call on a page that already asked.
  const catalogue = useQuery({ queryKey: ["roles"], queryFn: getRoles, staleTime: 300_000 })
  const [sessions, setSessions] = useState(false)
  const audioOn = useAudioEnabled()
  return (
    <header className="topbar">
      <div className="flex min-w-0 items-center gap-3">
        <Button
          className="md:hidden"
          variant="outline"
          size="icon"
          onClick={onMenu}
          aria-label="فتح قائمة التنقل"
        >
          <Menu />
        </Button>
        <div>
          <div className="mb-1 hidden text-[10px] text-muted-foreground sm:block">
            المنصة الصناعية <span className="mx-2 text-muted-foreground">/</span>غرفة العمليات
          </div>
          <div className="text-[15px] font-semibold leading-tight text-foreground">
            {tabLabel(tab, canDo(user, "manage_cameras"))}
          </div>
        </div>
      </div>
      <div className="flex items-center gap-2 sm:gap-4">
        <span
          className={`badge status-quiet hidden lg:inline-flex ${connection === "connected" ? "badge-success" : ""}`}
        >
          <span className="status-dot" />
          {connection === "connected"
            ? "الخادم متصل"
            : connection === "waiting"
              ? "الخادم يعمل · قاعدة البيانات لا تستجيب"
              : connection === "unreachable"
                ? "تعذّر الوصول إلى الخادم"
                : "بانتظار الخادم"}
        </span>
        <Button
          variant="outline"
          size="icon"
          aria-pressed={audioOn}
          aria-label={audioOn ? "تنبيهات الصوت مفعّلة، اضغط للكتم" : "تشغيل تنبيهات الصوت"}
          className={audioOn ? "text-primary" : ""}
          onClick={() => setAudioEnabled(!audioOn)}
        >
          {audioOn ? <Volume2 /> : <VolumeX />}
        </Button>
        <Button
          variant="ghost"
          size="icon"
          aria-label="تحديث البيانات"
          onClick={onRefresh}
          disabled={refreshing}
        >
          <RefreshCw className={refreshing ? "" : ""} />
        </Button>
        <Button
          variant="outline"
          size="icon"
          aria-label="الجلسات النشطة"
          onClick={() => setSessions(true)}
        >
          <Laptop />
        </Button>
        <SessionsPanel open={sessions} onClose={() => setSessions(false)} />
        <Button
          variant="outline"
          size="icon"
          className="relative"
          aria-label={`عرض التنبيهات، ${openAlerts(openEvents ?? 0)}`}
          onClick={onEvents}
        >
          <Bell />
          {openEvents ? (
            <span className="latin absolute -end-1.5 -top-1.5 rounded bg-destructive px-1 text-[9px] font-bold text-background">
              {num(openEvents > 99 ? 99 : openEvents)}
            </span>
          ) : null}
        </Button>
        <div className="hidden border-s border-border ps-4 text-start sm:block">
          <p className="latin text-xs text-foreground">{user.username}</p>
          {/* The catalogue the users list reads, and the same helper: one place names a role.
              A second map here is how the top bar said «مشرف السلامة» over a list that said
              «مشرف الموقع». While it loads, the line says nothing rather than something wrong. */}
          <p className="mt-1 text-[10px] text-muted-foreground">
            {(() => {
              // Blank rather than a Latin key when the catalogue cannot name this role: under a
              // username, "admin" reads as an internal value that escaped, not as a job title.
              const roles = normaliseRoles(catalogue.data)
              return roles.some((role) => role.key === user.role) ? roleLabel(roles, user.role) : ""
            })()}
          </p>
        </div>
        <Button variant="ghost" size="icon" onClick={onLogout} aria-label="تسجيل الخروج">
          <LogOut />
        </Button>
      </div>
    </header>
  )
}
