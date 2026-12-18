# Camera placement rule — one page for the installer

**The rule:** place the camera so a standing worker is **at least 150 px tall at the model
input**, which is **40% of the picture height** on a 1080p stream. Below **40 px** the system
does not see the worker at all. Between 40 and 150 px it sees the worker some of the time,
and that is not a floor anyone can sell.

Everything below is in the frame the model reads, not the frame the camera records. Both
inference paths letterbox the picture to **640 px wide**, so a 1080p frame is scaled by a
third before the model sees it: 150 px at the input is 450 px in the recording, and 450 px
is 41.7% of 1080. That is where the "40% of the picture" rule comes from; it is the same
number said in a way an installer can check on a monitor.

## What happens at each size

The band table below is the one on the landed accuracy page: v30 test split, 174 person
boxes, the shipped weights, and the person's box height **in the frame handed to the model**.

| Worker height at the model input | In a 1080p recording | Measured recall | What an installer should hear |
| --- | --- | --- | --- |
| 150 px and above | 450 px and above (≈40% of height) | 95 of 106 (**89.6%**) | The design target. Workers are found reliably enough to attribute a violation to a zone. |
| 80–150 px | 240–450 px | 17 of 26 (**65.4%**) | Two in three. Not a floor to commission on: one worker in three is missed before any other weakness applies. |
| 40–80 px | 120–240 px | 7 of 22 (**31.8%**) | One in three. On Egyptian site imagery at 45–53 px the same checkpoint found the worker proxy 66% of the time; the two numbers disagree because they are different data, and both say "unreliable". |
| under 40 px | under 120 px | 2 of 20 (**10%**) | Nearly blind, not blind: one box in ten. Nothing here can be fixed by a setting. |

Read the two middle rows as one message: **below 150 px the system does not stop, it becomes
unreliable**, and an installer who accepts a 40–80 px worker is accepting that two of every
three are missed. The 66% Egyptian figure sits in the 40–80 band because that is where the
45–53 px boxes measured; it is a second measurement of the same band, not a number for
80–150 px.

## Helmet recognition is the weak side at every distance

On the same Egyptian imagery the helmet was found **24–37%** of the time at 8, 11 and 20 px.
That is not a distance problem: the number barely moves with size. The shipped checkpoint
learned high-visibility hard hats, and white, yellow and scuffed helmets seen from behind or
above are outside what it learned.

**Do not promise helmet detection at any distance.** Placing the camera correctly fixes
whether the worker is seen. It does not fix whether the helmet is recognised. On the public
benchmark the missing-vest alert is the stronger of the two negative rules (35 of 61 at the
alert floor against 4 of 24 for the helmet on the shipped weights).

## A capped workforce is a blind spot

Measured on a welding bay with the worker filling the frame: the checkpoint emits **Hardhat 0.46
and NO-Hardhat 0.39 on the same head**, and the product requires 0.60 for a negative. So a cloth
cap, a hairnet or a bumped helmet reads as neither protection nor a violation, and the helmet
rule stays silent on a floor where nobody is wearing a hard hat.

The model catches **bare heads** (0.87 on a genuinely uncovered head in the held-out set). It
does not catch **the wrong head covering**. Two consequences for a site walk:

- Ask what the crew actually wears. If the answer is caps under welding helmets, the helmet rule
  will read zero all shift and that zero means nothing.
- Do not fix this by lowering `DETECTION_NEGATIVE_CONFIDENCE`. The 0.39 is the model hedging
  between two classes on the same pixels, not a claim; at 0.39 it would also fire on welding
  helmets, hairnets and dark hair.

The honest fix is a cap/cloth-headwear class in the next retrain. Until then, say it out loud at
handover, because a silent helmet rule on a capped floor looks exactly like compliance.

## Lens and distance

A 1/2.8" sensor (5.37 mm wide), a 1.70 m worker, 1080p. Regenerate with
`python -m scripts.ppe_pixel_budget`.

| Lens | Horizontal field of view | Furthest distance for 150 px input | Furthest for 80 px input |
| --- | --- | --- | --- |
| 2.8 mm | 88° | **3.8 m** | 7.1 m |
| 4 mm | 68° | **5.4 m** | 10.1 m |
| 6 mm | 48° | **8.1 m** | 15.2 m |
| 8 mm | 37° | **10.8 m** | 20.3 m |
| 12 mm | 25° | **16.2 m** | 30.4 m |

A 2.8 mm lens — the default on most cheap cameras — means the worker has to be within four
metres of the camera. If the camera cannot move and the lens cannot change, the site is out
of range and the answer is another camera, not another setting.

## Camera settings that decide this

1. **Main stream, not the sub stream.** The sub stream does not make the worker smaller at
   the model input, but it loses detail, and the product marks a stream below 960×540.
2. **I-frame interval two seconds or less.** A reader that joins mid-GOP cannot decode a
   frame before the next I-frame; with a 25 s interval and the default 5 s read timeout the
   camera shows "connected" with no frames (measured: 3 of 5 reads succeeded at 25 s, 5 of 5
   at 2 s).
3. **A fixed shutter and a fixed focus** where the camera offers them; auto-focus hunting at
   night is what makes a camera "work" in the afternoon and fail at 3 a.m.
4. **Draw the work zone on the floor**, around where people stand, not around their heads.
   The zone test uses the ground point (bottom-centre of the person box). A camera with no
   work zone is silent by design.

## The two-line version for the site walk

> Put the camera so a standing worker fills at least 40% of the picture height. If the
> picture shows a worker smaller than that, the system will miss them — and no setting fixes
> it, only distance or the lens.

*Sources: `docs/ACCURACY.md`, `scripts/ppe_pixel_budget.py`, `app/core/postprocess.py`,
`docs/INDUSTRIAL_GUIDE_AR.md`, and the Egyptian measurement recorded in
`docs/install-kit/DRY_RUN.md`. This page states what was measured; it is not an accuracy
guarantee for any site.*
