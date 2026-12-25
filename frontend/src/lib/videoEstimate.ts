/**
 * The clip's own duration and a measured frame rate, read in the browser before it is uploaded.
 *
 * Duration comes from the element's metadata. Frame rate is not exposed as a property, so it is
 * measured: play a fraction of a second and count the frames the compositor actually presents.
 * When the browser cannot report frames, this returns null and the caller says the estimate is
 * rough instead of pretending to a number it did not read.
 */
export interface VideoMeta {
  durationSeconds: number | null
  frameRate: number | null
}

/** How long to sample. Long enough for a few frames at 24fps, short enough to be invisible. */
const SAMPLE_MS = 600

/**
 * A file whose metadata never arrives must not leave the estimate pending forever: the line
 * either shows a number or it does not appear, and silence is the worse of the two.
 */
const META_TIMEOUT_MS = 4000

function withTimeout<T>(promise: Promise<T>, fallback: T): Promise<T> {
  return Promise.race([
    promise,
    new Promise<T>((resolve) => setTimeout(() => resolve(fallback), META_TIMEOUT_MS)),
  ])
}

export async function readVideoMeta(file: File): Promise<VideoMeta> {
  if (typeof document === "undefined" || typeof URL.createObjectURL !== "function")
    return { durationSeconds: null, frameRate: null }
  const url = URL.createObjectURL(file)
  const video = document.createElement("video")
  video.preload = "metadata"
  video.muted = true
  video.playsInline = true
  try {
    video.src = url
    const durationSeconds = await withTimeout(
      new Promise<number | null>((resolve) => {
        const done = () =>
          resolve(Number.isFinite(video.duration) && video.duration > 0 ? video.duration : null)
        video.addEventListener("loadedmetadata", done, { once: true })
        video.addEventListener("error", () => resolve(null), { once: true })
      }),
      null,
    )
    const frameRate = await withTimeout(sampleFrameRate(video), null)
    return { durationSeconds, frameRate }
  } finally {
    URL.revokeObjectURL(url)
    video.removeAttribute("src")
  }
}

async function sampleFrameRate(video: HTMLVideoElement): Promise<number | null> {
  const request = (
    video as HTMLVideoElement & {
      requestVideoFrameCallback?: (cb: (now: number, meta: { mediaTime: number }) => void) => number
    }
  ).requestVideoFrameCallback
  if (typeof request !== "function") return null
  const frames: number[] = []
  try {
    await video.play()
  } catch {
    return null
  }
  await new Promise<void>((resolve) => {
    const stop = setTimeout(resolve, SAMPLE_MS)
    const tick = () => {
      frames.push(performance.now())
      if (frames.length >= 240) {
        clearTimeout(stop)
        resolve()
        return
      }
      request.call(video, tick)
    }
    request.call(video, tick)
  })
  video.pause()
  // Two frames are enough to measure an interval; one is not.
  if (frames.length < 2) return null
  const span = (frames[frames.length - 1] - frames[0]) / 1000
  if (span <= 0) return null
  const rate = Math.round(((frames.length - 1) / span) * 10) / 10
  return rate > 0 && rate <= 240 ? rate : null
}
