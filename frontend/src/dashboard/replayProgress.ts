import { num } from "@/lib/formatters"
import type { Camera } from "@/types"

/**
 * How far a file replay has got, or nothing at all for a live camera.
 *
 * A live source has no last frame, so the server sends no counts and this returns null: the
 * screen must not invent a bar for something that never ends. A file source does have an end,
 * and a replay stopped before it leaves a partial analysis - a legitimate thing to do, so the
 * screen states the counts rather than presenting the stop as completion.
 */
export interface ReplayProgress {
  analysed: number
  total: number
  /** Whole percent, clamped: a worker can report one frame past the end on a rounding edge. */
  percent: number
  /** True only when the worker reached the last frame. */
  complete: boolean
  sentence: string
}

type Counts = Pick<Camera, "frames_analysed" | "frames_total">

export function replayProgress(camera: Counts): ReplayProgress | null {
  const total = camera.frames_total
  const analysed = camera.frames_analysed
  // Both must be present and sane. One alone is a half-answer, and a bar built on it would be
  // a guess dressed as a measurement.
  if (typeof total !== "number" || typeof analysed !== "number") return null
  if (!Number.isFinite(total) || !Number.isFinite(analysed) || total <= 0) return null
  const done = Math.max(0, Math.min(analysed, total))
  const percent = Math.min(100, Math.max(0, Math.round((done / total) * 100)))
  const complete = done >= total
  return {
    analysed: done,
    total,
    percent,
    complete,
    sentence: complete
      ? `حُلِّل ${num(done)} من ${num(total)} إطارًا: اكتمل تحليل المقطع.`
      : `حُلِّل ${num(done)} من ${num(total)} إطارًا (${num(percent)}%). المقطع لم يكتمل: الإطارات الباقية لم تُحلَّل، وما ظهر هنا هو ما رُصد فعلًا حتى التوقف.`,
  }
}

/**
 * What the operator can expect before the upload starts, from the file itself.
 *
 * An estimate, and the screen says so: the server may sample differently, and a clip whose
 * frames it skips will finish short of this number. That is why the sentence names the
 * duration and the rate it was computed from instead of showing a bare total.
 */
export interface ReplayEstimate {
  frames: number
  /** True when the frame rate had to be assumed, which makes the number much rougher. */
  rough: boolean
  sentence: string
}

export const ASSUMED_FRAME_RATE = 30

export function replayEstimate(
  durationSeconds: number | null,
  frameRate: number | null,
): ReplayEstimate | null {
  if (typeof durationSeconds !== "number" || !Number.isFinite(durationSeconds)) return null
  if (durationSeconds <= 0) return null
  const rough = typeof frameRate !== "number" || !Number.isFinite(frameRate) || frameRate <= 0
  const rate = rough ? ASSUMED_FRAME_RATE : (frameRate as number)
  const frames = Math.round(durationSeconds * rate)
  if (frames <= 0) return null
  const seconds = Math.round(durationSeconds)
  return {
    frames,
    rough,
    sentence: rough
      ? `تقدير: نحو ${num(frames)} إطارًا، من مدة الملف (${num(seconds)} ثانية) بمعدل مفترض ${num(rate)} إطارًا في الثانية. تعذّرت قراءة معدل الإطارات من هذا الملف، فالرقم تقدير خشن.`
      : `تقدير: نحو ${num(frames)} إطارًا، من مدة الملف (${num(seconds)} ثانية) ومعدل إطاراتها (${num(rate)} في الثانية). تقدير من الملف نفسه، وقد يختلف عمّا يعالجه الخادم.`,
  }
}
