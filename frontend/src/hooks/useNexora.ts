import { useQuery, useQueryClient } from "@tanstack/react-query"
import { shouldRetry } from "@/lib/readFailure"
import {
  getAlertFailures,
  getAlertSoundSettings,
  getCameras,
  getCapabilityReport,
  getDashboard,
  getHealth,
  getPermissionTable,
  getReadiness,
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
/**
 * The retry every read that shows a card uses.
 *
 * Exported so a test can hold the reads' own options instead of building a query client of its
 * own: the engine was correct and the reads were not using it, which a private default hid.
 */
export const READ_RETRY = { retry: shouldRetry } as const

export function useCameras(enabled = true) {
  // The camera list is gated on view_live, so a role without it must not ask at all: a
  // refused request would surface as a failed screen the account cannot do anything about.
  return useQuery({
    queryKey: ["cameras"],
    queryFn: getCameras,
    // A failing read stops polling: it is the screen's card, not a five-second timer, that
    // decides when to try again, and it does it on the server's Retry-After.
    refetchInterval: (query) => (query.state.status === "error" ? false : 5_000),
    // One retry for a failure that carries Retry-After, on that number, and none for a refusal.
    // A per-query `retry: false` here silently cancelled the retry the API had promised, which
    // is why these reads went quiet after their first request.
    ...READ_RETRY,
    enabled,
  })
}
export function useSites() {
  return useQuery({ queryKey: ["sites"], queryFn: getSites, ...READ_RETRY })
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
/**
 * Whether this process can serve requests, and which dependency is down when it cannot.
 *
 * The console reads it so a card can say "the database is not answering" instead of "could not
 * connect to the server" while the top bar says the server is connected. Two requests, one
 * truth: the bar and the cards read this same answer.
 */
export function useReadiness() {
  return useQuery({
    queryKey: ["readiness"],
    queryFn: getReadiness,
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
    refetchInterval: (query) => (query.state.status === "error" ? false : 10_000),
    ...READ_RETRY,
    enabled,
  })
}
export function useViolations(params: ViolationFilters) {
  return useQuery({
    queryKey: ["violations", params],
    queryFn: () => getViolations(params),
    refetchInterval: (query) => (query.state.status === "error" ? false : 10_000),
    ...READ_RETRY,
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
    refetchInterval: (query) => (query.state.status === "error" ? false : 30_000),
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
