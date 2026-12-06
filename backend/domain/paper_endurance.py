"""Same-batch, same-lamp paper endurance orders: claiming pairs and recording fog.

Concurrency
-----------
Every write takes ``FOR UPDATE`` on the order row first. Two shifts submitting
a requisition in parallel therefore serialise on the same order. A claim row is
the only way to consume a paper pair, and ``pair_serial`` is unique per order,
so the final pair can be opened at most once. Results must reference the
currently open claim, which stops a pair being shot twice.
"""
from decimal import Decimal

from core.errors import DomainError
from domain import endurance_plan
from domain.installation import room
from domain.photometric_evidence import references
from domain.principal_response import assess

FOG_LIMIT = endurance_plan.FOG_LIMIT


def _locked_order(conn, code):
    order = conn.execute(
        "SELECT * FROM paper_endurance_orders WHERE code=%s FOR UPDATE", (code,),
    ).fetchone()
    if order is None:
        raise DomainError(404, "Paper endurance order not found")
    return order


def _checks(conn, code):
    return conn.execute(
        "SELECT * FROM endurance_gear_checks WHERE \"order\"=%s ORDER BY id", (code,),
    ).fetchall()


def _claims(conn, code):
    return conn.execute(
        "SELECT * FROM endurance_pair_claims WHERE \"order\"=%s ORDER BY pair_serial", (code,),
    ).fetchall()


def _open_pairs(order, claims) -> int:
    # Every requisition consumes a pair from the moment it is opened, whether
    # or not the exposed coupon has come back yet.
    return order["paper_pairs"] - len(claims)


def _latest_forecast(conn, code, gear_count):
    rows = conn.execute(
        "SELECT * FROM endurance_fog_predictions WHERE \"order\"=%s ORDER BY id DESC LIMIT %s",
        (code, gear_count),
    ).fetchall()
    return [row["minutes"] for row in rows if row["passes"]] or None


def create_order(conn, form, actor):
    station = room(conn, form.room, lock=True)
    if station["installed_serial"] != form.lamp_serial:
        raise DomainError(409, "The lamp serial must be the filter currently lighting this room")
    paper = conn.execute(
        "SELECT paper_class FROM paper_batches WHERE batch=%s", (form.paper_batch,),
    ).fetchone()
    if paper is None:
        raise DomainError(409, "Unknown paper batch")
    gears = sorted({Decimal(str(minute)) for minute in form.minutes})
    return conn.execute(
        """
        INSERT INTO paper_endurance_orders
            (code, room, lamp_serial, paper_batch, paper_pairs, minutes_gears, opened_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING *
        """,
        (form.code, form.room, form.lamp_serial, form.paper_batch,
         form.paper_pairs, gears, actor),
    ).fetchone()


def predict(conn, code, reading):
    order = _locked_order(conn, code)
    paper_class = conn.execute(
        "SELECT paper_class FROM paper_batches WHERE batch=%s", (order["paper_batch"],),
    ).fetchone()["paper_class"]
    history = references(conn, paper_class)
    stored = []
    base = {key: Decimal(str(value)) for key, value in reading.items()}
    for minutes in order["minutes_gears"]:
        point = {**base, "minutes": minutes}
        finding = assess(history, point)
        passes = finding["predicted_fog"] + finding["training_rmse"] <= float(FOG_LIMIT)
        stored.append(conn.execute(
            """
            INSERT INTO endurance_fog_predictions
                ("order", blue, green, red, minutes, predicted_fog, training_rmse,
                 passes, sample_count, training_sha256)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *
            """,
            (code, reading["blue"], reading["green"], reading["red"], minutes,
             finding["predicted_fog"], finding["training_rmse"], passes,
             finding["sample_count"], finding["training_sha256"]),
        ).fetchone())
    return stored


def claim(conn, code, form, actor):
    order = _locked_order(conn, code)
    if order["status"] == "exhausted":
        raise DomainError(409, "Paper pairs for this order are exhausted")
    claims = _claims(conn, code)
    checks = _checks(conn, code)
    open_pairs = _open_pairs(order, claims)
    blocked = [row["minutes"] for row in claims if row["status"] == "open"]
    forecast = _latest_forecast(conn, code, len(order["minutes_gears"]))
    minutes = endurance_plan.choose_gear(
        order["minutes_gears"], checks, open_pairs,
        predicted_pass=forecast, blocked_minutes=blocked,
    )
    if minutes is None:
        raise DomainError(409, "No gear can be trialled with the remaining paper pairs")

    pair_serial = max((row["pair_serial"] for row in claims), default=0) + 1
    prediction = conn.execute(
        "SELECT id FROM endurance_fog_predictions WHERE \"order\"=%s AND minutes=%s "
        "ORDER BY id DESC LIMIT 1", (code, minutes),
    ).fetchone()
    row = conn.execute(
        """
        INSERT INTO endurance_pair_claims
            ("order", pair_serial, minutes, shift, prediction, claimed_by)
        VALUES (%s,%s,%s,%s,%s,%s) RETURNING *
        """,
        (code, pair_serial, minutes, form.shift,
         prediction and prediction["id"], actor),
    ).fetchone()
    if open_pairs == 1:  # this requisition spent the final pair: fire it only once
        conn.execute(
            "UPDATE paper_endurance_orders SET status='exhausted' WHERE code=%s", (code,),
        )
    return row


def record_result(conn, code, form, actor):
    order = _locked_order(conn, code)
    claim = conn.execute(
        "SELECT * FROM endurance_pair_claims WHERE id=%s AND \"order\"=%s FOR UPDATE",
        (form.pair_id, code),
    ).fetchone()
    if claim is None:
        raise DomainError(404, "Open paper pair claim not found on this order")
    if claim["status"] != "open":
        raise DomainError(409, "This paper pair has already been shot and reported")
    if conn.execute(
        "SELECT 1 FROM endurance_gear_checks WHERE claim=%s", (form.pair_id,),
    ).fetchone():
        raise DomainError(409, "This paper pair has already been shot and reported")
    if form.control_ref == form.exposed_ref:
        raise DomainError(409, "Control and exposed coupon IDs must identify two different pieces")

    checks = _checks(conn, code)
    minutes = claim["minutes"]
    observed = form.exposed_density - form.control_density
    if observed < Decimal("-0.010"):
        raise DomainError(409, "Reversed control and exposed coupons cannot be recognised")
    result = "pass" if observed <= FOG_LIMIT else "fog"

    row = conn.execute(
        """
        INSERT INTO endurance_gear_checks
            ("order", claim, minutes, prediction, shift, pair_serial, control_ref, exposed_ref,
             control_density, exposed_density, observed_fog, result, inspected_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *
        """,
        (code, claim["id"], minutes, claim["prediction"], claim["shift"], claim["pair_serial"],
         form.control_ref, form.exposed_ref, form.control_density, form.exposed_density,
         observed, result, actor),
    ).fetchone()
    conn.execute(
        "UPDATE endurance_pair_claims SET status='returned', returned_at=now() WHERE id=%s",
        (claim["id"],),
    )

    retracted = []
    if result == "fog":
        for gone in endurance_plan.retract_from(checks, minutes):
            conn.execute(
                "UPDATE endurance_gear_checks SET accepted=false, retracted_by=%s "
                "WHERE \"order\"=%s AND minutes=%s AND accepted=true",
                (row["id"], code, gone),
            )
            retracted.append(gone)

    remaining = _open_pairs(order, _claims(conn, code))
    if remaining == 0:
        conn.execute(
            "UPDATE paper_endurance_orders SET status='exhausted' WHERE code=%s", (code,),
        )
    return {**row, "retracted_minutes": retracted, "open_pairs": remaining}


def summary(conn, code):
    order = conn.execute(
        "SELECT * FROM paper_endurance_orders WHERE code=%s", (code,),
    ).fetchone()
    if order is None:
        raise DomainError(404, "Paper endurance order not found")
    claims = _claims(conn, code)
    checks = _checks(conn, code)
    used_pairs = len(claims)  # an open requisition has already consumed its pair
    maximum = endurance_plan.recognised_maximum(checks)
    return {
        "order": order,
        "claims": claims,
        "checks": checks,
        "used_pairs": used_pairs,
        "open_pairs": order["paper_pairs"] - used_pairs,
        "qualified_minutes": float(maximum) if maximum is not None else None,
        "verdict": "undetermined" if maximum is None else "qualified",
    }
