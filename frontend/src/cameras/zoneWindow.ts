/**
 * The window rules the zone form can state before the server has to.
 *
 * The API refuses a window it cannot read: an hours window needs at least one day, a start and
 * an end, and a start that is not its own end. Those refusals arrive as a 422 whose sentence is
 * in English and whose subject is a field the form was already showing, so an operator who had
 * just drawn a polygon met "An hours window needs at least one day" and had to work out that a
 * weekday had to be ticked. The form knows the same rules, so it says them in Arabic and stops
 * the save instead of sending it.
 *
 * The whole family is here, not only the day list: an empty time and a start equal to its end
 * are the other two ways the same request is refused, and meeting them one 422 at a time is the
 * defect this closes. An end *before* the start is deliberately not a problem: it is the night
 * window (22:00-06:00), which the server reads as one that runs past midnight.
 */
export type ZoneWindowDraft = {
  mode: "always" | "hours"
  days: number[]
  start: string
  end: string
}

/** What is wrong with this window, in the operator's words, or null when it can be saved. */
export function windowProblem(draft: ZoneWindowDraft): string | null {
  if (draft.mode !== "hours") return null
  if (!draft.days.length)
    return "اختر يومًا واحدًا على الأقل، أو اجعل المنطقة محظورة على مدار اليوم."
  if (!draft.start || !draft.end)
    return "حدّد وقت البداية ووقت النهاية، أو اجعل المنطقة على مدار اليوم."
  if (draft.start === draft.end)
    return "البداية والنهاية نفس الدقيقة: هذا يوم كامل. اجعلها على مدار اليوم، أو غيّر أحد الوقتين."
  return null
}
