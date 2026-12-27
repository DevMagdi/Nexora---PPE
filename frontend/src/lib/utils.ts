import axios from "axios"
import { type ClassValue, clsx } from "clsx"
import { twMerge } from "tailwind-merge"

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs))
}

/**
 * Whether a string is written in the operator's script.
 *
 * The console's one rule for "may this reach a person": a backend detail with no Arabic in it is
 * a machine string, and the screen answers in the reader's language or not at all. It lives here
 * because two callers need the same answer - the toast (getErrorMessage) and the read card
 * (showsServerSentence) - and two rules meant a mixed sentence was shown in one place and hidden
 * in the other. An Arabic sentence naming a Latin table or camera is legitimate and passes.
 */
export function containsArabic(value: string): boolean {
  return /[\u0600-\u06FF]/.test(value)
}

export function getErrorMessage(error: unknown, fallback = "حدث خطأ غير متوقع"): string {
  if (typeof error === "string") return error
  if (axios.isAxiosError(error)) {
    if (!error.response || error.response.status >= 500)
      return "تعذّر الاتصال بالخادم. تحقّق من تشغيل الخدمة والموديل المعتمد ثم أعد المحاولة."
    const status = error.response?.status
    // A refusal is the permission model working, not a fault: the screen says what happened
    // in the reader's language, and never echoes a backend string back at them.
    if (status === 401) return "انتهت الجلسة. سجّل الدخول من جديد للمتابعة."
    if (status === 403) return "صلاحيات حسابك لا تتيح هذا الإجراء."
    if (status === 404) return "العنصر المطلوب غير موجود أو خارج نطاق حسابك."
    if (status === 429) return "محاولات كثيرة في وقت قصير. انتظر قليلًا ثم أعد المحاولة."
    const detail = (error.response?.data as { detail?: unknown } | undefined)?.detail
    if (typeof detail === "string") {
      if (detail.includes("ALLOWED_HTTP_CAMERA_PREFIXES"))
        return "مصدر HTTP أو أحد موارد HLS خارج القائمة المسموحة أو غير مفعّل؛ راجع إعدادات الخادم."
      if (detail.includes("ALLOWED_RTSP_PREFIXES"))
        return "عنوان RTSP خارج شبكة الكاميرات المسموحة أو لم تُضبط القائمة على الخادم."
      if (detail.includes("ALLOWED_VIDEO_DIR"))
        return "مسار الفيديو غير مسموح؛ استخدم ملفًا داخل مجلد الفيديو المحدد على الخادم."
      if (detail.includes("USB") || detail.includes("ALLOWED_USB_DEVICE_INDICES"))
        return "USB للتطوير المحلي فقط، ويحتاج تفعيلًا وفهرس جهاز مسموحًا على الخادم."
      if (detail.includes("HLS source URI") || detail.includes("match the URI scheme"))
        return "نوع المصدر لا يطابق الرابط؛ HLS يحتاج HTTP(S) بامتداد m3u8 وRTSP يحتاج البروتوكول المطابق."
      if (detail.includes("cannot create or change an account at level"))
        return "لا يمكنك إنشاء حساب بدور مساوٍ لدورك أو أعلى منه. اختر دورًا أقل من دورك."
      if (detail.includes("Port field conflicts"))
        return "المنفذ لا يطابق المنفذ المكتوب داخل الرابط؛ صحّح أحدهما."
      if (detail.includes("confined to a site administers that site only"))
        return "هذا الحساب مقيّد بموقع واحد، فلا ينشئ حسابات ولا يديرها إلا في موقعه."
      // A backend detail with no Arabic in it is a machine string, not a sentence for the
      // person reading the screen; the console answers in the reader's language or not at all.
      if (!containsArabic(detail)) return fallback
      return detail
    }
    if (detail && typeof detail === "object" && "message" in detail) {
      const message = (detail as { message?: unknown }).message
      if (typeof message === "string") return message
    }

    if (error.response?.status === 401) {
      return "بيانات الدخول غير صحيحة أو انتهت الجلسة. من فضلك سجّل الدخول مرة أخرى."
    }
    if (error.response?.status === 429) {
      return "محاولات كثيرة؛ انتظر قليلاً ثم حاول مرة أخرى."
    }
    if (error.message) return error.message
  }
  if (error instanceof Error) return error.message
  return fallback
}
