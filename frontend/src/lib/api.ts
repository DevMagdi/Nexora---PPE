import axios from "axios"
import type {
  AccountSession,
  AlertFailureSummary,
  AlertSoundEntry,
  AlertSoundPayload,
  AlertSoundSettings,
  AuditChainVerdict,
  AuditLogEntry,
  AuditLogPage,
  Camera,
  CameraCreatePayload,
  CameraUpdatePayload,
  DashboardData,
  DetectionState,
  ImageResult,
  IssuedAccount,
  LoginResponse,
  MeResponse,
  PermissionTable,
  RangeKey,
  RuleKey,
  Site,
  SitePayload,
  SystemMeta,
  UserAccount,
  Violation,
  ZoneKind,
  VestColour,
  CameraZone,
  ZoneWindowInput,
  ViolationClosePayload,
  ViolationFilters,
  ViolationListResponse,
  ViolationQueue,
  ViolationReopenPayload,
} from "@/types"

export const api = axios.create({ baseURL: "/api/v1", timeout: 30_000, withCredentials: true })

// Every write echoes the CSRF token the server handed this page. The cookie is readable by
// our own scripts on purpose (the page has to send it back); another origin cannot read it.
api.interceptors.request.use((config) => {
  const method = (config.method ?? "get").toLowerCase()
  if (["post", "put", "patch", "delete"].includes(method)) {
    const match = document.cookie.match(/(?:^|;\s*)csrf_token=([^;]*)/)
    if (match?.[1]) config.headers.set("X-CSRF-Token", decodeURIComponent(match[1]))
  }
  return config
})

api.interceptors.response.use(
  (response) => response,
  (error) => {
    if (error?.response?.status === 401 && !String(error?.config?.url).startsWith("/auth/"))
      window.location.assign("/")
    return Promise.reject(error)
  },
)

export async function me(): Promise<MeResponse> {
  return (await api.get("/auth/me")).data
}
export async function login(
  username: string,
  password: string,
  totpCode?: string,
): Promise<LoginResponse> {
  const body = new URLSearchParams({ username, password })
  if (totpCode) body.set("totp_code", totpCode)
  return (await api.post("/auth/login", body)).data
}
/** Confirm the authenticator an admin or supervisor was just given the seed for. */
export async function enrolTotp(code: string): Promise<LoginResponse> {
  return (await api.post("/auth/totp/enrol", { code })).data
}
export async function getSessions(): Promise<AccountSession[]> {
  return (await api.get("/auth/sessions")).data
}
export async function revokeSession(id: string): Promise<void> {
  await api.delete(`/auth/sessions/${id}`)
}
export async function logout(): Promise<void> {
  await api.post("/auth/logout")
}
export async function changePassword(
  currentPassword: string,
  newPassword: string,
): Promise<LoginResponse> {
  return (
    await api.post("/auth/change-password", {
      current_password: currentPassword,
      new_password: newPassword,
    })
  ).data
}
export async function refreshMediaSession(): Promise<void> {
  await api.post("/auth/media-token")
}
export async function getHealth(): Promise<{ status: string }> {
  return (await api.get("/health")).data
}
/**
 * Readiness, not liveness: it answers with the dependency that is down, which is the difference
 * between a dead process, a dead database and one unreadable table on a screen.
 */
export interface Readiness {
  status: string
  database?: string
}
export async function getReadiness(): Promise<Readiness> {
  try {
    return (await api.get("/ready")).data
  } catch (error) {
    // A not-ready answer is a body, not a silence: 503 carries the dependency that is down, and
    // the console needs that sentence more than it needs the status code.
    const body = axios.isAxiosError(error)
      ? (error.response?.data as Readiness | undefined)
      : undefined
    if (body?.status) return body
    throw error
  }
}
export async function getSystemMeta(): Promise<SystemMeta> {
  return (await api.get("/meta/system")).data
}
/**
 * Whether this deployment can detect at all.
 *
 * `/meta/ppe-classes` answers every signed-in account, unlike `/meta/system`, which is gated on
 * one capability. The screens that offer detection work - the analysis screen and live
 * monitoring - are read by roles that do not hold it, and a control gated on an answer the
 * account cannot fetch is a control that never turns itself off.
 */
export interface CapabilityReport {
  detection?: DetectionState
  rules_that_cannot_alert?: RuleKey[] | null
  checkpoint_filename?: string | null
}
export async function getCapabilityReport(): Promise<CapabilityReport> {
  return (await api.get("/meta/ppe-classes")).data
}
/** The server's permission table: the roles, and the scope each one needs. */
export async function getPermissionTable(): Promise<PermissionTable> {
  return (await api.get("/meta/permissions")).data
}
export async function getCameras(): Promise<Camera[]> {
  return (await api.get("/cameras")).data
}
export async function createCamera(payload: CameraCreatePayload): Promise<Camera> {
  return (await api.post("/cameras", payload)).data
}
export async function updateCamera(id: number, payload: CameraUpdatePayload): Promise<Camera> {
  return (await api.put(`/cameras/${id}`, payload)).data
}
export async function deleteCamera(id: number): Promise<void> {
  await api.delete(`/cameras/${id}`)
}
export async function startCamera(id: number): Promise<void> {
  await refreshMediaSession()
  await api.post(`/cameras/${id}/start`)
}
export async function stopCamera(id: number): Promise<void> {
  await api.post(`/cameras/${id}/stop`)
}
export async function getCameraZones(id: number): Promise<CameraZone[]> {
  return (await api.get(`/cameras/${id}/zones`)).data
}
export async function createCameraZone(
  id: number,
  payload: {
    name: string
    kind: ZoneKind
    polygon: number[][]
    window?: ZoneWindowInput | null
    vest_colour?: VestColour | null
    vest_tolerance_degrees?: number | null
  },
): Promise<CameraZone> {
  return (await api.post(`/cameras/${id}/zones`, payload)).data
}
/** Rename a zone, arm or disarm it, or change the hours a restricted zone is armed for. */
export async function updateCameraZone(
  id: number,
  zoneId: number,
  payload: {
    name?: string
    is_enabled?: boolean
    window?: ZoneWindowInput | null
    vest_colour?: VestColour | null
    vest_tolerance_degrees?: number | null
  },
): Promise<CameraZone> {
  return (await api.patch(`/cameras/${id}/zones/${zoneId}`, payload)).data
}
export async function deleteCameraZone(id: number, zoneId: number): Promise<void> {
  await api.delete(`/cameras/${id}/zones/${zoneId}`)
}
/** Failed alerts with the reason the handler gave, and the last seven days counted. */
/**
 * The role catalogue, exactly as the server sent it.
 *
 * Deliberately untyped beyond `unknown`: the route answers {roles: [...]}, and the screen's
 * `catalogueIsBroken` / `normaliseRoles` are what judge the payload and say so on screen when it
 * is not a list at all. Unwrapping here would hide that judgement - one branch did, and a 200
 * carrying an object body silently became the fallback instead of a reported fault.
 */
export async function getRoles(): Promise<unknown> {
  return (await api.get("/auth/roles")).data
}

export async function getAlertFailures(): Promise<AlertFailureSummary> {
  return (await api.get("/alerts/failures")).data
}

export async function getShifts() {
  return (await api.get("/reports/shifts")).data as {
    key: string
    label: string
    is_current?: boolean
  }[]
}

/** One shift's report: violations, camera coverage, and the notes an inspector reads. */
export async function getShiftReport(siteId: number, day: string, shift: string) {
  return (await api.get("/reports/shift", { params: { site_id: siteId, day, shift } })).data
}

export type ZoneGateMode = "anchored" | "unanchored" | "off"

/** What this camera does with a PPE box that has no person box to anchor it to. */
export async function setCameraZoneGateMode(id: number, zone_gate_mode: ZoneGateMode) {
  return (await api.patch(`/cameras/${id}/zone-gate`, { zone_gate_mode })).data
}

export async function setCameraZoneMode(
  id: number,
  zone_mode: "silent" | "whole_frame",
): Promise<Camera> {
  return (await api.patch(`/cameras/${id}/zone-mode`, { zone_mode })).data
}
/** A person looked at the current picture: the zones still describe the real area. */
export async function confirmCameraView(id: number): Promise<void> {
  await api.post(`/cameras/${id}/view/confirm`)
}
export async function getSites(): Promise<Site[]> {
  return (await api.get("/sites")).data
}
export async function createSite(payload: SitePayload): Promise<Site> {
  return (await api.post("/sites", payload)).data
}
export async function updateSite(id: number, payload: SitePayload): Promise<Site> {
  return (await api.put(`/sites/${id}`, payload)).data
}
export async function deleteSite(id: number): Promise<void> {
  await api.delete(`/sites/${id}`)
}
export async function getDashboard(range: RangeKey, siteId?: number): Promise<DashboardData> {
  return (await api.get("/dashboard", { params: { range, site_id: siteId } })).data
}
export async function getViolations(params: ViolationFilters): Promise<ViolationListResponse> {
  return (await api.get("/violations", { params })).data
}
export async function acknowledgeViolation(id: number): Promise<Violation> {
  return (await api.post(`/violations/${id}/acknowledge`)).data
}
/** Closing requires the action: the server refuses a closure that does not say what was done. */
export async function closeViolation(
  id: number,
  payload: ViolationClosePayload,
): Promise<Violation> {
  return (await api.post(`/violations/${id}/close`, payload)).data
}
export async function getViolationQueue(siteId?: number): Promise<ViolationQueue> {
  return (await api.get("/violations/queue", { params: { site_id: siteId } })).data
}
/**
 * Send a closed violation back to the open queue.
 *
 * The reason is required by the server and is the whole point of the call: a reopen says the
 * closure was wrong or incomplete, and the record keeps that sentence beside the closure it
 * lifted instead of erasing it.
 */
export async function reopenViolation(
  id: number,
  payload: ViolationReopenPayload,
): Promise<Violation> {
  return (await api.post(`/violations/${id}/reopen`, payload)).data
}
/**
 * One page of the audit trail, newest first, with the scope the server stated for this account.
 *
 * The scope is read from the response headers rather than guessed from the role: a site-scoped
 * reader is not shown the installation-wide rows, and a screen that did not say so would look
 * like the trail had gaps.
 */
export async function getAuditLog(params: {
  page?: number
  page_size?: number
}): Promise<AuditLogPage> {
  const response = await api.get<AuditLogEntry[]>("/auth/audit-log", { params })
  const scope = response.headers["x-audit-scope"]
  return {
    entries: response.data,
    scope: scope === "site" || scope === "installation" ? scope : null,
    note: (response.headers["x-audit-note"] as string | undefined) ?? null,
  }
}
/**
 * The verifier's verdict on the trail's seal chain and its anchor.
 *
 * `deep` asks the server to recompute instead of answering from the verdict it cached for the
 * last minute. It is for the screen's own retry button: the walk costs one hash per row read,
 * so the default read reuses an answer that carries the moment it was computed.
 */
export async function getAuditVerdict(deep = false): Promise<AuditChainVerdict> {
  return (
    await api.get("/auth/audit-log/verify", {
      params: deep ? { deep: true } : undefined,
      timeout: 60_000,
    })
  ).data
}
export async function downloadViolationsCsv(params: ViolationFilters): Promise<void> {
  const { data } = await api.get<Blob>("/violations/export", { params, responseType: "blob" })
  const url = URL.createObjectURL(new Blob(["\ufeff", data], { type: "text/csv;charset=utf-8" }))
  const link = document.createElement("a")
  link.href = url
  link.download = "mantiq-industrial-events.csv"
  link.click()
  URL.revokeObjectURL(url)
}
export async function getAlertSoundSettings(): Promise<AlertSoundSettings> {
  return (await api.get("/alert-sounds")).data
}
export async function saveAlertSound(payload: AlertSoundPayload): Promise<AlertSoundEntry> {
  return (await api.put("/alert-sounds", payload)).data
}
export async function clearAlertSound(params: {
  scope: AlertSoundPayload["scope"]
  alert_type: string
  site_id?: number | null
  camera_id?: number | null
}): Promise<void> {
  await api.delete("/alert-sounds", { params })
}
export async function getUsers(): Promise<UserAccount[]> {
  return (await api.get("/auth/users")).data
}
/**
 * The role catalogue belongs to the API so a role added there appears here without a
 * frontend release. The contract is what the backend actually holds: `key` and `label_ar`,
 * with `label_en` and `description_ar` optional. A deployment without the route answers 404
 * and the screen falls back to the three roles it ships with.
 */
export async function createUser(
  username: string,
  role: string,
  siteId: number | null = null,
  portfolio: string | null = null,
  zone: string | null = null,
): Promise<IssuedAccount> {
  return (await api.post("/auth/users", { username, role, site_id: siteId, portfolio, zone })).data
}
export async function updateUser(
  id: number,
  payload: {
    role?: string
    is_active?: boolean
    site_id?: number | null
    portfolio?: string | null
    zone?: string | null
  },
): Promise<UserAccount> {
  return (await api.patch(`/auth/users/${id}`, payload)).data
}
export async function resetUserPassword(id: number): Promise<IssuedAccount> {
  return (await api.post(`/auth/users/${id}/reset-password`)).data
}
export async function inferImage(body: FormData): Promise<ImageResult> {
  return (await api.post("/inference/image", body, { timeout: 120_000 })).data
}
export async function uploadVideo(body: FormData): Promise<Camera> {
  return (await api.post("/inference/video", body, { timeout: 180_000 })).data
}
export function getMjpegStreamUrl(id: number): string {
  return `/api/v1/stream/${id}`
}
export function getWebSocketUrl(id: number): string {
  return `${window.location.protocol === "https:" ? "wss" : "ws"}://${window.location.host}/api/v1/ws/${id}`
}
export function resolveFrameUrl(value: string | null): string | null {
  // Evidence is served only by this application's authenticated media route.
  return value?.startsWith("/frames/") && !value.includes("..") ? value : null
}
