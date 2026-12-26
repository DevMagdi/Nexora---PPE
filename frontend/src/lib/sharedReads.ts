import type { ReadFailure, ReadResource } from "@/lib/readFailure"
import type { TabKey } from "@/types"

/**
 * The reads the shell makes once and hands to every screen: the camera list and the site list.
 *
 * They are fetched at the shell because nine screens need them, which also made them the
 * shell's single point of failure: one of them failing took the whole tab down, and a
 * supervisor's queue disappeared because the camera list did. What a read is worth to a tab is
 * a fact about that tab, so it is written down here, once, instead of in every screen.
 */
/** The reads the shell shares between tabs: a subset of the API's own resource names. */
export type SharedReadName = Extract<ReadResource, "cameras" | "sites">

export interface SharedReadState {
  /** Whether this account asks for the read at all. A read a role may not make cannot block it. */
  asked: boolean
  pending: boolean
  failed: boolean
  error?: unknown
  retry: () => void
  /** Whether an attempt is in flight, so a card's retry button must be disabled. */
  fetching: boolean
  /** What the failure means, named once from the response (see lib/readFailure). */
  failure?: ReadFailure | null
}

/**
 * What each shared read is worth to each tab: whether the tab is built on it, and the sentence
 * that says what the reader is missing when it fails.
 *
 * "Something is missing" is not enough. A supervisor has to know that the camera column will
 * read «كاميرا ٣» instead of a name, and that the rest of the screen is still real - that second
 * half is the sentence that stops them closing the tab.
 */
export interface TabReads {
  /** A read the tab is built from: if it fails, the tab has nothing to show. */
  required: SharedReadName[]
  /** A read the tab borrows, with what its failure costs on this screen. */
  borrowed: Partial<Record<SharedReadName, string>>
}

export const TAB_READS: Record<TabKey, TabReads> = {
  overview: {
    required: [],
    borrowed: {
      cameras: "أسماء الكاميرات في جدول الأحداث تظهر برقمها بدلًا من اسمها.",
    },
  },
  live: {
    required: ["cameras"],
    borrowed: {
      sites: "اسم موقع الكاميرا يظهر «موقع غير معيّن».",
    },
  },
  cameras: {
    // Not required any more: the screen keeps its frame, says which read failed and why, and
    // disables what needs the list. A page that vanished over one dead endpoint could not tell
    // anyone what was wrong with it.
    required: [],
    borrowed: {
      sites:
        "أسماء المواقع تظهر «موقع غير معيّن»، ولا يمكن إضافة كاميرا إلى موقع أو نقلها بين المواقع.",
    },
  },
  uploads: {
    required: [],
    borrowed: {
      sites: "قائمة المواقع في نموذج الرفع فارغة، فيُرفع الملف بلا موقع.",
    },
  },
  violations: {
    required: [],
    borrowed: {
      cameras: "أسماء الكاميرات في القائمة تظهر برقمها بدلًا من اسمها.",
    },
  },
  supervisor: {
    required: [],
    borrowed: {
      cameras: "أسماء الكاميرات في هذه القائمة تظهر برقمها بدلًا من اسمها.",
    },
  },
  reports: { required: ["sites"], borrowed: {} },
  sites: {
    required: ["sites"],
    borrowed: {
      cameras: "عدد كاميرات كل موقع يظهر صفرًا حتى تُحمّل القائمة.",
    },
  },
  users: { required: [], borrowed: {} },
  alerts: {
    required: ["sites"],
    borrowed: {
      cameras: "أسماء الكاميرات في نطاق التخصيص تظهر برقمها بدلًا من اسمها.",
    },
  },
  // The trail names actors and targets by id, not by the camera or site lists, so neither read
  // is worth anything here and a failure of either costs this screen nothing.
  audit: { required: [], borrowed: {} },
}

export function requiredReads(tab: TabKey): SharedReadName[] {
  return TAB_READS[tab]?.required ?? []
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
 * The borrowed reads this tab lost, each with the sentence that says what it costs here.
 * A read the tab does not use is not reported, however dead it is: a notice about data this
 * screen never shows is its own kind of noise.
 */
export function degradedReads(
  tab: TabKey,
  reads: Record<SharedReadName, SharedReadState>,
): { name: SharedReadName; sentence: string }[] {
  const borrowed = TAB_READS[tab]?.borrowed ?? {}
  return (Object.keys(borrowed) as SharedReadName[])
    .filter((name) => reads[name]?.asked && reads[name].failed)
    .map((name) => ({ name, sentence: borrowed[name] ?? "" }))
}

/** The Arabic name of a read, for a sentence an operator reads. */
export const READ_LABEL: Record<SharedReadName, string> = {
  cameras: "قائمة الكاميرات",
  sites: "قائمة المواقع",
}
