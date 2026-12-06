from decimal import Decimal

from domain.endurance_plan import (
    FOG_LIMIT,
    choose_gear,
    recognised_maximum,
    retract_from,
)

GEARS = [4, 6, 8, 10, 12]


def check(minutes, result, accepted=True, cid=0):
    return {"id": cid, "minutes": Decimal(str(minutes)),
            "result": result, "accepted": accepted}


def test_first_claim_picks_longest_predicted_pass_and_keeps_no_reserve_need():
    # Five pairs, all gears predicted to pass: probe the longest gear first.
    assert choose_gear(GEARS, [], open_pairs=5, predicted_pass=GEARS) == Decimal("12")


def test_last_pair_is_held_back_while_a_longer_gear_remains():
    # Forecast only clears the low gears: with one pair left and 8/10/12 still
    # open, the pair is reserved instead of being spent on gear 6.
    assert choose_gear(GEARS, [], open_pairs=1, predicted_pass=[4, 6]) is None
    # With two pairs in hand gear 6 may be opened; one pair stays in reserve.
    assert choose_gear(GEARS, [], open_pairs=2, predicted_pass=[4, 6]) == Decimal("6")


def test_last_pair_allowed_when_choosing_the_longest_gear_itself():
    checks = [check(12, "pass")]
    assert choose_gear(GEARS, checks, open_pairs=1, predicted_pass=[4, 6, 8, 10]) == Decimal("10")


def test_fog_disqualifies_longer_gears_but_leaves_shorter_ones_open():
    checks = [check(8, "fog"), check(10, "pass"), check(12, "pass")]
    # 8 fogged: 10 and 12 are no longer candidates, but 4 and 6 still are.
    assert choose_gear(GEARS, checks, open_pairs=3, predicted_pass=GEARS) == Decimal("6")
    assert choose_gear(GEARS, checks, open_pairs=1, predicted_pass=GEARS) == Decimal("6")
    # Once every shorter gear is tested, nothing can be chosen.
    settled = checks + [check(4, "pass"), check(6, "pass")]
    assert choose_gear(GEARS, settled, open_pairs=2) is None


def test_all_gears_fogged_leaves_no_candidate():
    checks = [check(minutes, "fog") for minutes in GEARS]
    assert choose_gear(GEARS, checks, open_pairs=3) is None
    assert recognised_maximum(checks) is None


def test_prediction_failure_falls_back_to_lowest_untested_gear():
    checks = [check(8, "fog")]
    # Nothing predicted to pass: confirm the lowest still-open gear first.
    assert choose_gear(GEARS, checks, open_pairs=4, predicted_pass=[]) == Decimal("4")


def test_retracted_passes_are_not_retested_and_count_as_settled():
    checks = [check(10, "pass", accepted=False), check(12, "pass", accepted=False)]
    assert choose_gear(GEARS, checks, open_pairs=3, predicted_pass=GEARS) == Decimal("8")


def test_late_short_fog_retracts_every_recognised_longer_pass():
    checks = [check(12, "pass", cid=1), check(10, "pass", cid=2), check(8, "pass", cid=3)]
    assert retract_from(checks, 8) == [Decimal("8"), Decimal("10"), Decimal("12")]
    assert retract_from(checks, 10) == [Decimal("10"), Decimal("12")]
    # A shorter pass below the boundary survives.
    shorter = checks + [check(6, "pass", cid=4)]
    assert retract_from(shorter, 8) == [Decimal("8"), Decimal("10"), Decimal("12")]


def test_recognised_maximum_ignores_retracted_passes():
    checks = [check(12, "pass", accepted=False), check(10, "pass"), check(8, "pass")]
    assert recognised_maximum(checks) == Decimal("10")
    assert recognised_maximum([check(12, "fog")]) is None
    assert recognised_maximum([]) is None


def test_open_pairs_zero_blocks_any_claim():
    assert choose_gear(GEARS, [], open_pairs=0) is None


def test_gears_with_open_requisitions_are_not_claimed_again():
    blocked = [Decimal("12")]
    chosen = choose_gear(GEARS, [], open_pairs=4, predicted_pass=GEARS,
                         blocked_minutes=blocked)
    assert chosen == Decimal("10")


def test_fog_limit_constant():
    assert FOG_LIMIT == Decimal("0.050")
