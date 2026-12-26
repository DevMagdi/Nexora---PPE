import type { MeResponse } from "@/types"

/**
 * What an account may do, read from the server's capability table.
 *
 * The screens used to compare role names ("not a viewer"), which meant every new role needed
 * every screen edited, and a role nobody remembered to add fell through to whatever the last
 * comparison happened to say. The server answers with capabilities; the fallback below only
 * exists for a cached response from before this field did, and is compared with the server's
 * own table by tests/unit/roleCatalogue.drift.test.ts rather than trusted.
 */
export const ROLE_CAPABILITIES: Record<string, string[]> = {
  platform_admin: [
    "approve_detection_rule",
    "approve_dual_control",
    "export_data",
    "grant_provider_access",
    "manage_alert_sounds",
    "manage_cameras",
    "manage_retention",
    "manage_service_tokens",
    "manage_site_settings",
    "manage_users",
    "manage_zones",
    "resolve_violations",
    "view_alert_failures",
    "view_audit",
    "view_live",
    "view_model_identity",
    "view_recording",
    "view_reports",
    "view_violations",
  ],
  site_admin: [
    "approve_detection_rule",
    "approve_dual_control",
    "export_data",
    "manage_alert_sounds",
    "manage_cameras",
    "manage_site_settings",
    "manage_users",
    "manage_zones",
    "resolve_violations",
    "view_alert_failures",
    "view_audit",
    "view_live",
    "view_model_identity",
    "view_recording",
    "view_reports",
    "view_violations",
  ],
  hse_manager: [
    "export_data",
    "manage_zones",
    "propose_detection_rule",
    "resolve_violations",
    "view_alert_failures",
    "view_audit",
    "view_live",
    "view_model_identity",
    "view_recording",
    "view_reports",
    "view_violations",
  ],
  hse_officer: [
    "resolve_violations",
    "view_alert_failures",
    "view_live",
    "view_recording",
    "view_reports",
    "view_violations",
  ],
  site_supervisor: [
    "manage_alert_sounds",
    "manage_cameras",
    "manage_zones",
    "resolve_violations",
    "view_alert_failures",
    "view_live",
    "view_model_identity",
    "view_reports",
    "view_violations",
  ],
  viewer: ["view_live"],
  auditor: [
    "view_alert_failures",
    "view_audit",
    "view_recording",
    "view_reports",
    "view_violations",
  ],
  portfolio_owner: ["view_alert_failures", "view_live", "view_reports", "view_violations"],
  contractor_admin: ["manage_users", "view_live", "view_violations"],
  contractor_user: ["view_violations"],
  service_account: ["view_violations"],
}

export function capabilitiesOf(
  user: Pick<MeResponse, "role"> & { capabilities?: string[] },
): string[] {
  return user.capabilities && user.capabilities.length
    ? user.capabilities
    : (ROLE_CAPABILITIES[user.role] ?? ["view_violations"])
}

export function canDo(
  user: Pick<MeResponse, "role"> & { capabilities?: string[] },
  capability: string,
): boolean {
  return capabilitiesOf(user).includes(capability)
}
