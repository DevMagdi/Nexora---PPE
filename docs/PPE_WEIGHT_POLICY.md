# سياسة الوزن المعتمد — Model/ppe.pt

## الوزن المعتمد والملفات المقبولة

| البند | القيمة |
| --- | --- |
| ملفات الوزن المقبولة | أي ملف محلي ينتهي بـ `.pt` أو `.onnx` (`ALLOWED_SUFFIXES`)؛ الافتراضي `Model/ppe.pt` |
| المسار الافتراضي | `Model/ppe.pt` |
| الثابت البرمجي | `app/core/model_policy.py` → `MODEL_FILENAME = "ppe.pt"` |
| البصمة الموصى بها | `PPE_MODEL_SHA256=ac162a4c1b1e5c94ab57578f9e5b30ca9d91862702ee8fbd225be152706a81c9` |
| ملف البديل العام | `Model/ppe-october-2026-10-07.pt` ببصمة `8ea2dc10d56f66b3b5adb80fc5094ac6b33f569068ac101852b209bd0df85266`؛ يُختار بـ`PPE_MODEL_PATH` مع تثبيت بصمته |
| محمّل النموذج | `app/core/detector.py` (منشئ `YOLO` واحد) |
| بوابة ما قبل التشغيل | `python -m app.model_check [--smoke]` |

## الرفض الصريح للأوزان unified

أي مسار أو اسم يحتوي `unified` أو `ppe_unified_best` يُرفض في:

- `Settings` عند قراءة `PPE_MODEL_PATH` (أي أن الخادم لا يبدأ).
- `app/core/model_policy.validate_model_path` قبل وبعد `resolve()` (بما في ذلك symlink يشير إلى وزن unified).
- `app/model_check` عند الفحص المسبق.

الرسالة الموحّدة:

```text
Weights must be a local .pt or .onnx checkpoint that the operator installed; any path or name containing 'unified' is refused.
```

هذه هي الجملة الواحدة المعلنة في `MODEL_POLICY_STATEMENT` داخل `app/core/model_policy.py`، ويقتبسها README وModel/README.md؛ واختبار `tests/unit/test_model_docs_match_code.py` يمنع انحراف أي مستند عنها.

ويُرفض أيضًا أي مسار يحتوي `://` (تنزيل غير مسموح)، وأي مسار فارغ، وأي ملف لا ينتهي بـ `.pt` أو `.onnx` بعد `resolve()`؛ أما اسم الملف نفسه فليس بوابة، و`ppe.pt` هو الافتراضي فقط.

## تثبيت الوزن وقراءة ما يعمل فعلًا

1. انسخ الملف إلى `Model/` أو أي مسار يقرأه الخدمة، ووجّه `PPE_MODEL_PATH` إليه.
2. احسب البصمة: `sha256sum Model/ppe.pt`، ثم اضبط `PPE_MODEL_SHA256` بالقيمة الناتجة.
3. افحص قبل التشغيل: `python -m app.model_check --smoke`.
4. بعد الإقلاع اقرأ الوزن المحمّل من `GET /api/v1/meta/system`: `model` هو اسم الملف المحمّل، و`model_identity` يحمل `sha256` و`size_bytes` و`backend` و`classes` و`pin`.

## التحقق من SHA-256

يُتحقق من البصمة فقط إن كانت `PPE_MODEL_SHA256` مضبوطة (64 حرفًا hex). عدم التطابق **يمنع الإقلاع** قبل تحميل أي محرك استدلال، ويذكر اسم الملف والبصمة المتوقعة والبصمة الفعلية؛ لا يوجد وضع «تحذير فقط». البصمة الموصى بها معلنة كقيمة منشورة في `RECOMMENDED_MODEL_SHA256` داخل `app/core/model_policy.py`، ولا يقرأها التطبيق وقت التشغيل؛ التنفيذ يعتمد على `PPE_MODEL_SHA256` وحدها، لذلك يجب تحديثها عند استبدال الوزن.

## مسار ONNX (int8)

ملف `.onnx` مدعوم فعليًا: يُثبَّت `requirements/onnx.txt` (نسخة التشغيل + onnxruntime، بلا torch)، ويُختار المسار من لاحقة الملف أو بفرض `PPE_MODEL_BACKEND=onnx` (فرضه على ملف `.pt` يُرفض برسالة تسمّي الخطأ، لا برسالة تثبيت onnxruntime). أسماء فئات التصدير تُضبط بـ `PPE_ONNX_CLASSES` بترتيب رقم الفئة (الافتراضي `Person,goggles,helmet,no-goggles,no-helmet,no-vest,vest`)، وتُطبَّع عبر نفس جدول المرادفات، ويُطبَّق عليها نفس الحد الأدنى للفئات ونفس بصمة `PPE_MODEL_SHA256`.

- **عدد الأسماء يجب أن يطابق عدد أعمدة الفئات في الرسم البياني.** يُقارن الطول بعرض الخرج عند الإقلاع، وأي اختلاف يمنع التشغيل برسالة تذكر العددين و`PPE_ONNX_CLASSES`؛ بدون هذا الفحص كانت الأعمدة الزائدة تُسقط بصمت (تصدير بـ13 عمودًا مع 7 أسماء كان يُهمل `no-gloves` بلا سجل).
- إذا كانت فئات التصدير بأسماء مختلفة، استخدم `PPE_MODEL_CLASS_MAP` لربطها بالمفردات (`head_helmet:Hardhat,no_head_helmet:NO-Hardhat`) بدل تعديل الكود.

القياس الفعلي للسرعة في [THROUGHPUT.md](THROUGHPUT.md)؛ على المعالج المرجعي كان تصدير int8 أبطأ من fp32، فاختيار التصدير قياس لا افتراض.

## فئات الوزن الافتراضي (13) وفئات البديل العام (25)

الوزن الافتراضي `Model/ppe.pt` (إعادة التدريب المصرية، بصمة `ac162a4c...`) يحمل الفئات الثلاث
عشرة بمفردات المنتج نفسها بأرقامها القياسية، فالقواعد الخمس كلها قابلة لإطلاق تنبيه به، ولا
يُتجاهل فيه إلا `Mask`/`NO-Mask`.

البديل العام `Model/ppe-october-2026-10-07.pt` هو تصدير 7 أكتوبر 2026، 25 فئة، وبصمته
`8ea2dc10...`. الربط بالمفردات الصناعية **بالاسم لا برقم الفئة**، لأن `Person` فيه رقم 8 بينما
موضعها في مفردات الـ13 هو 6.

```text
Excavator, Gloves, Hardhat, Ladder, Mask, NO-Hardhat, NO-Mask, NO-Safety Vest,
Person, SUV, Safety Cone, Safety Vest, bus, dump truck, fire hydrant, machinery,
mini-van, sedan, semi, trailer, truck and trailer, truck, van, vehicle, wheel loader
```

- **قاعدتان فقط يمكنهما إطلاق تنبيه** بهذا الوزن: الخوذة (Hardhat/NO-Hardhat) والسترة
  (Safety Vest/NO-Safety Vest).
- **القفازات**: فئة موجبة موجودة (Gloves) وسالبة **غائبة**؛ تُعرض المعدات ولا يُطلق تنبيه أبدًا.
- **الحذاء والنظارات**: الموجب والسالب **غائبان**؛ القاعدة لا تُنتج شيئًا إطلاقًا.
- «غائب» ليست «ضعيف»: لا توجد فئة في طبقة الخرج، فلا شيء يمكن أن يعمل ولا بيانات يمكن أن تقيسه.
- تُحفظ القواعد الثلاث على الكاميرا (قد يبقيها الموقع لوزن لاحق)، لكن استجابة الحفظ وبطاقة
  الكاميرا والعدادات الحيّة تنص على أن هذا الوزن لا يستطيع إطلاقها، والعداد يعرض
  `لا يعمل مع هذا الوزن` بدل صفر مضلِّل.
- تُسقط 19 فئة مع سبب معلن: `Mask`/`NO-Mask` غير صناعيتين، وفئات الآليات والمركبات
  (`Excavator`, `Ladder`, `SUV`, `Safety Cone`, `bus`, `dump truck`, `fire hydrant`,
  `machinery`, `mini-van`, `sedan`, `semi`, `trailer`, `truck and trailer`, `truck`, `van`,
  `vehicle`, `wheel loader`) ليست معدات وقاية. أي فئة غير مربوطة وغير معلنة كمسقَطة تُبلَّغ
  عند الإقلاع كـ`undeclared` بدل أن تختفي بصمت.
- التقرير نفسه يُحسب من الأسماء المحمَّلة عبر `app.core.ppe.capability_report`، ويُسجَّل عند
  الإقلاع، ويُخزَّن في كل ملف دقة، ويُقدَّم في `GET /api/v1/meta/system` تحت
  `rules_that_cannot_alert` و`missing_product_classes`.
- الحد الأدنى للتحميل ما زال `Person` و`Hardhat` و`NO-Hardhat` و`Safety Vest`. تحقيقه ليس
  دليل دقة على موقع صناعي.

## الجانب السالب هو الجانب الضعيف

على بيانات عامة (انظر [ACCURACY.md](ACCURACY.md)): عند حد التنبيه 0.60 يُطلق الوزن تنبيهًا
على 4 من 24 خوذة مفقودة و35 من 61 سترة مفقودة على GSNVB، و20 من 41 و43 من 90 على شريحة
اختبار v30. هذه أعداد لكل إطار بعد ربط الشخص وبعد حاسم التعارض بين الموجب والسالب، و**ليست**
أداءً على مستوى الحدث المستمر: التنبيه يحتاج دليلاً سالبًا مستمرًا لمدة `VIOLATION_PERSIST_SECONDS`
(8 افتراضيًا)، ومعدل الإطار الواحد ليس حدًّا أعلى ولا أدنى لمعدل الحدث. لا تُقتبس هذه الأرقام
كمعدل كشف في موقع.

## طبقة القرار الإلزامية

`resolve_ppe_conflicts` في `app/core/postprocess.py` تعمل قبل الرسم (`app/core/frame_annotator.py`) وقبل `violation_checker.py` وقبل عدادات الكاميرا وJSON:

- لا يظهر `Hardhat` و`NO-Hardhat` معًا على الشخص نفسه؛ الموجب يفوز عند التعادل أو الفرق `< 0.15` لصالح السالب.
- عتبة الدليل السالب `DETECTION_NEGATIVE_CONFIDENCE = 0.60` كحد أدنى (لا يمكن ضبطها أقل من ذلك)، وتُطبّق للعرض والتنبيه معًا؛ الموجب يظل يظهر من `DETECTION_CONFIDENCE` (0.50 افتراضيًا).
