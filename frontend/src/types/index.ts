/**
 * The role union, as a value as well as a type, so the suite can compare it with the
 * catalogue the server serves (tests/fixtures/role-catalogue.json). A role added there fails
 * a test here instead of drifting.
 */
export const USER_ROLES = [
  "platform_admin",
  "site_admin",
  "hse_manager",
  "hse_officer",
  "site_supervisor",
  "viewer",
  "auditor",
  "portfolio_owner",
  "contractor_admin",
  "contractor_user",
  "service_account",
] as const
export type UserRole = (typeof USER_ROLES)[number]
/**
 * One entry of the role catalogue the API owns; a role the console has never met still arrives
 * with its own Arabic name, so nothing here needs a release to learn it.
 */
export interface RoleOption {
  key: string
  label_ar: string
  label_en?: string
  description_ar?: string | null
  /** The server's own answer to "may an administrator hand this role out". */
  assignable?: boolean
  /** Seniority from the permission table; the screen orders and compares by this. */
  level?: number
  /** The server's own answer to "is this role meaningless without a portfolio". */
  requires_portfolio?: boolean
  /**
   * The server's own answer to "is this role meaningless without a zone". Absent on an older
   * API; the permission table's scope column answers the same question when it is.
   */
  requires_zone?: boolean
}
/**
 * One role as the server's permission table publishes it. `scope` is the server's own name for
 * what the role needs: an installation, a portfolio, a site, or a site and a zone.
 */
export interface PermissionRole {
  role: string
  label: string
  scope: string
  level: number
  capabilities: string[]
  two_factor?: boolean
  requires_expiry?: boolean
}
export interface PermissionTable {
  roles: PermissionRole[]
  scopes?: string[]
  capabilities?: string[]
}
export type RangeKey = "24h" | "7d"
export type TabKey =
  | "overview"
  | "live"
  | "cameras"
  | "uploads"
  | "violations"
  | "supervisor"
  | "reports"
  | "sites"
  | "users"
  | "alerts"
export type SiteKind = "factory" | "construction" | "workshop" | "warehouse" | "industrial"
export type CameraSourceType = "dvr" | "rtsp" | "rtsps" | "http_mjpeg" | "hls" | "file" | "usb"
export type ConnectionStatus =
  "starting" | "running" | "retrying" | "stopped" | "completed" | "error"
export type RuleKey = "helmet" | "vest" | "gloves" | "boots" | "goggles"

/** One signed-in device, as the session list shows it. */
export interface AccountSession {
  id: string
  created_at: string
  last_seen_at: string
  user_agent: string | null
  current: boolean
}

export interface LoginResponse {
  authenticated: boolean
  must_change_password: boolean
  totp_setup_required?: boolean
  totp_secret?: string | null
  totp_provisioning_uri?: string | null
}

export interface MeResponse {
  id: number
  username: string
  role: UserRole
  must_change_password: boolean
  // What this account may do, from the server's capability table.
  capabilities?: string[]
  site_id?: number | null
}
export interface LoginResponse {
  authenticated: boolean
  must_change_password: boolean
}
export interface Site {
  id: number
  name: string
  kind: SiteKind
  location: string
  /** The portfolio this site belongs to; NULL means no portfolio owner reads it. */
  portfolio?: string | null
  created_at: string
}
export interface SitePayload {
  name: string
  kind: SiteKind
  location: string
  /** The portfolio this site belongs to; a portfolio owner reads the sites that carry its key. */
  portfolio?: string | null
}
export type CameraHealthState = "ok" | "degraded" | "blind" | "off" | "completed"
export interface CameraHealth {
  state: CameraHealthState
  reasons: string[]
  frame_age_seconds: number | null
  last_frame_at: string | null
  resolution: { width: number; height: number } | null
  view_changed: boolean
  clock_drift_seconds: number | null
  // Whether the clock is a measured fact, and the sentence to show when it is not: a
  // clean card must not read the same for "no drift" and "never measured".
  clock_measured: boolean
  clock_note: string | null
}
export interface Camera {
  id: number
  name: string
  source_type: CameraSourceType
  source_uri: string
  site_id: number | null
  enabled_classes: RuleKey[]
  is_active: boolean
  created_at: string
  is_running: boolean
  connection_status: ConnectionStatus
  last_error: string | null
  device_index: number | null
  port: number | null
  auth_mode: "basic" | "digest"
  onvif_device_uri: string | null
  zone_mode: "silent" | "whole_frame"
  zone_gate_mode: "anchored" | "unanchored" | "off"
  dvr_vendor: string | null
  dvr_channel: number | null
  dvr_stream: "main" | "sub" | null
  health: CameraHealth | null
  zones_stale: boolean
  // PPE detections this camera's work-zone gate threw away in the last hour and the last day.
  // Absent from a backend that does not count them, which is not the same as a zero.
  zone_gate_dropped_last_hour?: number
  zone_gate_dropped_last_day?: number
  // Enabled rules the loaded checkpoint can never raise. Accepted, not refused: the rule
  // is kept for a later checkpoint, but the screen must not let it read as a quiet site.
  rules_the_checkpoint_cannot_raise?: RuleKey[]
  /**
   * The server's own answer that this camera has no zones drawn on it. A configuration error
   * the site administrator fixes, not an empty screen: every detection from it is recorded
   * outside every zone. Absent on an older API.
   */
  zone_missing?: boolean
  /**
   * The server's own answer that no **work** zone is drawn on this camera, which is the question
   * the PPE gate asks: a camera derives `silent` from its mode whenever it has no work zone, even
   * when it has a restricted or ignore polygon. `null` means the caller did not load the zones,
   * and absent means the API does not answer it: neither is "none drawn", and the console must
   * not flag on silence.
   */
  work_zone_missing?: boolean | null
  /**
   * A file replay's own progress, from the worker: how many frames of the clip it has analysed
   * and how many the clip holds. Both are null for a live camera, which has no last frame - and
   * absent on an API that does not report them, which is not the same as zero. A replay stopped
   * before the end keeps its counts, so the screen can say "k of N" instead of "done".
   */
  frames_analysed?: number | null
  frames_total?: number | null
}

export type ZoneKind = "work" | "ignore" | "restricted"

/**
 * The hours a restricted zone is armed.
 *
 * `always` is the shape a work or ignore zone has by definition. `hours` needs a day list
 * (ISO: 1 is Monday, 7 is Sunday) and two clock times, read on the site's clock; a window
 * whose end is before its start runs past midnight, which is the shape a night shift needs.
 */
export interface ZoneWindow {
  mode: "always" | "hours"
  days: number[]
  start: string | null
  end: string | null
  /** The same window in one Arabic sentence, composed by the server. */
  summary: string
}

export interface ZoneWindowInput {
  mode: "always" | "hours"
  days: number[]
  start: string | null
  end: string | null
}

/**
 * A vest colour the detector knows. The server validates the same list; an unknown name is
 * refused there, so a typo in a request cannot silently arm a zone with no colour.
 */
export type VestColour =
  | "blue"
  | "navy"
  | "hi_vis_yellow"
  | "yellow"
  | "lime"
  | "green"
  | "orange"
  | "red"
  | "brown"
  | "purple"
  | "pink"
  | "white"
  | "grey"
  | "black"

export interface CameraZone {
  id: number
  camera_id: number
  name: string
  kind: ZoneKind
  polygon: number[][]
  is_enabled: boolean
  /** Null for a work or ignore zone, and for a restricted zone armed round the clock. */
  window: ZoneWindow | null
  /** The vest colour that passes this zone. Null on a work or ignore zone. */
  vest_colour: VestColour | null
  /** How far the measured hue may sit from that colour. Null means the colour's default. */
  vest_tolerance_degrees: number | null
}
export interface CameraSourceFields {
  source_uri?: string
  device_index?: number
  port?: number
  source_username?: string
  source_password?: string
  clear_credentials?: boolean
  auth_mode?: "basic" | "digest"
  onvif_device_uri?: string | null
  dvr_vendor?: string
  dvr_channel?: number
  dvr_stream?: "main" | "sub"
}
export interface CameraCreatePayload extends CameraSourceFields {
  name: string
  source_type: CameraSourceType
  site_id: number | null
  enabled_classes: RuleKey[]
}
export interface CameraUpdatePayload extends CameraSourceFields {
  name: string
  source_type?: CameraSourceType
  site_id: number | null
  enabled_classes: RuleKey[]
}
export type ViolationStatus = "open" | "acknowledged" | "closed"
export type ViolationSeverity = "critical" | "high" | "medium"

export interface Violation {
  id: number
  camera_id: number
  violation_type: string
  zone: string | null
  confidence: number
  timestamp: string
  resolved_at: string | null
  is_resolved: boolean
  frame_path: string | null
  frame_url: string | null
  // The closure lifecycle. Optional because a cached response, or the browser fixtures, can
  // come from a backend that predates it; every screen degrades to the two fields above.
  status?: ViolationStatus
  severity?: ViolationSeverity
  due_at?: string | null
  is_overdue?: boolean
  minutes_overdue?: number
  acknowledged_at?: string | null
  acknowledged_by?: number | null
  acknowledged_by_name?: string | null
  owner_user_id?: number | null
  owner_name?: string | null
  responsible_role?: string
  responsible_role_label?: string | null
  escalated_at?: string | null
  escalated_to_role?: string | null
  escalated_to_role_label?: string | null
  closed_by?: number | null
  closed_by_name?: string | null
  action_taken?: string | null
  closure_evidence?: string | null
  /**
   * The server's own answer that this detection happened outside every drawn zone, or on a
   * camera with none. A real state, not missing data: the row is shown as «خارج المناطق»
   * rather than as a blank cell. Absent on an older API, and then the screen claims nothing.
   */
  outside_zones?: boolean
  /**
   * The server's own answer to "may this account close this row", computed per viewer with the
   * same function the close route enforces. The console draws the button from it and keeps no
   * rule of its own: the two used to disagree, and the screen offered what the API refused.
   */
  closeable?: boolean
}

/** What closing a violation requires: the action, in words, and optionally what was checked. */
export interface ViolationClosePayload {
  action: string
  evidence?: string | null
  reason?: string | null
}

/** The supervisor's three questions, answered by the server in one response. */
export interface ViolationQueue {
  now: string
  counts: Record<string, number>
  overdue: Violation[]
  waiting_on_me: Violation[]
  open: Violation[]
  /**
   * Acknowledged, still open, past due: somebody took the violation and is not finishing it.
   * Absent on a server that does not publish the list yet, and then the screen says nothing
   * about a case it cannot see.
   */
  acknowledged_overdue?: Violation[]
}
export interface ViolationListResponse {
  total: number
  page: number
  page_size: number
  items: Violation[]
}
export interface ViolationFilters {
  camera_id?: number
  site_id?: number
  violation_type?: string
  status?: "all" | "open" | "resolved"
  from?: string
  to?: string
  page?: number
  page_size?: number
}
export interface LiveCounts {
  person: number
  hardhat: number
  no_hardhat: number
  /**
   * What the checkpoint could judge about each worker's head, beside the box counts above.
   * `head_helmet` is not `hardhat`: a head covered by a cap often draws a hardhat box, so the
   * box count is not a compliance figure and these three are.
   */
  head_helmet?: number
  head_no_helmet?: number
  head_uncertain?: number
  vest: number
  no_vest: number
  gloves: number
  no_gloves: number
  boots: number
  no_boot: number
  goggles: number
  no_goggles: number
  total: number
}
export interface ModelIdentity {
  loaded: boolean
  // Null when no detector is loaded: the API does not name a checkpoint it is not serving.
  filename: string | null
  path: string | null
  configured_path?: string
  sha256: string | null
  size_bytes: number | null
  backend: "torch" | "onnx" | null
  classes: Record<string, string>
  pin: { configured: boolean; sha256: string | null; enforced: boolean; matched: boolean | null }
}

export interface SystemMeta {
  scope: "industrial"
  // The filename of the loaded checkpoint, or null when nothing is loaded.
  model: string | null
  model_identity?: ModelIdentity
  confidence: number
  negative_confidence?: number
  effective_negative_confidence?: number
  platform_name?: "MANTIQ PPE"
  capabilities_known?: boolean
  supported_negative_rules?: RuleKey[] | null
  // Computed by the server from the loaded weights: rules that can never raise an alert
  // with this checkpoint, rules that have no positive class to display, and the product
  // classes the checkpoint does not emit at all.
  rules_that_cannot_alert?: RuleKey[] | null
  rules_that_cannot_display?: RuleKey[] | null
  missing_product_classes?: string[] | null
  max_upload_mb: number
  max_video_seconds: number
  supported_source_types: CameraSourceType[]
  recommended_source_type: CameraSourceType
  dvr_vendors?: { key: string; label: string; note: string; covers?: string }[]
  rtsp_sources_enabled: boolean
  http_sources_enabled: boolean
  file_sources_enabled: boolean
  usb_sources_enabled: boolean
  usb_device_indices: number[]
  onvif_mode: "metadata_only"
  rules: {
    key: RuleKey
    label_ar: string
    label_en: string
    positive_supported?: boolean | null
    negative_supported?: boolean | null
  }[]
}
/** Helmets, explicit violations, and heads nobody could read, kept apart. */
export interface HeadStates {
  helmet: number
  no_helmet: number
  uncertain: number
  total: number
  /** The compliance denominator: helmets and violations only. Never includes `uncertain`. */
  counted: number
  /** Helmets over counted heads; null when nothing could be judged, so no figure is invented. */
  rate: number | null
  states: string[]
  samples: number
}

/** Whether this deployment can detect at all, and why not when it cannot. */
export interface DetectionState {
  enabled: boolean
  /** The server's sentence for an operator; the screen says its own in Arabic. */
  reason?: string | null
}
export interface DashboardData {
  range: RangeKey
  from: string
  to: string
  total_events: number
  open_events: number
  resolved_events: number
  /** Past due and not closed, across all time: the one count that ignores the range. */
  overdue_events: number
  total_cameras: number
  running_cameras: number
  sites: number
  live_people: number
  head_states?: HeadStates
  /** Absent on an older API; a screen that has no answer stays quiet about it. */
  detection?: DetectionState
  series: { timestamp: string; count: number }[]
  breakdown: { type: string; count: number }[]
}
export interface UserAccount extends MeResponse {
  is_active: boolean
  created_at: string
  /** The zone inside the site this account works in; NULL is a misconfiguration for a
   * zone-requiring role, and the account then sees nothing at all. */
  zone?: string | null
  /** NULL means every site; a value confines the account to that site. */
  site_id?: number | null
  /** The portfolio a portfolio owner answers for; NULL reads no site through that rule. */
  portfolio?: string | null
}
export interface IssuedAccount extends UserAccount {
  initial_password: string
}
export interface ImageResult {
  detections: {
    class_name: string
    confidence: number
    box: number[]
    person_index?: number | null
  }[]
  preview: string
  width: number
  height: number
}

export type AlertSoundScope = "default" | "site" | "camera"
export type AlertSoundSource = "camera" | "site" | "default" | "builtin"
export interface EffectiveSound {
  sound: string
  enabled: boolean
  source: AlertSoundSource
}
export interface AlertSoundOption {
  key: string
  label_ar: string
  label_en: string
  description_ar: string
  url: string
}
export interface AlertTypeOption {
  key: string
  label_ar: string
  label_en: string
  default_sound: string
  supported?: boolean | null
}
export interface AlertSoundEntry {
  scope: AlertSoundScope
  site_id: number | null
  camera_id: number | null
  alert_type: string
  sound: string
  enabled: boolean
  updated_at: string
}
export interface AlertSoundSettings {
  sounds: AlertSoundOption[]
  alert_types: AlertTypeOption[]
  overrides: AlertSoundEntry[]
  defaults: Record<string, EffectiveSound>
  sites: Record<string, Record<string, EffectiveSound>>
  cameras: Record<string, Record<string, EffectiveSound>>
}
export interface AlertSoundPayload {
  scope: AlertSoundScope
  site_id?: number | null
  camera_id?: number | null
  alert_type: string
  sound: string
  enabled: boolean
}

export interface ShiftDefinition {
  key: string
  label: string
}

export interface ShiftReportLine {
  time: string
  camera: string
  zone: string
  rule: string
  confidence: string
  evidence: string
}

export interface ShiftReportCount {
  label: string
  count: number
}

export interface ShiftReportCoverage {
  camera: string
  violations: number
  notes: string[]
}

export interface ShiftReport {
  site: string
  site_id: number
  shift: string
  shift_key: string
  day: string
  day_label: string
  window: string
  generated_at: string
  total: number
  lines: ShiftReportLine[]
  by_rule: ShiftReportCount[]
  by_zone: ShiftReportCount[]
  coverage: ShiftReportCoverage[]
  notes: string[]
  text: string
}

export interface AlertFailure {
  id: number
  handler_type: string
  /** The Arabic name of that handler, sent by the backend that emits the type. */
  channel: string
  // The code the screen translates, and the handler's own sentence for the tooltip.
  code: string
  detail: string | null
  sent_at: string
  violation_id: number | null
  camera: string | null
}

export interface AlertFailureSummary {
  // Whether an alert can reach a person at all, and what is missing when it cannot.
  can_deliver: boolean
  configured_channels: string[]
  delivery_message: string | null
  /** Where alerts do go, counted in Arabic: "قناة واحدة", "قناتان", "3 قنوات". */
  delivery_summary: string | null
  /** Failures recorded before a violation existed; they name no site, so every account sees them. */
  unattributed_count: number
  last_7_days: number
  previous_7_days: number
  recent: AlertFailure[]
  by_handler: Record<string, number>
  /**
   * Per camera, detections the zone gate threw away. A failure of geometry, not of delivery:
   * the API sends only the cameras that dropped something, so every row here is a real count.
   */
  zone_gate?: ZoneGateDrop[]
  // Per camera, alerts the cooldown or the rearm window held back. Not a delivered alert and
  // not a delivery failure: a decision not to tell anyone, counted so a quiet screen says so.
  suppressed?: SuppressedAlerts[]
  suppressed_by_reason?: Record<string, number>
}

export interface SuppressedAlerts {
  camera: string
  last_hour: number
  last_day: number
}

export interface ZoneGateDrop {
  camera: string
  last_hour: number
  last_day: number
}
