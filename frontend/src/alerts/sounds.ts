import type { AlertSoundSettings, EffectiveSound, Violation } from "@/types"

/** Where the browser remembers whether this operator switched alert sound on. */
export const AUDIO_STORAGE_KEY = "mantik.alert-sounds.audio"
/** One alert can repeat faster than a human can listen; never stack a burst. */
export const MAX_SOUNDS_PER_POLL = 3
export const FALLBACK_SOUND = "chime"

const SILENT: EffectiveSound = { sound: FALLBACK_SOUND, enabled: false, source: "builtin" }

export function soundUrl(settings: AlertSoundSettings | undefined, sound: string): string {
  const option = settings?.sounds.find((item) => item.key === sound)
  return option?.url ?? `/sounds/${sound}.wav`
}

/**
 * What one camera actually plays for one alert type.
 *
 * The server resolves the full matrix (camera → site → default → built-in), so
 * the browser never re-implements the override order. If the matrix has not
 * loaded yet the answer is "silent": playing a guessed sound is worse than a
 * moment of quiet.
 */
export function effectiveFor(
  settings: AlertSoundSettings | undefined,
  cameraId: number,
  alertType: string,
): EffectiveSound {
  if (!settings) return SILENT
  const camera = settings.cameras?.[String(cameraId)]?.[alertType]
  if (camera) return camera
  return settings.defaults?.[alertType] ?? SILENT
}

export interface NewAlerts {
  plays: Violation[]
  seenThrough: number
}

/**
 * The alerts worth a sound on this poll, and the watermark to remember.
 *
 * The first poll only establishes the watermark: an operator opening the page
 * must not hear yesterday's open events all at once.
 */
export function collectNewAlerts(items: Violation[], seenThrough: number): NewAlerts {
  const fresh = items.filter((item) => item.id > seenThrough).sort((a, b) => a.id - b.id)
  if (!fresh.length) return { plays: [], seenThrough }
  return {
    plays: fresh.slice(0, MAX_SOUNDS_PER_POLL),
    seenThrough: fresh[fresh.length - 1].id,
  }
}

export function readAudioPreference(storage: Pick<Storage, "getItem"> | null): boolean {
  try {
    return storage?.getItem(AUDIO_STORAGE_KEY) === "on"
  } catch {
    return false
  }
}

export function writeAudioPreference(
  storage: Pick<Storage, "setItem"> | null,
  enabled: boolean,
): void {
  try {
    storage?.setItem(AUDIO_STORAGE_KEY, enabled ? "on" : "off")
  } catch {
    /* a blocked storage (private mode) must not break the screen */
  }
}

type ElementFactory = (url: string) => HTMLAudioElement

/**
 * Plays one alert sound at a time per sound file.
 *
 * Browsers block audio until the operator has touched the page once, so every
 * play is best-effort: a refused play is swallowed, and the UI tells the
 * operator to press «تشغيل الإنذارات» instead of failing silently.
 */
export class AlertSoundPlayer {
  private readonly cache = new Map<string, HTMLAudioElement>()
  private readonly create: ElementFactory

  constructor(create: ElementFactory = (url) => new Audio(url)) {
    this.create = create
  }

  play(url: string): void {
    try {
      let element = this.cache.get(url)
      if (!element) {
        element = this.create(url)
        element.preload = "auto"
        this.cache.set(url, element)
      }
      element.currentTime = 0
      const started = element.play() as Promise<void> | undefined
      if (started && typeof started.catch === "function") started.catch(() => undefined)
    } catch {
      /* a missing codec or a blocked context must never break the console */
    }
  }

  get cachedCount(): number {
    return this.cache.size
  }
}

export const alertPlayer = new AlertSoundPlayer()
