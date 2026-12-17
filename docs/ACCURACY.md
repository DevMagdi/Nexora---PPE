# Accuracy: what these numbers say, and what they do not

Every figure below was computed by `scripts/measure_accuracy.py` on data this repository
can name. Anyone holding the approved checkpoint can re-run it; anyone at all can check the
dataset fingerprint, the script hash and the counts without running a model. The stored
artifacts are in `docs/accuracy/`. If a number is not in one of those files, it is not
measured and must not be quoted.

## The one sentence for a client meeting

**English:** On a public construction-site benchmark that covers five of this system's
thirteen classes (90 test images, 24 annotated missing-helmet instances), the approved
model found 9 of 24 missing helmets in a single frame at the alert threshold: 38%, with a
95% range of 21% to 57%. On those same images it found none of the 214 workers at the
display threshold, so read this as a detection floor on public photographs, not as site
performance. Whole-event
misses, which is what the sustained-alert rule actually decides, are not measured yet.

**العربية:** على مجموعة اختبار عامة لمواقع الإنشاء تغطي خمساً من الفئات الثلاث عشرة في
هذا النظام (90 صورة و24 حالة خوذة مفقودة موسومة)، رصد النموذج المعتمد 9 من 24 حالة خوذة
مفقودة في الإطار الواحد على حد التنبيه، أي 38% ونطاق ثقة 95% بين 21% و57%. وفي الصور
نفسها لم يرصد النموذج أي شخص من 214 شخصاً موسوماً عند حد العرض، فاقرأ الرقم كحد أدنى للكشف على صور
عامة، لا كأداء في موقع. ولم يُقس بعد الفقد على مستوى الحدث الكامل، وهو ما يحسمه شرط
الاستمرار الحالي.

Do not turn 38% into "we catch 38% of violations". It is a per-frame detection recall on a
24-case sample from a public construction dataset, not a per-event site measurement.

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
| Weights scored | `Model/ppe.pt`, sha256 `15c758c669eeb557d9439bd18c5a3929680238122a95286210ca69e11af8218a` (matches `APPROVED_MODEL_SHA256`) |
| Display threshold | 0.50 (`DETECTION_CONFIDENCE`) |
| Negative (alert) threshold | 0.60 (`DETECTION_NEGATIVE_CONFIDENCE`) |
| Matching | greedy per class in descending confidence, IoU 0.50, each labelled box used once |
| AP | 101-point interpolated average precision |
| Dataset fingerprint | `83a4777d50ab5b0de9be7e0ff51d449b7f505f19136213f5ace130ceaa045991` |
| Script sha256 | `d7a2b6a5548e1eef0da116bb8e7cc35ee617d25fe3ba7ec48fa2781ba7a267d9` |

The weights are not in the working tree (they are a deployment artifact, and
`Model/README.md` explains why), but the exact bytes that produced these numbers are in
this repository's own history and can be checked without trusting me:

```bash
git show bfadeb5:Model/ppe.pt > Model/ppe.pt
sha256sum Model/ppe.pt
# must print 15c758c669eeb557d9439bd18c5a3929680238122a95286210ca69e11af8218a
```

If your file hashes to anything else, you are measuring a different model and none of the
numbers below apply to it.

## Re-running all three artifacts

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

Recorded environment for all three: python 3.10.12, numpy 2.2.6, ultralytics 8.4.245,
torch 2.14.1+cpu, CPU only. The artifact records these itself. A run on the repository's
pinned python 3.11 should produce the same numbers, but that has not been demonstrated and
a different ultralytics version may not.

The JSON carries no timestamp, so the same weights and the same data produce the same
bytes. Three full runs of each artifact with this script were byte identical, and a further
run from a fresh `git archive` of this commit reproduced the headline artifact byte for
byte. The hashes are:
`d9f28fb1f1210b44bf3e34a162fd410d97bfe5a1b513f6a254f790b6effd8c46` (GSNVB 90 images),
`38b488338a1c3002f7b03211f6c5c09fbe4ffb4d89897b1038abf7654ca50927` (v30 82 images),
`1ec47a81f5edc8748ce0bf7eeadd801e695ea4405cf700e02a5cdb5bfc9d3480` (GSNVB without the
classroom image).

## The numbers, each with the count it came from

GSNVB test split, 90 images, 623 scored instances, approved checkpoint at the 0.50 display
threshold:

| Class | Labelled boxes | Detected (correct) | Recall | 95% range | AP50 |
| --- | --- | --- | --- | --- | --- |
| Hardhat | 195 | 183 | 0.9385 | 0.8955 to 0.9645 | 0.9293 |
| Safety Vest | 129 | 118 | 0.9147 | 0.8538 to 0.9517 | 0.8797 |
| NO-Safety Vest | 61 | 44 | 0.7213 | 0.5983 to 0.8181 | 0.7235 |
| NO-Hardhat | 24 | 11 | 0.4583 | 0.2789 to 0.6493 | 0.7157 |
| Person | 214 | 0 | 0.0000 | 0.0000 to 0.0176 | see below |

mAP50 over those five classes is 0.5558 at the display threshold. Over all detections at a
0.001 floor it is 0.7421, but that second figure should not be quoted, because Person's
contribution to it (0.4623) comes from boxes the model emitted at near-zero confidence.
The honest statement is the table: four classes behave, Person does not, on this data.

Read 0.5558 for what it is: a thresholded AP, computed only from detections at or above
0.50, so it is lower than the same model's unthresholded mAP50 by construction and is not
comparable to published mAP50 figures. The dataset's own Roboflow page reports 88.2%
mAP@50 for a model trained on this data, computed the usual way over the full curve by a
different implementation. Do not put 0.5558 next to 88.2% and draw a conclusion about the
models; if a comparison is needed, compare the per-class counts above with a run of the
same script on that model.

## Missing helmet, the question Mo will be asked

| Measurement | Count | Rate | 95% range |
| --- | --- | --- | --- |
| Detected at the 0.50 display threshold | 11 of 24 | 0.4583 | 0.2789 to 0.6493 |
| Detected at the 0.60 alert floor | 9 of 24 | 0.3750 | 0.2116 to 0.5729 |
| Detected at the 0.60 floor after the conflict resolver | 9 of 24 | 0.3750 | 0.2116 to 0.5729 |
| Missed at the alert floor | 15 of 24 | 0.6250 | 0.4271 to 0.7884 |

The conflict resolver removes nothing on this data, so the two alert rows are the same
counts, not a coincidence to hide.

What this does not cover: the alert needs a sustained negative classification for
`VIOLATION_PERSIST_SECONDS` (8 by default, and 8 is also the floor) before it fires, so a
violation that persists for seconds gets many chances to be seen. Event-level sensitivity
over a real video is not measured here and cannot be inferred from a per-frame rate.

## The violations are the weak side, and missing vest is the stronger one

Worn PPE reads best at the display threshold: Hardhat 183 of 195 (0.9385) and Safety Vest
118 of 129 (0.9147). The violation classes are weaker, which is the expected shape and the
one that matters, because they are what the product alerts on. Within them, the vest
negative is the better detected:

| Violation | At the 0.60 alert floor | Rate | 95% range |
| --- | --- | --- | --- |
| NO-Safety Vest | 37 of 61 | 0.6066 | 0.4812 to 0.7193 |
| NO-Hardhat | 9 of 24 | 0.3750 | 0.2116 to 0.5729 |

So a missing vest is caught about 1.6 times as often per frame as a missing helmet on this
data, and the helmet is the weakest measured rule. If Mo is asked which rule to be careful
about, that is the answer, and it is a better answer than the helmet number alone.

## Person is not detected on this benchmark, and that matters

The approved checkpoint produced no Person box at or above 0.50 anywhere in the 90 images.
It produced 4 Person boxes above 0.25 in total, 3 of them correct, and its highest Person
confidence in the whole split was 0.414. On the second dataset below it does fire, 70 of
174 boxes at 0.50, so this is a weakness on this imagery rather than a broken class name.

This is load-bearing for the product, not just for the score: `person_index` association,
the person-anchored rule evaluation and every person-size figure rest on Person being
found. The helmet and vest numbers above are real, and they were obtained without the
model ever locating the worker wearing them.

## Person size bands

The comment at `app/camera/dvr.py` claimed recall of 0.54 above 150 px, 0.27 at 80 to
150 px and 0.14 at 40 to 80 px, with no dataset, method or denominator behind it. **That claim cannot be measured on the benchmark it
appears to describe.** On GSNVB the person boxes split 205 above 150 px, 6 at 80 to 150 px
and 3 at 40 to 80 px, and the model detects none of them, so a band curve from that split
would be three rows of noise, not a curve.

It can be measured on the other CC BY 4.0 export in this repository's history,
`construction-site-safety` v30 (82 test images, 174 person boxes), which is a **substitute
dataset, not the same measurement**:

| Person box height | Labelled boxes | Detected | Recall | 95% range |
| --- | --- | --- | --- | --- |
| 150 px and above | 106 | 64 | 0.6038 | 0.5086 to 0.6917 |
| 80 to 150 px | 26 | 3 | 0.1154 | 0.0400 to 0.2898 |
| 40 to 80 px | 22 | 2 | 0.0909 | 0.0253 to 0.2782 |
| under 40 px | 20 | 1 | 0.0500 | 0.0089 to 0.2361 |

Below 150 px the three lower bands together hold 68 boxes and 6 are found, a recall of
0.0882.
Above 150 px, 64 of 106 are found. That is the direction the DVR comment asserted, now
with denominators, on a different dataset, with wide ranges on the small bands. It is
enough to support the decision to ingest the main stream rather than the DVR substream. It
is not enough to quote a precise number for 80 to 150 px.

v30 is licensed CC BY 4.0 as well (`roboflow.license` in its `data.yaml`, and
`README.dataset.txt`), and is available at
https://universe.roboflow.com/roboflow-universe-projects/construction-site-safety. Its
scored classes are person 174, helmet 110, no-vest 90, vest 61, no-helmet 41; 330 further
boxes are in classes the product does not use (cones, vehicles, ladders and so on) and are
counted in the artifact, not dropped silently. mAP50 there is 0.4874 at the display
threshold over the five classes.

## What these numbers do not say

- **Five of thirteen classes.** The checkpoint declares 13 classes; this benchmark has
  ground truth for 5. Goggles, NO-Goggles, Gloves, NO-Gloves, Safety Boots and
  NO-Safety Boots are **unmeasured**. The goggles rules are unmeasured, not working.
- **Small denominators.** 24 no-helmet boxes is a small sample. Any single-digit change in
  those 24 moves the headline by about 4 points.
- **Single frames, not events.** No tracking, no sustain rule, no alert timing is measured.
- **Not your factory.** These are public construction photographs, not Egyptian plant
  imagery at 10 m on a DVR main stream. Site accuracy will differ, and only a site pilot
  with labelled frames can settle by how much.
- **The old figures are a different model.** The commit message that carried mAP50 0.5962
  and Person 0.7361 assumed the class ids 0=person 2=helmet 4=no-helmet 5=no-vest 6=vest,
  which is a seven-class export. The public GSNVB labels are 0=helmet 1=no-helmet
  2=no-vest 3=person 4=vest, and the approved checkpoint has thirteen classes. No public
  copy of the label export that run used exists, so that run cannot be reproduced, and its
  numbers do not describe `Model/ppe.pt`. They are superseded by the artifacts above.

## The excluded-image variant, disclosed

The old note also reported a second figure with "the classroom image" removed, which
raised the headline. That image is
`ppe_0014_jpg.rf.85eab056e0d78bf348203a261683723f.jpg` (children at desks with a teacher),
and it carries 5 person and 5 no-helmet annotations, the largest no-helmet concentration
in the split. (`ppe_0133_jpg.rf...` is a second indoor teaching-room image; it stays in
every run.) Dropping ppe_0014 removes 5 of the 24 no-helmet cases, 21% of the class the
client will ask about. It is kept in the headline run.

The variant is stored as `docs/accuracy/gsnvb-v1-test-metrics-excluding-ppe_0014.json`
only so the difference is on the record: 89 images, 613 instances, mAP50 0.558 at the
display threshold against 0.556, and no-helmet recall 8 of 19 (0.4211) at the alert floor
against 9 of 24 (0.3750). Removing that image makes the no-helmet number look better, which
is exactly why it is not the headline.

## Files

| File | What it holds |
| --- | --- |
| `docs/accuracy/gsnvb-v1-test-metrics.json` | the headline artifact, 90 images |
| `docs/accuracy/construction-site-safety-v30-test-metrics.json` | the size-band artifact, 82 images |
| `docs/accuracy/gsnvb-v1-test-metrics-excluding-ppe_0014.json` | the disclosed 89-image variant |
| `scripts/measure_accuracy.py` | produces all three |
| `tests/unit/test_measure_accuracy.py` | the metric functions, without needing torch |
