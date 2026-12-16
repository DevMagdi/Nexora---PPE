import { describe, expect, it, vi } from "vitest"
import {
  AUDIO_STORAGE_KEY,
  AlertSoundPlayer,
  MAX_SOUNDS_PER_POLL,
  collectNewAlerts,
  effectiveFor,
  readAudioPreference,
  soundUrl,
  writeAudioPreference,
} from "@/alerts/sounds"
import type { AlertSoundSettings, EffectiveSound, Violation } from "@/types"

const builtin: EffectiveSound = { sound: "siren", enabled: true, source: "builtin" }

const settings: AlertSoundSettings = {
  sounds: [
    {
      key: "siren",
      label_ar: "إنذار صاعد",
      label_en: "Rising siren",
      description_ar: "…",
      url: "/sounds/siren.wav",
    },
    {
      key: "chime",
      label_ar: "نغمة صاعدة",
      label_en: "Rising chime",
      description_ar: "…",
      url: "/sounds/chime.wav",
    },
  ],
  alert_types: [
    {
      key: "NO-Hardhat",
      label_ar: "بدون خوذة أمان",
      label_en: "No Hardhat",
      default_sound: "siren",
    },
  ],
  overrides: [],
  defaults: { "NO-Hardhat": builtin },
  sites: {},
  cameras: {
    "4": { "NO-Hardhat": { sound: "chime", enabled: false, source: "camera" } },
  },
}

function violation(id: number, alertType = "NO-Hardhat", cameraId = 4): Violation {
  return {
    id,
    camera_id: cameraId,
    violation_type: alertType,
    zone: null,
    confidence: 0.9,
    timestamp: "2026-12-16T10:00:00Z",
    resolved_at: null,
    is_resolved: false,
    frame_path: null,
    frame_url: null,
  }
}

describe("effectiveFor", () => {
  it("uses the camera's own choice when it has one", () => {
    expect(effectiveFor(settings, 4, "NO-Hardhat")).toEqual({
      sound: "chime",
      enabled: false,
      source: "camera",
    })
  })

  it("falls back to the tenant default for a camera with no override", () => {
    expect(effectiveFor(settings, 9, "NO-Hardhat")).toEqual(builtin)
  })

  it("stays silent until the matrix has loaded", () => {
    expect(effectiveFor(undefined, 4, "NO-Hardhat").enabled).toBe(false)
  })

  it("keeps a muted alert type silent while another type still plays", () => {
    const muted: AlertSoundSettings = {
      ...settings,
      defaults: {
        ...settings.defaults,
        "NO-Safety Vest": { sound: "chime", enabled: false, source: "default" },
      },
    }
    expect(effectiveFor(muted, 9, "NO-Safety Vest").enabled).toBe(false)
    expect(effectiveFor(muted, 9, "NO-Hardhat").enabled).toBe(true)
  })
})

describe("soundUrl", () => {
  it("resolves a catalogue entry to its served file", () => {
    expect(soundUrl(settings, "chime")).toBe("/sounds/chime.wav")
  })

  it("still answers when the catalogue has not loaded", () => {
    expect(soundUrl(undefined, "pulse")).toBe("/sounds/pulse.wav")
  })
})

describe("collectNewAlerts", () => {
  it("plays only alerts newer than the watermark, oldest first", () => {
    const items = [violation(7), violation(5), violation(6)]
    expect(collectNewAlerts(items, 5)).toEqual({
      plays: [violation(6), violation(7)],
      seenThrough: 7,
    })
  })

  it("caps a burst but still advances past it", () => {
    const items = [violation(10), violation(11), violation(12), violation(13)]
    const result = collectNewAlerts(items, 9)
    expect(result.plays).toHaveLength(MAX_SOUNDS_PER_POLL)
    expect(result.seenThrough).toBe(13)
    expect(collectNewAlerts(items, result.seenThrough).plays).toEqual([])
  })

  it("leaves the watermark alone when nothing is new", () => {
    expect(collectNewAlerts([violation(3)], 8)).toEqual({ plays: [], seenThrough: 8 })
  })
})

describe("audio preference", () => {
  it("round-trips through storage", () => {
    const store = new Map<string, string>()
    const storage = {
      getItem: (key: string) => store.get(key) ?? null,
      setItem: (key: string, value: string) => void store.set(key, value),
    }
    expect(readAudioPreference(storage)).toBe(false)
    writeAudioPreference(storage, true)
    expect(store.get(AUDIO_STORAGE_KEY)).toBe("on")
    expect(readAudioPreference(storage)).toBe(true)
    writeAudioPreference(storage, false)
    expect(readAudioPreference(storage)).toBe(false)
  })

  it("survives storage that throws", () => {
    const broken = {
      getItem: () => {
        throw new Error("blocked")
      },
      setItem: () => {
        throw new Error("blocked")
      },
    }
    expect(readAudioPreference(broken)).toBe(false)
    expect(() => writeAudioPreference(broken, true)).not.toThrow()
    expect(readAudioPreference(null)).toBe(false)
  })
})

describe("AlertSoundPlayer", () => {
  function fakeElement() {
    return {
      preload: "",
      currentTime: 5,
      play: vi.fn(() => Promise.resolve()),
    }
  }

  it("plays the requested file and rewinds it first", () => {
    const element = fakeElement()
    const create = vi.fn(() => element)
    const player = new AlertSoundPlayer(create as never)
    player.play("/sounds/chime.wav")
    expect(create).toHaveBeenCalledWith("/sounds/chime.wav")
    expect(element.currentTime).toBe(0)
    expect(element.play).toHaveBeenCalledTimes(1)
    player.play("/sounds/chime.wav")
    expect(create).toHaveBeenCalledTimes(1)
    expect(element.play).toHaveBeenCalledTimes(2)
  })

  it("does not throw when the browser refuses to play", () => {
    const element = fakeElement()
    element.play.mockImplementation(() => Promise.reject(new Error("blocked")))
    const player = new AlertSoundPlayer(() => element as never)
    expect(() => player.play("/sounds/siren.wav")).not.toThrow()
  })
})
