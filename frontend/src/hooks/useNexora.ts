import { useQuery, useQueryClient } from "@tanstack/react-query"
import {
  getAlertFailures,
  getAlertSoundSettings,
  getCameras,
  getCapabilityReport,
  getDashboard,
  getHealth,
  getPermissionTable,
  getSites,
  getSystemMeta,
  getUsers,
  getViolations,
  me,
} from "@/lib/api"
import type { RangeKey, ViolationFilters } from "@/types"

export function useMe() {
  return useQuery({ queryKey: ["me"], queryFn: me, retry: false, staleTime: 30_000 })
}
export function useCameras(enabled = true) {
  // The camera list is gated on view_live, so a role without it must not ask at all: a
  // refused request would surface as a failed screen the account cannot do anything about.
  return useQuery({
    queryKey: ["cameras"],
    queryFn: getCameras,
    refetchInterval: 5_000,
    enabled,
  })
}
export function useSites() {
  return useQuery({ queryKey: ["sites"], queryFn: getSites })
}
export function useSystem(enabled = true) {
  // The installation's own model identity is a capability, so a role without it asks nothing:
  // otherwise every screen load made a request the server answers with 403, twice, in the
  // network panel of a role that was never going to read the answer.
  return useQuery({ queryKey: ["system"], queryFn: getSystemMeta, staleTime: 60_000, enabled })
}
/**
 * Whether this deployment can detect at all.
 *
 * Read from the capability report rather than the system meta because every signed-in account
 * may read it: the two screens that offer detection work are seen by roles that do not hold
 * `view_model_identity`, and a control gated on an answer its own reader cannot fetch stays
 * offered and then fails.
 */
export function useDetection() {
  return useQuery({
    queryKey: ["capability-report"],
    queryFn: getCapabilityReport,
    staleTime: 60_000,
  })
}
/** The server's permission table: the scope each role needs, published by the server itself. */
export function usePermissionTable() {
  return useQuery({
    queryKey: ["permissions"],
    queryFn: getPermissionTable,
    staleTime: 300_000,
    retry: false,
  })
}
export function useHealth() {
  return useQuery({
    queryKey: ["health"],
    queryFn: getHealth,
    refetchInterval: 15_000,
    retry: false,
  })
}
export function useDashboard(range: RangeKey, siteId?: number, enabled = true) {
  // Same rule: the record is read by the roles that may read it. A live-only viewer gets the
  // live screen instead of a dashboard request it is not allowed to make.
  return useQuery({
    queryKey: ["dashboard", range, siteId],
    queryFn: () => getDashboard(range, siteId),
    refetchInterval: 10_000,
    enabled,
  })
}
export function useViolations(params: ViolationFilters) {
  return useQuery({
    queryKey: ["violations", params],
    queryFn: () => getViolations(params),
    refetchInterval: 10_000,
  })
}
/**
 * The alert-failure summary: what did not reach a person, what the zone gate dropped, and what
 * the repeat rules held back. Shared by every screen that has to say so, so the same summary is
 * fetched once and refreshed once.
 */
export function useAlertFailures(canView: boolean) {
  return useQuery({
    queryKey: ["alert-failures"],
    queryFn: getAlertFailures,
    // Asked only of an account that may read it: a contractor and a viewer were otherwise
    // refused every sixty seconds on a screen that had nothing for them.
    enabled: canView,
    refetchInterval: 60_000,
  })
}
export function useAlertSoundSettings() {
  return useQuery({
    queryKey: ["alert-sounds"],
    queryFn: getAlertSoundSettings,
    refetchInterval: 30_000,
  })
}
export function useRecentAlerts(enabled: boolean) {
  return useQuery({
    queryKey: ["alerts", "recent"],
    queryFn: () => getViolations({ page_size: 10, status: "open" }),
    refetchInterval: enabled ? 8_000 : false,
    enabled,
  })
}
export function useUsers() {
  return useQuery({ queryKey: ["users"], queryFn: getUsers })
}
export function useRefresh() {
  const client = useQueryClient()
  return async () => {
    await Promise.all(
      ["cameras", "sites", "dashboard", "violations", "users", "alert-sounds", "alerts"].map(
        (key) => client.invalidateQueries({ queryKey: [key] }),
      ),
    )
  }
}
