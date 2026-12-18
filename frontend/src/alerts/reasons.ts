/**
 * Why an alert did not go out, in Arabic.
 *
 * The backend stores a code, never the channel's own English sentence: a supervisor reading an
 * Arabic screen cannot act on "24 hours passed and no approved template in this language". A
 * code with no translation here renders an honest Arabic sentence rather than the raw key, so a
 * new failure mode is visibly unknown instead of visibly broken.
 */
const REASONS: Record<string, string> = {
  no_template_for_language:
    "لا توجد رسالة معتمدة بهذه اللغة على حساب واتساب؛ لن تُسلَّم الرسائل حتى يُعتمد القالب.",
  template_not_approved: "قالب الرسالة غير معتمد على حساب واتساب.",
  outside_service_window:
    "مرّ أكثر من 24 ساعة على آخر رسالة من المشرف، ولا يُسمح برسالة جديدة بدون قالب معتمد.",
  chat_not_found: "معرّف المحادثة غير صحيح: القناة لا تجد المستلم.",
  auth_failed: "بيانات دخول القناة مرفوضة؛ تحقّق من الرمز أو كلمة المرور.",
  rate_limited: "القناة رفضت الإرسال مؤقتًا بسبب كثرة الرسائل؛ أعد المحاولة بعد قليل.",
  media_too_large: "صورة الدليل أكبر من الحد المسموح للقناة، فأُرسلت الرسالة بدونها.",
  network_error: "تعذّر الوصول إلى خدمة القناة: الشبكة أو المهلة.",
  not_configured: "القناة غير مهيّأة، فلا تُرسل أي تنبيهات منها.",
  template_mismatch: "قالب الرسالة لا يطابق المتغيّرات المُرسلة؛ صحّح المتغيّرات أو القالب.",
  template_paused: "القالب موقوف من واتساب؛ أعد اعتماده أو استخدم قالبًا آخر.",
  recipient_unreachable: "رقم المستلم غير صالح أو غير مسجّل على واتساب.",
  account_restricted: "حساب واتساب مقيّد؛ راجع الفواتير أو قدّم اعتراضًا إلى ميتا.",
  violation_not_saved: "لم تُحفظ المخالفة في قاعدة البيانات، فلم يُسجَّل الحدث ولم يُرسل تنبيه.",
  evidence_not_saved:
    "المخالفة اتسجلت والتنبيه اتبعت، لكن صورة الدليل ماتحفظتش (قرص ممتلئ أو صلاحيات على مجلد الأدلة). اتعامل مع التنبيه كأنه صحيح وروح للمكان، وبلّغ مسؤول النظام.",
  alert_queue_full: "طابور التنبيهات امتلأ فأُسقط هذا التنبيه؛ القناة لم تحاول إرساله.",
  handler_raised: "توقّفت القناة بخطأ داخلي أثناء الإرسال.",
  handler_failed: "لم تُرسل الرسالة، ولم تفصح القناة عن سبب مصنّف.",
}

export function reasonLabel(code: string): string {
  return REASONS[code] ?? "لم تُرسل الرسالة لسبب غير معروف بعد؛ راجع سجل القناة."
}

export function hasReasonLabel(code: string): boolean {
  return code in REASONS
}
