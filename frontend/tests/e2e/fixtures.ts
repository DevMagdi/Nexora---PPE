import type { Page } from "@playwright/test"
import { ROLE_CAPABILITIES } from "../../src/lib/capabilities"

/**
 * The accounts in this fixture carry the legacy role names the server still resolves
 * (`app/core/roles.py`, LEGACY_ROLE_ALIASES), and the real `/auth/me` answers with the
 * capabilities of the role they resolve to. Without them the console falls back to
 * "read only" and a screen that should offer an action does not: the supervisor close button
 * disappeared and a test kept passing for the wrong reason.
 */
const CAPABILITIES_BY_ROLE: Record<string, string[]> = {
  admin: ROLE_CAPABILITIES.platform_admin,
  supervisor: ROLE_CAPABILITIES.site_supervisor,
  hse: ROLE_CAPABILITIES.hse_officer,
  site_manager: ROLE_CAPABILITIES.portfolio_owner,
  contractor: ROLE_CAPABILITIES.contractor_user,
  viewer: ROLE_CAPABILITIES.viewer,
}

export const IMAGE = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aQSsAAAAASUVORK5CYII=",
  "base64",
)
const stamp = "2026-10-24T10:00:00Z"

/** Browser contract fixtures only; production never imports this module. */
/**
 * The role catalogue the mock serves, importable so a spec can assert the rule about it rather
 * than a copy of its contents: the create form offers every assignable role, in the server's
 * level order, and nothing else.
 */
export const CATALOGUE_ROLES = [
  { key: "admin", label_ar: "مدير النظام", assignable: false, level: 100 },
  { key: "supervisor", label_ar: "مشرف الموقع", assignable: true, level: 40 },
  { key: "hse", label_ar: "مسؤول السلامة (HSE)", assignable: true, level: 50 },
  { key: "site_manager", label_ar: "مدير المصنع", assignable: true, level: 80 },
  { key: "contractor", label_ar: "مقاول", assignable: true, level: 10 },
  { key: "viewer", label_ar: "مشاهد", assignable: true, level: 20 },
  // The roles the server actually serves, beside the legacy names the account fixtures
  // use: a violation's `responsible_role` carries these keys, and the console ranks a
  // role only with the catalogue's number. Not assignable here, so the create form
  // still offers the six names the other specs exercise.
  { key: "platform_admin", label_ar: "مدير المنصة", assignable: false, level: 100 },
  { key: "site_admin", label_ar: "مدير الموقع", assignable: false, level: 70 },
  { key: "hse_manager", label_ar: "مدير السلامة (HSE)", assignable: false, level: 60 },
  { key: "auditor", label_ar: "مدقق", assignable: false, level: 55 },
  { key: "hse_officer", label_ar: "مسؤول السلامة (HSE)", assignable: false, level: 50 },
  {
    key: "site_supervisor",
    label_ar: "مشرف الموقع",
    assignable: false,
    level: 40,
  },
  {
    key: "contractor_admin",
    label_ar: "مدير المقاولين",
    assignable: false,
    level: 30,
  },
  { key: "contractor_user", label_ar: "مستخدم مقاول", assignable: false, level: 10 },
  { key: "service_account", label_ar: "حساب خدمة", assignable: false, level: 5 },
]

/**
 * The events the mock serves. Exported so a spec can count what the fixture holds instead of
 * typing the number: adding an event here should not fail a screen that renders it correctly.
 */
export function buildEvents(options: { empty?: boolean } = {}) {
  // The lifecycle rides on every fixture event, because a screen that only works when the
  // server omits it is a screen nobody has seen working.
  const events = options.empty
    ? []
    : Array.from({ length: 6 }, (_, index) => ({
        id: index + 1,
        camera_id: 1,
        violation_type: index % 2 ? "NO-Safety Vest" : "NO-Hardhat",
        confidence: 0.87 + index / 100,
        timestamp: stamp,
        resolved_at: index > 3 ? stamp : null,
        is_resolved: index > 3,
        frame_path: "camera_1/evidence.jpg",
        frame_url: "/frames/camera_1/evidence.jpg",
        status: index > 3 ? "closed" : index === 1 ? "acknowledged" : "open",
        severity: index % 2 ? "high" : "critical",
        due_at: stamp,
        is_overdue: index === 2,
        minutes_overdue: index === 2 ? 35 : 0,
        acknowledged_at: index === 1 ? stamp : null,
        acknowledged_by: index === 1 ? 1 : null,
        acknowledged_by_name: index === 1 ? "supervisor" : null,
        owner_user_id: index === 1 ? 1 : null,
        owner_name: index === 1 ? "supervisor" : null,
        responsible_role: index === 2 ? "hse_officer" : "site_supervisor",
        responsible_role_label: index === 2 ? "مسؤول السلامة (HSE)" : "مشرف الموقع",
        escalated_at: index === 2 ? stamp : null,
        escalated_to_role: index === 2 ? "hse_officer" : null,
        escalated_to_role_label: index === 2 ? "مسؤول السلامة (HSE)" : null,
        closed_by: index > 3 ? 1 : null,
        closed_by_name: index > 3 ? "supervisor" : null,
        action_taken: index > 3 ? "أُوقف العامل وأُحضرت خوذة" : null,
        closure_evidence: index > 3 ? "إعادة فحص الكاميرا" : null,
        // The server's per-viewer answer: the fixture's account is an administrator, so every
        // row is closable by it - including the closed ones, which the real API answers with
        // `closeable: true` too, because `may_close` asks who owns the row, not whether it is
        // already closed. The console then renders the reopen on a closed row instead of a
        // second close, which is the control the 409 tells the operator to use.
        closeable: true,
      }))
  return events
}

export async function mockApi(
  page: Page,
  options: {
    signedIn?: boolean
    role?: "admin" | "supervisor" | "viewer"
    rotate?: boolean
    empty?: boolean
    usb?: boolean
    cameraFailure?: boolean
    missingNegativeVest?: boolean
    unsupportedAlerts?: string[]
    // Rules the loaded checkpoint cannot raise, as /meta/system reports them. Defaults to
    // the shipped 25-class export, which has no negative class for these three.
    checkpointRules?: string[]
    // A deployment with no detector: the analysis and the source start are off, with a reason.
    detectionOff?: boolean
    conflictResolvedPreview?: boolean
  } = {},
) {
  let signedIn = options.signedIn ?? true
  let rotate = options.rotate ?? false
  const role = options.role ?? "admin"
  let sites = options.empty
    ? []
    : [
        {
          id: 1,
          name: "مصنع المنطقة الصناعية",
          kind: "factory",
          location: "الجيزة · المنطقة الصناعية",
          created_at: stamp,
        },
      ]
  let cameras = options.empty
    ? []
    : [
        {
          id: 1,
          name: "بوابة خط الإنتاج",
          source_type: "rtsp",
          source_uri: "rtsp://192.168.10.20/…",
          site_id: 1,
          enabled_classes: ["helmet", "vest"],
          is_active: false,
          is_running: false,
          connection_status: "stopped",
          last_error: null as string | null,
          device_index: null as number | null,
          port: null as number | null,
          auth_mode: "basic",
          onvif_device_uri: null as string | null,
          created_at: stamp,
        },
      ]
  // The checkpoint's own capability list, and the per-camera subset the server computes
  // from it, so a screen that reads either one is exercised the way production runs it.
  const blockedRules = options.checkpointRules ?? ["gloves", "boots", "goggles"]
  const blockedFor = (enabled: string[]) => enabled.filter((key) => blockedRules.includes(key))

  let events = buildEvents(options)
  const rules = [
    { key: "helmet", label_ar: "خوذة أمان", label_en: "Hardhat" },
    { key: "vest", label_ar: "سترة عاكسة", label_en: "Safety Vest" },
    { key: "gloves", label_ar: "قفازات عمل", label_en: "Gloves" },
    { key: "boots", label_ar: "حذاء أمان", label_en: "Safety Boots" },
    { key: "goggles", label_ar: "نظارات واقية", label_en: "Goggles" },
  ]
  let soundOverridesSeed: Array<{
    scope: string
    site_id: number | null
    camera_id: number | null
    alert_type: string
    sound: string
    enabled: boolean
    updated_at: string
  }> = []
  let users = [
    {
      id: 1,
      username: "site.admin",
      role: "admin",
      is_active: true,
      must_change_password: false,
      created_at: stamp,
    },
    {
      id: 2,
      username: "shift.supervisor",
      role: "supervisor",
      is_active: true,
      must_change_password: false,
      created_at: stamp,
    },
  ]
  await page.route("**/api/v1/**", async (route) => {
    const request = route.request()
    const path = new URL(request.url()).pathname.replace("/api/v1", "")
    const params = new URL(request.url()).searchParams
    const method = request.method()
    const json = (body: unknown, status = 200) =>
      route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) })
    const empty = () => route.fulfill({ status: 204 })
    const payload = () => request.postDataJSON()
    if (path === "/health") return json({ status: "ok" })
    if (path === "/auth/me")
      return signedIn
        ? json({
            id: 1,
            username: "site.admin",
            role,
            must_change_password: rotate,
            capabilities: CAPABILITIES_BY_ROLE[role] ?? ROLE_CAPABILITIES.viewer,
          })
        : json({ detail: "Not authenticated" }, 401)
    if (path === "/auth/login") {
      const body = new URLSearchParams(request.postData() ?? "")
      if (body.get("password") !== "PilotTest!2026")
        return json({ detail: "بيانات الدخول غير صحيحة" }, 401)
      signedIn = true
      return json({ authenticated: true, must_change_password: rotate })
    }
    if (!signedIn) return json({ detail: "Not authenticated" }, 401)
    if (path === "/auth/logout") {
      signedIn = false
      return empty()
    }
    if (path === "/auth/change-password") {
      rotate = false
      return json({ authenticated: true, must_change_password: false })
    }
    if (path === "/auth/media-token") return empty()
    if (path === "/meta/system")
      return json({
        scope: "industrial",
        model: "ppe.pt",
        confidence: 0.5,
        max_upload_mb: 100,
        max_video_seconds: 120,
        supported_source_types: ["rtsp", "rtsps", "http_mjpeg", "hls", "file", "usb"],
        recommended_source_type: "rtsp",
        rtsp_sources_enabled: true,
        http_sources_enabled: true,
        file_sources_enabled: true,
        usb_sources_enabled: options.usb ?? false,
        usb_device_indices: options.usb ? [0, 1] : [],
        onvif_mode: "metadata_only",
        platform_name: "MANTIQ PPE",
        negative_confidence: 0.6,
        effective_negative_confidence: 0.6,
        capabilities_known: true,
        supported_negative_rules: rules
          .map((rule) => rule.key)
          .filter(
            (key) =>
              !blockedRules.includes(key) && (!options.missingNegativeVest || key !== "vest"),
          ),
        rules: rules.map((rule) => ({
          ...rule,
          positive_supported: true,
          negative_supported:
            !blockedRules.includes(rule.key) &&
            (!options.missingNegativeVest || rule.key !== "vest"),
        })),
        rules_that_cannot_alert: blockedRules,
        rules_that_cannot_display: blockedRules.filter(
          (key) => key === "boots" || key === "goggles",
        ),
        missing_product_classes: ["NO-Gloves", "Safety Boots", "NO-Boot", "Goggles", "NO-Goggles"],
        dropped_checkpoint_classes: {
          Excavator: "plant and vehicle class",
          Mask: "non-industrial class",
        },
        undeclared_checkpoint_classes: [],
      })
    // The role catalogue the real route serves. A spec that needs a broken one overrides this
    // route; every other spec gets the six roles the server actually has, so a screen that
    // reads the catalogue is exercised the way production runs it.
    if (path === "/auth/roles" && method === "GET") return json({ roles: CATALOGUE_ROLES })
    // Whether this deployment can detect at all. The console gates the analysis and the source
    // start on it, so a fixture that omits it leaves those controls waiting for an answer.
    if (path === "/meta/ppe-classes")
      return json({
        detection: options.detectionOff
          ? { enabled: false, reason: "no model runtime installed" }
          : { enabled: true, reason: null },
        checkpoint_filename: "ppe.pt",
        rules_that_cannot_alert: blockedRules,
      })
    if (path === "/sites" && method === "GET") return json(sites)
    if (path === "/sites" && method === "POST") {
      const site = { id: sites.length + 1, ...payload(), created_at: stamp }
      sites.push(site)
      return json(site, 201)
    }
    if (/^\/sites\/\d+$/.test(path) && method === "PUT") {
      const id = Number(path.split("/")[2])
      sites = sites.map((site) => (site.id === id ? { ...site, ...payload() } : site))
      return json(sites.find((site) => site.id === id))
    }
    if (/^\/sites\/\d+$/.test(path) && method === "DELETE") {
      const id = Number(path.split("/")[2])
      if (cameras.some((camera) => camera.site_id === id))
        return json({ detail: "Reassign this site's cameras before deleting it" }, 409)
      sites = sites.filter((site) => site.id !== id)
      return empty()
    }
    const cameraPayload = () => {
      const fields = payload()
      for (const key of ["source_username", "source_password", "clear_credentials"])
        delete fields[key]
      if (fields.source_uri) {
        if (fields.source_type === "file") fields.source_uri = "Restricted video file"
        else {
          const uri = new URL(fields.source_uri)
          fields.source_uri = `${uri.protocol}//${uri.host}/…`
        }
      }
      return fields
    }
    if (path === "/cameras" && method === "GET") return json(cameras)
    if (path === "/cameras" && method === "POST") {
      const camera = {
        id: cameras.length + 1,
        connection_status: "stopped",
        last_error: null,
        device_index: null,
        port: null,
        auth_mode: "basic",
        onvif_device_uri: null,
        source_uri: "Local development USB",
        ...cameraPayload(),
        is_active: false,
        is_running: false,
        created_at: stamp,
      }
      camera.rules_the_checkpoint_cannot_raise = blockedFor(camera.enabled_classes ?? [])
      cameras.push(camera)
      return json(camera, 201)
    }
    if (/^\/cameras\/\d+$/.test(path) && method === "PUT") {
      const id = Number(path.split("/")[2])
      cameras = cameras.map((camera) =>
        camera.id === id
          ? {
              ...camera,
              ...cameraPayload(),
              rules_the_checkpoint_cannot_raise: blockedFor(
                (cameraPayload().enabled_classes as string[] | undefined) ?? camera.enabled_classes,
              ),
            }
          : camera,
      )
      return json(cameras.find((camera) => camera.id === id))
    }
    if (/^\/cameras\/\d+$/.test(path) && method === "DELETE") {
      cameras = cameras.filter((camera) => camera.id !== Number(path.split("/")[2]))
      return empty()
    }
    if (/^\/cameras\/\d+\/(start|stop)$/.test(path)) {
      const id = Number(path.split("/")[2])
      const running = path.endsWith("start")
      if (running && options.cameraFailure) {
        const detail = "تعذّر فتح مصدر الكاميرا؛ راجع العنوان والمصادقة وسياسة الشبكة."
        cameras = cameras.map((camera) =>
          camera.id === id
            ? {
                ...camera,
                connection_status: "error",
                last_error: detail,
                is_active: false,
                is_running: false,
              }
            : camera,
        )
        return json({ detail }, 400)
      }
      cameras = cameras.map((camera) =>
        camera.id === id
          ? {
              ...camera,
              is_active: running,
              is_running: running,
              connection_status: running ? "running" : "stopped",
              last_error: null,
            }
          : camera,
      )
      return json({ status: running ? "started" : "stopped", camera_id: id })
    }
    if (path.startsWith("/stream/")) return route.fulfill({ contentType: "image/png", body: IMAGE })
    if (path === "/dashboard") {
      const filtered = events.filter(
        (event) =>
          !params.has("site_id") ||
          cameras.find((camera) => camera.id === event.camera_id)?.site_id ===
            Number(params.get("site_id")),
      )
      const totals = filtered.reduce<Record<string, number>>(
        (sum, event) => ({ ...sum, [event.violation_type]: (sum[event.violation_type] ?? 0) + 1 }),
        {},
      )
      return json({
        range: params.get("range"),
        from: "2026-10-24T00:00:00Z",
        to: "2026-10-24T12:00:00Z",
        total_events: filtered.length,
        open_events: filtered.filter((event) => !event.is_resolved).length,
        overdue_events: filtered.filter((event) => event.is_overdue).length,
        resolved_events: filtered.filter((event) => event.is_resolved).length,
        total_cameras: cameras.length,
        running_cameras: cameras.filter((camera) => camera.is_running).length,
        sites: sites.length,
        live_people: 0,
        series: Array.from({ length: params.get("range") === "24h" ? 24 : 7 }, (_, index) => ({
          timestamp: `2026-10-24T${String(index).padStart(2, "0")}:00:00Z`,
          count: index === 10 ? filtered.length : 0,
        })),
        breakdown: Object.entries(totals).map(([type, count]) => ({ type, count })),
      })
    }
    if (/^\/violations\/\d+\/(close|resolve)$/.test(path)) {
      const id = Number(path.split("/")[2])
      const body = JSON.parse(route.request().postData() ?? "{}")
      if (String(body.action ?? "").trim().length < 3) {
        return route.fulfill({ status: 422, json: { detail: "action is required" } })
      }
      events = events.map((event) =>
        event.id === id
          ? {
              ...event,
              is_resolved: true,
              resolved_at: stamp,
              status: "closed",
              closed_by: 1,
              closed_by_name: "supervisor",
              action_taken: body.action,
              closure_evidence: body.evidence ?? null,
            }
          : event,
      )
      return json(events.find((event) => event.id === id))
    }
    if (/^\/violations\/\d+\/reopen$/.test(path)) {
      const id = Number(path.split("/")[2])
      const body = JSON.parse(route.request().postData() ?? "{}")
      if (String(body.reason ?? "").trim().length < 3) {
        return json({ detail: "reason is required" }, 422)
      }
      events = events.map((event) =>
        event.id === id
          ? {
              ...event,
              is_resolved: false,
              resolved_at: null,
              status: "open",
              reopened_at: stamp,
              reopened_by: 1,
              reopened_by_name: "site.admin",
              reopen_reason: body.reason,
              closure_history: [
                ...((event as { closure_history?: unknown[] }).closure_history ?? []),
                {
                  resolved_at: stamp,
                  closed_by: event.closed_by ?? 1,
                  action_taken: event.action_taken ?? null,
                  closure_evidence: event.closure_evidence ?? null,
                  reopen_reason: body.reason,
                },
              ],
              closed_by: null,
              closed_by_name: null,
              action_taken: null,
              closure_evidence: null,
              acknowledged_at: null,
              acknowledged_by: null,
              owner_user_id: null,
              owner_name: null,
            }
          : event,
      )
      return json(events.find((event) => event.id === id))
    }
    if (/^\/violations\/\d+\/acknowledge$/.test(path)) {
      const id = Number(path.split("/")[2])
      events = events.map((event) =>
        event.id === id
          ? {
              ...event,
              status: "acknowledged",
              acknowledged_at: stamp,
              acknowledged_by: 1,
              acknowledged_by_name: "supervisor",
              owner_user_id: 1,
              owner_name: "supervisor",
            }
          : event,
      )
      return json(events.find((event) => event.id === id))
    }
    if (path === "/violations/queue") {
      const open = events.filter((event) => event.status !== "closed")
      const overdue = open.filter((event) => event.is_overdue)
      return json({
        now: stamp,
        counts: {
          open: open.length,
          overdue: overdue.length,
          waiting_on_me: open.length,
          unacknowledged: open.filter((event) => event.status === "open").length,
          escalated: open.filter((event) => event.escalated_at).length,
        },
        overdue,
        waiting_on_me: open,
        open,
      })
    }
    if (path === "/violations" || path === "/violations/export") {
      const filtered = events.filter(
        (event) =>
          (!params.get("status") ||
            params.get("status") === "all" ||
            event.is_resolved === (params.get("status") === "resolved")) &&
          (!params.get("violation_type") ||
            event.violation_type === params.get("violation_type")) &&
          (!params.get("camera_id") || event.camera_id === Number(params.get("camera_id"))),
      )
      if (path.endsWith("/export"))
        return route.fulfill({
          contentType: "text/csv",
          body:
            "id,violation_type\n" +
            filtered.map((event) => `${event.id},${event.violation_type}`).join("\n"),
        })
      const size = Number(params.get("page_size") ?? 25)
      const pageNum = Number(params.get("page") ?? 1)
      return json({
        items: filtered.slice((pageNum - 1) * size, pageNum * size),
        total: filtered.length,
        page: pageNum,
        page_size: size,
      })
    }
    if (path === "/inference/image")
      return json({
        // Already-resolved server output: UI contracts, not a fake ML accuracy test.
        detections: [
          {
            class_name: options.missingNegativeVest ? "Safety Vest" : "Hardhat",
            confidence: options.conflictResolvedPreview ? 0.68 : 0.91,
            box: [0, 0, 1, 1],
            source: "model",
            person_index: null,
          },
        ],
        preview: `data:image/png;base64,${IMAGE.toString("base64")}`,
        width: 1,
        height: 1,
      })
    // The audit trail and the verifier's verdict. Both are read-only screens, and the mock
    // answers the same shape the API does, including the scope header the screen reads.
    if (path === "/auth/audit-log/verify")
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          ok: true,
          code: "intact",
          first_bad_id: null,
          reason: "the trail is intact; checkpoint 2 anchors 41 row(s)",
          unsealed: 0,
          sealed_checked: 41,
          checkpoint: { id: 2, row_count: 41, at: stamp },
          tail_anchored: true,
          rows_since_anchor: 0,
          checked_rows: 41,
          total_rows: 41,
          complete: true,
          computed_at: stamp,
          cached: false,
        }),
      })
    if (path === "/auth/audit-log" && method === "GET")
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        headers: { "X-Audit-Scope": "installation" },
        body: JSON.stringify([
          {
            id: 41,
            actor_user_id: 1,
            action: "violation.closed",
            target_type: "violation",
            target_id: "2",
            ip_hash: "9f2a",
            details: { camera_id: 1, reason: null },
            created_at: stamp,
          },
          {
            id: 40,
            actor_user_id: 2,
            action: "violation.reopened",
            target_type: "violation",
            target_id: "2",
            ip_hash: "9f2a",
            details: { reason: "الإجراء المكتوب لا يطابق ما تحقق منه المشرف" },
            created_at: stamp,
          },
          {
            id: 39,
            actor_user_id: null,
            action: "auth.login_failed",
            target_type: "user",
            target_id: null,
            ip_hash: "9f2a",
            details: { username_hash: "ab12", reason: "invalid_credentials" },
            created_at: stamp,
          },
        ]),
      })
    if (path === "/auth/users" && method === "GET") return json(users)
    if (path === "/auth/users" && method === "POST") {
      const user = {
        id: users.length + 1,
        ...payload(),
        is_active: true,
        must_change_password: true,
        created_at: stamp,
      }
      users.push(user)
      return json({ ...user, initial_password: "Temporary!2026-Site" }, 201)
    }
    if (/^\/auth\/users\/\d+$/.test(path)) {
      const id = Number(path.split("/")[3])
      users = users.map((user) => (user.id === id ? { ...user, ...payload() } : user))
      return json(users.find((user) => user.id === id))
    }
    if (path.endsWith("/reset-password")) {
      const id = Number(path.split("/")[3])
      return json({
        ...users.find((user) => user.id === id),
        initial_password: "Temporary!2026-New",
      })
    }
    if (path === "/alert-sounds") {
      const optionDescriptions: Record<string, string> = {
        chime: "نغمتان صاعدتان قصيرتان — مناسبة للتنبيه المتكرر غير الحرج.",
        beep: "ثلاث صفرات قصيرة متساوية — واضحة في الضوضاء الصناعية.",
        siren: "إنذار ممتد صاعد — للأخطار التي تحتاج انتباهًا فوريًا.",
        pulse: "ثلاث نبضات منخفضة — لا تختلط بأصوات الورشة العالية.",
        alarm: "نغمتان متبادلتان حادتان — أقوى تنبيه في القائمة.",
      }
      const soundOptions = [
        {
          key: "chime",
          label_ar: "نغمة صاعدة",
          label_en: "Rising chime",
          url: "/sounds/chime.wav",
        },
        { key: "beep", label_ar: "صفير ثلاثي", label_en: "Triple beep", url: "/sounds/beep.wav" },
        {
          key: "siren",
          label_ar: "إنذار صاعد",
          label_en: "Rising siren",
          url: "/sounds/siren.wav",
        },
        { key: "pulse", label_ar: "نبض منخفض", label_en: "Low pulse", url: "/sounds/pulse.wav" },
        {
          key: "alarm",
          label_ar: "إنذار متناوب",
          label_en: "Alternating alarm",
          url: "/sounds/alarm.wav",
        },
      ].map((option) => ({ ...option, description_ar: optionDescriptions[option.key] }))
      const unsupportedAlerts = options.unsupportedAlerts ?? ["NO-Gloves", "NO-Boot"]
      const alertTypes = [
        {
          key: "NO-Hardhat",
          label_ar: "بدون خوذة أمان",
          label_en: "No Hardhat",
          default_sound: "siren",
        },
        {
          key: "NO-Safety Vest",
          label_ar: "بدون سترة عاكسة",
          label_en: "No Safety Vest",
          default_sound: "chime",
        },
        {
          key: "NO-Gloves",
          label_ar: "بدون قفازات عمل",
          label_en: "No Gloves",
          default_sound: "beep",
        },
        { key: "NO-Boot", label_ar: "بدون حذاء أمان", label_en: "No Boot", default_sound: "pulse" },
        {
          key: "NO-Goggles",
          label_ar: "بدون نظارات واقية",
          label_en: "No Goggles",
          default_sound: "alarm",
        },
      ].map((type) => ({ ...type, supported: !unsupportedAlerts.includes(type.key) }))
      const builtin: Record<string, string> = Object.fromEntries(
        alertTypes.map((type) => [type.key, type.default_sound]),
      )
      let soundOverrides = soundOverridesSeed
      const choice = (alertType: string, site: number | null, camera: number | null) => {
        const cameraRow = soundOverrides.find(
          (row) =>
            row.scope === "camera" && row.camera_id === camera && row.alert_type === alertType,
        )
        if (cameraRow)
          return { sound: cameraRow.sound, enabled: cameraRow.enabled, source: "camera" }
        const siteRow = soundOverrides.find(
          (row) => row.scope === "site" && row.site_id === site && row.alert_type === alertType,
        )
        if (siteRow) return { sound: siteRow.sound, enabled: siteRow.enabled, source: "site" }
        const tenantRow = soundOverrides.find(
          (row) => row.scope === "default" && row.alert_type === alertType,
        )
        if (tenantRow)
          return { sound: tenantRow.sound, enabled: tenantRow.enabled, source: "default" }
        return { sound: builtin[alertType], enabled: true, source: "builtin" }
      }
      const matrix = (site: number | null, camera: number | null) =>
        Object.fromEntries(alertTypes.map((type) => [type.key, choice(type.key, site, camera)]))
      if (method === "GET")
        return json({
          sounds: soundOptions,
          alert_types: alertTypes,
          overrides: soundOverrides,
          defaults: matrix(null, null),
          sites: Object.fromEntries(sites.map((site) => [site.id, matrix(site.id, null)])),
          cameras: Object.fromEntries(
            cameras.map((camera) => [camera.id, matrix(camera.site_id, camera.id)]),
          ),
        })
      if (method === "PUT") {
        const body = payload() as {
          scope: "default" | "site" | "camera"
          site_id: number | null
          camera_id: number | null
          alert_type: string
          sound: string
          enabled: boolean
        }
        const row = {
          scope: body.scope,
          site_id: body.scope === "site" ? body.site_id : null,
          camera_id: body.scope === "camera" ? body.camera_id : null,
          alert_type: body.alert_type,
          sound: body.sound,
          enabled: body.enabled,
          updated_at: stamp,
        }
        soundOverrides = soundOverrides.filter(
          (item) =>
            !(
              item.scope === row.scope &&
              item.site_id === row.site_id &&
              item.camera_id === row.camera_id &&
              item.alert_type === row.alert_type
            ),
        )
        soundOverrides.push(row)
        soundOverridesSeed = soundOverrides
        return json(row)
      }
      if (method === "DELETE") {
        const scope = params.get("scope")
        const site = params.get("site_id") ? Number(params.get("site_id")) : null
        const camera = params.get("camera_id") ? Number(params.get("camera_id")) : null
        const alertType = params.get("alert_type")
        const before = soundOverrides.length
        soundOverrides = soundOverrides.filter(
          (row) =>
            !(
              row.scope === scope &&
              row.site_id === site &&
              row.camera_id === camera &&
              row.alert_type === alertType
            ),
        )
        soundOverridesSeed = soundOverrides
        return before === soundOverrides.length ? json({ detail: "No override" }, 404) : empty()
      }
    }
    return json({ detail: "Unmocked browser contract endpoint" }, 404)
  })
  await page.route("**/frames/**", (route) =>
    route.fulfill({ contentType: "image/png", body: IMAGE }),
  )
  await page.routeWebSocket(/\/api\/v1\/ws\//, (ws) =>
    ws.send(
      JSON.stringify({ person: 2, hardhat: 1, no_hardhat: 1, vest: 2, no_vest: 0, total: 6 }),
    ),
  )
}

export async function navigate(page: Page, label: string) {
  const menu = page.getByRole("button", { name: "فتح قائمة التنقل", includeHidden: true })
  await menu.waitFor({ state: "attached" })
  if (await menu.isVisible()) await menu.click()
  await page.getByRole("button", { name: label, exact: true }).click()
}
