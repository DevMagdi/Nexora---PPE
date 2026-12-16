import { useSyncExternalStore } from "react"
import { readAudioPreference, writeAudioPreference } from "./sounds"

/**
 * Whether this browser is allowed to play alert sounds.
 *
 * Browsers refuse audio until the operator touches the page, so the choice is
 * explicit, remembered per browser, and shared by every component that needs it
 * (the settings screen and the live watcher) through one small store.
 */
const listeners = new Set<() => void>()
let enabled = false
let initialised = false

function storage(): Storage | null {
  try {
    return typeof window === "undefined" ? null : window.localStorage
  } catch {
    return null
  }
}

function ensureInitialised(): boolean {
  if (!initialised) {
    enabled = readAudioPreference(storage())
    initialised = true
  }
  return enabled
}

export function subscribeAudio(listener: () => void): () => void {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

export function getAudioEnabled(): boolean {
  return ensureInitialised()
}

export function setAudioEnabled(value: boolean): void {
  initialised = true
  enabled = value
  writeAudioPreference(storage(), value)
  for (const listener of listeners) listener()
}

export function useAudioEnabled(): boolean {
  return useSyncExternalStore(subscribeAudio, getAudioEnabled, () => false)
}
