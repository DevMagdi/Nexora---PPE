import type { ReadFailure } from "@/lib/readFailure"

/**
 * The sentence the degraded overview opens with, composed from the reads that actually failed.
 *
 * The screen used to print one hard-coded line - «الأرقام أدناه تُقرأ من سجل المخالفات وقائمة
 * المواقع مباشرة، وهي أرقام حقيقية» - whatever state those two reads were in. On the screen whose
 * event tiles were already saying «غير متاح الآن» because the violation log could not be read, the
 * one line meant to tell a reader what to trust promised a source it could not back.
 *
 * One function, called with the failures the screen holds, so the sentence cannot drift from the
 * tiles it describes: a screen that gains a read gains it here rather than a second copy of the
 * promise.
 */
export type DegradedReads = {
  /** The violation log, when this screen could not read it. */
  violations?: ReadFailure | null
  /** The site list, when this screen could not read it. */
  sites?: ReadFailure | null
}

export function degradedScope({ violations, sites }: DegradedReads): string {
  const events = Boolean(violations)
  const places = Boolean(sites)
  if (events && places)
    return "سجل المخالفات وقائمة المواقع غير مقروءين الآن، فلا أرقام من أي منهما في هذه الشاشة، وكل رقم لا يمكن قراءته مكتوب عليه ذلك."
  if (events)
    return "سجل المخالفات غير مقروء الآن، فلا أرقام منه في هذه الشاشة، وأرقام الأحداث والتنبيهات مكتوب عليها أنها غير متاحة. قائمة المواقع تُقرأ مباشرة."
  if (places)
    return "قائمة المواقع غير مقروءة الآن، فعدد المصانع والمواقع غير متاح. أرقام سجل المخالفات تُقرأ منه مباشرة."
  return "الأرقام أدناه تُقرأ من سجل المخالفات وقائمة المواقع مباشرة، وهي أرقام حقيقية. ما يحتاج قراءة الجدول غير المتاح مكتوب عليه ذلك."
}
