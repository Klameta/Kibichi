from pathlib import Path

import sqlalchemy as sa
from sqlalchemy.engine import URL

from .schema import INSERT_ORDER, metadata

DELETE_ORDER = (
    "synth_ground_truth",
    "synth_app_reports",
    "synth_calls",
    "synth_devices",
    "synth_accounts",
    "synth_cell_sites",
    "synth_generation_runs",
)


def default_sqlite_url(database_path):
    return URL.create("sqlite", database=str(Path(database_path).resolve()))


def insert_dataset(database_url, dataset):
    engine = sa.create_engine(database_url)
    try:
        metadata.create_all(engine)
        with engine.begin() as connection:
            for table_name in DELETE_ORDER:
                table = metadata.tables[table_name]
                connection.execute(sa.delete(table))
            for table in INSERT_ORDER:
                rows = dataset.get(table.name.removeprefix("synth_"), [])
                if rows:
                    columns = table.c.keys()
                    filtered_rows = [
                        {column: row[column] for column in columns}
                        for row in rows
                    ]
                    connection.execute(table.insert(), filtered_rows)
    finally:
        engine.dispose()
