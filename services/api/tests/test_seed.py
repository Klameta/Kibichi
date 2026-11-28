import unittest
from contextlib import contextmanager

from kibichi_api.seed import SEED_KEY, SYNTHETIC_RECORDS, seed_database


class FakeResult:
    def __init__(self, value):
        self.value = value

    def scalar_one_or_none(self):
        return self.value


class FakeConnection:
    def __init__(self, engine):
        self.engine = engine

    def execute(self, statement, parameters):
        sql = str(statement)
        if sql.startswith("SELECT 1 FROM seed_runs"):
            return FakeResult(SEED_KEY if SEED_KEY in self.engine.seed_runs else None)
        if sql.startswith("INSERT INTO seed_records"):
            self.engine.records.append(parameters)
        elif sql.startswith("INSERT INTO seed_runs"):
            self.engine.seed_runs.add(parameters["seed_key"])
        return FakeResult(None)


class FakeEngine:
    def __init__(self):
        self.seed_runs = set()
        self.records = []

    @contextmanager
    def begin(self):
        yield FakeConnection(self)


class SeedSmokeTest(unittest.TestCase):
    def test_seed_is_committed_once_per_database(self):
        engine = FakeEngine()

        self.assertTrue(seed_database(engine))
        self.assertFalse(seed_database(engine))
        self.assertEqual(len(engine.records), len(SYNTHETIC_RECORDS))
        self.assertEqual(engine.seed_runs, {SEED_KEY})


if __name__ == "__main__":
    unittest.main()
