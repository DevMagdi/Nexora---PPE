# Industrial inference weights

This directory holds the weights a site serves. The shipped bytes are committed here as the
default `Model/ppe.pt` (the default path only: any local `.pt` or `.onnx` is accepted, and
the file is force-added past the `*.pt` ignore rule) so that anyone can verify what is being
served against a hash instead of trusting a description. Nothing is ever downloaded, and
startup fails closed when the file named by `PPE_MODEL_PATH` is missing, empty or corrupt. A deployment image does not carry them: the repository root `.dockerignore` excludes
`Model/*.pt` and the image creates an empty `Model/` for the operator to install into.

## What the application accepts

`app/core/model_policy.py` accepts any **local** file whose name ends in `.pt` or
`.onnx` (`ALLOWED_SUFFIXES`). The filename itself is not a gate: a newly trained
export can stay `best.pt` and be pointed at with one config line, which is why nobody
has to copy a new checkpoint over the approved one. What is still refused, before any
file is opened:

- any path or name containing `unified` or `ppe_unified_best`, including through a
  symlink — the process aborts with the one policy sentence from
  `app/core/model_policy.py`:
  `Weights must be a local .pt or .onnx checkpoint that the operator installed; any path or name containing 'unified' is refused.`
- any remote reference (`://` in `PPE_MODEL_PATH`).

`Model/ppe.pt` is only the default value of `PPE_MODEL_PATH`, not the only accepted
name. Nothing is substituted, renamed or downloaded automatically.

## Installing a checkpoint

1. Copy the artifact here, or anywhere the service can read:
   `cp /media/approved/ppe.pt Model/ppe.pt`
2. Point `PPE_MODEL_PATH` at it, relative to the repository root or absolute:
   `PPE_MODEL_PATH=Model/ppe.pt`
3. Record the hash and pin it:
   `sha256sum Model/ppe.pt` → `PPE_MODEL_SHA256=<the 64 hex characters>`
4. Check before serving: `python -m app.model_check --smoke`
5. Start the service, then confirm what is live:
   `curl -s -H "Authorization: Bearer <token>" http://localhost:8000/api/v1/meta/system`

## The pin is enforced, not advisory

A configured `PPE_MODEL_SHA256` that does not match the file **stops startup**, and
the message carries the expected hash, the hash of the file on disk and its filename.
There is no warning-only mode: a site running the wrong weights still looks like it is
watching. With no pin configured nothing is compared, so pin every production install.

At runtime the same facts are in the API rather than in the log. `GET
/api/v1/meta/system` returns `model` (the filename actually loaded), and
`model_identity` with `sha256`, `size_bytes`, `backend` (`torch` or `onnx`), `classes`
(the class map that is live) and `pin` (`configured`, `sha256`, `enforced`,
`matched`). A swap to `best_int8.onnx` is visible there; it does not keep reporting
`ppe.pt`.

## ONNX (int8) checkpoint

An `.onnx` export is served through onnxruntime instead of torch, which is what a
CPU-only industrial PC wants:

```bash
python -m pip install -r requirements/onnx.txt   # runtime.txt + onnxruntime, no torch
PPE_MODEL_PATH=Model/best_int8.onnx
PPE_MODEL_BACKEND=auto          # auto picks onnx for a .onnx file; `onnx` forces it
PPE_ONNX_CLASSES=Person,goggles,helmet,no-goggles,no-helmet,no-vest,vest
```

`PPE_ONNX_CLASSES` is the export's class names **in class-id order** and defaults to
the trained order above; the names go through the same alias table as a torch
checkpoint, so `helmet` becomes `Hardhat` and `no-vest` becomes `NO-Safety Vest`. The
loader still requires Person, Hardhat, NO-Hardhat and Safety Vest, and still applies
`PPE_MODEL_SHA256`. If a checkpoint names its classes differently,
`PPE_MODEL_CLASS_MAP` maps them (`head_helmet:Hardhat,no_head_helmet:NO-Hardhat`)
instead of a code change.

The number of names must match the graph. The loader compares `PPE_ONNX_CLASSES` with
the output's class columns at startup and refuses to start when they disagree, naming
both numbers: a 13-column export listed with 7 names used to drop every box from column
7 onward with no log line and no error, so a `no-gloves` violation simply never
happened. Measured throughput for this path is in
[`docs/THROUGHPUT.md`](../docs/THROUGHPUT.md), which also carries the export and
quantization recipe. On the reference box the shipped checkpoint does 3.9 frames per
second through torch; an fp32 ONNX export of the same weights measured *slower* than
torch (2.57 fps), so exporting without quantizing is a downgrade. An int8 export with the detection head kept in float
reaches 8.77 fps and costs 19 mAP50 against fp32 (7.4 AP on Person, NO-Hardhat recall
halved), so it is an option for a site that measures it, not the default; quantizing the
head as well produces an export that returns no detections. Serve the torch checkpoint
unless you have measured otherwise, and measure any export you intend to serve.

The full contract is in [`docs/PPE_WEIGHT_POLICY.md`](../docs/PPE_WEIGHT_POLICY.md).
Run `python -m app.model_check` before starting the pilot. The command validates the
file, the industrial class vocabulary and the optional SHA-256 pin. The service fails
closed if the artifact is missing, empty, incompatible or corrupt.

## The default checkpoint and the general-scene fallback

Two checkpoints live here, and they are two tools rather than two versions of one:

| File | What it is | Classes | Rules that can alert |
| --- | --- | --- | --- |
| `Model/ppe.pt` (default) | the Egyptian retrain, trained for the fixed-camera product; sha256 `ac162a4c...` | 13, the product vocabulary in the checkpoint's own id order | all five: helmet, vest, gloves, boots, goggles |
| `Model/ppe-october-2026-10-07.pt` | the general-scene export of 7 October 2026, kept as the selectable fallback and the base every retrain starts from; sha256 `8ea2dc10...` | 25 | helmet and vest only |

`PPE_MODEL_PATH` selects between them. Serving the fallback is that one variable plus
`PPE_MODEL_SHA256=8ea2dc10d56f66b3b5adb80fc5094ac6b33f569068ac101852b209bd0df85266`. The
compose file mounts exactly one checkpoint at a time: to serve the fallback in a container,
change its bind-mount source and `PPE_MODEL_PATH` together. The measured comparison of the
two, with the trade stated, is in the top-level README.

## What the default checkpoint can and cannot do

The default carries the product's thirteen classes in the checkpoint's own id order, so every
name maps one-to-one and all five industrial rules have a positive and a negative class:
helmet, vest, gloves, boots and goggles can each raise an alert. `Mask` and `NO-Mask` are
ignored as non-industrial. The per-rule answer is computed from the loaded names by
`app.core.ppe.capability_report`, logged once at startup, stored in every accuracy artifact
and served at `GET /api/v1/meta/system` under `rules_that_cannot_alert`, which is empty for
this checkpoint.

## What the October checkpoint can and cannot do

The October checkpoint (sha256 `8ea2dc10...`, 25 classes) is mapped to the product's
thirteen classes **by name**, never by class id: its `Person` is id 8 while the thirteen-name
vocabulary puts Person at id 6. The mapping, the drop reasons and the
per-rule answer are computed from the loaded names by `app.core.ppe.capability_report`,
logged once at startup, stored in every accuracy artifact and served at
`GET /api/v1/meta/system` under `rules_that_cannot_alert`.

Two of the five industrial rules can raise an alert with these weights:

| Rule | Positive | Negative | Alert |
| --- | --- | --- | --- |
| Helmet | Hardhat | NO-Hardhat | yes |
| Vest | Safety Vest | NO-Safety Vest | yes |
| Gloves | Gloves | **absent** | **no: displays only** |
| Boots | **absent** | **absent** | **no** |
| Goggles | **absent** | **absent** | **no** |

The October checkpoint emits no `NO-Gloves`, no `Safety Boots`, no `NO-Safety Boots` and no
`Goggles`/`NO-Goggles`. **Absent is not the same as weak**: there is no class in the output
layer, so nothing can ever fire and no dataset can measure it. The gloves rule can display a
glove box and can never alert; boots and goggles produce nothing. Those rules stay
configurable and are stored on a camera - a site may keep them for the checkpoint it installs
later - but the camera save response, the camera card and the live counters all say which
enabled rules these weights cannot raise, and the live counter shows
`لا يعمل مع هذا الوزن` instead of a zero.

The other nineteen classes are dropped with a stated reason: `Mask`/`NO-Mask` because mask is
non-industrial for this product, and the plant and vehicle classes (`Excavator`, `Ladder`,
`SUV`, `Safety Cone`, `bus`, `dump truck`, `fire hydrant`, `machinery`, `mini-van`, `sedan`,
`semi`, `trailer`, `truck and trailer`, `truck`, `van`, `vehicle`, `wheel loader`) because
they are not PPE items. A class that is neither mapped nor declared as dropped is reported
as undeclared at startup: that is the case where a renamed PPE class would otherwise vanish
behind a log line.

The minimum a checkpoint must carry to start is still Person, Hardhat, NO-Hardhat and
Safety Vest. Passing that minimum is not evidence of accuracy on a real industrial site.

## The alert side is the weak side

Measured on public data for the October checkpoint (`docs/ACCURACY.md`), the negative
classes are the weakest thing in it: at the 0.60 alert floor it raises an alert on 4 of 24
missing helmets and 35 of 61 missing vests on GSNVB, and 20 of 41 and 43 of 90 on the v30
test split. Those are
per-frame class-box counts at the alert floor, taken before the conflict resolver (on this
data the resolver removes nothing, so the post-resolver counts are the same). They are not a
measurement of attribution: the alert path does not require a person box, so an alert naming
the worker who caused it is not what this measures.
They are **not** sustained-event performance: the alert needs the negative classification to
hold for `VIOLATION_PERSIST_SECONDS` (8 by default), so a violation that lasts for seconds
gets repeated chances, and a per-frame rate is neither an upper nor a lower bound on the
event rate. Do not quote a per-frame number as a site detection rate.
