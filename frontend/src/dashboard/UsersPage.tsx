import { Fragment, useEffect, useMemo, useState, type ReactNode } from "react"
import { useMutation, useQueries, useQuery } from "@tanstack/react-query"
import {
  Check,
  ChevronDown,
  Copy,
  KeyRound,
  Loader2,
  Plus,
  ShieldCheck,
  TriangleAlert,
  UserRound,
} from "lucide-react"
import { Button } from "@/components/ui/button"
import { Empty, ErrorPanel, InlineError, Loading } from "@/components/Feedback"
import Modal from "@/components/Modal"
import { useCameras, useMe, usePermissionTable, useSites, useUsers } from "@/hooks/useNexora"
import { createUser, getCameraZones, getRoles, resetUserPassword, updateUser } from "@/lib/api"
import { canDo } from "@/lib/capabilities"
import {
  noZonesSentence,
  siteZoneNames,
  unknownZoneSentence,
  zoneIsDrawn,
  type SiteZones,
} from "./siteZones"
import { formatDate } from "@/lib/formatters"
import {
  activationSentence,
  assignableRoles,
  canEditAccount,
  catalogueIsBroken,
  catalogueFallbackReason,
  createRoleOptions,
  deactivationSentence,
  normaliseRoles,
  resetSentence,
  roleChangeSentence,
  roleDescription,
  roleLabel,
  scopeLabel,
  scopeSentence,
  missingZone,
  roleNeedsSite,
  roleNeedsZone,
  userCountLabel,
  userErrorMessage,
  zoneConfigError,
  zoneRequirementKnown,
  zoneSentence,
} from "./userRoles"
import type { CameraZone, IssuedAccount, RoleOption, Site, UserAccount } from "@/types"

/** Every change to an account waits here until an administrator confirms what it does. */
type Pending =
  | { kind: "role"; user: UserAccount; next: string }
  | { kind: "scope"; user: UserAccount; next: number | null }
  | { kind: "status"; user: UserAccount; next: boolean }
  | { kind: "portfolio"; user: UserAccount; next: string }
  | { kind: "zone"; user: UserAccount; next: string }
  | { kind: "reset"; user: UserAccount }

function pendingTitle(pending: Pending): string {
  if (pending.kind === "role") return "تغيير دور المستخدم"
  if (pending.kind === "scope") return "تغيير نطاق الحساب"
  if (pending.kind === "portfolio") return "تغيير محفظة الحساب"
  if (pending.kind === "zone") return "تعيين منطقة الحساب"
  if (pending.kind === "reset") return "إعادة تعيين كلمة المرور"
  return pending.next ? "تفعيل الحساب" : "تعطيل الحساب"
}

function pendingSentence(pending: Pending, roles: RoleOption[], sites: Site[]): string {
  if (pending.kind === "role")
    return roleChangeSentence(pending.user.username, pending.user.role, pending.next, roles)
  if (pending.kind === "scope") return scopeSentence(pending.user.username, pending.next, sites)
  if (pending.kind === "portfolio")
    return `سيقرأ «${pending.user.username}» مواقع المحفظة «${pending.next}» وحدها بعد الحفظ، ولا يرى غيرها.`
  if (pending.kind === "zone") return zoneSentence(pending.user.username, pending.next)
  if (pending.kind === "reset") return resetSentence(pending.user.username)
  return pending.next
    ? activationSentence(pending.user.username)
    : deactivationSentence(pending.user.username)
}

function pendingConfirmLabel(pending: Pending): string {
  if (pending.kind === "role") return "تأكيد تغيير الدور"
  if (pending.kind === "scope") return "تأكيد تغيير النطاق"
  if (pending.kind === "portfolio") return "تأكيد تغيير المحفظة"
  if (pending.kind === "zone") return "تأكيد تعيين المنطقة"
  if (pending.kind === "reset") return "تأكيد إعادة التعيين"
  return pending.next ? "تفعيل الحساب" : "تعطيل الحساب"
}

/**
 * The portfolio an account answers for, edited where the account is.
 *
 * Shown only when the server says the role needs one, so the screen asks for exactly what the
 * API requires. The save goes through the same confirm step as a role or scope change.
 */
function PortfolioField({
  user,
  disabled,
  onSave,
  compact = false,
}: {
  user: UserAccount
  disabled: boolean
  onSave: (next: string) => void
  /** In a table cell the label and the hint sit in the column header instead. */
  compact?: boolean
}) {
  const [draft, setDraft] = useState(user.portfolio ?? "")
  useEffect(() => {
    setDraft(user.portfolio ?? "")
  }, [user.portfolio])
  const saved = user.portfolio ?? ""
  const changed = draft.trim() !== saved.trim() && draft.trim().length > 0
  return (
    <div>
      {!compact && (
        <label className="field-label" htmlFor={`portfolio-${user.id}`}>
          المحفظة
        </label>
      )}
      <div className="flex items-center gap-2">
        <input
          id={`portfolio-${user.id}`}
          aria-label={compact ? `محفظة ${user.username}` : undefined}
          dir="ltr"
          className={compact ? "field latin w-40" : "field latin"}
          maxLength={80}
          value={draft}
          disabled={disabled}
          spellCheck={false}
          autoComplete="off"
          onChange={(event) => setDraft(event.target.value)}
          placeholder="delta"
        />
        <Button
          type="button"
          variant="outline"
          disabled={!changed || disabled}
          onClick={() => onSave(draft.trim())}
        >
          حفظ
        </Button>
      </div>
      {!compact && (
        <p className="mt-1 text-[10px] leading-relaxed text-muted-foreground">
          الحساب يرى مواقع المحفظة التي تحمل المفتاح نفسه فقط.
        </p>
      )}
    </div>
  )
}

/**
 * The zone an officer or a contractor works in, edited where the account is.
 *
 * It sits under the scope because that is what it is: the second half of the account's scope.
 * Shown only for a role the server says needs one, and shown even when it is empty - an empty
 * field that says "لا منطقة" is how the administrator sees the fault and fixes it in place.
 */
function ZonePicker({
  user,
  zones,
  loading,
  canDrawZones,
  siteName,
  disabled,
  onSave,
  compact = false,
}: {
  user: UserAccount
  zones: SiteZones
  loading: boolean
  canDrawZones: boolean
  siteName: string | null
  disabled: boolean
  onSave: (next: string) => void
  /** In a table cell the label is carried by the column and the picker saves on choice. */
  compact?: boolean
}) {
  const saved = user.zone ?? ""
  if (loading)
    return (
      <p className="mt-2 text-[10px] text-muted-foreground">جارٍ قراءة مناطق الموقع من كاميراته…</p>
    )
  if (!zones.drawn)
    return (
      <div role="status" className="notice mt-2">
        <p className="text-[11px] leading-relaxed">{noZonesSentence(siteName, canDrawZones)}</p>
      </div>
    )
  return (
    <div className={compact ? "mt-2" : ""}>
      {!compact && (
        <label className="field-label" htmlFor={`zone-${user.id}`}>
          المنطقة
        </label>
      )}
      <Choice
        id={compact ? undefined : `zone-${user.id}`}
        label={`منطقة ${user.username}`}
        value={zoneIsDrawn(saved, zones) ? saved : ""}
        disabled={disabled}
        className={compact ? "w-44" : ""}
        onChange={(next) => {
          if (next && next !== saved) onSave(next)
        }}
      >
        {/* A zone the site does not draw is a fault on the account, so the picker states it and
            offers only zones that exist. Offering the old value back would read as a choice and
            hide the fault behind a control that looks settled. */}
        {!zoneIsDrawn(saved, zones) && (
          <option value="">
            {saved.trim() ? `«${saved.trim()}» غير مرسومة — اختر منطقة` : "اختر منطقة"}
          </option>
        )}
        {zones.names.map((name: string) => (
          <option key={name} value={name}>
            {name}
          </option>
        ))}
      </Choice>
      {!compact && (
        <p className="mt-1 text-[10px] leading-relaxed text-muted-foreground">
          {!saved.trim()
            ? "لا منطقة لهذا الحساب: لا يرى أي مخالفة ولا أي كاميرا حتى تُعيَّن."
            : zoneIsDrawn(saved, zones)
              ? "الحساب يرى مخالفات وكاميرات هذه المنطقة داخل موقعه فقط."
              : `المنطقة المسجَّلة «${saved.trim()}» غير مرسومة على كاميرات الموقع، فلا يرى الحساب شيئًا حتى تُستبدل بمنطقة موجودة.`}
        </p>
      )}
    </div>
  )
}

/**
 * A zone-requiring account with no zone, said as what it is.
 *
 * Fail-closed visibility is right and stays: the account sees nothing. What was wrong is that
 * it happened silently, so the administrator read an empty queue as "nothing to do". This is a
 * configuration error on the account, in the administrator's own list, with the field that
 * fixes it directly under it.
 */
function ZoneConfigurationError({
  username,
  roleLabelAr,
}: {
  username: string
  roleLabelAr: string
}) {
  return (
    <div role="alert" className="notice notice-error flex items-start gap-3 text-start">
      <TriangleAlert className="mt-0.5 size-4 shrink-0 text-destructive" aria-hidden="true" />
      <div className="min-w-0">
        <p className="text-xs font-semibold text-destructive">خطأ إعداد: حساب بلا منطقة</p>
        <p className="mt-1 text-[11px] leading-relaxed">{zoneConfigError(username, roleLabelAr)}</p>
      </div>
    </div>
  )
}

/** Below a tablet the table cannot show a role name without scrolling it out of view. */
function useWideLayout(): boolean {
  const [wide, setWide] = useState(() => window.matchMedia("(min-width: 768px)").matches)
  useEffect(() => {
    const query = window.matchMedia("(min-width: 768px)")
    const update = () => setWide(query.matches)
    query.addEventListener("change", update)
    return () => query.removeEventListener("change", update)
  }, [])
  return wide
}

/** A select with our own chevron: the browser's arrow reserves width the Arabic needs. */
function Choice({
  id,
  label,
  value,
  disabled,
  onChange,
  className = "",
  children,
}: {
  id?: string
  label: string
  value: string | number
  disabled: boolean
  onChange: (value: string) => void
  className?: string
  children: ReactNode
}) {
  return (
    <div className={`relative ${className}`}>
      <select
        id={id}
        className="field appearance-none !h-10 !w-full !ps-3 !pe-8 !text-[14px]"
        aria-label={label}
        value={value}
        disabled={disabled}
        onChange={(event) => onChange(event.target.value)}
      >
        {children}
      </select>
      <ChevronDown
        aria-hidden="true"
        className="pointer-events-none absolute inset-y-0 end-2 my-auto size-4 text-muted-foreground"
      />
    </div>
  )
}

export default function UsersPage({ refresh }: { refresh: () => Promise<void> }) {
  const query = useUsers()
  const wide = useWideLayout()
  const sites = useSites()
  // A zone is drawn on a camera, so the site's real zone names come from its cameras: the
  // server refuses a zone no camera carries, and a free-text field could only produce that 422.
  const cameras = useCameras()
  const cameraList = cameras.data ?? []
  const zoneQueries = useQueries({
    queries: cameraList.map((camera) => ({
      queryKey: ["camera-zones", camera.id],
      queryFn: () => getCameraZones(camera.id),
      staleTime: 60_000,
    })),
  })
  // Built from the query results directly rather than from the camera array, so the map is
  // stable across renders that do not change the data.
  const zonesByCamera = useMemo(() => {
    const found: Record<number, CameraZone[] | undefined> = {}
    for (const [index, camera] of (cameras.data ?? []).entries()) {
      found[camera.id] = zoneQueries[index]?.data
    }
    return found
    // The query list is rebuilt each render; its data is what matters here.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [cameras.data, zoneQueries.map((query) => query.data).join("|")])
  const zonesLoading = cameras.isPending || zoneQueries.some((query) => query.isPending)
  const me = useMe()
  const roles = useQuery({
    queryKey: ["roles"],
    queryFn: getRoles,
    staleTime: 300_000,
    retry: false,
  })
  const catalogue = useMemo(() => normaliseRoles(roles.data), [roles.data])
  // Which roles cannot exist without a zone is the server's answer, from the catalogue when it
  // carries it and from the permission table's scope column when it does not. No list here.
  const permissions = usePermissionTable()
  const assignable = useMemo(() => assignableRoles(catalogue), [catalogue])
  const createOptions = useMemo(() => createRoleOptions(catalogue), [catalogue])
  const siteList = sites.data ?? []
  // The accounts a site administrator has to fix: their role needs a zone, they have none, and
  // everything they were hired to see is invisible to them.
  const misconfigured = useMemo(
    () =>
      Array.isArray(query.data)
        ? query.data.filter((account) => missingZone(account, catalogue, permissions.data))
        : [],
    [query.data, catalogue, permissions.data],
  )
  const [open, setOpen] = useState(false)
  const [username, setUsername] = useState("")
  const [role, setRole] = useState("")
  // An account confined to one site creates accounts in that site and nowhere else, so the
  // form starts there and does not offer the choice at all.
  const ownSite = me.data?.site_id ?? null
  const [siteId, setSiteId] = useState<number | null>(ownSite)
  const [portfolio, setPortfolio] = useState("")
  const [zone, setZone] = useState("")
  const [issued, setIssued] = useState<IssuedAccount | null>(null)
  const [pending, setPending] = useState<Pending | null>(null)
  const [notice, setNotice] = useState("")
  const [copied, setCopied] = useState(false)
  const [copyError, setCopyError] = useState("")
  const catalogueReady = createOptions.length > 0
  // No catalogue, no role to hand out: the form says why rather than guessing a default.
  // No default. The list is ordered by the server's level, and the least senior role on this
  // installation is a service account: a default taken from the top of the list would hand a
  // person a machine identity for typing a username and pressing the button. The role is
  // chosen, not inherited, so an unattended click cannot create the wrong kind of account.
  const chosenRole = role
  // Asked of the catalogue after the role is known: reading it above the declaration is a
  // temporal-dead-zone ReferenceError, which unmounts the whole console - it did, on the
  // first deploy of this change.
  const chosenRoleNeedsPortfolio = Boolean(
    catalogue.find((option) => option.key === chosenRole)?.requires_portfolio,
  )
  // A zone is the second half of the scope, so the form asks for it exactly when the role needs
  // one, and asks for a site when the role cannot exist without one.
  const chosenRoleNeedsZone = roleNeedsZone(chosenRole, catalogue, permissions.data) === true
  const chosenRoleNeedsSite = roleNeedsSite(chosenRole, catalogue, permissions.data)
  // A role that needs a site cannot be created without one, so the form shows the first site
  // rather than a scope the API refuses. Derived, not written into state: the value the form
  // sends is the value on screen.
  const effectiveSiteId =
    siteId ?? (chosenRoleNeedsSite && ownSite === null ? (siteList[0]?.id ?? null) : null)
  const zoneKnown = zoneRequirementKnown(catalogue, permissions.data)
  /** Whether the server says this account's role needs a zone. */
  /** The zones of the site a row belongs to, read from that site's cameras. */
  const zonesFor = (siteId: number | null) => siteZoneNames(cameraList, zonesByCamera, siteId)
  const siteNameOf = (siteId: number | null) =>
    siteList.find((site) => site.id === siteId)?.name ?? null
  // Zones are drawn on cameras by a role that owns the geometry, not the accounts.
  const canDrawZones = Boolean(me.data && canDo(me.data, "manage_zones"))
  const needsZone = (user: UserAccount) =>
    roleNeedsZone(user.role, catalogue, permissions.data) === true
  // Accounts whose zone the site no longer draws: a second, quieter way to see nothing. Only
  // decided once the zone names have arrived, so no row is called faulty while they load.
  const undrawnZone =
    !zonesLoading && Array.isArray(query.data)
      ? query.data.filter((account) => {
          const zone = (account.zone ?? "").trim()
          if (!zone || !needsZone(account)) return false
          const siteZones = zonesFor(account.site_id ?? null)
          return siteZones.drawn && !zoneIsDrawn(zone, siteZones)
        })
      : []
  const catalogueIssue = catalogueFallbackReason(roles.error)
  // A 200 whose body is not a list of roles is a broken answer, not a missing route.
  const catalogueBroken = catalogueIsBroken(roles.data)

  const create = useMutation({
    mutationFn: () =>
      createUser(
        username.trim(),
        chosenRole,
        effectiveSiteId,
        portfolio.trim() || null,
        chosenRoleNeedsZone ? zone.trim() || null : null,
      ),
    onSuccess: async (data) => {
      setOpen(false)
      setUsername("")
      setRole("")
      setSiteId(ownSite)
      setPortfolio("")
      setZone("")
      setIssued(data)
      setNotice(`أُنشئ حساب «${data.username}» بدور «${roleLabel(catalogue, data.role)}».`)
      await refresh()
    },
  })
  const change = useMutation({
    mutationFn: (action: Exclude<Pending, { kind: "reset" }>) => {
      if (action.kind === "role") return updateUser(action.user.id, { role: action.next })
      if (action.kind === "scope") return updateUser(action.user.id, { site_id: action.next })
      if (action.kind === "portfolio") return updateUser(action.user.id, { portfolio: action.next })
      if (action.kind === "zone") return updateUser(action.user.id, { zone: action.next || null })
      return updateUser(action.user.id, { is_active: action.next })
    },
    onSuccess: async (_data, action) => {
      setPending(null)
      if (action.kind === "role")
        setNotice(
          `تم تغيير دور «${action.user.username}» إلى «${roleLabel(catalogue, action.next)}».`,
        )
      else if (action.kind === "scope")
        setNotice(
          `تم تحديث نطاق «${action.user.username}» إلى «${scopeLabel(action.next, siteList)}».`,
        )
      else if (action.kind === "portfolio")
        setNotice(`تم تحديث محفظة «${action.user.username}» إلى «${action.next}».`)
      else if (action.kind === "zone")
        setNotice(`تم تعيين منطقة «${action.user.username}» إلى «${action.next}».`)
      else
        setNotice(
          action.next
            ? `تم تفعيل «${action.user.username}»، ويستطيع الدخول بكلمة مروره الحالية.`
            : `تم تعطيل «${action.user.username}»، وأُلغيت جلساته الحالية.`,
        )
      await refresh()
    },
  })
  const password = useMutation({
    mutationFn: (user: UserAccount) => resetUserPassword(user.id),
    onSuccess: async (data, user) => {
      setPending(null)
      setIssued(data)
      setNotice(`أُصدرت كلمة مرور مؤقتة لـ «${user.username}».`)
      await refresh()
    },
  })
  const actionError = pending?.kind === "reset" ? password.error : change.error
  const actionPending = pending?.kind === "reset" ? password.isPending : change.isPending

  function closeIssued() {
    setIssued(null)
    setCopied(false)
    setCopyError("")
  }

  async function copyPassword() {
    if (!issued) return
    setCopyError("")
    try {
      await navigator.clipboard.writeText(issued.initial_password)
      setCopied(true)
    } catch {
      setCopied(false)
      setCopyError("تعذّر النسخ من المتصفح؛ حدّد كلمة المرور يدويًا ثم انسخها.")
    }
  }

  /**
   * A role the catalogue does not list is still the role the account has: the control must
   * show it, or the screen would quietly claim the account holds some other role.
   */
  function roleOptionsFor(current: string) {
    return (
      <>
        {!assignable.some((option) => option.key === current) && (
          <option value={current}>{roleLabel(catalogue, current)}</option>
        )}
        {assignable.map((option) => (
          <option key={option.key} value={option.key}>
            {option.label_ar}
          </option>
        ))}
      </>
    )
  }

  /**
   * The scope control lists the sites it knows about. An account confined to a site that is
   * not in that list (a fresh install, a site deleted while the page was open, /sites down)
   * must still show the site it is confined to, or the screen claims it is unscoped.
   */
  function scopeOptions(user: UserAccount) {
    const confined =
      user.site_id !== null &&
      user.site_id !== undefined &&
      !siteList.some((site) => site.id === user.site_id)
    return (
      <>
        {confined && (
          <option value={user.site_id ?? ""}>{scopeLabel(user.site_id, siteList)}</option>
        )}
        <option value="">كل المواقع</option>
        {siteList.map((site) => (
          <option key={site.id} value={site.id}>
            {site.name}
          </option>
        ))}
      </>
    )
  }

  /**
   * Editing an account needs to know which row is the signed-in one. While /auth/me is in
   * flight or has failed that is unknown, so no row gets a control that could act on the
   * admin's own account: the API refuses self-demotion but not a self password reset.
   */
  function rowActions(user: UserAccount) {
    if (!canEditAccount(me.data, user))
      return (
        <p className="max-w-44 whitespace-normal text-[10px] leading-relaxed text-muted-foreground">
          {me.data
            ? "لا يمكن تعديل حسابك من هنا."
            : me.isError
              ? "تعذّر التحقق من حسابك؛ أعد تحميل الصفحة قبل تعديل أي حساب."
              : "بانتظار التحقق من حسابك…"}
        </p>
      )
    return (
      <div className="flex flex-wrap gap-2">
        <Button
          size="sm"
          variant="outline"
          onClick={() => {
            password.reset()
            setPending({ kind: "reset", user })
          }}
        >
          <KeyRound />
          إعادة تعيين
        </Button>
        <Button
          size="sm"
          variant="ghost"
          onClick={() => {
            change.reset()
            setPending({ kind: "status", user, next: !user.is_active })
          }}
        >
          {user.is_active ? "تعطيل" : "تفعيل"}
        </Button>
      </div>
    )
  }

  function body() {
    if (query.isPending) return <Loading label="جارٍ تحميل الحسابات…" />
    if (query.isError) return <ErrorPanel error={query.error} retry={() => void query.refetch()} />
    // A body that is not a list is a broken answer, not an installation without accounts.
    if (!Array.isArray(query.data))
      return (
        <ErrorPanel
          error="تعذّر قراءة قائمة الحسابات من الخادم: الرد ليس قائمة حسابات. أعد المحاولة، وإن تكرر راجع سجل الخادم."
          retry={() => void query.refetch()}
        />
      )
    if (!query.data.length)
      return (
        <Empty
          icon={<UserRound />}
          title="لا توجد حسابات بعد"
          description="لم يُرجع الخادم أي حساب. أضف أول مستخدم من الزر أعلى الصفحة، أو أعد تحميل القائمة إذا كان الحساب قد أُنشئ للتو."
        />
      )
    if (!wide)
      return (
        <div className="divide-y divide-border">
          {query.data.map((user) => {
            const isSelf = me.data?.id === user.id
            return (
              <article key={user.id} className="space-y-4 p-5">
                <div className="flex items-start justify-between gap-3">
                  <div className="flex items-center gap-3">
                    <span className="metric-icon !size-8">
                      <ShieldCheck />
                    </span>
                    <span className="flex flex-col">
                      <span dir="ltr" className="latin text-xs text-foreground">
                        {user.username}
                      </span>
                      {isSelf && <span className="text-[10px] text-muted-foreground">حسابك</span>}
                    </span>
                  </div>
                  <span className={`badge ${user.is_active ? "badge-success" : ""}`}>
                    <span className="status-dot" />
                    {user.is_active ? "نشط" : "معطّل"}
                  </span>
                </div>
                {missingZone(user, catalogue, permissions.data) && (
                  <ZoneConfigurationError
                    username={user.username}
                    roleLabelAr={roleLabel(catalogue, user.role)}
                  />
                )}
                <div>
                  <label className="field-label" htmlFor={`role-${user.id}`}>
                    الدور
                  </label>
                  {!canEditAccount(me.data, user) ? (
                    <div className="text-xs text-foreground">
                      {roleLabel(catalogue, user.role)}
                      <span className="mt-1 block text-[10px] text-muted-foreground">
                        {isSelf ? "دور حسابك لا يُغيَّر من هنا" : "دور المدير يُدار من أداة الخادم"}
                      </span>
                    </div>
                  ) : (
                    <Choice
                      id={`role-${user.id}`}
                      label={`دور ${user.username}`}
                      value={user.role}
                      disabled={actionPending || !catalogueReady}
                      onChange={(next) => {
                        if (next === user.role) return
                        change.reset()
                        setPending({ kind: "role", user, next })
                      }}
                    >
                      {roleOptionsFor(user.role)}
                    </Choice>
                  )}
                </div>
                <div>
                  <label className="field-label" htmlFor={`scope-${user.id}`}>
                    النطاق
                  </label>
                  {!canEditAccount(me.data, user) ? (
                    <p className="text-xs text-muted-foreground">
                      {scopeLabel(user.site_id, siteList)}
                    </p>
                  ) : (
                    <Choice
                      id={`scope-${user.id}`}
                      label={`نطاق ${user.username}`}
                      value={
                        user.site_id === null || user.site_id === undefined ? "" : user.site_id
                      }
                      disabled={actionPending || sites.isPending || sites.isError}
                      onChange={(value) => {
                        const next = value === "" ? null : Number(value)
                        const current =
                          user.site_id === null || user.site_id === undefined ? null : user.site_id
                        if (next === current) return
                        change.reset()
                        setPending({ kind: "scope", user, next })
                      }}
                    >
                      {scopeOptions(user)}
                    </Choice>
                  )}
                </div>
                {needsZone(user) && (
                  <div>
                    {canEditAccount(me.data, user) ? (
                      <ZonePicker
                        key={`zone-${user.id}-${user.zone ?? ""}`}
                        user={user}
                        zones={zonesFor(user.site_id ?? null)}
                        loading={zonesLoading}
                        canDrawZones={canDrawZones}
                        siteName={siteNameOf(user.site_id ?? null)}
                        disabled={actionPending}
                        onSave={(next) => {
                          if (next === (user.zone ?? "")) return
                          change.reset()
                          setPending({ kind: "zone", user, next })
                        }}
                      />
                    ) : (
                      <>
                        <span className="field-label">المنطقة</span>
                        <p className="text-xs text-foreground">{user.zone?.trim() || "لا منطقة"}</p>
                      </>
                    )}
                  </div>
                )}
                {Boolean(
                  catalogue.find((option) => option.key === user.role)?.requires_portfolio,
                ) && (
                  <div>
                    {canEditAccount(me.data, user) ? (
                      <PortfolioField
                        user={user}
                        disabled={actionPending}
                        onSave={(next) => {
                          if (next === (user.portfolio ?? "")) return
                          change.reset()
                          setPending({ kind: "portfolio", user, next })
                        }}
                      />
                    ) : (
                      <>
                        <span className="field-label">المحفظة</span>
                        <p className="text-xs text-foreground">{user.portfolio || "غير محددة"}</p>
                      </>
                    )}
                  </div>
                )}
                <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border pt-3">
                  <span className="text-[10px] text-muted-foreground">
                    أُنشئ في {formatDate(user.created_at)}
                    {user.must_change_password && " · تغيير كلمة المرور مطلوب"}
                  </span>
                  {rowActions(user)}
                </div>
              </article>
            )
          })}
        </div>
      )
    return (
      <div className="overflow-x-auto">
        <table className="event-table">
          <thead>
            <tr>
              <th scope="col">المستخدم</th>
              <th scope="col">الدور</th>
              <th scope="col">النطاق</th>
              <th scope="col">المحفظة</th>
              <th scope="col">الحالة</th>
              <th scope="col">الإجراءات</th>
            </tr>
          </thead>
          <tbody>
            {query.data.map((user) => {
              const isSelf = me.data?.id === user.id
              return (
                <Fragment key={user.id}>
                  <tr>
                    <td className="whitespace-normal">
                      <div className="flex items-center gap-3">
                        <span className="metric-icon !size-8">
                          <ShieldCheck />
                        </span>
                        <span className="flex max-w-44 flex-col">
                          <span dir="ltr" className="latin break-all text-xs text-foreground">
                            {user.username}
                          </span>
                          {/* The creation date costs a column of its own and buys nothing:
                              it belongs with the account, not beside it. */}
                          <span className="text-[10px] text-muted-foreground">
                            {isSelf ? "حسابك · " : ""}أُنشئ في {formatDate(user.created_at)}
                          </span>
                        </span>
                      </div>
                    </td>
                    <td>
                      {!canEditAccount(me.data, user) ? (
                        <div className="flex flex-col gap-1">
                          <span className="badge w-fit">{roleLabel(catalogue, user.role)}</span>
                          <span className="max-w-44 whitespace-normal text-[10px] leading-relaxed text-muted-foreground">
                            {isSelf
                              ? "دور حسابك لا يُغيَّر من هنا"
                              : "دور المدير يُدار من أداة الخادم"}
                          </span>
                        </div>
                      ) : (
                        <Choice
                          label={`دور ${user.username}`}
                          value={user.role}
                          disabled={actionPending || !catalogueReady}
                          className="w-48"
                          onChange={(next) => {
                            if (next === user.role) return
                            change.reset()
                            setPending({ kind: "role", user, next })
                          }}
                        >
                          {roleOptionsFor(user.role)}
                        </Choice>
                      )}
                    </td>
                    <td>
                      {!canEditAccount(me.data, user) ? (
                        <span className="inline-block max-w-44 whitespace-normal text-xs leading-relaxed text-muted-foreground">
                          {scopeLabel(user.site_id, siteList)}
                        </span>
                      ) : (
                        <Choice
                          label={`نطاق ${user.username}`}
                          value={
                            user.site_id === null || user.site_id === undefined ? "" : user.site_id
                          }
                          disabled={actionPending || sites.isPending || sites.isError}
                          className="w-56"
                          onChange={(value) => {
                            const next = value === "" ? null : Number(value)
                            const current =
                              user.site_id === null || user.site_id === undefined
                                ? null
                                : user.site_id
                            if (next === current) return
                            change.reset()
                            setPending({ kind: "scope", user, next })
                          }}
                        >
                          {scopeOptions(user)}
                        </Choice>
                      )}
                      {needsZone(user) &&
                        (canEditAccount(me.data, user) ? (
                          <ZonePicker
                            key={`zone-${user.id}-${user.zone ?? ""}`}
                            compact
                            user={user}
                            zones={zonesFor(user.site_id ?? null)}
                            loading={zonesLoading}
                            canDrawZones={canDrawZones}
                            siteName={siteNameOf(user.site_id ?? null)}
                            disabled={actionPending}
                            onSave={(next) => {
                              if (next === (user.zone ?? "")) return
                              change.reset()
                              setPending({ kind: "zone", user, next })
                            }}
                          />
                        ) : (
                          <p className="mt-2 max-w-44 whitespace-normal text-[10px] leading-relaxed text-muted-foreground">
                            المنطقة: {user.zone?.trim() || "لا منطقة"}
                          </p>
                        ))}
                    </td>
                    <td>
                      {catalogue.find((option) => option.key === user.role)?.requires_portfolio ? (
                        canEditAccount(me.data, user) ? (
                          <PortfolioField
                            compact
                            user={user}
                            disabled={actionPending}
                            onSave={(next) => {
                              if (next === (user.portfolio ?? "")) return
                              change.reset()
                              setPending({ kind: "portfolio", user, next })
                            }}
                          />
                        ) : (
                          <span dir="ltr" className="latin text-xs text-foreground">
                            {user.portfolio || "غير محددة"}
                          </span>
                        )
                      ) : (
                        <span className="text-xs text-muted-foreground">—</span>
                      )}
                    </td>
                    <td>
                      <span className={`badge ${user.is_active ? "badge-success" : ""}`}>
                        <span className="status-dot" />
                        {user.is_active ? "نشط" : "معطّل"}
                      </span>
                      {user.must_change_password && (
                        <p className="mt-2 text-[10px] text-muted-foreground">
                          تغيير كلمة المرور مطلوب
                        </p>
                      )}
                    </td>
                    <td className="min-w-[132px] whitespace-normal">{rowActions(user)}</td>
                  </tr>
                  {missingZone(user, catalogue, permissions.data) && (
                    <tr>
                      <td colSpan={6} className="whitespace-normal">
                        <ZoneConfigurationError
                          username={user.username}
                          roleLabelAr={roleLabel(catalogue, user.role)}
                        />
                      </td>
                    </tr>
                  )}
                  {undrawnZone.includes(user) && (
                    <tr>
                      <td colSpan={6} className="whitespace-normal">
                        <p role="alert" className="notice notice-error text-[11px] leading-relaxed">
                          {unknownZoneSentence(
                            user.username,
                            (user.zone ?? "").trim(),
                            siteNameOf(user.site_id ?? null),
                          )}
                        </p>
                      </td>
                    </tr>
                  )}
                </Fragment>
              )
            })}
          </tbody>
        </table>
      </div>
    )
  }

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div className="space-y-1">
          <p className="text-xs leading-relaxed text-muted-foreground">
            كل حساب يدخل باسمه وكلمة مروره، ويصل إلى ما يسمح به دوره ونطاقه فقط.
          </p>
          {query.data && (
            <p className="text-[10px] text-muted-foreground">{userCountLabel(query.data.length)}</p>
          )}
        </div>
        <Button
          onClick={() => {
            create.reset()
            setOpen(true)
          }}
        >
          <Plus />
          إضافة مستخدم
        </Button>
      </div>

      <section aria-labelledby="roles-legend-title" className="panel p-5 sm:p-6">
        <h2 id="roles-legend-title" className="text-sm font-semibold text-foreground">
          الأدوار وما يسمح به كل دور
        </h2>
        <div className="mt-4 grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
          {catalogue.map((option) => (
            <div key={option.key} className="rounded-lg border border-border p-4">
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <span className="text-xs font-medium text-foreground">{option.label_ar}</span>
                {option.label_en && (
                  <span dir="ltr" className="latin text-[10px] text-muted-foreground">
                    {option.label_en}
                  </span>
                )}
              </div>
              {roleDescription(catalogue, option.key) && (
                <p className="mt-2 text-[11px] leading-relaxed text-muted-foreground">
                  {roleDescription(catalogue, option.key)}
                </p>
              )}
            </div>
          ))}
        </div>
        {(catalogueIssue === "failed" ||
          catalogueBroken ||
          (roles.isSuccess && !catalogue.length)) && (
          <p className="mt-4 text-[10px] leading-relaxed text-muted-foreground">
            تعذّر تحميل قائمة الأدوار من الخادم، فلا تُعرض أدوار ولا يمكن تعديل أي دور حتى تُحمّل.
            أعد تحميل الصفحة.
          </p>
        )}
      </section>

      {notice && (
        <p role="status" aria-live="polite" className="notice">
          {notice}
        </p>
      )}

      {sites.isError && (
        <p role="alert" className="notice notice-error">
          تعذّر تحميل قائمة المواقع، فلا يمكن تغيير نطاق أي حساب الآن. النطاق المعروض لكل حساب هو ما
          يقرؤه الخادم.
        </p>
      )}

      {misconfigured.length > 0 && (
        // A site administrator scanning the list has to meet this before the table, not by
        // reading each row: these accounts are invisible to themselves until someone fixes them.
        <p role="alert" className="notice notice-error">
          <strong className="text-foreground">
            خطأ إعداد في {userCountLabel(misconfigured.length)}:
          </strong>{" "}
          {misconfigured.map((account) => `«${account.username}»`).join("، ")} — الدور يحتاج منطقة
          ولم تُعيَّن له منطقة، فلا يرى الحساب أي مخالفة ولا أي كاميرا، وطابوره يظهر فارغًا كأنه لا
          عمل عليه. عيّن المنطقة لكل حساب منهم من عمود «النطاق» في صفه.
        </p>
      )}
      {undrawnZone.length > 0 && (
        // The quietest version of the same fault: the account has a zone, and no camera draws it.
        <p role="alert" className="notice notice-error">
          <strong className="text-foreground">
            خطأ إعداد في {userCountLabel(undrawnZone.length)}:
          </strong>{" "}
          {undrawnZone.map((account) => `«${account.username}»`).join("، ")} — المنطقة المعيَّنة لكل
          منهم غير مرسومة على كاميرات موقعه، فلا يرى الحساب أي مخالفة ولا أي كاميرا، وطابوره يظهر
          فارغًا كأنه لا عمل عليه. اختر لهم منطقة موجودة من عمود «النطاق» في صفوفهم.
        </p>
      )}
      {!zoneKnown && (
        <p className="notice">
          تعذّر التحقق من متطلبات المنطقة من الخادم، فلا يُعرض خطأ إعداد لأي حساب الآن. أعد تحميل
          الصفحة بعد لحظات.
        </p>
      )}

      <div className="panel overflow-hidden">{body()}</div>

      <p className="text-[10px] leading-relaxed text-muted-foreground">
        إنشاء مدير إضافي محصور بأداة إدارة الحسابات المحلية. تغيير الدور أو تعطيل الحساب يلغي جلساته
        الحالية. التعطيل يوقف الدخول ولا يحذف الحساب ولا سجل عمله.
      </p>

      <Modal
        open={open}
        onClose={() => {
          if (!create.isPending) setOpen(false)
        }}
        title="إصدار حساب جديد"
        description="تُولّد كلمة مرور مؤقتة ويُلزم المستخدم بتغييرها عند أول دخول."
      >
        <form
          className="space-y-5"
          onSubmit={(event) => {
            event.preventDefault()
            create.mutate()
          }}
        >
          <div>
            <label className="field-label" htmlFor="new-username">
              اسم المستخدم
            </label>
            <input
              id="new-username"
              dir="ltr"
              className="field latin"
              value={username}
              required
              minLength={3}
              maxLength={100}
              pattern="[A-Za-z0-9_.\-]+"
              autoComplete="off"
              spellCheck={false}
              onChange={(event) => setUsername(event.target.value)}
              placeholder="safety.supervisor"
              aria-describedby="new-username-hint"
            />
            <p id="new-username-hint" className="mt-2 text-[10px] text-muted-foreground">
              حروف لاتينية وأرقام ونقطة أو شرطة فقط، بلا مسافات.
            </p>
          </div>
          <div>
            <label className="field-label" htmlFor="new-role">
              الدور
            </label>
            <select
              id="new-role"
              className="field"
              value={chosenRole}
              required
              disabled={!catalogueReady}
              onChange={(event) => setRole(event.target.value)}
            >
              {/* A placeholder, not a default: nothing is chosen until someone chooses. */}
              <option value="" disabled>
                اختر الدور
              </option>
              {createOptions.map((option) => (
                <option key={option.key} value={option.key}>
                  {option.label_ar}
                </option>
              ))}
            </select>
            {roleDescription(catalogue, chosenRole) && (
              <p className="mt-2 text-[10px] leading-relaxed text-muted-foreground">
                {roleDescription(catalogue, chosenRole)}
              </p>
            )}
          </div>
          {/* The server says which roles are meaningless without a portfolio, so the form asks
              for one exactly then: a portfolio owner with no portfolio reads no site at all. */}
          {chosenRoleNeedsPortfolio && (
            <div>
              <label className="field-label" htmlFor="new-portfolio">
                المحفظة
              </label>
              <input
                id="new-portfolio"
                dir="ltr"
                className="field latin"
                value={portfolio}
                required
                maxLength={80}
                autoComplete="off"
                spellCheck={false}
                onChange={(event) => setPortfolio(event.target.value)}
                placeholder="delta"
                aria-describedby="new-portfolio-hint"
              />
              <p
                id="new-portfolio-hint"
                className="mt-2 text-[10px] leading-relaxed text-muted-foreground"
              >
                مفتاح المحفظة الذي يحمل الموقع نفسه؛ الحساب يرى مواقع المحفظة فقط.
              </p>
            </div>
          )}
          {chosenRoleNeedsZone && (
            <div>
              <label className="field-label" htmlFor="new-zone">
                المنطقة
              </label>
              {zonesLoading ? (
                <p className="text-[10px] text-muted-foreground">جارٍ قراءة مناطق الموقع…</p>
              ) : zonesFor(effectiveSiteId).drawn ? (
                <>
                  <select
                    id="new-zone"
                    className="field"
                    required
                    value={zone}
                    onChange={(event) => setZone(event.target.value)}
                    aria-describedby="new-zone-hint"
                  >
                    <option value="">اختر منطقة</option>
                    {zonesFor(effectiveSiteId).names.map((name) => (
                      <option key={name} value={name}>
                        {name}
                      </option>
                    ))}
                  </select>
                  <p
                    id="new-zone-hint"
                    className="mt-2 text-[10px] leading-relaxed text-muted-foreground"
                  >
                    الدور يحتاج منطقة داخل موقعه: بلا منطقة لا يرى الحساب أي مخالفة ولا أي كاميرا،
                    وطابوره يظهر فارغًا.
                  </p>
                </>
              ) : (
                <div role="status" className="notice">
                  <p className="text-[11px] leading-relaxed">
                    {noZonesSentence(siteNameOf(effectiveSiteId), canDrawZones)}
                  </p>
                </div>
              )}
            </div>
          )}
          <div>
            <label className="field-label" htmlFor="new-scope">
              نطاق الحساب
            </label>
            <select
              id="new-scope"
              className="field"
              value={effectiveSiteId === null ? "" : effectiveSiteId}
              disabled={ownSite !== null}
              onChange={(event) =>
                setSiteId(event.target.value === "" ? null : Number(event.target.value))
              }
            >
              {/* An account confined to one site cannot widen anyone else: the only scope it
                  can hand out is its own, so that is the only one the form shows. */}
              {ownSite === null && !chosenRoleNeedsSite && <option value="">كل المواقع</option>}
              {siteList
                .filter((site) => ownSite === null || site.id === ownSite)
                .map((site) => (
                  <option key={site.id} value={site.id}>
                    {site.name}
                  </option>
                ))}
            </select>
            <p className="mt-2 text-[10px] leading-relaxed text-muted-foreground">
              اختيار موقع يقصر الحساب على كاميراته وأحداثه وأدلته.
            </p>
          </div>
          <InlineError error={create.error ? userErrorMessage(create.error) : null} />
          <Button
            className="w-full"
            type="submit"
            disabled={
              create.isPending ||
              !catalogueReady ||
              !chosenRole ||
              (chosenRoleNeedsSite && effectiveSiteId === null) ||
              (chosenRoleNeedsZone && !zone.trim())
            }
          >
            {create.isPending && <Loader2 />}إصدار الحساب
          </Button>
        </form>
      </Modal>

      <Modal
        open={pending !== null}
        onClose={() => {
          if (!actionPending) setPending(null)
        }}
        title={pending ? pendingTitle(pending) : ""}
        description={pending ? pendingSentence(pending, catalogue, siteList) : ""}
      >
        <InlineError error={actionError ? userErrorMessage(actionError) : null} />
        <div className="flex justify-end gap-2">
          <Button variant="outline" disabled={actionPending} onClick={() => setPending(null)}>
            إلغاء
          </Button>
          <Button
            variant={pending?.kind === "status" && !pending.next ? "destructive" : "default"}
            disabled={actionPending}
            onClick={() => {
              if (!pending) return
              if (pending.kind === "reset") password.mutate(pending.user)
              else change.mutate(pending)
            }}
          >
            {actionPending && <Loader2 />}
            {pending ? pendingConfirmLabel(pending) : ""}
          </Button>
        </div>
      </Modal>

      <Modal
        open={issued !== null}
        onClose={closeIssued}
        title="بيانات الدخول المؤقتة"
        description="تظهر كلمة المرور هنا مرة واحدة فقط. سلّمها للمستخدم عبر قناة آمنة قبل إغلاق النافذة."
      >
        {issued && (
          <div className="space-y-4">
            <dl className="space-y-2">
              <div className="flex items-baseline justify-between gap-3">
                <dt className="text-xs text-muted-foreground">اسم المستخدم</dt>
                <dd dir="ltr" className="latin text-xs text-foreground">
                  {issued.username}
                </dd>
              </div>
              <div className="flex items-baseline justify-between gap-3">
                <dt className="text-xs text-muted-foreground">الدور</dt>
                <dd className="text-xs text-foreground">{roleLabel(catalogue, issued.role)}</dd>
              </div>
              <div className="flex items-baseline justify-between gap-3">
                <dt className="text-xs text-muted-foreground">النطاق</dt>
                <dd className="text-xs text-foreground">{scopeLabel(issued.site_id, siteList)}</dd>
              </div>
            </dl>
            <div>
              <p className="field-label" id="issued-password-label">
                كلمة المرور المؤقتة
              </p>
              <div className="flex items-center gap-2">
                <code
                  dir="ltr"
                  aria-labelledby="issued-password-label"
                  className="block min-w-0 flex-1 select-all break-all rounded-lg border border-border bg-muted p-3 text-center text-sm text-foreground"
                >
                  {issued.initial_password}
                </code>
                <Button
                  type="button"
                  variant="outline"
                  size="icon"
                  aria-label="نسخ كلمة المرور"
                  onClick={() => void copyPassword()}
                >
                  {copied ? <Check /> : <Copy />}
                </Button>
              </div>
              <p
                role="status"
                aria-live="polite"
                className="mt-2 text-[10px] text-muted-foreground"
              >
                {copied ? "تم نسخ كلمة المرور إلى الحافظة." : "انسخها الآن؛ لن تُعرض مرة أخرى."}
              </p>
              {copyError && (
                <p role="alert" className="notice notice-error mt-2">
                  {copyError}
                </p>
              )}
            </div>
            <p className="notice">
              سيُطلب تغيير كلمة المرور فور تسجيل الدخول. لا تشارك هذه البيانات في قنوات عامة.
            </p>
            <Button className="w-full" onClick={closeIssued}>
              تم تسليم البيانات بأمان
            </Button>
          </div>
        )}
      </Modal>
    </div>
  )
}
