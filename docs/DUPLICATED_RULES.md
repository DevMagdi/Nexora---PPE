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

## 2. Portfolio scope

`apply_portfolio_scope()` covers queries. `require_scoped_site()` covers single rows. The
evidence route in `app/main.py:412` still compares `user.portfolio` to `site.portfolio` by hand,
which is the same rule with a different 404 message. It was the second of the four copies of
the site rule, and it is the one that let a portfolio owner read any violation by id.

## 3. The close rule

`may_close()` (is this row yours now) and `can()` / `require_capability()` (are you allowed to
close things) are separate on purpose, and both are needed: `closeable` on a row is their
conjunction, computed once in `_to_response`. `violations.py` still builds the closeable-role
list for the queue's "waiting on me" with `level()` directly. That is a second expression of
`may_close`, kept because it has to be a SQL `IN` list rather than a per-row check; if the
level table changes shape, both places change.

## 4. The zone rule

Fixed: `zone_scope_condition()` in `app/api/deps.py`, called by the list, the queue, the
dashboard counts and the evidence route. Do not add a fifth caller that compares zone strings.

## 5. The chain rule

`SITE_CHAIN`, `next_role_up()`, `at_top_of_chain()` and `stranded_role_names()` in
`app/core/violation_lifecycle.py` are the only place the escalation order is written. The
sweep (`escalation_job.py`) and the "late with the administrator" list both derive from them.
A role list typed anywhere else is a future disagreement.

## Legitimately separate

* `app/api/routes/auth.py:848` - the rule that an account may not act on an equal or higher
  account. It is about two accounts, not about a capability, and it belongs beside login.
* `app/api/routes/alert_sounds.py:84` - `AlertSoundSetting` rows are scoped by a `scope`
  column ("default", "site", "camera"), not by a site column. Same idea, different table.
* `app/api/routes/cameras.py:299` - resolving a filter parameter is validation, not a query
  scope; it only needs the comparison from `in_site_scope`.
