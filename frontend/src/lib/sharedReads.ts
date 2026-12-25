import type { TabKey } from "@/types"

/**
 * The reads the shell makes once and hands to every screen: the camera list and the site list.
 *
 * They are fetched at the shell because nine screens need them, which also made them the
 * shell's single point of failure: one of them failing took the whole tab down, and a
 * supervisor's queue disappeared because the camera list did. What a read is worth to a tab is
 * a fact about that tab, so it is written down here, once, instead of in every screen.
 */
export type SharedReadName = "cameras" | "sites"

export interface SharedReadState {
  /** Whether this account asks for the read at all. A read a role may not make cannot block it. */
  asked: boolean
  pending: boolean
  failed: boolean
  error?: unknown
  retry: () => void
}

/**
 * The shared reads a tab is actually built from. A read on this list failing means that tab has
 * nothing to show, so it gets the failed panel with a retry.
 */
export const TAB_READS: Record<TabKey, SharedReadName[]> = {
  overview: [],
  live: ["cameras"],
  cameras: ["cameras"],
  // The analysis screen works on a file the operator picks; a site is optional on it.
  uploads: [],
  violations: [],
  // The queue is its own read; camera names only decorate it.
  supervisor: [],
  reports: ["sites"],
  sites: ["sites"],
  users: [],
  alerts: ["sites"],
}

export function requiredReads(tab: TabKey): SharedReadName[] {
  return TAB_READS[tab] ?? []
}

/** The read that leaves this tab with nothing to render, if there is one. */
export function blockingRead(
  tab: TabKey,
  reads: Record<SharedReadName, SharedReadState>,
): { name: SharedReadName; read: SharedReadState } | null {
  for (const name of requiredReads(tab)) {
    const read = reads[name]
    if (!read || !read.asked) continue
    if (read.pending || read.failed) return { name, read }
  }
  return null
}

/**
 * Shared reads this tab uses but does not depend on. They failed, so part of the screen is
 * missing while the rest is real; the shell says which part, and offers the retry.
 */
export function degradedReads(
  tab: TabKey,
  reads: Record<SharedReadName, SharedReadState>,
): SharedReadName[] {
  const required = requiredReads(tab)
  return (Object.keys(reads) as SharedReadName[]).filter(
    (name) => reads[name].asked && reads[name].failed && !required.includes(name),
  )
}

/** The Arabic name of a read, for a sentence an operator reads. */
export const READ_LABEL: Record<SharedReadName, string> = {
  cameras: "قائمة الكاميرات",
  sites: "قائمة المواقع",
}
