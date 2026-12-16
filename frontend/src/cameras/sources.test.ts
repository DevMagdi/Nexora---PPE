import { describe, expect, it } from "vitest"
import { SOURCE_OPTIONS, buildDvrUri, validateSourceInput } from "./sources"

describe("typed source input", () => {
  it("offers the DVR channel first and lists the seven actual adapters", () => {
    expect(SOURCE_OPTIONS.map((item) => item.value)).toEqual([
      "dvr",
      "rtsp",
      "rtsps",
      "http_mjpeg",
      "hls",
      "file",
      "usb",
    ])
  })
  it("does not confuse protocols, playlists, file paths or inline credentials", () => {
    expect(validateSourceInput("hls", "rtsp://192.168.10.20/live")).toBeTruthy()
    expect(validateSourceInput("hls", "https://camera.test/live.mjpg")).toBeTruthy()
    expect(validateSourceInput("http_mjpeg", "https://camera.test/live.m3u8")).toBeTruthy()
    expect(validateSourceInput("rtsps", "rtsp://192.168.10.20/live")).toBeTruthy()
    expect(validateSourceInput("rtsp", "rtsp://user:secret@192.168.10.20/live")).toBeTruthy()
    expect(validateSourceInput("file", "samples/config.txt")).toBeTruthy()
  })
  it("accepts the right URI without attempting server-side network policy checks", () => {
    expect(validateSourceInput("rtsp", "rtsp://192.168.10.20/live")).toBeNull()
    expect(validateSourceInput("hls", "https://camera.test/live.m3u8?channel=1")).toBeNull()
    expect(validateSourceInput("http_mjpeg", "http://192.168.10.20/video.mjpg")).toBeNull()
    expect(validateSourceInput("file", "samples/demo.mp4")).toBeNull()
    expect(validateSourceInput("rtsp", "")).toBeNull()
  })
})

describe("DVR channel paths", () => {
  // The path is built from the vendor and the channel, exactly as the server builds it.
  it("selects the main stream by default for each vendor family", () => {
    expect(buildDvrUri("hikvision", "192.168.10.40", "", 1, "main")).toBe(
      "rtsp://192.168.10.40:554/Streaming/Channels/101",
    )
    expect(buildDvrUri("hikvision", "192.168.10.40", "", 5, "main")).toBe(
      "rtsp://192.168.10.40:554/Streaming/Channels/501",
    )
    expect(buildDvrUri("dahua", "192.168.10.40", "8554", 3, "main")).toBe(
      "rtsp://192.168.10.40:8554/cam/realmonitor?channel=3&subtype=0",
    )
    expect(buildDvrUri("uniview", "192.168.10.40", "", 2, "main")).toBe(
      "rtsp://192.168.10.40:554/media/video3",
    )
  })
  it("marks the substream clearly, since it costs two thirds of the person size", () => {
    expect(buildDvrUri("hikvision", "10.0.0.5", "", 2, "sub")).toBe(
      "rtsp://10.0.0.5:554/Streaming/Channels/202",
    )
    expect(buildDvrUri("dahua", "10.0.0.5", "", 2, "sub")).toBe(
      "rtsp://10.0.0.5:554/cam/realmonitor?channel=2&subtype=1",
    )
  })
  it("needs an address before it can build anything", () => {
    expect(buildDvrUri("hikvision", "  ", "", 1, "main")).toBe("")
    expect(validateSourceInput("dvr", "")).toBeNull()
    expect(validateSourceInput("dvr", "rtsp://192.168.10.40:554/Streaming/Channels/101")).toBeNull()
    expect(validateSourceInput("dvr", "not-a-url")).toBeTruthy()
  })
})
