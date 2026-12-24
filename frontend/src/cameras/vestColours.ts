/**
 * The colours a vest can be, as the site names them.
 *
 * The server owns the palette: it decides what each colour means on the picture, and it
 * refuses a name it does not know with a 422. This list is the same palette, written out so
 * the screen can offer it. The `swatch` is only a dot beside the name; it is not what the
 * detector compares against.
 */
export const VEST_COLOURS = [
  { value: "blue", label: "أزرق", swatch: "#1d4ed8", tolerance: 18 },
  { value: "navy", label: "كحلي", swatch: "#1e293b", tolerance: 16 },
  { value: "hi_vis_yellow", label: "أصفر فسفوري", swatch: "#d4f000", tolerance: 8 },
  { value: "yellow", label: "أصفر", swatch: "#eab308", tolerance: 9 },
  { value: "lime", label: "أخضر ليموني", swatch: "#84cc16", tolerance: 7 },
  { value: "green", label: "أخضر", swatch: "#15803d", tolerance: 12 },
  { value: "orange", label: "برتقالي", swatch: "#f97316", tolerance: 9 },
  { value: "red", label: "أحمر", swatch: "#dc2626", tolerance: 10 },
  { value: "brown", label: "بني", swatch: "#78350f", tolerance: 10 },
  { value: "purple", label: "بنفسجي", swatch: "#7e22ce", tolerance: 15 },
  { value: "pink", label: "وردي", swatch: "#ec4899", tolerance: 12 },
  { value: "white", label: "أبيض", swatch: "#f8fafc", tolerance: 0 },
  { value: "grey", label: "رمادي", swatch: "#94a3b8", tolerance: 0 },
  { value: "black", label: "أسود", swatch: "#0f172a", tolerance: 0 },
] as const

export type VestColourValue = (typeof VEST_COLOURS)[number]["value"]

export function vestColour(value: string | null | undefined) {
  return VEST_COLOURS.find((colour) => colour.value === value) ?? null
}

/** The tolerance a colour starts with, before anyone tunes it for this zone's lighting. */
export function defaultTolerance(value: string): number {
  return vestColour(value)?.tolerance ?? 20
}
