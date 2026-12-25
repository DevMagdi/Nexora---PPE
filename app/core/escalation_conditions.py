"""Who can act on a violation, as a SQL question the sweep and the screens both ask.

The sweep has to know, for a row, whether any role above the one holding it has somebody who
could take it. That question was answered inline - twice, in two different shapes - and the two
answers were allowed to disagree with the routes that decide what a person can actually see.

It matters for more than tidiness. The sweep selects a batch ordered by due time and stops at
200; a row that cannot move stays in that batch for ever, so two hundred of them mean no row at
that site ever escalates again. The fix is to exclude those rows from the batch, which means the
question has to be expressible in SQL. It is: one EXISTS per role, correlated to the row's site
and zone, with the same predicates the queue applies when it decides whether to show a row.

"Eligible" means the same thing here as it does when the person opens their queue: the role
matches, the account is active, a zone-requiring role has a zone, and a site-confined account is
at the camera's site. An account with no site is an installation-wide account and does count.
"""

from __future__ import annotations

from sqlalchemy import func, or_, select

from app.core.roles import requires_zone
from app.core.violation_lifecycle import SITE_CHAIN, next_role_up, normalise_role
from app.db.models import Camera, User, Violation


def holder_exists(role: str):
    """An EXISTS for "somebody could take a row of this role", correlated to the row.

    The correlation is on the Violation and Camera entities, so a statement using this must
    select from Violation joined to Camera (or otherwise have both in scope).
    """
    conditions = [User.role == role, User.is_active.is_(True)]
    if requires_zone(role):
        # Deny closed, the same rule the queue applies: a zone-requiring account with no zone
        # sees nothing, so it does not count as a holder.
        conditions.append(func.length(func.trim(func.coalesce(User.zone, ""))) > 0)
        # A row with no zone belongs to the whole site, so any zone holder can see it; a row
        # with a zone belongs to that zone's holder.
        conditions.append(
            or_(
                Violation.zone.is_(None),
                func.trim(func.coalesce(Violation.zone, "")) == "",
                User.zone == Violation.zone,
            )
        )
    conditions.append(or_(User.site_id.is_(None), User.site_id == Camera.site_id))
    return select(User.id).where(*conditions).exists()


def roles_above(role: str | None) -> tuple[str, ...]:
    """The roles further up the site chain than this one, nearest first."""
    above: list[str] = []
    candidate = next_role_up(normalise_role(role) or None)
    while candidate is not None:
        above.append(candidate)
        candidate = next_role_up(candidate)
    return tuple(above)


def holder_above_exists(role: str | None):
    """An EXISTS for "somebody above this role could take the row", or None when none can."""
    above = roles_above(role)
    if not above:
        return None
    return or_(*[holder_exists(candidate) for candidate in above])


def blocked_condition():
    """Rows that are owed an escalation and have nowhere to go.

    A row whose responsible role is the top of the chain that has a holder: the sweep cannot
    move it, so it would sit at the head of every batch for ever. The condition is the OR over
    the chain's roles of "this row sits here, and nobody above can take it", which is what lets
    the batch exclude them and keep draining.

    An unknown role resolves to the bottom of the chain, the same way ``next_role_up`` treats it,
    so a row written before the catalogue existed is judged by the same rule as a new one.
    """
    conditions = []
    for role in SITE_CHAIN:
        above = holder_above_exists(role)
        if above is None:
            # The top of the chain: nobody above it by definition.
            conditions.append(Violation.responsible_role == role)
        else:
            conditions.append((Violation.responsible_role == role) & ~above)
    return or_(*conditions)
