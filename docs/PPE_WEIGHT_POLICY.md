# سياسة الوزن المعتمد — Model/ppe.pt

## الوزن المعتمد والملفات المقبولة

| البند | القيمة |
| --- | --- |
| ملفات الوزن المقبولة | أي ملف محلي ينتهي بـ `.pt` أو `.onnx` (`ALLOWED_SUFFIXES`)؛ الافتراضي `Model/ppe.pt` |
| المسار الافتراضي | `Model/ppe.pt` |
| الثابت البرمجي | `app/core/model_policy.py` → `MODEL_FILENAME = "ppe.pt"` |
| البصمة الموصى بها | `PPE_MODEL_SHA256=15c758c669eeb557d9439bd18c5a3929680238122a95286210ca69e11af8218a` |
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

## الفئات المتوقعة من ppe.pt (13)

```text
Hardhat, NO-Hardhat, Safety Vest, NO-Safety Vest, Mask, NO-Mask,
Person, Gloves, NO-Gloves, Safety Boots, NO-Safety Boots, Goggles, NO-Goggles
```

- `Mask` و`NO-Mask` غير صناعيتين: تُتجاهلان في العرض والقواعد دون إسقاط التشغيل، ولا تظهران كفئات منتج أو عدادات.
- `NO-Safety Boots` و`Safety Boots` تُطبّعان إلى `NO-Boot` و`Safety Boots` في المفردات القياسية.
- لا تُطلب فئات `Ladder` أو `Cone` أو `Excavator`، وتُتجاهل إن ظهرت.
- الحد الأدنى للتحميل: `Person` و`Hardhat` و`NO-Hardhat` و`Safety Vest`.

## طبقة القرار الإلزامية

`resolve_ppe_conflicts` في `app/core/postprocess.py` تعمل قبل الرسم (`app/core/frame_annotator.py`) وقبل `violation_checker.py` وقبل عدادات الكاميرا وJSON:

- لا يظهر `Hardhat` و`NO-Hardhat` معًا على الشخص نفسه؛ الموجب يفوز عند التعادل أو الفرق `< 0.15` لصالح السالب.
- عتبة الدليل السالب `DETECTION_NEGATIVE_CONFIDENCE = 0.60` كحد أدنى (لا يمكن ضبطها أقل من ذلك)، وتُطبّق للعرض والتنبيه معًا؛ الموجب يظل يظهر من `DETECTION_CONFIDENCE` (0.50 افتراضيًا).
