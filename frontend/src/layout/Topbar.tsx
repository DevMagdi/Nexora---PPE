import { Bell, LogOut, Menu, RefreshCw, Volume2, VolumeX } from "lucide-react"
import { Button } from "@/components/ui/button"
import { setAudioEnabled, useAudioEnabled } from "@/alerts/useAlertAudio"
import { ROLE_LABEL, TAB_TITLES, num } from "@/lib/formatters"
import type { MeResponse, TabKey } from "@/types"

export default function Topbar({
  tab,
  user,
  healthy,
  refreshing,
  openEvents,
  onMenu,
  onRefresh,
  onEvents,
  onLogout,
}: {
  tab: TabKey
  user: MeResponse
  healthy: boolean
  refreshing: boolean
  openEvents?: number
  onMenu: () => void
  onRefresh: () => void
  onEvents: () => void
  onLogout: () => void
}) {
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
            {TAB_TITLES[tab]}
          </div>
        </div>
      </div>
      <div className="flex items-center gap-2 sm:gap-4">
        <span
          className={`badge status-quiet hidden lg:inline-flex ${healthy ? "badge-success" : ""}`}
        >
          <span className="status-dot" />
          {healthy ? "الخادم متصل" : "بانتظار الخادم"}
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
          className="relative"
          aria-label={`عرض التنبيهات، ${openEvents} تنبيهات مفتوحة`}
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
          {/*
            The API owns the role names and this map only labels the three the console ships
            with, so the fallback is deliberate: an unknown role shows its own key rather than
            a blank. Wiring the catalogue in here was considered and rejected, because the top
            bar renders on every page and would add a request per page to serve one label.
          */}
          <p className="mt-1 text-[10px] text-muted-foreground">
            {ROLE_LABEL[user.role] ?? user.role}
          </p>
        </div>
        <Button variant="ghost" size="icon" onClick={onLogout} aria-label="تسجيل الخروج">
          <LogOut />
        </Button>
      </div>
    </header>
  )
}
