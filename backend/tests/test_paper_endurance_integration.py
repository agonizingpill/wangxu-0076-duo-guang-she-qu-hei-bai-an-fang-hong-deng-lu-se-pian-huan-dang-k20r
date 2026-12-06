import threading

import pytest
from psycopg.errors import UniqueViolation

from core.errors import DomainError
from domain import paper_endurance as pe
from domain.contracts import (
    EnduranceClaimInput,
    EnduranceOrderInput,
    EnduranceResultInput,
)
from tests.db_support import open_connection, seed_fixtures


def order_form(overrides=None):
    base = {"code": "ORD-1", "room": "RED-HALL", "lamp_serial": "R-NEW",
            "paper_batch": "RC-J08", "paper_pairs": 6,
            "minutes": [4, 6, 8, 10, 12]}
    if overrides:
        base.update(overrides)
    return EnduranceOrderInput(**base)


def reading():
    return {"blue": 0.5, "green": 0.5, "red": 2.0, "minutes": 4.0}


def test_order_rejects_lamp_not_lighting_the_room(conn):
    seed_fixtures(conn)
    conn.execute("INSERT INTO red_filters(serial,frame_family,inventory_ref) "
                 "VALUES('R-OLD','rect','STOCK-2')")
    with pytest.raises(DomainError) as exc:
        pe.create_order(conn, order_form({"lamp_serial": "R-OLD"}), "op")
    assert exc.value.status == 409


def test_full_flow_prediction_claim_result_retraction_and_verdict(conn):
    seed_fixtures(conn)
    order = pe.create_order(conn, order_form(), "op")
    assert order["status"] == "active"

    predictions = pe.predict(conn, "ORD-1", reading())
    assert [float(row["minutes"]) for row in predictions] == [4, 6, 8, 10, 12]
    assert all(row["passes"] for row in predictions)

    # Longest predicted-pass gear is probed first.
    first = pe.claim(conn, "ORD-1", EnduranceClaimInput(shift="day"), "op")
    assert float(first["minutes"]) == 12 and first["pair_serial"] == 1
    result = pe.record_result(conn, "ORD-1", EnduranceResultInput(
        pair_id=first["id"], control_ref="C-12", exposed_ref="E-12",
        control_density=0.10, exposed_density=0.12), "op")
    assert result["result"] == "pass" and result["accepted"] is True

    claim_10 = pe.claim(conn, "ORD-1", EnduranceClaimInput(shift="night"), "op")
    assert float(claim_10["minutes"]) == 10 and claim_10["pair_serial"] == 2
    pe.record_result(conn, "ORD-1", EnduranceResultInput(
        pair_id=claim_10["id"], control_ref="C-10", exposed_ref="E-10",
        control_density=0.10, exposed_density=0.13), "op")

    claim_8 = pe.claim(conn, "ORD-1", EnduranceClaimInput(shift="day"), "op")
    assert float(claim_8["minutes"]) == 8
    pe.record_result(conn, "ORD-1", EnduranceResultInput(
        pair_id=claim_8["id"], control_ref="C-8", exposed_ref="E-8",
        control_density=0.10, exposed_density=0.14), "op")

    # A late short-gear fog record strikes every recognised longer gear.
    claim_6 = pe.claim(conn, "ORD-1", EnduranceClaimInput(shift="night"), "op")
    assert float(claim_6["minutes"]) == 6
    fog = pe.record_result(conn, "ORD-1", EnduranceResultInput(
        pair_id=claim_6["id"], control_ref="C-6", exposed_ref="E-6",
        control_density=0.10, exposed_density=0.17), "op")
    assert fog["result"] == "fog"
    assert [float(value) for value in fog["retracted_minutes"]] == [8, 10, 12]

    view = pe.summary(conn, "ORD-1")
    assert view["qualified_minutes"] is None and view["verdict"] == "undetermined"
    assert {float(row["minutes"]) for row in view["checks"] if not row["accepted"]} == {8, 10, 12}

    # Shorter gears remain open; a pass at four minutes becomes the answer.
    claim_4 = pe.claim(conn, "ORD-1", EnduranceClaimInput(shift="day"), "op")
    assert float(claim_4["minutes"]) == 4
    pe.record_result(conn, "ORD-1", EnduranceResultInput(
        pair_id=claim_4["id"], control_ref="C-4", exposed_ref="E-4",
        control_density=0.10, exposed_density=0.11), "op")
    view = pe.summary(conn, "ORD-1")
    assert view["qualified_minutes"] == 4.0 and view["verdict"] == "qualified"


def test_claim_pair_can_only_be_reported_once(conn):
    seed_fixtures(conn)
    pe.create_order(conn, order_form({"paper_pairs": 3}), "op")
    pe.predict(conn, "ORD-1", reading())
    claim = pe.claim(conn, "ORD-1", EnduranceClaimInput(shift="day"), "op")
    form = EnduranceResultInput(pair_id=claim["id"], control_ref="C-1",
                                exposed_ref="E-1", control_density=0.1, exposed_density=0.12)
    pe.record_result(conn, "ORD-1", form, "op")
    with pytest.raises(DomainError) as exc:
        pe.record_result(conn, "ORD-1", form, "op")
    assert exc.value.status == 409


def test_last_pair_is_opened_once_under_parallel_requisitions(conn):
    seed_fixtures(conn, pairs=1)
    form = {"code": "ORD-C", "room": "RED-HALL", "lamp_serial": "R-NEW",
            "paper_batch": "RC-J08", "paper_pairs": 1,
            "minutes": [4, 6, 8, 10, 12]}
    pe.create_order(conn, EnduranceOrderInput(**form), "op")
    pe.predict(conn, "ORD-C", reading())
    conn.commit()

    outcomes, errors = [], []
    barrier = threading.Barrier(2)

    def worker(shift):
        connection = open_connection()
        try:
            with connection.transaction():
                barrier.wait()
                row = pe.claim(connection, "ORD-C",
                               EnduranceClaimInput(shift=shift), "op")
                outcomes.append((shift, row["pair_serial"], float(row["minutes"])))
        except DomainError as exc:
            errors.append((shift, exc.status, exc.detail))
        finally:
            connection.close()

    threads = [threading.Thread(target=worker, args=("day",)),
               threading.Thread(target=worker, args=("night",))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(outcomes) == 1 and len(errors) == 1
    assert outcomes[0][1] == 1 and errors[0][1] == 409

    with open_connection() as check:
        rows = check.execute(
            "SELECT pair_serial, status FROM endurance_pair_claims WHERE \"order\"='ORD-C' "
            "ORDER BY pair_serial").fetchall()
        assert rows == [{"pair_serial": 1, "status": "open"}]
        view = pe.summary(check, "ORD-C")
        assert view["open_pairs"] == 0


def test_two_pairs_claimed_concurrently_land_on_different_gears(conn):
    seed_fixtures(conn, pairs=2)
    form = {"code": "ORD-D", "room": "RED-HALL", "lamp_serial": "R-NEW",
            "paper_batch": "RC-J08", "paper_pairs": 2,
            "minutes": [4, 6, 8, 10, 12]}
    pe.create_order(conn, EnduranceOrderInput(**form), "op")
    pe.predict(conn, "ORD-D", reading())
    conn.commit()

    outcomes, errors = [], []
    barrier = threading.Barrier(2)

    def worker(shift):
        connection = open_connection()
        try:
            with connection.transaction():
                barrier.wait()
                row = pe.claim(connection, "ORD-D",
                               EnduranceClaimInput(shift=shift), "op")
                outcomes.append((shift, float(row["minutes"]), row["pair_serial"]))
        except DomainError as exc:
            errors.append(exc.detail)
        finally:
            connection.close()

    threads = [threading.Thread(target=worker, args=("day",)),
               threading.Thread(target=worker, args=("night",))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert not errors and len(outcomes) == 2
    assert {row[1] for row in outcomes} == {10.0, 12.0}
    assert {row[2] for row in outcomes} == {1, 2}


def test_exhausting_paper_marks_order_and_reports_longest_remaining_pass(conn):
    seed_fixtures(conn, pairs=2)
    pe.create_order(conn, order_form({"paper_pairs": 2, "minutes": [4, 6]}), "op")
    pe.predict(conn, "ORD-1", reading())
    first = pe.claim(conn, "ORD-1", EnduranceClaimInput(shift="day"), "op")
    pe.record_result(conn, "ORD-1", EnduranceResultInput(
        pair_id=first["id"], control_ref="C-6", exposed_ref="E-6",
        control_density=0.1, exposed_density=0.12), "op")
    second = pe.claim(conn, "ORD-1", EnduranceClaimInput(shift="night"), "op")
    pe.record_result(conn, "ORD-1", EnduranceResultInput(
        pair_id=second["id"], control_ref="C-4", exposed_ref="E-4",
        control_density=0.1, exposed_density=0.11), "op")

    view = pe.summary(conn, "ORD-1")
    assert view["order"]["status"] == "exhausted"
    assert view["open_pairs"] == 0
    assert view["qualified_minutes"] == 6.0

    with pytest.raises(DomainError) as exc:
        pe.claim(conn, "ORD-1", EnduranceClaimInput(shift="day"), "op")
    assert exc.value.status == 409


def test_reversed_control_coupons_are_rejected(conn):
    seed_fixtures(conn)
    pe.create_order(conn, order_form(), "op")
    pe.predict(conn, "ORD-1", reading())
    claim = pe.claim(conn, "ORD-1", EnduranceClaimInput(shift="day"), "op")
    with pytest.raises(DomainError) as exc:
        pe.record_result(conn, "ORD-1", EnduranceResultInput(
            pair_id=claim["id"], control_ref="C-R", exposed_ref="E-R",
            control_density=0.20, exposed_density=0.10), "op")
    assert exc.value.status == 409
    # The rejected report must not consume the claim's reporting slot.
    open_claim = conn.execute(
        "SELECT status FROM endurance_pair_claims WHERE id=%s", (claim["id"],),
    ).fetchone()
    assert open_claim["status"] == "open"


def test_order_is_exhausted_as_soon_as_the_last_pair_is_claimed(conn):
    seed_fixtures(conn, pairs=2)
    pe.create_order(conn, order_form({"paper_pairs": 2, "minutes": [4, 6]}), "op")
    pe.predict(conn, "ORD-1", reading())
    first = pe.claim(conn, "ORD-1", EnduranceClaimInput(shift="day"), "op")
    pe.record_result(conn, "ORD-1", EnduranceResultInput(
        pair_id=first["id"], control_ref="C-6", exposed_ref="E-6",
        control_density=0.1, exposed_density=0.12), "op")
    last = pe.claim(conn, "ORD-1", EnduranceClaimInput(shift="night"), "op")
    assert conn.execute(
        "SELECT status FROM paper_endurance_orders WHERE code='ORD-1'").fetchone()["status"] == "exhausted"
    with pytest.raises(DomainError):
        pe.claim(conn, "ORD-1", EnduranceClaimInput(shift="day"), "op")
    pe.record_result(conn, "ORD-1", EnduranceResultInput(
        pair_id=last["id"], control_ref="C-4", exposed_ref="E-4",
        control_density=0.1, exposed_density=0.11), "op")


def test_same_minutes_gear_cannot_be_shot_twice(conn):
    seed_fixtures(conn, pairs=3)
    pe.create_order(conn, order_form({"paper_pairs": 3, "minutes": [4, 6]}), "op")
    pe.predict(conn, "ORD-1", reading())
    claim = pe.claim(conn, "ORD-1", EnduranceClaimInput(shift="day"), "op")
    pe.record_result(conn, "ORD-1", EnduranceResultInput(
        pair_id=claim["id"], control_ref="C-6", exposed_ref="E-6",
        control_density=0.1, exposed_density=0.12), "op")
    # Hand-craft a second claim on the same gear; the unique order/minutes rule must reject it.
    conn.execute(
        "INSERT INTO endurance_pair_claims(\"order\",pair_serial,minutes,shift,claimed_by) "
        "VALUES('ORD-1',2,6,'night','op')")
    duplicate = conn.execute(
        "SELECT id FROM endurance_pair_claims WHERE \"order\"='ORD-1' AND pair_serial=2"
    ).fetchone()
    with pytest.raises(UniqueViolation):
        pe.record_result(conn, "ORD-1", EnduranceResultInput(
            pair_id=duplicate["id"], control_ref="C-6B", exposed_ref="E-6B",
            control_density=0.1, exposed_density=0.13), "op")
