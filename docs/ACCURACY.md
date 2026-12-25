# Accuracy: what these numbers say, and what they do not

Every figure below was computed by `scripts/measure_accuracy.py` on data this repository
can name, against the October checkpoint this repository keeps as the general-scene
fallback. Anyone holding that checkpoint can re-run it; anyone at all can check the dataset
fingerprints, the script hash and the counts without running a model. The stored artifacts
are in `docs/accuracy/`. If a number is not in one of those files, it is not measured and
must not be quoted.

> **Which checkpoint this page measures.** Every figure here was measured on the October
> general-scene checkpoint (sha256 `8ea2dc10...`, 25 classes). This repository now serves the
> Egyptian retrain as the default `Model/ppe.pt` (sha256 `ac162a4c...`) and keeps the October
> bytes beside it as the selectable fallback, `Model/ppe-october-2026-10-07.pt`. The
> three-checkpoint comparison, with the trade stated, is in the top-level README.

## The one sentence for a client meeting

**English:** On the public construction-site benchmark GSNVB (90 images, 214 labelled
workers), this checkpoint finds 176 of those 214 workers in a single frame at the 0.50
display threshold, and detects the missing-helmet class on 4 of 24 and the missing-vest
class on 35 of 61 at the 0.60 alert floor. On the 82-image test split of the dataset it was
trained on it finds 121 of 174 workers, 20 of 41 missing helmets and 43 of 90 missing vests.
These are per-frame class-box counts on public photographs, not sustained-event performance
on a site, and not a measurement of attribution: the alert path does not require a person
box, so whether a given alert names the worker who caused it is not measured here. Three of
the product's five rules cannot fire with these weights at all.

**العربية:** على مجموعة الاختبار العامة لمواقع الإنشاء GSNVB (90 صورة و214 عاملاً موسوماً)،
يرصد هذا الوزن 176 من 214 عاملاً في الإطار الواحد عند حد العرض 0.50، ويرصد فئة الخوذة المفقودة
في 4 من 24 وفئة السترة المفقودة في 35 من 61 عند حد التنبيه 0.60. وعلى شريحة الاختبار (82 صورة)
من البيانات التي دُرّب عليها يرصد 121 من 174 عاملاً، و20 من 41، و43 من 90. هذه أعداد صناديق
لكل إطار على صور عامة، وليست أداءً على مستوى الحدث المستمر في موقع، وليست قياساً لنسبة التنبيه
إلى عامله: مسار التنبيه لا يشترط وجود صندوق شخص، فليست نسبة التنبيه إلى صاحبه مقيسة هنا.
وثلاث من قواعد المنتج الخمس لا يمكنها أن تعمل بهذا الوزن إطلاقًا.

Do not turn 176 of 214 into "we detect 82% of workers on a site". It is per-frame recall on
one public split, and the same checkpoint scores 0.695 on the held-out split of the dataset
it was trained on.

## What this checkpoint is, and the swap it made

| Item | Value |
| --- | --- |
| Weights scored | `Model/ppe-october-2026-10-07.pt` (the October general-scene checkpoint), sha256 `8ea2dc10d56f66b3b5adb80fc5094ac6b33f569068ac101852b209bd0df85266`, 52,048,402 bytes, 25 classes |
| Trained | 150 epochs, dated 2026-10-07T11:11:38Z inside the checkpoint, on the `construction-site-safety` export |
| Superseded checkpoint | sha256 `15c758c669eeb557d9439bd18c5a3929680238122a95286210ca69e11af8218a`, 13 classes |

The swap was made for the person layer and for nothing else. Same split, same script, same
bytes of data, at the display threshold 0.50 and the alert floor 0.60:

| Measurement | Superseded 13-class | October 25-class |
| --- | --- | --- |
| Person detected at 0.50 | 0 of 214 | 176 of 214 (0.8224) |
| NO-Hardhat at the 0.60 alert floor | 9 of 24 (0.3750) | 4 of 24 (0.1667) |
| NO-Safety Vest at the 0.60 alert floor | 37 of 61 (0.6066) | 35 of 61 (0.5738) |
| NO-Safety Vest at the 0.50 display threshold | 44 of 61 (0.7213) | 37 of 61 (0.6066) |
| Hardhat at 0.50 | 183 of 195 (0.9385) | 153 of 195 (0.7846) |
| Safety Vest at 0.50 | 118 of 129 (0.9147) | 99 of 129 (0.7674) |

Read that table as a trade, not a gain. The person layer went from finding no worker at all
to finding 176 of 214, which is what makes zone attribution, the association of equipment to
a person and the alert's "which worker" sentence work. In exchange, every other class on
this split is lower: the helmet negative 9 to 4 of 24, the vest negative 37 to 35 of 61 at
the alert floor and 44 to 37 at the display threshold, and both positive classes down by
roughly 15 points.

The superseded checkpoint could raise an alert without locating anyone: the serving path
does not require a person box, so a NO-Hardhat box at the alert floor fires with no owner,
no zone and no person index. That is why an alert nobody can attribute was treated as worse
than a lower per-frame number that names the worker. The superseded figures are the ones
`3da9026:docs/accuracy/gsnvb-v1-test-metrics.json` carried before this swap, produced by the
same script on the same split, and a re-run of this script on the superseded bytes reproduced
them exactly (0 of 214, 9 of 24, 37 of 61).

## The three rules these weights cannot raise

This block is generated from the loaded checkpoint's own class names by
`app.core.ppe.capability_report`, stored in every artifact under `capabilities`, and served
at `GET /api/v1/meta/system`. It is not written by hand, so a later swap cannot leave this
page claiming a rule the weights do not have.

| Rule | Positive class in the checkpoint | Negative class in the checkpoint | Can alert |
| --- | --- | --- | --- |
| Helmet | Hardhat | NO-Hardhat | yes |
| Vest | Safety Vest | NO-Safety Vest | yes |
| Gloves | Gloves | absent | **no** |
| Boots | absent | absent | **no** |
| Goggles | absent | absent | **no** |

The checkpoint emits no `NO-Gloves`, no `Safety Boots`, no `NO-Safety Boots` (the product's
`NO-Boot`), no `Goggles` and no `NO-Goggles`. What a site sees: the gloves rule can display a
positive glove box but can never produce a missing-gloves alert; the boots and goggles rules
produce nothing at all. Those rules stay configurable and are stored on a camera, because a
site may keep them for the checkpoint it installs next, but the save response, the camera
card and the live counters all say that these weights cannot raise them. A permanently zero
counter is labelled `لا يعمل مع هذا الوزن`, not shown as a zero, because a rule that cannot
fire and a rule that fires and finds nothing look identical on a dashboard otherwise.

The other 19 checkpoint classes are dropped with a stated reason: `Mask` and `NO-Mask`
because the product treats mask as non-industrial, and the plant and vehicle classes
(`Excavator`, `Ladder`, `SUV`, `Safety Cone`, `bus`, `dump truck`, `fire hydrant`,
`machinery`, `mini-van`, `sedan`, `semi`, `trailer`, `truck and trailer`, `truck`, `van`,
`vehicle`, `wheel loader`) because they are not PPE items the product speaks. Mapping is by
name, never by class id: this checkpoint's `Person` is id 8, and the thirteen-name vocabulary
puts it at id 6.

## Where the numbers come from

| Item | Value |
| --- | --- |
| Benchmark | `construction-safety-gsnvb` v1 (release-640), Roboflow 100 |
| Source | https://universe.roboflow.com/roboflow-100/construction-safety-gsnvb/dataset/1 |
| Public copy used | https://huggingface.co/datasets/LibreYOLO/construction-safety-gsnvb |
| Licence | CC BY 4.0 (`roboflow.license` in the export's own `data.yaml`, and `README.dataset.txt`) |
| Attribution | Dataset "construction safety" (RF100), Roboflow Universe, CC BY 4.0. Images and annotations used unchanged; this repository only renames the dataset's classes to the model's class names. |
| Citation | Ciaglia, Zuppichini, Guerrie, McQuade, Solawetz (2022). Roboflow 100: A Rich, Multi-Domain Object Detection Benchmark. arXiv:2211.13523 |
| Split | `test`, 90 images, all 640x640, 623 scored instances |
| Display threshold | 0.50 (`DETECTION_CONFIDENCE`) |
| Negative (alert) threshold | 0.60 (`DETECTION_NEGATIVE_CONFIDENCE`) |
| Matching | greedy per class in descending confidence, IoU 0.50, each labelled box used once |
| AP | 101-point interpolated average precision |
| Dataset fingerprint | `83a4777d50ab5b0de9be7e0ff51d449b7f505f19136213f5ace130ceaa045991` |
| Script sha256 | `85f50080d3f6e269bb70d1d38937987bee4a97e58bd21ec7bbfdf98b94cdfa5c` |

The exact bytes that produced these numbers are committed to this repository as
`Model/ppe-october-2026-10-07.pt` (52,048,402 bytes; `Model/README.md` explains why they are
committed and why a deployment image still does not carry them), so they can be checked
without trusting me:

```bash
git show 0f2610f:Model/ppe.pt > Model/ppe-october-2026-10-07.pt
sha256sum Model/ppe-october-2026-10-07.pt
# must print 8ea2dc10d56f66b3b5adb80fc5094ac6b33f569068ac101852b209bd0df85266
```

If your file hashes to anything else, you are measuring a different model and none of the
numbers below apply to it.

## Re-running every artifact

The dataset comes from the public mirror (any copy of the same export will do, the
fingerprint above is how you know):

```bash
python -c "from huggingface_hub import snapshot_download as d; d('LibreYOLO/construction-safety-gsnvb', repo_type='dataset', local_dir='/data/gsnvb', allow_patterns=['test/*','data.yaml'])"
```

The headline artifact, 90 images:

```bash
python scripts/measure_accuracy.py --dataset /data/gsnvb --split test \
    --weights Model/ppe.pt --json-out docs/accuracy/gsnvb-v1-test-metrics.json
```

The disclosed 89-image variant, which names the image it removes:

```bash
python scripts/measure_accuracy.py --dataset /data/gsnvb --split test \
    --weights Model/ppe.pt --exclude-stem ppe_0014_jpg.rf.85eab056e0d78bf348203a261683723f \
    --json-out docs/accuracy/gsnvb-v1-test-metrics-excluding-ppe_0014.json
```

The size-band artifact, whose dataset is in this repository's history:

```bash
mkdir -p /data/v30 && git archive 0f2610f dataset | tar -x -C /data/v30
python scripts/measure_accuracy.py --dataset /data/v30/dataset --split test \
    --weights Model/ppe.pt --json-out docs/accuracy/construction-site-safety-v30-test-metrics.json
```

The in-domain probe, which is the first 40 images of that export's `train` split in sorted
order, assembled into a split directory of its own:

```bash
python scripts/measure_accuracy.py --dataset /data/v30-train-40 --split train \
    --weights Model/ppe.pt --json-out docs/accuracy/construction-site-safety-v30-train-40-sample-metrics.json
```

Recorded environment for all four: python 3.11.18, numpy 2.2.6, ultralytics 8.4.245,
torch 2.14.1+cpu, CPU only, one core. The artifact records these itself, and a run on a
different ultralytics version may not reproduce these numbers.

The JSON carries no timestamp, so the same weights and the same data produce the same bytes.
Three full runs of each artifact with this script were byte identical, and the hashes are:
`31419ade3eb0ae1170a11ef7bb148764823e33e3b0d6acbcd7ae115d6c43c81d` (GSNVB 90 images),
`6fdb7f41227a740bcaa6b70f235ccb711cfe4417b1d858bdc2c9e27aa95ca512` (GSNVB without the
classroom image), `6d4332d64a36f7468ec10768c23ec6301f26229bf85ac1b11a27323da427c970` (v30
82 images) and `d53f2ec7de56b726bb6e067f35150e7d6326d36f0c6bd45e49a24eb18e490110` (v30
train sample).

## The numbers, each with the count it came from

GSNVB test split, 90 images, 623 scored instances, shipped checkpoint:

| Class | Labelled boxes | Detected at 0.50 | Recall | 95% range | AP50 over all detections |
| --- | --- | --- | --- | --- | --- |
| Hardhat | 195 | 153 | 0.7846 | 0.7217 to 0.8365 | 0.8213 |
| NO-Hardhat | 24 | 4 | 0.1667 | 0.0668 to 0.3585 | 0.1398 |
| NO-Safety Vest | 61 | 37 | 0.6066 | 0.4812 to 0.7193 | 0.4721 |
| Person | 214 | 176 | 0.8224 | 0.7657 to 0.8678 | 0.7675 |
| Safety Vest | 129 | 99 | 0.7674 | 0.6875 to 0.8320 | 0.7547 |

mAP50 over those five classes is 0.5308 at the display threshold, and 0.5911 over all
detections at a 0.001 floor: the mean of the five AP50 values in the table above, Person
included, so a reader can recompute it from the row rather than take it on trust. Read 0.5308 for what it is: a thresholded AP, computed only
from detections at or above 0.50, so it is lower than the same model's unthresholded mAP50
by construction and is not comparable to published mAP50 figures.

## The violations are the weak side, and this checkpoint is weakest on the helmet

| Violation | At the 0.60 alert floor | Rate | 95% range |
| --- | --- | --- | --- |
| NO-Safety Vest | 35 of 61 | 0.5738 | 0.4490 to 0.6898 |
| NO-Hardhat | 4 of 24 | 0.1667 | 0.0668 to 0.3585 |

Missing helmet, the question a client asks first, with every count and the threshold it was
taken at:

| Measurement | Count | Rate | 95% range |
| --- | --- | --- | --- |
| Detected at the 0.50 display threshold | 4 of 24 | 0.1667 | 0.0668 to 0.3585 |
| Detected at the 0.60 alert floor | 4 of 24 | 0.1667 | 0.0668 to 0.3585 |
| Detected at the 0.60 floor after the conflict resolver | 4 of 24 | 0.1667 | 0.0668 to 0.3585 |
| Missed at the alert floor | 20 of 24 | 0.8333 | 0.6415 to 0.9332 |

The conflict resolver removes nothing on this data, so the two alert rows are the same
counts, not a coincidence to hide.

The negative classes are what the product alerts on, and they are the weakest classes in the
checkpoint. A missing vest is caught about 3.4 times as often per frame as a missing helmet
on this data, and the helmet is the weakest measured rule: 4 of 24. On the v30 test split the
same two rules are 20 of 41 and 43 of 90 at the alert floor, so the helmet number is not a
property of one dataset alone.

## The 82-image split is a legitimate test, not an independent one

The checkpoint was trained on the `construction-site-safety` export, and the 82-image test
split is that export's own held-out split. That is a legitimate way to measure a model, and
it is not an independent one: it shares imagery, cameras and lighting with the training
data. It is also better on that dataset than on real site footage until real site footage
says otherwise.

The distance between the two is measured. The same script on the first 40 images of that
export's `train` split, 138 labelled workers:

| Split | Person at 0.50 | NO-Hardhat at 0.60 | NO-Safety Vest at 0.60 | Workers under 40 px |
| --- | --- | --- | --- | --- |
| v30 train, 40-image sample | 133 of 138 (0.9638) | 35 of 45 (0.7778) | 94 of 108 (0.8704) | 11 of 12 |
| v30 test, 82 images | 121 of 174 (0.6954) | 20 of 41 (0.4878) | 43 of 90 (0.4778) | 2 of 20 |

Near-perfect on the imagery it trained on, materially lower on the held-out split of the same
dataset, and lowest of all on the small workers. Any figure measured on the training
project's own imagery should be read with that gap in view.

## Person size bands

Person box height in pixels of the frame handed to the model, upper bound exclusive, on the
v30 test split:

| Person box height | Labelled boxes | Detected | Recall | 95% range |
| --- | --- | --- | --- | --- |
| 150 px and above | 106 | 95 | 0.8962 | 0.8237 to 0.9411 |
| 80 to 150 px | 26 | 17 | 0.6538 | 0.4622 to 0.8059 |
| 40 to 80 px | 22 | 7 | 0.3182 | 0.1636 to 0.5268 |
| under 40 px | 20 | 2 | 0.1000 | 0.0279 to 0.3010 |

Below 150 px the three lower bands hold 68 boxes and 26 are found, a recall of 0.3824.
Above 150 px, 95 of 106 are found. That is the direction the DVR comment in
`app/camera/dvr.py` asserted, now with denominators. On GSNVB the same split of boxes is
almost entirely large workers (205 of 214 above 150 px), so a band curve from that split
would be three rows of noise; the bands are quoted from v30 only.

## What these numbers do not say

- **Five of thirteen product classes, three of five rules.** The October checkpoint emits 25
  classes and two of the product's five rules can alert with it. The default 13-class retrain
  carries a positive and a negative class for all five, so this bullet describes the fallback,
  not the checkpoint a new install serves. Gloves, boots and goggles are
  **absent**, not unmeasured: no class exists in the output layer, so no dataset can measure
  them.
- **Single frames, not events.** The alert needs a sustained negative classification for
  `VIOLATION_PERSIST_SECONDS` (8 by default, and 8 is also the floor) before it fires, so a
  violation that persists for seconds gets many chances to be seen. Event-level sensitivity
  over real video is not measured here and cannot be inferred from a per-frame rate.
- **Small denominators.** 24 no-helmet boxes is a small sample. Any single-digit change in
  those 24 moves the number by about 4 points.
- **Not your factory.** These are public construction photographs, not Egyptian plant
  imagery at 10 m on a DVR main stream. Site accuracy will differ, and only a site pilot
  with labelled frames can settle by how much.
- **No compliance statement.** Nothing here is evidence of compliance with any regulation,
  and nothing in this repository claims that a camera running this checkpoint prevents an
  injury, a fine or a citation.

## The excluded-image variant, disclosed

`ppe_0014_jpg.rf.85eab056e0d78bf348203a261683723f.jpg` is children at desks with a teacher,
and it carries 5 person and 5 no-helmet annotations, the largest no-helmet concentration in
the split. Dropping it removes 5 of the 24 no-helmet cases, 21% of the class the client will
ask about. It is kept in the headline run, and the variant is stored as
`docs/accuracy/gsnvb-v1-test-metrics-excluding-ppe_0014.json` so the difference is on the
record: 89 images, 613 instances, person 173 of 209, no-helmet 3 of 19 at the alert floor.
Removing that image makes the no-helmet number look worse, not better, which is worth knowing
before anyone proposes removing images.

## Heads covered by something that is not a hard hat

The placement page carries this one in full, because it changes what a supervisor should do
with a compliance figure. It is stored here too, because it is a measurement of the same
checkpoint at the same thresholds and the rule above applies to it: if the number is not in
the artifact, it is not measured.

Measured on 81 labelled heads at the display threshold 0.50 and the alert floor 0.60: bare
heads raise NO-Hardhat 19 of 28, peaked caps 1 of 7, cloth caps 3 of 9, hijab-style coverings
0 of 10, and the 25-head hardhat control raises none. The direction that matters is the other
one: 15 of the 28 covered heads show a `Hardhat` at or above the display floor, so a covered
worker can be presented as compliant. A helmet-compliance figure from this checkpoint is not
proof that the people in frame were wearing one.

The measurement, its labelled manifest and the script that regenerates it:

| Item | Value |
| --- | --- |
| Artifact | `docs/accuracy/head-covering-2026-12-18.json` |
| Artifact sha256 | `01ba95cfb1055db2721eca06d3bce775ead240401ec4e7aea62307a7a2b50fcf` |
| Manifest | `docs/accuracy/head-covering/manifest.json` |
| Script | `scripts/measure_head_covering.py` |
| Page that reads it | [`CAMERA_PLACEMENT.md`](CAMERA_PLACEMENT.md) |

That measurement is now enforced in the product rather than only documented: a head whose
hardhat evidence is weak is reported as `uncertain` and is never counted as compliant. The rule,
the band and what it costs are in [`HEAD_STATE.md`](HEAD_STATE.md); the counts above are the
ones its thresholds were chosen from.

## Files

| File | What it holds |
| --- | --- |
| `docs/accuracy/gsnvb-v1-test-metrics.json` | the headline artifact, 90 images |
| `docs/accuracy/construction-site-safety-v30-test-metrics.json` | the size-band artifact, 82 images |
| `docs/accuracy/construction-site-safety-v30-train-40-sample-metrics.json` | the in-domain probe, 40 images |
| `docs/accuracy/gsnvb-v1-test-metrics-excluding-ppe_0014.json` | the disclosed 89-image variant |
| `docs/accuracy/head-covering-2026-12-18.json` | the capped-head measurement, 81 labelled heads |
| `scripts/measure_accuracy.py` | produces the four detection artifacts |
| `scripts/measure_head_covering.py` | produces the capped-head artifact |
| `tests/unit/test_measure_accuracy.py` | the metric functions, without needing torch |
