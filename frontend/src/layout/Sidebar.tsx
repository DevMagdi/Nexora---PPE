import {
  Cctv,
  Factory,
  ClipboardList,
  FileClock,
  ListChecks,
  LayoutDashboard,
  Radio,
  ScanLine,
  ScrollText,
  ShieldCheck,
  Volume2,
  UsersRound,
} from "lucide-react"
import Brand from "@/components/Brand"
import Modal from "@/components/Modal"
import { tabLabel } from "@/lib/formatters"
import type { MeResponse, SystemMeta, TabKey } from "@/types"

const OPERATIONS = [
  { key: "overview", icon: LayoutDashboard },
  { key: "live", icon: Radio },
  { key: "cameras", icon: Cctv },
  { key: "uploads", icon: ScanLine },
] as const
const MANAGEMENT = [
  { key: "supervisor", icon: ListChecks },
  { key: "violations", icon: FileClock },
  { key: "reports", icon: ClipboardList },
  { key: "sites", icon: Factory },
  { key: "users", icon: UsersRound },
  { key: "alerts", icon: Volume2 },
  // The trail is its own screen for the roles that may read it, beside the screens that write
  // to it: an auditor holds view_audit and nothing else here, and a menu item that refused
  // them would be the same broken promise as any other.
  { key: "audit", icon: ScrollText },
] as const
interface Props {
  tab: TabKey
  onNavigate: (tab: TabKey) => void
  can: (user: Pick<MeResponse, "role"> & { capabilities?: string[] }, capability: string) => boolean
  user: Pick<MeResponse, "role"> & { capabilities?: string[] }
  model?: SystemMeta
  open: boolean
  onClose: () => void
}

// Every entry names the capability that opens it, so the sidebar never offers a screen that
// will refuse the account: a menu item that leads to "insufficient permissions" is a broken
// promise, not a permission.
const NEEDS: Record<string, string> = {
  overview: "view_violations",
  live: "view_live",
  cameras: "view_live",
  uploads: "manage_cameras",
  violations: "view_violations",
  supervisor: "view_violations",
  reports: "view_reports",
  sites: "manage_users",
  users: "manage_users",
  alerts: "manage_alert_sounds",
  audit: "view_audit",
}

function allowed(
  user: Pick<MeResponse, "role"> & { capabilities?: string[] },
  key: string,
  can: Props["can"],
) {
  const capability = NEEDS[key]
  return capability === undefined || can(user, capability)
}

function Navigation({ tab, onNavigate, can, user, model }: Omit<Props, "open" | "onClose">) {
  return (
    <>
      <div className="sidebar-brand">
        <Brand />
      </div>
      <nav aria-label="التنقل الرئيسي">
        <div className="nav-caption">غرفة العمليات</div>
        {OPERATIONS.filter((item) => allowed(user, item.key, can)).map((item) => (
          <button
            key={item.key}
            className="nav-item"
            aria-current={tab === item.key ? "page" : undefined}
            onClick={() => onNavigate(item.key)}
          >
            <item.icon />
            <span>{tabLabel(item.key, can(user, "manage_cameras"))}</span>
          </button>
        ))}
        <div className="nav-caption mt-7">المتابعة والإدارة</div>
        {MANAGEMENT.filter(
          (item) =>
            allowed(user, item.key, can) &&
            // Sites is a management page: an account that cannot manage users is not offered the
            // door, however well locked the handles inside are.
            (item.key !== "sites" || can(user, "manage_users")),
        ).map((item) => (
          <button
            key={item.key}
            className="nav-item"
            aria-current={tab === item.key ? "page" : undefined}
            onClick={() => onNavigate(item.key)}
          >
            <item.icon />
            <span>{tabLabel(item.key, can(user, "manage_cameras"))}</span>
          </button>
        ))}
      </nav>
      <div className="sidebar-footer">
        <div className="flex items-center gap-2 text-[10px] text-muted-foreground">
          <ShieldCheck className="size-3.5 shrink-0" strokeWidth={1.5} />
          وزن معتمد · استدلال محلي
        </div>
        {/* The file name and the confidence are engineering detail: named in Arabic so nobody
            has to guess what the number means, and shown only to the roles that work on the
            installation. */}
        {can(user, "manage_cameras") && model ? (
          <div className="mt-1.5 text-[9px] text-muted-foreground">
            الوزن المعتمد{" "}
            <span className="latin" dir="ltr">
              {model.model}
            </span>{" "}
            · ثقة التدريب {Math.round(model.confidence * 100)}%
          </div>
        ) : null}
        <p className="eyebrow mt-4 !text-[8px] !text-muted-foreground" dir="ltr">
          SAFETY IS AN OPERATING STANDARD.
        </p>
      </div>
    </>
  )
}
export default function Sidebar(props: Props) {
  const navigate = (tab: TabKey) => {
    props.onNavigate(tab)
    props.onClose()
  }
  return (
    <>
      <aside className="sidebar">
        <Navigation {...props} onNavigate={navigate} />
      </aside>
      <Modal
        open={props.open}
        onClose={props.onClose}
        title="قائمة التنقل"
        description="منصة السلامة الصناعية"
      >
        <div className="flex max-h-[65vh] flex-col overflow-auto">
          <Navigation {...props} onNavigate={navigate} />
        </div>
      </Modal>
    </>
  )
}
