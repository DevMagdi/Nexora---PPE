import { describe, expect, it } from "vitest"
import { TAB_READS } from "@/lib/sharedReads"

/**
 * The console's read names and the API's 503 body keys are one vocabulary.
 *
 * A card can only attribute the server's sentence to the read that lost it if both sides use the
 * same word for it. If a read is renamed on one side, the card stops diagnosing it - silently,
 * which is the failure mode this test exists to make loud. The list below is the API's side, as
 * the 503 bodies name it (`{ "cameras": "unavailable", ... }`).
 */
const API_RESOURCES = [
  "cameras",
  "sites",
  "violations",
  "dashboard",
  "alert-failures",
  "alert-sounds",
  "alerts",
  "users",
] as const

describe("read names line up with the API's own vocabulary", () => {
  it("every read a tab depends on is a resource the API names", () => {
    for (const [tab, reads] of Object.entries(TAB_READS)) {
      for (const name of reads.required ?? []) {
        expect(API_RESOURCES, `${tab} requires "${name}", which the API does not name`).toContain(
          name,
        )
      }
    }
  })
})
