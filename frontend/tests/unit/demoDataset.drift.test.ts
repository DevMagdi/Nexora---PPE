import { describe, expect, it } from "vitest"
import dataset from "../fixtures/demo-dataset.json"
import { NEGATIVE_LABELS, RULE_LABEL, SITE_LABEL, VIOLATION_TYPE_KEYS } from "@/lib/formatters"
import type { RuleKey, SiteKind, ZoneKind } from "@/types"

/**
 * The demo tenant is generated in Python (app/demo/plan.py) and exported to the fixture beside
 * this file by scripts/export_demo_dataset.py, which tests/unit/test_demo_dataset_drift.py keeps
 * current. The console cannot import that generator, so the thing that can drift here is the
 * vocabulary: a rule, a class or a site kind the dataset names and the console cannot render
 * would reach a client's screen as "فئة غير مدعومة" or as a blank label.
 *
 * These tests are the console half of the pair. They do not compare prose; they compare the
 * identifiers both sides have to agree on.
 */
const RULE_KEYS = Object.keys(RULE_LABEL) as RuleKey[]
const SITE_KINDS = Object.keys(SITE_LABEL) as SiteKind[]
const ZONE_KINDS: ZoneKind[] = ["work", "ignore"]

describe("the demo dataset the console is shown", () => {
  it("names only sites the console can label", () => {
    for (const site of dataset.sites) {
      expect(SITE_KINDS, site.name).toContain(site.kind as SiteKind)
    }
  })

  it("names only rules the console can label", () => {
    for (const camera of dataset.cameras) {
      for (const rule of camera.rules) {
        expect(RULE_KEYS, `${camera.name} · ${rule}`).toContain(rule as RuleKey)
      }
    }
  })

  it("names only classes the console can translate", () => {
    for (const rule of dataset.rules) {
      expect(RULE_KEYS).toContain(rule.key as RuleKey)
      expect(NEGATIVE_LABELS[rule.negative], rule.negative).toBeTruthy()
    }
  })

  it("draws only the two kinds of zone the editor has", () => {
    for (const camera of dataset.cameras) {
      for (const zone of camera.zones) {
        expect(ZONE_KINDS, `${camera.name} · ${zone.name}`).toContain(zone.kind as ZoneKind)
      }
    }
  })

  it("puts every camera on a site that exists", () => {
    const sites = new Set(dataset.sites.map((site) => site.name))
    for (const camera of dataset.cameras) {
      expect(sites, camera.name).toContain(camera.site)
    }
  })

  it("labels every site, so a screenshot of the console is not a client's records", () => {
    for (const site of dataset.sites) {
      expect(site.name.endsWith(dataset.site_marker_suffix), site.name).toBe(true)
      expect(site.location.endsWith(dataset.location_marker_suffix), site.location).toBe(true)
    }
  })

  it("carries the invented registration numbers only on lines that call themselves demo", () => {
    const identifiers = [
      dataset.tenant.tax_registration,
      dataset.tenant.landline_factory,
      dataset.tenant.landline_store,
    ]
    for (const site of dataset.sites) {
      for (const identifier of identifiers) {
        if (!site.location.includes(identifier)) continue
        expect(site.location.endsWith(dataset.location_marker_suffix), identifier).toBe(true)
      }
    }
    expect(dataset.tenant.demo).toBe(true)
  })

  it("is the dataset the runbook quotes, not a fixture that moved", () => {
    expect(dataset.counts.cameras).toBe(dataset.cameras.length)
    expect(dataset.counts.sites).toBe(dataset.sites.length)
    expect(dataset.counts.violations).toBeGreaterThan(50)
    expect(dataset.counts.open_violations).toBeGreaterThan(0)
    expect(dataset.counts.open_violations).toBeLessThan(dataset.counts.violations)
    expect(dataset.anchor).toBe("2026-12-17T21:18:00")
  })

  it("uses the evidence prefix the CSV export and the frames route both carry", () => {
    expect(dataset.evidence_prefix).toBe("demo_")
  })

  it("labels every violation type the API can store, and invents none", () => {
    // The events table labels a row from this table. A type the API stores and the console has
    // no words for reaches an operator as a code in the middle of an Arabic row, and before
    // this test it reached them as «فئة غير مدعومة» - a claim that the product does not
    // support an event it had just recorded. The catalogue is stated in Python
    // (app/core/alert_sounds.py), exported by scripts/export_demo_dataset.py, and compared
    // here, so a new violation type is a failing build on both sides rather than a screen
    // that tells an operator nothing.
    expect([...VIOLATION_TYPE_KEYS]).toEqual(dataset.alert_types.map((item) => item.key))
  })
})
