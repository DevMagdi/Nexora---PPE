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
  admin: [
    "view_violations",
    "resolve_violations",
    "view_reports",
    "view_alert_failures",
    "manage_cameras",
    "manage_zones",
    "manage_users",
    "manage_alert_sounds",
  ],
  supervisor: [
    "view_violations",
    "resolve_violations",
    "view_reports",
    "view_alert_failures",
    "manage_cameras",
    "manage_zones",
    "manage_alert_sounds",
  ],
  hse: ["view_violations", "resolve_violations", "view_reports", "view_alert_failures"],
  site_manager: ["view_violations", "view_reports", "view_alert_failures"],
  contractor: ["view_violations"],
  viewer: ["view_violations"],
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
