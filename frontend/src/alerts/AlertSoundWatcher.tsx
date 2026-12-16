import { useEffect, useRef } from "react"
import { useAlertSoundSettings, useRecentAlerts } from "@/hooks/useNexora"
import { alertPlayer, collectNewAlerts, effectiveFor, soundUrl } from "./sounds"
import { useAudioEnabled } from "./useAlertAudio"

/**
 * Plays the configured sound for every alert that arrives while the console is
 * open. It reads the server-resolved matrix, so a camera's own choice wins over
 * its site's, and a muted camera stays quiet.
 */
export default function AlertSoundWatcher() {
  const audioOn = useAudioEnabled()
  const settings = useAlertSoundSettings()
  const alerts = useRecentAlerts(audioOn)
  const seen = useRef<number | null>(null)

  useEffect(() => {
    if (!audioOn || !settings.data || !alerts.data) return
    const items = alerts.data.items
    if (seen.current === null) {
      // First answer only sets the watermark: opening the page must not replay
      // every open event that was already on screen.
      seen.current = items.reduce((max, item) => Math.max(max, item.id), 0)
      return
    }
    const { plays, seenThrough } = collectNewAlerts(items, seen.current)
    seen.current = seenThrough
    for (const item of plays) {
      const choice = effectiveFor(settings.data, item.camera_id, item.violation_type)
      if (!choice.enabled) continue
      alertPlayer.play(soundUrl(settings.data, choice.sound))
    }
  }, [audioOn, alerts.data, settings.data])

  return null
}
