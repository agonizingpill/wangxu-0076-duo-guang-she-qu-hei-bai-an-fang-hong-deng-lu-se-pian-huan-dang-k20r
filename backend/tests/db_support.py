"""Shared database fixtures for paper endurance integration tests."""
import os

import psycopg
from psycopg.rows import dict_row

DSN = os.environ.get(
    "ENDURANCE_TEST_DATABASE_URL", "postgresql://wangxu@127.0.0.1:15432/wangxu",
)

DOMAIN_TABLES = [
    "endurance_gear_checks", "endurance_pair_claims", "endurance_fog_predictions",
    "paper_endurance_orders", "filter_releases", "paper_exposures", "photometer_runs",
    "filter_trials", "photometry_reference", "installed_filters", "red_filters",
    "paper_batches", "darkrooms", "audit_events", "jobs", "users",
]


def open_connection():
    return psycopg.connect(DSN, row_factory=dict_row)


def seed_fixtures(connection, pairs=4, gears=(4, 6, 8, 10, 12)):
    connection.execute(
        "INSERT INTO darkrooms(code,location,frame_family) VALUES('RED-HALL','room','rect')"
    )
    connection.execute(
        "INSERT INTO red_filters(serial,frame_family,inventory_ref) "
        "VALUES('R-NEW','rect','STOCK-1')"
    )
    connection.execute(
        "INSERT INTO installed_filters(room,serial) VALUES('RED-HALL','R-NEW')"
    )
    connection.execute(
        "INSERT INTO paper_batches(batch,paper_class) VALUES('RC-J08','vc_rc')"
    )
    connection.execute(
        "INSERT INTO users(username,password,role) VALUES('op','secret','operator')"
    )
    rows = []
    for index in range(28):
        blue = 0.2 + (index % 7) * 0.3
        green = 0.4 + (index % 5) * 0.2
        red = 1.5 + (index % 4)
        minutes = (4, 6, 8, 10)[index % 4]
        fog = round(0.004 * minutes * blue + 0.0001 * index, 5)
        rows.append((f"S{index:02}", "vc_rc", blue, green, red, minutes, fog))
    with connection.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO photometry_reference(sample_ref,paper_class,blue,green,red,"
            "minutes,measured_fog) VALUES(%s,%s,%s,%s,%s,%s,%s)", rows,
        )
    return {"code": "ORD-1", "room": "RED-HALL", "lamp_serial": "R-NEW",
            "paper_batch": "RC-J08", "paper_pairs": pairs, "minutes": list(gears)}
