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

| Worker height at the model input | In a 1080p recording | What the system does |
| --- | --- | --- |
| 150 px and above | 450 px and above (≈40% of height) | The design target. Workers are found reliably enough to attribute a violation to a zone. |
| 80–150 px | 240–450 px | Works sometimes. Measured on Egyptian site imagery at 45–53 px the worker proxy was found **66%** of the time; below the target the system is unreliable, not blind. |
| 40–80 px | 120–240 px | Unreliable to the point of uselessness. The size-band measurement that produced the 150 px target was taken on an earlier checkpoint and the landed accuracy page no longer quotes it; treat this band as below the design floor, not as a measured rate. |
| under 40 px | under 120 px | Nothing. There is no information to detect; move the camera or change the lens. |

Two measurements sit behind that table, and they are not the same measurement:

- **Size bands, an earlier checkpoint** (v30 split, 174 person boxes): 60% of workers found
  above 150 px and 9% below it. That measurement was taken on the checkpoint before the
  shipped one, so the landed `docs/ACCURACY.md` no longer quotes it; it is why the target is
  150 px, not a current figure for these weights.
- **Egyptian site imagery, the shipped 7 October checkpoint**: worker proxy 91% at mid
  distance and 66% at far, where the boxes were 45–53 px.

The first is why the target is 150 px. The second is the correction underneath it: at 45–53
px the worker is still found two times in three, so the honest sentence is "below the target
it degrades", not "below the target it stops".

## Helmet recognition is the weak side at every distance

On the same Egyptian imagery the helmet was found **24–37%** of the time at 8, 11 and 20 px.
That is not a distance problem: the number barely moves with size. The shipped checkpoint
learned high-visibility hard hats, and white, yellow and scuffed helmets seen from behind or
above are outside what it learned.

**Do not promise helmet detection at any distance.** Placing the camera correctly fixes
whether the worker is seen. It does not fix whether the helmet is recognised. On the public
benchmark the missing-vest alert is the stronger of the two negative rules (35 of 61 at the
alert floor against 4 of 24 for the helmet on the shipped weights).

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
