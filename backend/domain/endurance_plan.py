"""Pure gear-planning rules for same-batch, same-lamp paper endurance trials.

A "gear" is one exposure duration in minutes. The planner only reasons about
ordered gears and the evidence already returned; persistence and concurrency
live in :mod:`domain.paper_endurance`.

Evidence states
---------------
* accepted pass  -> the gear is currently recognised as qualified
* accepted fog   -> the gear exceeded the fog limit
* retracted pass -> a shorter gear later fogged, so the pass no longer counts
"""
from __future__ import annotations

from decimal import Decimal

FOG_LIMIT = Decimal("0.050")


def _as_minutes(value) -> Decimal:
    return value if isinstance(value, Decimal) else Decimal(str(value))


def accepted(checks, result: str) -> set[Decimal]:
    return {_as_minutes(row["minutes"]) for row in checks
            if row["accepted"] and row["result"] == result}


def choose_gear(gears, checks, open_pairs, predicted_pass=None, reserve_pairs=1,
                blocked_minutes=None):
    """Pick the next gear to shoot.

    ``open_pairs`` is the number of paper pairs still in hand. ``reserve_pairs``
    pairs are always kept so a longer gear can still be probed: while a higher
    untested gear remains, the last pair is never spent on a lower one.

    ``predicted_pass`` optionally restricts candidates to gears the fog model
    predicts will stay under the limit. When no candidate is predicted to pass
    the lowest candidate is confirmed anyway, since a measured boundary is
    needed before the ladder can be bracketed.

    ``blocked_minutes`` lists gears already claimed by an open requisition:
    they cannot be claimed again before the first coupon comes back.

    Returns the chosen minutes, or ``None`` when no trial can be opened.
    """
    ladder = sorted({_as_minutes(gear) for gear in gears})
    passes = accepted(checks, "pass")
    fogged = accepted(checks, "fog")
    settled = {_as_minutes(row["minutes"]) for row in checks if not row["accepted"]}
    blocked = {_as_minutes(gear) for gear in (blocked_minutes or [])}
    tested = passes | fogged | settled | blocked

    if open_pairs <= 0:
        return None

    # Any fogging gear disqualifies itself and every longer gear; shorter gears
    # remain open because fog at six minutes says nothing about four minutes.
    fog_floor = min(fogged, default=None)
    candidates = [gear for gear in ladder
                  if gear not in tested
                  and (fog_floor is None or gear < fog_floor)]
    if not candidates:
        return None

    if predicted_pass is not None:
        forecast = {_as_minutes(gear) for gear in predicted_pass}
        hopeful = [gear for gear in candidates if gear in forecast]
        if hopeful:
            chosen = max(hopeful)  # longest reach: find the limit early
        else:
            chosen = min(candidates)  # nothing looks safe: confirm the low boundary first
    else:
        chosen = max(candidates)

    longer_open = any(gear > chosen for gear in candidates)
    if open_pairs <= reserve_pairs and longer_open:
        return None  # keep the last pair for probing the longer gear
    return chosen


def retract_from(checks, fog_minutes) -> list[Decimal]:
    """Accepted passes at ``fog_minutes`` or longer that must be withdrawn.

    A shorter exposure fogging proves every recognised longer exposure is
    physically impossible, so recognition is withdrawn from the fogging gear
    upward.
    """
    boundary = _as_minutes(fog_minutes)
    return sorted(gear for gear in accepted(checks, "pass") if gear >= boundary)


def recognised_maximum(checks):
    """Longest still-accepted passing gear, or ``None`` when nothing qualifies."""
    passes = accepted(checks, "pass")
    return max(passes) if passes else None
