# Industrial inference weights

This directory holds the checkpoint a site serves. It is **not** in the repository and
it is never downloaded: `.gitignore` excludes `*.pt`, and startup fails closed when the
file named by `PPE_MODEL_PATH` is missing, empty or corrupt.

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
[`docs/THROUGHPUT.md`](../docs/THROUGHPUT.md); note that int8 measured slower than fp32
on the reference CPU, so measure the export you intend to serve.

The full contract is in [`docs/PPE_WEIGHT_POLICY.md`](../docs/PPE_WEIGHT_POLICY.md).
Run `python -m app.model_check` before starting the pilot. The command validates the
file, the industrial class vocabulary and the optional SHA-256 pin. The service fails
closed if the artifact is missing, empty, incompatible or corrupt.

## Actual checkpoint capabilities

The minimum contract is Person, Hardhat, NO-Hardhat and Safety Vest, not every
positive/negative pair. Missing NO-Safety Vest disables the vest **negative
alert rule only**, never positive vest display or startup. Other supported
negative rules are discovered from the actual class map, not invented.

The 13 expected classes are Hardhat, NO-Hardhat, Safety Vest, NO-Safety Vest,
Mask, NO-Mask, Person, Gloves, NO-Gloves, Safety Boots, NO-Safety Boots, Goggles
and NO-Goggles. Boots/NO-Boots/NO-Safety Boots normalize to Safety Boots/NO-Boot.
Mask/NO-Mask and any other non-industrial labels are ignored at display and rule
level, never turned into product classes, and never block startup. Ladder, Cone
and Excavator are not required.
The shared PPE resolver runs before preview, counts and sustained alerts;
see `docs/MANTIK_PPE_UPDATE.md` for the deterministic conflict policy. Passing
class compatibility is not evidence of accuracy on a real industrial site.
