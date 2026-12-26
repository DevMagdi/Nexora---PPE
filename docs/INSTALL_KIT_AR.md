# حزمة تركيب موقع — Mantik PPE

هذه هي القائمة اللي بتمشي عليها من سيرفر فاضي إلى خدمة شغالة على موقع عميل، ومنها إلى كاميرا
حقيقية بحدث مسجّل، وتنتهي بسجل تسليم. مكتوبة بترتيب التنفيذ: كل خطوة ليها أمر، ونتيجة متوقعة،
وشرط توقف.

**اقرأ ده قبل أي حاجة:** المسار (أ) هو اللي اتنفّذ فعليًا واتجرّب من الصفر في بيئة نضيفة،
وسجله في `docs/install-kit/DRY_RUN.md`. المسار (ب) مكتوب وموصوف فقط، و**لم يُنفَّذ** في هذه
البيئة لأنها لا تشغّل Docker. اللي بيوقّع على الحزمة لازم يعرف الفرق ده قبل ما يقرأ.

---

## ٠. قبل ما تبدأ

| الحاجة | المسار (أ) سيرفر واحد | المسار (ب) Docker |
| --- | --- | --- |
| نظام | Ubuntu 22.04/24.04، 4 أنوية، 8 جيجا ذاكرة، 100 جيجا قرص | نفسها + Docker وCompose |
| Python | 3.11 بالضبط | داخل الصورة |
| قاعدة بيانات | PostgreSQL 16 على نفس السيرفر | حاوية postgres:16 |
| TLS | Caddy على نفس السيرفر | حاوية caddy |
| الوزن | `Model/ppe.pt` من تاريخ المستودع، بصمة `ac162a4c…81c9` (والبديل العام `Model/ppe-october-2026-10-07.pt` ببصمة `8ea2dc10…5266`) | نفسها، تُركَّب read-only |

قرارين لازم يتاخدوا قبل التركيب، وكل واحد فيهم بيغيّر الحزمة:

1. **العميل عنده كاميرات IP موجودة ولا لأ؟**
   - عنده: هناخد RTSP من الكاميرا أو من الـDVR/NVR، والباقي زي ما هو في الخطوة ٩.
   - مش عنده: نفس التركيب، بس الكاميرا بتتشتري بمواصفات صفحة
     `docs/CAMERA_PLACEMENT_AR.md` (عدسة والمسافة)، ومفيش فرق في البرنامج.
2. **قناة التنبيه.** الإنتاج مش بيقلع من غير قناة. `setup_onprem.py` بياخد أي قناة من
   البيئة، مش تلجرام بس:

   | القناة | المتغيرات |
   | --- | --- |
   | تلجرام | `TELEGRAM_BOT_TOKEN` و`TELEGRAM_CHAT_ID` |
   | ويب هوك | `WEBHOOK_URL` (أو `SLACK_WEBHOOK_URL`) |
   | بريد | `SENDER_EMAIL` و`RECEIVER_EMAIL` و`SMTP_HOST` و`EMAIL_PASSWORD` — الأربعة مع بعض |
   | واتساب | مش من السكريبت: بيحتاج اعتماد قالب من ميتا الأول، وبعدها يتكتب في `.env` |

   نص قناة مرفوض (توكن بلا chat id، أو بريد ناقص متغير): الرسالة بتسمّي الناقص. ولو اخترت
   قناة مش من دول، المسار الوحيد هو `--allow-no-alert-channel` وبعدها تعدّل `.env` بإيدك —
   والسكريبت بيطبع تحذير واضح إنك عملت كده.

---

## المسار (أ) — سيرفر واحد بدون Docker  ·  **مُنفَّذ ومُثبت**

### ١. مستخدم الخدمة والمسارات

```bash
sudo useradd --system --create-home --shell /usr/sbin/nologin mantik
sudo mkdir -p /opt/nexora /var/nexora/{videos/uploads,backups,violation_frames,handover}
sudo chown -R mantik:mantik /opt/nexora /var/nexora
```

`/opt/nexora` كود، و`/var/nexora` حالة (فيديو، صور دليل، نسخ احتياطية). الحالة مش جوه الكود:
كده تحديث الكود مش بيمسح الأدلة.

### ٢. الكود على النسخة المعتمدة

```bash
sudo -u mantik git clone https://github.com/DevMagdi/Nexora---PPE.git /opt/nexora
cd /opt/nexora
sudo -u mantik git checkout <commit-approved-by-review>
sudo -u mantik git rev-parse HEAD^{tree}      # سجّل الشجرة في سجل التسليم
```

### ٣. الوزن: من التاريخ، مش من رسالة

الوزن مش في الشجرة افتراضيًا، وهو موجود في تاريخ المستودع نفسه:

```bash
sudo -u mantik git show <commit-approved-by-review>:Model/ppe.pt > Model/ppe.pt
sha256sum Model/ppe.pt
# لازم يطبع: ac162a4c1b1e5c94ab57578f9e5b30ca9d91862702ee8fbd225be152706a81c9
stat -c %s Model/ppe.pt
# لازم يطبع: 52010989
```

البديل العام للمشاهد العامة (25 فئة، قاعدتان فقط يمكنهما إطلاق تنبيه) محفوظ في الشجرة باسم
`Model/ppe-october-2026-10-07.pt`، ببصمة
`8ea2dc10d56f66b3b5adb80fc5094ac6b33f569068ac101852b209bd0df85266` وحجم 52048402 بايت؛ اختياره
يكون بـ`PPE_MODEL_PATH` مع تثبيت بصمته في `PPE_MODEL_SHA256`.

لو البصمة مختلفة، وقّف. وزن مختلف = أرقام دقة مختلفة = كل كلام الحزمة دي مش عن الملف اللي
هو مركّب.

### ٤. بيئة التشغيل

```bash
cd /opt/nexora
sudo -u mantik python3.11 -m venv .venv
sudo -u mantik .venv/bin/pip install -r requirements/base.txt   # أو requirements/onnx.txt لنسخة ONNX
```

### ٥. ملف البيئة والأسرار

```bash
sudo -u mantik TELEGRAM_BOT_TOKEN=... TELEGRAM_CHAT_ID=... \
  .venv/bin/python scripts/setup_onprem.py --mode venv \
    --host mantik.site.lan --rtsp-prefix rtsp://192.168.10.20:554
```

- بيكتب `/opt/nexora/.env` بصلاحية 0600: أسرار عشوائية (JWT، مفتاح تشفير كلمات الكاميرات،
  مفتاح النسخ)، `DATABASE_URL` على `127.0.0.1`، `PPE_MODEL_SHA256` على بصمة النسخة المشحونة،
  و`NEXORA_HTTPS_PORT`.
- بيطبع **كلمة مرور المدير المؤقتة مرة واحدة**. سلّمها لقناة خاصة، مش في شات جماعي.
- بياخد التوكن من البيئة مش من سطر الأمر، عشان ما يتسجلش في تاريخ الشِل.
- لو المنفذ 443 مشغول: `--https-port 8443` (وأصل CORS بيتكتب بالمنفذ صح).
- لو التركيب مش في `/opt/nexora`: `--site-root` و`--state-root`.

### ٦. قاعدة البيانات

التركيب بيستخدم **دورين** مش دور واحد: `nexora_migrate` بيملك الجداول وبيعمل الترحيل،
و`nexora_app` بيخدم الطلبات وبيكتب صفوف بس. الكلمتين بيتولدوا في `.env`
(`NEXORA_MIGRATE_PASSWORD` و`NEXORA_APP_PASSWORD`)، والدور اللي بيخدم مابيقدرش يعدّل
سجل التدقيق — وده اللي بيخلي السجل مقفول.

```bash
sudo -u postgres createdb -E UTF8 -T template0 ppe_detection
sudo -u postgres psql -d ppe_detection \
  -v migrate_password="<NEXORA_MIGRATE_PASSWORD من .env>" \
  -v app_password="<NEXORA_APP_PASSWORD من .env>" \
  -v dbname=ppe_detection \
  -f scripts/db_roles.sql
```

قاعدة البيانات لازم تكون UTF8: الأسماء العربية بتتخزن في `varchar(n)`، وعلى تجمّع مش UTF8
الـ`n` بيتحسب بايت فاسم زي `خط التعبئة` ممكن يترفض. البرنامج بيرفض يشتغل على تجمّع مش UTF8
وبيقول الأمر الصح.

الترتيب مهم: `createdb` الأول، وبعده `db_roles.sql` لأن السكربت هو اللي بيعمل الدورين.
مالك قاعدة البيانات مش لازم يكون `nexora_migrate`؛ السكربت بيدّي الصلاحيات بنفسه.

الكلمتين اللي في الأمر فوق بتتنسخ من `.env` **من غير** علامات التنصيص اللي حوالين القيمة في
الملف: لو دخلت بعلاماتها، الدور بيتعمل وكلمة مروره فيها `'` والتطبيق مش هيقدر يتصل.

`scripts/db_roles.sql` آمن لو اتشغّل مرتين. لو الدور موجود بالفعل، السكربت مابيغيّرش كلمة
مروره: غيّرها بـ`ALTER ROLE nexora_app PASSWORD '...'`.

**تركيب موجود بالفعل** (نسخة قديمة بدور واحد): شغّل
`sudo -u postgres psql -d ppe_detection -v migrate_password=... -v app_password=... -v dbname=ppe_detection -f scripts/upgrade_to_two_roles.sql`،
وبعدها ظبّط `DATABASE_URL` و`MIGRATION_DATABASE_URL` في `.env` وأعد التشغيل.
**دي نقطة توقف إجبارية مش تحذير:** نكسورا هيرفض البدء لو دور الخدمة مالك `audit_logs`؛ التركيب القديم لازم يشغّل `scripts/upgrade_to_two_roles.sql` ويضبط `DATABASE_URL` على `nexora_app` و`MIGRATION_DATABASE_URL` على `nexora_migrate`. التركيبات الجديدة من `scripts/setup_onprem.py` مجهزة بالدورين ومش محتاجة الخطوة دي.

### ٧. بناء الواجهة — **قبل** التشغيل

الصورة بتخدم `frontend/dist`، والتثبيت النضيف مابيكونش فيه. لو شغّلت الخدمة الأول، أول سطر في
السجل هيبقى `Frontend bundle not found — API-only mode`، وده في قائمة التوقف تحت. ابنِ الأول:

```bash
sudo -u mantik bash -lc 'cd /opt/nexora/frontend && npm ci && npm run build'
test -f /opt/nexora/frontend/dist/index.html && echo "console built"
```

بعد أي إعادة بناء للواجهة، الخدمة الشغالة لسه بتخدم النسخة القديمة: `systemctl restart
nexora-api` وإلا التغيير مش موجود على الشاشة.

### ٨. الترحيل والتشغيل

```bash
sudo cp deploy/systemd/nexora-api.service deploy/systemd/nexora-caddy.service \
        deploy/systemd/nexora-audit-checkpoint.service deploy/systemd/nexora-audit-checkpoint.timer \
        /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now nexora-api nexora-caddy
sudo systemctl enable --now nexora-audit-checkpoint.timer
journalctl -u nexora-api -n 40 --no-pager
```

**الـtimer اللي بيقفل سجل التدقيق.** سجل التدقيق ممنوع يتعدّل على الدور اللي بيخدم، بس الجدول
نفسه مش شايف ديله: لو أحدث الصفوف اتمسحت، السلسلة اللي فاضلة بتتحقق من أولها وبتقول «سليمة»،
والصفوف اللي اتشالت مش باينة. الـcheckpoint هو المرساة اللي بره الجدول، والوحدة
`nexora-audit-checkpoint.timer` بتشغّل `python -m app.cli audit-checkpoint` **كل ساعة** — نفس
الأمر اللي في `docs/AUDIT_TRAIL_ROLES.md`، بس متسطّب مع المنتج مش مكتوب في ورقة.

- الساعة دي كفاية: كل صف جديد بعد آخر checkpoint بيبقى هو الجزء اللي لسه مش مربوط، وساعة من
  الصفوف أرخص بكتير من ديل ممسوح مش باين.
- `Persistent=true`: لو السيرفر كان مقفول وقت الميعاد، الـtimer بيشتغل أول ما يفتح بدل ما يفوّت
  النافذة.
- لو التشغيل فشل — السجل مش متحقق، أو القاعدة مش رادة — الأمر بيرجع بكود ٢ والوحدة بتتسجل
  `failed`، فبتشوفها في `systemctl --failed` وفي `journalctl -u nexora-audit-checkpoint`. مفيش
  فشل صامت.

**إزاي تتأكد إنه شغال فعلًا:**

```bash
systemctl list-timers nexora-audit-checkpoint.timer --no-pager
journalctl -u nexora-audit-checkpoint -n 20 --no-pager
sudo -u mantik /opt/nexora/.venv/bin/python scripts/verify_audit_chain.py
```

المتوقع في السجل سطر زي `Audit checkpoint 1: 42 sealed rows, last seal 9f3c…`، وفي آخر أمر
`audit chain: the trail is intact; checkpoint 1 anchors 42 row(s)`. ولو الـtimer مش شغال، الأمر
الأخير بيقول `no checkpoint: the tail is unanchored` — وده بالظبط اللي الوحدة دي بتمنعه.

لو التركيب مش في `/opt/nexora`، متنسخش الوحدات بإيدك: `sudo scripts/install_audit_checkpoint_timer.sh --site-root <مسار التركيب>` بيكتب المسارات الصح، بيعمل enable، وبيجرّب أول
تشغيل قبل ما يسيبك.

**لو قاعدة البيانات في حاوية على نفس السيرفر** (يعني مفيش `postgresql.service` على الهوست): الوحدة
مش بتشترط خدمة القاعدة، فبتتسطّب وتشتغل عادي. أول تشغيل ممكن يفشل لو القاعدة لسه بتقلع — الأمر
بيرجع ٢ والوحدة بتتسجل `failed`، والساعة اللي بعدها بتحفظ عادي. السكريبت بيقولك انت في أنهي حالة
من التلاتة قبل ما يسطّب: قاعدة على الهوست، قاعدة في حاوية، ولا واحدة — عشان ما تكتشفش بنفسك
بعد أسبوع إن مفيش حاجة بتتحفظ.

الخدمة بتطبّق ترحيلات Alembic بنفسها عند الإقلاع، وبتنشئ حساب المدير الأول **لو وفقط لو** جدول
المستخدمين فاضي. المتوقع في السجل:

```text
Serving checkpoint Model/ppe.pt (torch, sha256=ac162a4c…81c9, pin=enforced)
Database migrations applied
Bootstrap industrial admin created: username=admin (CHANGE PASSWORD!)
Camera manager started — API is ready
```

**شرط توقف:** لو ظهر `refused` أو `pin` مش `enforced`، أو السجل قال `Frontend bundle not found`
على تثبيت إنتاجي، متكملش.

### ٩. أول دخول، وأول موقع، وأول حساب

1. افتح `https://<host>`، ثبّت جذر Caddy الداخلي على الأجهزة المعتمدة
   (`/var/lib/caddy/.local/share/caddy/pki/authorities/local/root.crt`).
2. ادخل بـ`admin` وكلمة المرور المؤقتة، وغيّرها فورًا. النظام بيمنع أي شغل قبل التغيير.
3. **المصنع/الموقع:** شاشة «المصانع والمواقع» → أضف الموقع بنوعه (مصنع/إنشاءات/ورشة/مخزن/صناعي)
   وعنوانه.
4. **الحسابات:** من شاشة المستخدمين أصدر حساب مشرف وردية وحساب مشاهدة. كلمات المرور المؤقتة
   تظهر مرة واحدة. حساب Admin إضافي من الـCLI فقط:

```bash
sudo -u mantik /opt/nexora/.venv/bin/python -m app.cli create-user --username site.admin --role admin
```

### ١٠. التأكد إن التثبيت فاضي فعلًا

```bash
sudo -u mantik /opt/nexora/.venv/bin/python -m app.cli list-users
```

المتوقع: الحسابات اللي أصدرتها بس. **مفيش بيانات عرض:** لا `seed-demo` ولا مواقع بأسماء
«(بيانات تجريبية)». لو التثبيت ده اتعمل عليه عرض قبل كده:

```bash
sudo -u mantik /opt/nexora/.venv/bin/python -m app.cli demo-purge
```

### ١١. القدرات: اللي الوزن ده يقدر يعمله واللي لأ

دي الخطوة اللي بتفرق بين تركيب وتسليم. اقرأ التقرير من الخدمة نفسها:

```bash
curl -s --cacert /var/lib/caddy/.local/share/caddy/pki/authorities/local/root.crt \
  https://<host>/api/v1/meta/system -b cookies.txt | jq '{
    model, sha256: .model_identity.sha256, backend: .model_identity.backend,
    rules_that_cannot_alert, rules_that_cannot_display, missing_product_classes }'
```

**الرقم ده بيتغير مع الوزن، فاقرأ اللي الخدمة بتقوله عندك، مش اللي مكتوب هنا.** على الوزن
الافتراضي المشحون (النسخة المصرية، بصمة `ac162a4c…81c9`) القواعد الخمسة كلها بتشتغل:

```json
{"rules_that_cannot_alert": [], "rules_that_cannot_display": [], "missing_product_classes": []}
```

ولو الموقع مركّب الوزن القديم كبديل (`PPE_MODEL_PATH=Model/ppe-october-2026-10-07.pt`)، النتيجة:

```json
{"rules_that_cannot_alert": ["gloves","boots","goggles"],
 "rules_that_cannot_display": ["boots","goggles"],
 "missing_product_classes": ["NO-Gloves","Safety Boots","NO-Boot","Goggles","NO-Goggles"]}
```

اقرأها كده، ومتقراهاش كرقم واحد:

- **على الوزن القديم:** القفازات بتتعرض ومابتنبّهش أبدًا (الفئة السالبة `NO-Gloves` مش في
  الوزن)، والحذاء والنظارات مابيتعرضوش ومابتنبّهوش (الفئة الموجبة والسالبة مش في الوزن).
- **على الوزن الافتراضي:** مفيش حاجة ناقصة، ومفيش قاعدة متوقفة. لو اللستة مش فاضية على التركيب
  الافتراضي، يبقى الملف اللي اتحمّل مش الملف المعتمد — ارجع للخطوة ٣.

**ده مش عيب ضبط بيتصلح في الموقع، وده مش ضعف دقة.** مفيش فئة في مخرج الموديل، فمفيش حاجة
تقدر تشتغل. الخطوة دي بتتكتب في سجل التسليم (الخطوة ١٢) قبل أي كلام مع العميل عن القواعد.

### ١٢. كاميرا حقيقية من الأول للآخر

**(أ) سجّل المصدر.** شاشة إدارة الكاميرات → كاميرا جديدة:

- النوع `rtsp`، والرابط كامل `rtsp://<ip>:554/<path>`، والمستخدم وكلمة المرور في حقولهم
  (مش جوه الرابط).
- الشبكة لازم تكون في `ALLOWED_RTSP_PREFIXES` وإلا الاتصال بيترفض — الأصل الدقيق مش نطاق واسع.
- **البث الرئيسي**، وفاصل الإطارات المرجعية في الكاميرا ≤ ٢ ثانية.
- فعّل القواعد اللي هتستخدمها. استجابة الحفظ فيها `rules_the_checkpoint_cannot_raise`: لو فيها
  حاجة، دي قواعد هتفضل محفوظة ومش هتنبّه أبدًا بالوزن ده.

**(ب) ارسم منطقة العمل** على الأرض حوالين مكان وقوف الناس، نوعها «منطقة عمل — يُحتسب داخلها
الإنذار». الكاميرا الجديدة **صامتة قبل رسم المنطقة**، وده مقصود.

**(ج) شغّل المصدر.** التشغيل مابينجحش غير لما يوصل **إطار مُعالج**، مش لما الاتصال يفتح بس.

**(د) أثبت التلاتة، بالترتيب:**

```bash
# 1) البث اتصل: الحالة والحجم وعمر آخر إطار
curl -s .../api/v1/cameras/<id> -b cookies.txt | jq '{connection_status,is_running,health}'
# 2) الإطارات وصلت التحليل: عدادات الاستدلال
curl -s .../api/v1/metrics -b cookies.txt | jq '.inference, .cameras'
# 3) الحدث ظهر، ومعه المنطقة
curl -s .../api/v1/violations -b cookies.txt | jq '.items[0] | {violation_type,zone,confidence,frame_path}'
```

الحدث بيتسجل بعد **٨ ثواني** من تصنيف سالب متواصل، وبيتكرر بعد **٦٠ ثانية** على الأقل لكل
كاميرا/قاعدة. صورة الدليل بتتحفظ في `violation_frames/camera_<id>/`، والمسار في الحدث نسبي
للمجلد ده.

**(هـ) لو الصناديق على الأشخاص ظاهرة ومفيش أي صندوق معدات خالص:** الشك في البث أو المفك، مش
في الموديل. بث بيتفك بأخطاء مراجع (co-located POC، mmco unref، أو رسائل h264 في سجل المفك)
بيبان للناس طبيعي، وبيضيّع فئات المعدات بصمت: المشغّل بيشوف صناديق أشخاص، وصفر مخالفات، ويقرا
موقع خطر على إنه سليم. جرّب نفس الإطار كملف فيديو من صفحة التحليل: لو الفئات ظهرت هناك، العيب
في البث (المصدر أو الشبكة أو المفك) ومش في الوزن.

**شرط توقف:** لو الحدث ظهر بـ`zone: null`، المنطقة مش حاوية نقطة القدم — أعد رسمها على الأرض.
ولو الإطارات مش واصلة، شوف فاصل الإطارات المرجعية قبل أي حاجة تانية.

### ١٣. سجل التسليم

```bash
sudo -u mantik /opt/nexora/.venv/bin/python -m scripts.commission_site \
  --base-url https://<host> \
  --ca-cert /var/lib/caddy/.local/share/caddy/pki/authorities/local/root.crt \
  --username admin \
  --expected-sha256 ac162a4c1b1e5c94ab57578f9e5b30ca9d91862702ee8fbd225be152706a81c9 \
  --expected-commit "$(git -C /opt/nexora rev-parse HEAD)" \
  --expected-tree "$(git -C /opt/nexora rev-parse HEAD^{tree})" \
  --out /var/nexora/handover
```

`--expected-sha256` **مطلوب** ومش اختياري: سجل مش مثبّت بالبصمة بيوصف تشغيل واحد مش تثبيت.
بيسأل على كلمة المرور (أو `--password-stdin`)، وبيقرأ من الخدمة نفسها: الوزن وبصمته، والكوميت
والشجرة اللي اتبنى منهم، القواعد
المتوقفة (بشكلين منفصلين)، غياب بيانات العرض، قناة التنبيه، وكل كاميرا (حالة، عمر آخر إطار،
مناطق عمل). بيكتب `commission-<time>.md` و`.json`، وبيرجع كود ٠ لو كل الفحوص المطلوبة نجحت.
الملف ده هو اللي بيتسلّم للعميل وبيتقرأ قبل أي وعد بالقواعد.

---

## المسار (ب) — Docker Compose  ·  **موصوف فقط، لم يُنفَّذ هنا**

نفس الخطوات ١–٥، وبعدها:

```bash
sudo -u mantik TELEGRAM_BOT_TOKEN=... TELEGRAM_CHAT_ID=... \
  .venv/bin/python scripts/setup_onprem.py --mode compose --host mantik.site.lan \
    --rtsp-prefix rtsp://192.168.10.20:554
sudo docker compose up --build -d
sudo docker compose ps
sudo docker compose logs -f app
```

الفرق عن المسار (أ): القاعدة والوكيل حاويات، و`DATABASE_URL` بيشاور على `db:5432`، والـCaddy
بيوصل على `app:8000`. أوامر الإدارة جوه الحاوية:

```bash
sudo docker compose exec app python -m app.cli list-users
sudo docker compose exec app python -m scripts.commission_site --base-url https://<host> ...
```

**قفل سجل التدقيق في المسار (ب).** نفس المرساة، بشكل تاني: مفيش systemd على السيرفر ده،
فالـ`docker-compose.yml` فيه خدمة `checkpoint` بتشغّل `python -m app.cli audit-checkpoint` كل
ساعة جوه صورة التطبيق. مفيش حاجة على السيرفر نفسه مطلوبة.

```bash
sudo docker compose logs checkpoint --tail 20      # سطر الحفظ: Audit checkpoint N: M sealed rows
sudo docker compose exec app python scripts/verify_audit_chain.py
```

`scripts/` بقت جوه صورة النشر (كانت مش موجودة، فأي أمر في الحزمة بيتشغل جوه الحاوية كان بيرجع
`No module named scripts`). المتوقع من الأمر التاني `the trail is intact; checkpoint N anchors M row(s)`،
وأول ما الـtimer يشتغل مرة تانية الرقم `M` بيكبر. لو الـtimer واقف، السطر بيقول
`no checkpoint: the tail is unanchored`.

الخدمة دي بتقرأ نفس `.env`، وبتستخدم `DATABASE_URL` و`MIGRATION_DATABASE_URL` زي التطبيق. الصف
نفسه بيتكتب بدور الخدمة (`nexora_app` عنده `INSERT` على جدول الـcheckpoints)، و`MIGRATION_DATABASE_URL`
متمرر لأن الـCLI بيطبّق الترحيلات قبل ما يكتب.

ولو التشغيل فشل، الحاوية بتستنى دقيقة وبتخرج بكود غير صفري، و`restart: unless-stopped` بيعيد
تشغيلها: `docker compose ps` بيوري `Restarting` بدل `Up`، فمش محتاج تقرا اللوج عشان تعرف إن
المرساة واقفة. الدقيقة دي مقصودة: السلسلة المكسورة بتتفشل جوّه الفحص اللي بيمشي على كل صف مختوم
ويحسب ختمه، فإعادة فورية في حلقة كانت هتصرف المعالج على إثبات نفس الكسر. المحاولة بتتعاد كل
دقيقة لحد ما ترجع — مش بتستسلم ولا بتفضل `Up` وهي مش بتحفظ.

**اللي لازم يتقال بصراحة:** المسار ده مبني على `docker-compose.yml` الموجود في المستودع،
و`scripts/ci.sh deployed` بيبني الصورة ويشغّل الترحيل على قاعدة compose في CI — لكن **مفيش
تشغيل كامل له على موقع أو في هذه البيئة**. أول واحد بيشغّله لازم يعتبر نفسه أول من يشغّله،
ويبدأ بموقع تجريبي مش موقع عميل.

### لو التركيب على Compose موجود بالفعل

التركيب اللي اتعمل قبل التعديل ده فيه في `/opt/nexora/.env` السطر
`DATABASE_URL=sqlite+aiosqlite:///./ppe_detection.db`. السطر ده بيغلب القيمة المكتوبة في
`docker-compose.yml` (`db:5432`)، فالتطبيق بيبقى بيكتب في ملف جوه الحاوية نفسها، والملف ده
بيتمسح مع الحاوية لما تتعاد — يعني كل المخالفات اللي اتسجلت بتضيع.

خلّي السطرين في `.env` كده (القيم الأربعة كلها موجودة في نفس الملف):

```bash
DATABASE_URL=postgresql+asyncpg://nexora_app:<NEXORA_APP_PASSWORD>@db:5432/ppe_detection
MIGRATION_DATABASE_URL=postgresql+asyncpg://nexora_migrate:<NEXORA_MIGRATE_PASSWORD>@db:5432/ppe_detection
```

أو امسح السطر خالص عشان `docker-compose.yml` يستخدم القيمة الافتراضية بتاعته، وبعدها:

```bash
sudo docker compose up -d --force-recreate app
```

اتأكد إن القاعدة اللي التطبيق شايفها هي خدمة `db` مش ملف:

```bash
sudo docker compose exec app python -c "from app.core.config import settings; print(settings.DATABASE_URL.rsplit('@', 1)[-1])"
```

ومن النسخة دي، أي تشغيل بـ `APP_ENV=prod` على قاعدة SQLite بيرفض يقلع، إلا لو حطيت
`ALLOW_SQLITE_IN_PRODUCTION=true` في `.env` وأنت متعمّد إن القاعدة تبقى ملف بتعمل له نسخ بنفسك.

---

## لو العميل مش عنده كاميرات

البرنامج زي ما هو، اللي بيتغير التوريد:

1. اختار الكاميرا بعدسة من جدول `docs/CAMERA_PLACEMENT_AR.md` على مسافة التركيب الفعلية.
2. اتأكد إن الكاميرا بتطلع RTSP (مش تطبيق سحابي فقط) وفاصل الإطارات المرجعية قابل للضبط.
3. ركّب على ارتفاع ٢٫٥–٣ م بزاوية لتحت، والعامل في نص الصورة.
4. قيس بالعين: العامل لازم يملا ٤٠٪ من ارتفاع الصورة على الأقل. أقل من كده متكملش.

---

## قائمة التوقف — متكملش لو

- بصمة الوزن مختلفة، أو السجل مش بيقول `pin=enforced`.
- الخدمة قلعت من غير قناة تنبيه (الإنتاج بيرفض يقلع أصلًا، وده صح).
- التثبيت فيه أي صف «بيانات تجريبية».
- القاعدة SQLite والتشغيل `APP_ENV=prod` (بيرفض يقلع أصلًا، وده صح).
- الكاميرا «متصلة» ومفيش إطار مُعالج.
- الحدث ظهر من غير منطقة.
- الـtimer بتاع قفل السجل مش شغال، أو آخر تشغيل ليه `failed` في `systemctl --failed` (مساره (أ))،
  أو `docker compose logs checkpoint` بيقول `audit checkpoint failed` (مساره (ب)).
- فحص واحد من فحوص `commission_site` رجع فاشل.
