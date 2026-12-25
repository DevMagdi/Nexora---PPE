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

## A covered head is missed, and is often shown as compliant

In one welding-bay frame the checkpoint scored **Hardhat 0.46 and NO-Hardhat 0.39 on the same
capped head**. The positive score was below the 0.50 display floor and the negative score was
below the 0.60 alert floor, so the system neither showed a hard hat nor raised a missing hard
hat alert for that head.

That was two frames. It is now a measurement over a stated denominator, written by
`scripts/measure_head_covering.py` and stored in
[`docs/accuracy/head-covering-2026-12-18.json`](accuracy/head-covering-2026-12-18.json) with
the labelled manifest beside it. Eighty-one heads, each one a photograph of a worker in a
workplace, each labelled by eye with what the head is actually wearing, scored with the
shipped `Model/ppe.pt` at the product's own thresholds: display 0.50, alert floor 0.60.

| Head covering | Heads | Raises NO-Hardhat at 0.60 | Missed | Rate | Shows **Hardhat** instead |
| --- | --- | --- | --- | --- | --- |
| bare head | 28 | 19 | 9 | 0.68 | 1 |
| peaked cap | 7 | 1 | 6 | 0.14 | 3 |
| cloth cap | 9 | 3 | 6 | 0.33 | 6 |
| hijab-style covering | 10 | 0 | 10 | 0.00 | 6 |
| turban | 2 | 1 | 1 | 0.50 | 0 |
| hardhat (control) | 25 | 0 | 25 | 0.00 | 18 |

These are per-head counts on photographs, not a site detection rate: the alert needs the
negative class to hold for `VIOLATION_PERSIST_SECONDS` on a live stream, which is a different
denominator. The images are Wikimedia Commons photographs and two CC BY 4.0 construction
safety datasets; **none of them is Egyptian site footage**, and there are only seven peaked
caps, so that row moves on a single image.

### The false-compliance direction is the risk to tell a site about

The last column is the one that changes what a supervisor should do. Of the 28 covered heads
that were not hardhats, **15 showed a `Hardhat` at or above the display floor**. A capped or
veiled worker does not only pass unnoticed: the system can present them to a supervisor as
compliant. **A helmet-compliance figure from this checkpoint must not be read as proof that
the people in the frame were wearing a hard hat.** An installer should say that at handover,
and a supervisor should read the figure as what the system saw, never as a count of who
complied. Zero alerts does not show that the crew is wearing compliant head protection.

Do not lower `DETECTION_NEGATIVE_CONFIDENCE` to compensate: the same measurement shows the
miss is not a threshold artefact, because 15 of those covered heads already carry a confident
`Hardhat` label that a lower negative floor would not displace.

### The head-region rule was measured and rejected

The cheap fix that needs no training was implemented and measured on the same 81 heads: for
every `Person` box, the top 22% of the box is the head region, and the rule raises a distinct
event when no `Hardhat` at or above 0.50 falls in that region. It fires on 27 of 28 bare
heads, 4 of 7 peaked caps, 3 of 9 cloth caps, 4 of 10 hijab-style coverings - and on **7 of
the 25 workers who really were wearing a hardhat**, a 28% false-alarm rate on compliant
workers.

That number is structural rather than tunable. The rule can only know what the detector knows,
so its false-positive rate on compliant workers is the detector's own hardhat miss rate at the
display floor, which on this set is 7 of 25. Restricting the rule to close workers (person box
180 px or taller) brings it to 2 of 18 and leaves the cap count unchanged at 4 of 7, because
the three caps it misses are the ones the checkpoint labels `Hardhat`. False compliance is a
label problem, and geometry cannot repair a label.

The rule is therefore **not in the serving path** as an event. No threshold was changed to make
any number on this page look better.

The same geometry is now used for the opposite decision: it can only withhold a `helmet` verdict,
never raise an event, so a head the checkpoint cannot read comes out `uncertain` instead of
compliant. The rule, the band behind it and what it costs are in
[`HEAD_STATE.md`](HEAD_STATE.md).

### What a real fix would require

- **Cap-labelled training images**, with a class for the covering itself - cap, cloth cap,
  turban, hijab, bare - rather than inferring "not a hardhat" from the absence of a positive
  box. Stated minimum: enough labelled heads per covering type to measure a held-out rate per
  type, at the distances the site cameras actually see.
- **A held-out Egyptian-site set** to measure the result on, because every number on this page
  comes from borrowed photographs.
- The reason this cannot be borrowed: hard hats are mandatory on construction sites, so peaked
  caps are rare in construction datasets. They appear in workshops, garages, garment
  factories, brick kilns and ports. Egyptian workshops and garment factories are where this
  data would have to be collected.

Reproduce the table with:

```bash
python scripts/measure_head_covering.py \
    --manifest docs/accuracy/head-covering/manifest.json \
    --weights Model/ppe.pt \
    --images-root /path/to/labelled/images \
    --json-out docs/accuracy/head-covering-2026-12-18.json
```

## How long a violation has to last: the eight-second window

An alert is raised only after the same violation has been seen **continuously for eight
seconds** (`VIOLATION_PERSIST_SECONDS`). One frame without the detection sets the clock back
to zero, and the count starts again from the next frame that has it. That is what keeps a
single bad frame from waking a supervisor at night, and it also sets a floor on how short an
event can be and still alert.

The floor depends on the frame rate, because the window is time and the frames are what
carry it:

| Frames per second | Time between frames | Shortest event that can alert |
| --- | --- | --- |
| 5 | 0.2 s | about 8.2 s |
| 2 | 0.5 s | about 8.5 s |
| 1 | 1.0 s | about 9 s |
| 0.5 | 2.0 s | about 10 s |
| 0.25 | 4.0 s | about 12 s |

The rule of thumb: **the event must last at least the window plus one frame interval**, and
the first frame that sees it has to land early in the event.

This is a limit of the rule, not an explanation for any particular silence. A camera that
raises nothing at all is more often muted than slow: check its health on the console before
blaming the window, and read the next section.

What to do about it:

- **A worker who is out of a helmet for a few seconds may never alert on a slow box**, while
  the same worker out of a helmet for a minute always will. If the site cares about short
  events, the answer is a faster pipeline (a GPU, a smaller model, a smaller stream) before it
  is a shorter window, because shortening the window trades away exactly the protection
  against false positives that this rule provides.
- **The cooldown is separate and also matters.** After an alert, the same rule on the same
  camera stays quiet for 60 seconds (`ALERT_COOLDOWN_SECONDS`), even if the second event is a
  different worker. A supervisor who expects two events in a minute will see one.

State both numbers at handover: the frame rate the installation actually achieves, and the
window in force. A window nobody matched to the frame rate is a promise the system cannot
keep.

## A view that changes this much mutes the camera

The product stores a reference of each camera's view and compares the live picture with it.
When the view changes enough - by default 40% of the frame's blocks, on two consecutive
checks (`VIEW_GUARD_CHANGE_THRESHOLD`, `VIEW_GUARD_CONSECUTIVE_CHECKS`) - the camera is marked
**degraded**, the console says in Arabic that the angle changed and the drawn zones need
confirming, and **violations stop counting on that camera until a person confirms the view**.

That is the right behaviour for the case it was built for: a camera knocked sideways, a lens
covered, a stand walked into. Until someone looks, the zones no longer describe where people
stand, and an alert drawn from them would be a claim about an area nobody checked.

It also means a silent camera is not always a blind one. Before a site reports "it sees
nothing":

- Open the camera on the console and read its health line. Degraded with an angle reason means
  the camera is seeing fine and counting nothing.
- Look at the picture. If the camera was moved, re-aim it and draw the zones again; if it was
  not, confirm the view, and counting resumes immediately.
- Ask whether the view changes by design: a PTZ that pans, or a stream that switches between
  several scenes, will trip this guard repeatedly and stay muted. Those cameras need the guard
  turned off for them (`VIEW_GUARD_ENABLED`), and that decision belongs to whoever owns the
  camera, because it removes a real protection.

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
