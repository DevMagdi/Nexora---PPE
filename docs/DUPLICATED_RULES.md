# Rules that are written more than once

Tonight's defect was not a typo. The rule "which rows may this account see" was written in
four places - the violations list, the queue, the dashboard counts and the evidence route - and
two of them were fixed while the other two kept answering the old way. A screen that disagrees
with the screen beside it costs more trust than a screen that is empty.

So: a rule lives in one function, and this file lists the ones that still do not, with the file
and the function that should replace them. Read it before adding a fifth hand-written scope.

## 1. Site scope - the big one

`apply_site_scope()` in `app/api/deps.py` is the rule. These still write it by hand:

| Where | What it does | Should call |
| --- | --- | --- |
| `app/api/routes/sites.py:26` | `Site.id == user.site_id` | `apply_site_scope(query, user, Site.id)` |
| `app/api/routes/alert_sounds.py:73` | `Site.id == user.site_id` | same |
| `app/api/routes/alert_sounds.py:170,173,207,211` | object-level `camera.site_id != user.site_id` -> 404 | `in_site_scope(user, site_id)` |
| `app/api/routes/retention.py:141,252` | object-level `approval.site_id != user.site_id` -> 403 | `in_site_scope(user, site_id)` |
| `app/api/routes/cameras.py:299` | resolves the `site_id` filter, refuses a site the account does not own | `in_site_scope` for the comparison, then the resolved id |
| `app/api/routes/dashboard.py:46` | the account's own site wins over the query parameter | `in_site_scope` for the comparison |
| `app/main.py:412` | the evidence route re-implements the portfolio check | `require_scoped_site(camera.site_id, db, user)` |

`apply_site_scope` needs a column argument to cover the `Site` queries - it hard-codes
`Camera.site_id` today, which is why `sites.py` and `alert_sounds.py` were written by hand.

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
