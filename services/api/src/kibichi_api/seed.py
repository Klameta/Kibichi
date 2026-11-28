import json
import os

from sqlalchemy import create_engine, text

SEED_KEY = "initial-synthetic-scaffold-v1"
SYNTHETIC_RECORDS = (
    {
        "external_id": "synthetic-demo-001",
        "payload": {"label": "Synthetic demo record", "value": 1},
    },
    {
        "external_id": "synthetic-demo-002",
        "payload": {"label": "Synthetic demo record", "value": 2},
    },
    {
        "external_id": "synthetic-demo-003",
        "payload": {"label": "Synthetic demo record", "value": 3},
    },
)


def seed_database(engine):
    with engine.begin() as connection:
        already_seeded = connection.execute(
            text("SELECT 1 FROM seed_runs WHERE seed_key = :seed_key"),
            {"seed_key": SEED_KEY},
        ).scalar_one_or_none()

        if already_seeded is not None:
            return False

        for record in SYNTHETIC_RECORDS:
            connection.execute(
                text(
                    "INSERT INTO seed_records (external_id, payload) "
                    "VALUES (:external_id, CAST(:payload AS jsonb))"
                ),
                {
                    "external_id": record["external_id"],
                    "payload": json.dumps(record["payload"]),
                },
            )

        connection.execute(
            text("INSERT INTO seed_runs (seed_key) VALUES (:seed_key)"),
            {"seed_key": SEED_KEY},
        )
    return True


def main():
    database_url = os.environ["DATABASE_URL"]
    engine = create_engine(database_url)
    try:
        seeded = seed_database(engine)
    finally:
        engine.dispose()
    if seeded:
        print(f"Inserted {len(SYNTHETIC_RECORDS)} synthetic scaffold records.")
    else:
        print("Synthetic scaffold data already exists; skipping seed.")


if __name__ == "__main__":
    main()
