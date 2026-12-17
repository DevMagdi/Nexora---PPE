# The demo dataset: what the seed writes, and what it refuses

`python -m app.cli seed-demo` fills a fresh installation with a believable Egyptian plastics
factory so that the first screen a client sees is not empty. `python -m app.cli demo-purge`
takes it away again. The operator-facing guide is [DEMO_RUNBOOK_AR.md](DEMO_RUNBOOK_AR.md).

**No migration is needed.** The seed writes only rows in tables that already exist: `sites`,
`cameras`, `camera_zones`, `violations`, `camera_health_events`, `alert_logs` and `audit_logs`.
It creates no tables, no columns and no accounts, so it reconciles with any branch that has not
changed those tables.

## Which tenant is which

This repository now describes three tenants, because three different stages need one. They are
deliberately separate, and each one says which it is:

This table is the contract. Nothing in a build stops a fourth tenant from appearing, so a new
one is added here, in the same change, with the column that says how it is told apart.

| Where | Tenant | Who uses it | Accounts it reserves |
| --- | --- | --- | --- |
| `frontend/tests/e2e/fixtures.ts` | مصنع المنطقة الصناعية, fixed stamp 2026-10-24 | the browser contract tests, with the API mocked | none; it never reaches a database |
| `tests/serving/seed.py` | مصنع اختبار حقيقي | the CI serving stage, against a real backend | user 1 `site.admin`, user 2 `line.supervisor` |
| `app/demo/` (this) | مصنع الرواد للبلاستيك والنايلون and its store | a sales demonstration, read by a person | none, ever |

The demo seed therefore creates no accounts and reserves no ids, and its site names share
nothing with the CI fixture, so a database carrying either one cannot be mistaken for the other.
It is not unified with the other two on purpose: those are signed CI and browser contracts, and
merging them would change what a green tick means. What holds the demo together instead is the
definition in `app/demo/plan.py`, the export and the drift tests on both sides, plus
`tests/unit/test_demo_runbook_drift.py`, which fails if the runbook stops quoting the tenant,
the areas, the shifts, the distances or the commands the seed actually writes.

## What it writes

| Table | Rows | Notes |
| --- | --- | --- |
| `sites` | 2 | a factory in 10th of Ramadan and a store in Borg El Arab, both named with the demo marker |
| `cameras` | 4 | `is_active = False`, RTSP placeholder URIs, `enabled_classes` per area, names starting `DEMO-01` to `DEMO-04` |
| `camera_zones` | 5 | four work zones and one ignore zone (the pedestrian walkway) |
| `violations` | 78 to 98 | eight days, every shift that has started, negative classes only, confidence 0.62 to 0.94 |
| `camera_health_events` | 7 | low resolution, stream lost and restored, view changed, clock drift |
| `alert_logs` | 0 | deliberately none: this installation has no channel configured and the console says so in a banner, so a seeded "delivered" row would be the product claiming a delivery it cannot make |
| `audit_logs` | 1 per run, plus one per closed violation | action `demo.seed` carries the plan digest, the counts, the invented tenant and the violation ids it wrote; action `violation.resolved` is the row the console writes when a person closes an event |

Every row that carries an invented identity also carries the demo marker where a client reads
it: the site name ends with `(بيانات تجريبية)`, the site location ends with `· بيانات تجريبية`
beside the commercial registry and tax numbers, every camera name starts with an asset tag
(`DEMO-01` and so on) because the dashboard and the violations table show a camera name and
nothing else, and every evidence card says `DEMO DATA` and `NOT CAMERA FOOTAGE` in the largest
type on the image.

## The rules it enforces

**It refuses a database that holds anything of its own.** Before writing, it looks for a site,
a camera, a violation or a camera-health event that this seed did not create. If it finds one it
stops, writes nothing, and names what it found. There is no override. Ownership is the pair:
a camera counts as the demo's only when it carries a demo name *and* sits on a demo site, so a
lookalike name on somebody else's site is refused rather than deleted.

**It replaces, it does not duplicate.** A second run removes the previous demo rows (found by
the names it wrote) and inserts fresh ones. With a pinned anchor the two runs produce the same
values, and the evidence files come out byte-identical.

**It refuses `APP_ENV=prod`** unless `--allow-production` is passed, so demo data cannot be
written onto a production installation by a copy-pasted command.

**It touches no accounts.** The bootstrap administrator and every account an operator creates
stay exactly as they are. That is also why the seed reserves no user ids and creates no site
named `مصنع اختبار حقيقي`: the CI fixture can own those on its own database, and the two must
not share one anyway, because a foreign site makes this seed refuse by design.

## Determinism

The dataset's content is fixed: the same cameras, zones, rules, confidences, sequence and
counts pattern on every run. Its clock is anchored to the run, because the dashboard window is
"the last 24 hours" and the shift report is a Cairo calendar day, so a dataset pinned to a fixed
date is empty on every screen the next morning.

Pass `--anchor 2026-12-17T21:00:00` (UTC) to pin it. Then:

* `plan.digest()` is a sha256 over the whole dataset, printed by the command and stored in the
  audit row, so two runs can be compared by one value.
* every generated evidence card is byte-identical, on the same database and across two of them,
  because the card names the camera's position in the dataset rather than its database id: the
  id is reused after a delete on SQLite and never reused on PostgreSQL, and a card that said
  "camera 5" after a re-run would break the one promise a pinned anchor makes.
* primary keys are not part of the contract: they follow the database's own sequence.

## Evidence

Each violation with evidence carries a card at `camera_<id>/demo_<nnnn>.jpg` under
`FRAMES_DIR`, which is the only shape `/frames/{path}` serves, and the camera id in the path is
the row's own camera. The cards are drawn, never photographed: a flat navy field with a gold
rule and the words `DEMO DATA` / `NOT CAMERA FOOTAGE`, plus the camera id, the rule and the
timestamp. Nothing on them can be mistaken for a frame of a person.

Only files whose name starts with `demo_` are ever deleted, and the purge also sweeps
`camera_*/demo_*.jpg` for cards left under an id this run no longer uses, because ids are
reused on SQLite and not on PostgreSQL. A real frame on a demo camera is named
`violation_<epoch>_<hex>.jpg` by the camera worker and is never touched; a violation on a demo
camera that the last batch does not record writing is refused, not deleted.

The files are written with the current mtime. They are deliberately not backdated to their
violations: the frame cleanup deletes by file mtime older than `MAX_FRAME_AGE_DAYS` (30) every
six hours, so a backdated card would delete itself and the evidence would 404 after the first
cleanup pass.

The `demo_` prefix in the file name is what carries the marker into the CSV export, whose
columns are fixed at `id, camera_id, violation_type, zone, confidence, timestamp, resolved_at,
frame_path` and hold no camera or site name.

The card is stamped in the site's own time (Africa/Cairo), like the report, so the same event
does not read 19:42 on the card and 21:42 in the report.

**What is marked and what is not.** Site names, site locations, every camera name, every
evidence card and every evidence file name carry the demo marker. Zone names are in the plant's
own idiom and carry none, because the client is meant to read his own world on that screen, and
a zone is only ever read inside a camera row that is already marked.

## Coherence the seed keeps on purpose

Three pairs of rows would contradict each other on screen if they were generated
independently, so the seed ties them together and a test holds each one:

* a camera whose angle changed is marked `zones_stale_at` at the moment of the event and gets
  no violation dated after it, because the product stops counting on a camera whose zones no
  longer describe the place;
* every violation with `resolved_at` carries the `violation.resolved` audit row the console
  writes when a person closes one, or the row says it was closed and nothing says by whom;
* the stream outage sits inside the shift the run started in, on the factory camera, so the
  report an operator opens first holds violations and a camera that could not see, and no
  violation is ever dated inside an outage the health feed declares. That last one is a filter
  in the generator, not luck: sampling missed the window on most anchors and hit it on three of
  a hundred and twenty, which is how a latent contradiction looks.

## The person-size arithmetic

`scripts/ppe_pixel_budget.py` owns the numbers the runbook quotes. Both inference paths feed the
model 640 px across (ONNX letterboxes to 640×640; the torch path passes no image size), so the
size that matters is the person's height **at the model input**, and 150 px there is 450 px in a
1080p frame. For a 1.70 m person and a 1/2.8" sensor 5.37 mm wide, 150 px at the model input is
3.8 m with a 2.8 mm lens, 5.4 m at 4 mm, 8.1 m at 6 mm, 10.8 m at 8 mm and 16.2 m at 12 mm.
`tests/unit/test_ppe_pixel_budget.py` pins the reviewer's own figures for the 2.8 mm case.

Two inconsistencies were found and deliberately not fixed here, because the detector and the
docs around it belong to other owners:

* `app/camera/dvr.py` states the model's size bands in *recorded-frame* pixels ("roughly 350 px
  on a 1080p main stream") and concludes that the substream moves detections into a weak band.
  With a 640-wide input the substream does not change the person's size at the model input at
  all; what it removes is detail. The runbook therefore states sizes at the model input only,
  and says in as many words that the substream keeps the size and loses the detail.
* `docs/VALIDATION_REPORT.md` says this build ships no approved accuracy figure, while
  `dvr.py` carries recall numbers in a code comment. The runbook quotes no recall figure and
  gives the operator a scripted answer instead.

## The console half

`scripts/export_demo_dataset.py` writes `frontend/tests/fixtures/demo-dataset.json` from the
generator, the same way `scripts/export_role_catalogue.py` writes the role catalogue. Two tests
keep it honest: `tests/unit/test_demo_dataset_drift.py` fails until the checked-in export
matches a fresh generation, and `frontend/tests/unit/demoDataset.drift.test.ts` fails if the
dataset names a rule, a class, a site kind or a zone kind the console cannot render.

Regenerate after changing `app/demo/plan.py`:

```bash
python -m scripts.export_demo_dataset
```

It also runs the console's own Prettier over the file, because `prettier --check .` is a gate in
the frontend stage and Prettier puts short arrays on one line. The drift test compares parsed
JSON, so the layout is not the contract; the format check is.

## Using it as a fixture

For a deterministic fixture on a throwaway database:

```bash
DATABASE_URL=sqlite+aiosqlite:////tmp/demo.db python -m app.cli seed-demo --anchor 2026-12-17T21:00:00
```

For a demonstration, run it without `--anchor` so the screens are current, and purge it before
the installation is used for anything real.
