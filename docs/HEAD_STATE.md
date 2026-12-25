# A covered head is not a helmet: the third head state

This page is the record of one change: a worker's head now has three states — `helmet`,
`no_helmet` and `uncertain` — instead of two. It states the rule, the numbers each threshold was
chosen from, what the change does and does not fix, and how to replace the rule when a trained
covered-head class exists.

## The defect

On a head covered by a cap, a cloth cap or a hijab the shipped checkpoint frequently emits a
`Hardhat` box. Measured on 81 labelled heads
(`docs/accuracy/head-covering-2026-12-18.json`): **15 of the 28 covered heads showed a `Hardhat`
at or above the 0.50 display threshold**. A screen, a shift report or an export that reads "a
`Hardhat` box was displayed" therefore reports a worker as compliant when the worker is not.

That direction is the one this product refuses. A miss costs an alert somebody can still make; a
false compliance signal stops anyone looking, and it is the number a client would repeat to an
inspector.

## The three states

| State | Meaning | Counted as compliant |
| --- | --- | --- |
| `helmet` | A hardhat box on the head region, at or above the helmet band, with no negative evidence on that head | yes |
| `no_helmet` | A `NO-Hardhat` box on that head at or above the product's alert floor (0.60) | no, it is a violation |
| `uncertain` | Everything else: weak hardhat evidence, a hardhat box that does not sit on the head, or no helmet evidence at all | **never** |

`uncertain` is not a violation and never raises an alert. It is a head the checkpoint could not
read, reported so a supervisor can look.

## The rule

`app/core/head_state.py`, one function (`assess_heads`) and one arithmetic (`HeadSummary`):

1. A `NO-Hardhat` box on the head at or above the alert floor → `no_helmet`. Unchanged from the
   existing alert path; the band below does not touch it.
2. A `Hardhat` box that **sits on the head** and reaches **0.80** → `helmet`.
3. Anything else → `uncertain`, with a reason code (`helmet_evidence_weak`, `helmet_off_head`,
   `no_helmet_evidence`) so the screen can say which case it was.

"Sits on the head" is three gates: the box centre is inside the top 22% of the person box (the
fraction `scripts/measure_head_covering.py` already measured with), at least half the box is
inside that region, and the box is between 4% and 40% of the worker's height. The first two
answer "that box is on the chest" and "that box belongs to the worker behind"; the third answers
"that box is the size of a torso". These are plausibility gates, not fitted thresholds: the
labelled artifact stores one confidence per head and no box geometry, so nothing here was tuned
on data and it is not claimed to be.

### This is not the head-region rule that was rejected

`CAMERA_PLACEMENT.md` records a head-region rule that was measured and **rejected**: it raised a
distinct event when no `Hardhat` fell in the top 22% of a person box, and it fired on 7 of the
25 workers who really were wearing a hardhat, a 28% false-alarm rate on compliant workers. That
rule raised an alarm, so a wrong answer cost a supervisor's attention on a worker who had done
nothing wrong.

This rule uses the same geometry for the opposite decision. It never raises an event: it only
**withholds** the `helmet` verdict, and the cost of a wrong answer is one `uncertain` head that a
supervisor can dismiss, never an alert about a compliant worker. The geometry gate is also
stricter than the rejected rule (the box must be centred in the region, mostly inside it, and of
a plausible size), so a hardhat box that merely overlaps the region is not enough to refuse a
verdict.

The measured cost still shows up, and it is in the table below: several of the 20 genuinely
helmeted heads that come out `uncertain` at 0.80 are heads where the checkpoint drew no hardhat
box in the head region at all. That is the detector's own hardhat miss rate, not something a
threshold can repair, and the honest answer for those heads is `uncertain`.

## Why 0.80, and what it costs

The two confidence distributions overlap. On the labelled heads, genuinely helmeted heads score
from 0.51 upward and covered heads score up to 0.84, so **no band separates them**. The band is
therefore a policy choice about which error to prefer, and the owner's stated position is that
false compliance is worse than a miss.

| Hardhat band | Covered heads shown as helmet | Helmeted heads confirmed | Helmeted heads uncertain | Bare heads with a violation |
| --- | --- | --- | --- | --- |
| 0.50 | 15 of 28 | 18 of 25 | 7 of 25 | 19 of 28 |
| 0.60 | 11 of 28 | 15 of 25 | 10 of 25 | 19 of 28 |
| 0.65 | 9 of 28 | 14 of 25 | 11 of 25 | 19 of 28 |
| 0.70 | 7 of 28 | 12 of 25 | 13 of 25 | 19 of 28 |
| 0.75 | 3 of 28 | 9 of 25 | 16 of 25 | 19 of 28 |
| **0.80 (in use)** | **1 of 28** | **5 of 25** | **20 of 25** | 19 of 28 |
| 0.85 | 0 of 28 | 2 of 25 | 23 of 25 | 19 of 28 |
| 0.90 | 0 of 28 | 0 of 25 | 25 of 25 | 19 of 28 |

Read the row in use honestly: false compliance falls from 15 of 28 covered heads to 1 of 28, and
the price is that 20 of the 25 genuinely helmeted heads are reported `uncertain` rather than
`helmet`. That is not a bug to be tuned away — it is the true state of this checkpoint's
knowledge, and the alternative is a number that says safe when it is not. A site that finds the
uncertain count too loud moves this one constant; the table above is what it is choosing between.

The bare-head column never moves, because that branch is decided by the alert floor and not by
the band: the rule does not weaken a single violation.

Reproduce the table:

```bash
python scripts/tune_head_state_band.py
```

## Where `uncertain` is counted, and where it is not

| Place | What it does |
| --- | --- |
| Live counters (`hardhat`, `no_hardhat`, …) | Unchanged: the number of boxes the model drew. Three new keys beside them, `head_helmet`, `head_no_helmet`, `head_uncertain`, are the honest per-head counts. |
| Live screen | A third row, `غير محسوم`, with a sentence saying it is neither a violation nor compliance. |
| Dashboard | A head-state block: the three counts and a rate that divides helmets by helmets plus violations only. When nothing could be judged the rate is `null`, not 0% and not 100%. |
| Shift report | Its own section in the Arabic text and its own `head_states` block in the JSON, with a note saying the uncertain heads are outside the rate and need a human look. |
| Export (`/api/v1/reports/head-states/export`) | One row per camera per hour with the three counts kept apart, and a share column that is **empty** for an hour that produced no verdict — five unreadable heads cannot read as 100%. |
| Violation list and its export | Untouched. An uncertain head is not a violation, so it does not appear there and no violation's state is reinterpreted. |

The arithmetic that decides all of this lives in one place, `HeadSummary` in
`app/core/head_state.py`: `counted = helmet + no_helmet`, `rate = helmet / counted`,
`rate = None` when `counted == 0`. No screen, report or export computes its own version.

## Storage, and what did not change

`head_state_tallies` is a new table: one row per camera per hour with `helmet`, `no_helmet` and
`uncertain`. The migration (`20261232headstate`) creates that table and nothing else — no column
is added, altered or dropped, and every stored violation keeps its meaning and its state. A
database that predates this change reads zero head states, which is the truth: it never measured
any.

Samples are written at most once a minute per camera, and only for a camera whose helmet rule is
on. They are samples of what the camera showed, not unique workers; the product does not identify
people and a figure that implied it did would not survive the first question an inspector asks.
No picture is stored with a sample: a frame written outside the violation path is a frame the
retention sweep does not know about, and an evidence file nobody expires is a leak. A supervisor
who wants to see the head opens that camera's live view.

## What this does not fix

- **It is a heuristic, not a detector.** It reduces false compliance from 15 of 28 covered heads
  to 1 of 28 on the labelled set and **does not eliminate it**: one covered head still reads as
  helmet, and on imagery nobody has labelled the rate is unknown.
- **It cannot tell a cap from a helmet.** No threshold can; the evidence is not in the weights.
- **The real fix is a trained covered-head class**: labelled images of caps, cloth caps and
  hijabs from Egyptian factories, added as their own class (or as an explicit `NO-Hardhat`
  example set) and trained. Until that data exists, any claim that the product recognises a
  covered head is false.
- **Nothing here is a compliance statement.** The rate covers the heads the checkpoint could
  judge, on the frames it saw. It is not evidence of compliance with any regulation.

## Replacing the rule

When a checkpoint carries a covered-head class:

1. Map the new class names in `app/core/ppe.py` (aliases and, if it is a new rule, `PPE_CLASSES`).
2. Replace the body of `assess_heads` in `app/core/head_state.py` so a covered head is
   `no_helmet` (or its own violation class) from the model, and keep `HeadSummary` and the three
   state names as they are.
3. Re-run `scripts/measure_head_covering.py` on the same manifest and compare with the artifact
   quoted here, then update this page with the new counts.

Nothing outside `app/core/head_state.py` needs to change: the dashboard, the shift report and the
export read `HeadSummary`, not the rule.
