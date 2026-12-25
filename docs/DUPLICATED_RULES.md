# Rules that are written more than once

Tonight's defect was not a typo. The rule "which rows may this account see" was written in
four places - the violations list, the queue, the dashboard counts and the evidence route - and
two of them were fixed while the other two kept answering the old way. A screen that disagrees
with the screen beside it costs more trust than a screen that is empty.

So: a rule lives in one function, and this file lists the ones that still do not, with the file
and the function that should replace them. Read it before adding a fifth hand-written scope.

## 1. Site scope - consolidated

`apply_site_scope(query, user, site_column)` and `in_site_scope(user, site_id)` in
`app/api/deps.py` are the rule: one for queries, one for a single row. Every caller that used
to write it by hand now calls one of them:

| Where | Now calls |
| --- | --- |
| `sites.py`, `alert_sounds.py` (site list) | `apply_site_scope(..., Site.id)` |
| `alert_sounds.py` (object checks), `retention.py` (approvals), `cameras.py` (filter), `dashboard.py` (filter) | `in_site_scope(user, site_id)` |
| `main.py` evidence route | `require_scoped_site(..., detail="Frame not found")` |
| `violations.py`, `camera_health.py`, `alert_failures.py`, `dashboard.py` (camera query) | `apply_site_scope(..., Camera.site_id)` |

Two things to keep true when you add a route: a query over sites passes `Site.id`, because the
default column is `Camera.site_id`; and a row with no site belongs to the installation, so a
site-confined account does not get it (`in_site_scope(user, None)` is False).

## 2. Portfolio scope - consolidated

`apply_portfolio_scope()` covers queries and `require_scoped_site()` covers single rows. The
evidence route used to compare `user.portfolio` to `site.portfolio` by hand; it asks
`require_scoped_site(..., detail="Frame not found")` now, which keeps the 404 message and loses
the second copy.

A correction to what this file said before: that hand-written copy was **not** the one that let
a portfolio owner read any violation by id. That was `_get_scoped_violation` in
`violations.py`, which is where the violation detail route checks the account's site at all.
Both are fixed; they were different defects.

## 3. The close rule

`may_close()` (is this row yours now) and `can()` / `require_capability()` (are you allowed to
close things) are separate on purpose, and both are needed: `closeable` on a row is their
conjunction, computed once in `_to_response`, and it is per account rather than per row.

The queue no longer builds a closeable-role list from `level()`: "waiting on me" is an equality
against the account's own role (`role_names()` from the alias table), because being able to
close a row and being the person it waits on are different questions. The one remaining second
expression is the SQL equality itself, which cannot call `may_close()` per row; if the chain
changes shape, both places change.

## 4. The zone rule

`zone_scope_condition()` and `apply_zone_scope()` in `app/api/deps.py`. Six callers, and the
count matters because this is the rule that has already been fixed in some places and not
others:

| Caller | Which form |
| --- | --- |
| the violations list (`violations.py`, `_apply_filters`) | `apply_zone_scope` |
| the queue (`violations.py`, `_queue_payload`) | `apply_zone_scope` |
| the export (`violations.py`) | `apply_zone_scope` |
| the shift report and the head-state export (`reports.py`) | `apply_zone_scope` |
| the dashboard counts (`dashboard.py`) | `zone_scope_condition` |
| the evidence route (`main.py`) | `zone_scope_condition` |

Plus `zone_visible()` for the single-row question - "may this account open this violation" - in
the violation detail route. Do not add a seventh caller that compares zone strings.

## 5. The assignment rule

`app/core/escalation_conditions.py` answers "could somebody above this role take this row", in
SQL, once. The sweep uses it to exclude rows it cannot move (`blocked_condition`), the queue
uses it to count them, and `_has_eligible_holder` asks the same predicates for a single row.
An eligibility rule written anywhere else - role, active, zone, site - is the next disagreement.

## 6. The chain rule

`SITE_CHAIN`, `next_role_up()`, `at_top_of_chain()` and `stranded_role_names()` in
`app/core/violation_lifecycle.py` are the only place the escalation order is written. The
sweep (`escalation_job.py`) and the "late with the administrator" list both derive from them.
A role list typed anywhere else is a future disagreement.

## 7. Names that were correct when they were written - a known gap

Three of tonight's defects were the same shape: a name written by one part of the system,
consumed by another, and wrong in a way no check caught. The legacy role vocabulary; the zone
rule written in four places; and the hosted demo's seeded accounts carrying «خط التعبئة» while
its only camera carried «منطقة التحميل» and «منطقة محظورة».

Each place now validates where it consumes: `_require_zone_exists` in `auth.py` refuses an
account whose zone no camera carries, `assert_account_zones_exist` in `app/demo/seed.py` refuses
a seed whose plan and database disagree, and `production_database_refusal` in `app/db/session.py`
refuses a production start on a database that will not survive a restart.

That protects the product. It does not protect a running installation. A row that was written
correctly, against a plan that has since changed - or against a plan that was never the one in
front of it - is indistinguishable from a correct row, and no validation at the point of
consumption can tell the difference. The hosted demo passed every check for that reason.

**Open question, not built:** an installation cannot say what it was seeded with, so nothing can
compare its data to the plan it came from. Recording the plan's fingerprint on the installation
when a demo dataset is written - one row, the plan's version and a digest of the names it
writes - would let a check ask "does this installation still match the plan it was seeded from"
and answer it. That is the only shape that would have caught the hosted demo before a person
noticed an empty queue. Left open deliberately: it needs a decision about where the record lives
and what it should do on drift, and it is not a midnight change.

## Legitimately separate

* `app/api/routes/auth.py:848` - the rule that an account may not act on an equal or higher
  account. It is about two accounts, not about a capability, and it belongs beside login.
* `app/api/routes/alert_sounds.py:84` - `AlertSoundSetting` rows are scoped by a `scope`
  column ("default", "site", "camera"), not by a site column. Same idea, different table.
* `app/api/routes/cameras.py:299` - resolving a filter parameter is validation, not a query
  scope; it only needs the comparison from `in_site_scope`.
