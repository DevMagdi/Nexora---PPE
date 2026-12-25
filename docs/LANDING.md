# Landing changes on main

Everything that reaches `main` goes through `.github/workflows/land.yml`, and `land.yml` only
ever runs when a person with write access dispatches it.

## Why a workflow on main

GitHub offers `workflow_dispatch` only for a workflow that exists on the default branch. A copy
on a side branch cannot be dispatched, from the Actions page or through the API, so "keep the
landing workflow off main" is not something GitHub allows.

The harm the old rule guarded against was a workflow that fires on push or lingers as a corpse
after it has done its job - one file per landing, left behind, running again on the next push.
`land.yml` is neither:

- **It has no `push` trigger, ever.** The only trigger is `workflow_dispatch`. It cannot fire on
  its own, cannot race a landing, and cannot be "left running for the next one to find". If an
  edit adds a trigger, the file is wrong.
- **Dispatching requires repository write access**, so this workflow grants nobody a power they
  did not already have. Whoever can dispatch it can already push to `main` by hand.

That is the trade: one inert file on `main`, visible and reviewable, instead of a bespoke
workflow per landing that appears, runs, and has to be deleted again.

## What a landing is

One dispatch, carrying a patch series:

1. `git format-patch` output (an mbox), gzipped and base64 encoded, split across the `c1`-`c6`
   inputs. A single dispatch input is size-limited, which is why it is chunked.
2. `delete_paths` - space separated paths to remove in a follow-up commit. This is where the
   corpses of the old mechanism go.

The workflow checks out `main`, applies the series with `git am --3way`, and pushes.

**A patch, never a bundle.** A thin git bundle names prerequisite commits, and a bundle cut
from a branch whose commits were cherry-picked names commits `main` has never had - it fails at
the fetch, before it can apply anything. A patch has no prerequisites. That failure cost an hour
on 2026-12-25; do not reintroduce bundles here.

## What it refuses to do

- **No force push, ever.** `git push` without `--force`, and no branch deletion.
- **No conflict resolution.** If `git am --3way` cannot apply, the run fails and reports. A
  landing mechanism that resolves conflicts is a mechanism that lands something nobody reviewed.
- **No unchecked payload.** `expect_files` is the number of files the landing is supposed to
  change; the run fails if the applied series changes a different number. A landing route that
  trusts its payload is the same class of defect as a test that asserts the old behaviour.

## Verifying a landing

Read the tip from an authenticated view - the commits page, or a fetch with credentials. The
anonymous API list can serve a cached answer for many minutes, and believing it means telling
someone a commit did not land when it did.
