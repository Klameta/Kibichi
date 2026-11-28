from datetime import datetime, timedelta, timezone

import fakeredis
import h3
import sqlalchemy as sa

from kibichi_api.models import (
    accounts,
    decisions,
    devices,
    metadata,
    place_profiles,
)
from kibichi_api.scoring import GroupResult, combine
from kibichi_api.scoring.extractors.behaviour import extract_behaviour
from kibichi_api.scoring.extractors.place import extract_place

OBSERVED_AT = datetime(2026, 6, 1, 12, tzinfo=timezone.utc)


def _database():
    engine = sa.create_engine("sqlite://")
    metadata.create_all(engine)
    return engine


def test_registration_prior_orders_verified_phone_email_anonymous():
    results = [
        extract_behaviour(
            registration_level=level,
            observed_at=OBSERVED_AT,
        )
        for level in ("verified", "phone", "email", "anonymous")
    ]

    assert results[0].phi > results[1].phi > results[2].phi > results[3].phi
    assert results[-1].reasons[0].code == "behaviour.registration.anonymous"


def test_text_only_reporter_gets_the_anonymous_prior():
    result = extract_behaviour(
        {"report": {"text": "Fire in an apartment building"}},
        observed_at=OBSERVED_AT,
    )

    assert result.available is True
    assert result.phi < 0
    assert result.reasons[0].code == "behaviour.registration.anonymous"


def test_report_payload_cannot_claim_a_trusted_account_or_attestation():
    result = extract_behaviour(
        {
            "account_id": "verified-reporter",
            "device_id": "trusted-device",
            "registration_level": "verified",
            "device_attestation": "passed",
            "ip_address": "192.0.2.99",
            "text": "Fire in an apartment building",
        },
        observed_at=OBSERVED_AT,
    )

    assert result.reasons[0].code == "behaviour.registration.anonymous"
    assert len(result.reasons) == 1


def test_device_attestation_pass_and_failure_are_evidence():
    passed = extract_behaviour(
        registration_level="email",
        device_attestation="passed",
        observed_at=OBSERVED_AT,
    )
    failed = extract_behaviour(
        registration_level="email",
        device_attestation="failed",
        observed_at=OBSERVED_AT,
    )

    assert passed.phi > failed.phi
    assert "behaviour.device_attestation.passed" in {
        reason.code for reason in passed.reasons
    }
    assert "behaviour.device_attestation.failed" in {
        reason.code for reason in failed.reasons
    }


def test_account_and_attestation_are_loaded_through_device_record():
    engine = _database()
    with engine.begin() as connection:
        connection.execute(
            sa.insert(accounts).values(
                account_id="reporter",
                registration_level="phone",
            )
        )
        connection.execute(
            sa.insert(devices).values(
                device_id="device",
                public_key=b"x" * 32,
                account_id="reporter",
                attestation_status="passed",
            )
        )
        result = extract_behaviour(
            device_id="device",
            connection=connection,
            observed_at=OBSERVED_AT,
        )

    codes = {reason.code for reason in result.reasons}
    assert "behaviour.registration.phone" in codes
    assert "behaviour.device_attestation.passed" in codes
    engine.dispose()


def test_account_age_penalizes_new_accounts_but_rewards_established_accounts():
    new_account = extract_behaviour(
        registration_level="email",
        account_created_at=OBSERVED_AT - timedelta(hours=2),
        observed_at=OBSERVED_AT,
    )
    established_account = extract_behaviour(
        registration_level="email",
        account_created_at=OBSERVED_AT - timedelta(days=90),
        observed_at=OBSERVED_AT,
    )

    assert established_account.phi > new_account.phi
    assert "behaviour.account_age.under_1_day" in {
        reason.code for reason in new_account.reasons
    }
    assert "behaviour.account_age.established" in {
        reason.code for reason in established_account.reasons
    }


def test_past_decisions_adjust_the_prior():
    engine = _database()
    with engine.begin() as connection:
        connection.execute(
            sa.insert(accounts).values(account_id="reporter", registration_level="email")
        )
        connection.execute(
            sa.insert(decisions),
            [
                {
                    "decision_id": "good-1",
                    "account_id": "reporter",
                    "outcome": "confirmed_genuine",
                },
                {
                    "decision_id": "good-2",
                    "account_id": "reporter",
                    "outcome": "genuine",
                },
            ],
        )
        positive = extract_behaviour(
            account_id="reporter",
            connection=connection,
            observed_at=OBSERVED_AT,
        )
        connection.execute(
            sa.insert(decisions).values(
                decision_id="bad-1",
                account_id="reporter",
                outcome="false_alarm",
            )
        )
        negative = extract_behaviour(
            account_id="reporter",
            connection=connection,
            observed_at=OBSERVED_AT,
        )

    assert positive.phi > negative.phi
    assert "behaviour.report_outcomes" in {reason.code for reason in positive.reasons}
    engine.dispose()


def test_sliding_burst_windows_track_account_device_and_ip():
    redis_client = fakeredis.FakeRedis(decode_responses=True)
    for _ in range(21):
        result = extract_behaviour(
            account_id="reporter",
            device_id="device",
            ip_address="192.0.2.1",
            redis_client=redis_client,
            observed_at=OBSERVED_AT,
        )

    codes = {reason.code for reason in result.reasons}
    assert "behaviour.burst.account" in codes
    assert "behaviour.burst.device" in codes
    assert "behaviour.burst.ip" in codes

    after_window = extract_behaviour(
        account_id="reporter",
        device_id="device",
        ip_address="192.0.2.1",
        redis_client=redis_client,
        observed_at=OBSERVED_AT + timedelta(seconds=301),
    )
    assert not any(reason.code.startswith("behaviour.burst.") for reason in after_window.reasons)


class _FakeResult:
    def scalar_one_or_none(self):
        return 0.97


class _FakeNestedTransaction:
    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


class _FakePostgresConnection:
    class _Dialect:
        name = "postgresql"

    dialect = _Dialect()

    def __init__(self):
        self.statements = []

    def begin_nested(self):
        return _FakeNestedTransaction()

    def execute(self, statement, parameters):
        self.statements.append((str(statement), parameters))
        return _FakeResult()


def test_near_duplicate_text_uses_pgvector_cosine_similarity():
    connection = _FakePostgresConnection()
    vector = [1.0] + [0.0] * 383

    result = extract_behaviour(
        {"text": "There is a fire in the apartment"},
        signal_id="new-signal",
        connection=connection,
        observed_at=OBSERVED_AT,
        embedding_fn=lambda _: vector,
    )

    sql = "\n".join(statement for statement, _ in connection.statements)
    codes = {reason.code for reason in result.reasons}
    assert "<=>" in sql
    assert "vector" in sql
    assert "behaviour.near_duplicate_text" in codes


def test_new_anonymous_fire_can_be_credible_with_matching_location_and_place():
    position = {"latitude": 42.6977, "longitude": 23.3219}
    engine = sa.create_engine("sqlite://")
    place_profiles.create(engine)
    cell = h3.latlng_to_cell(position["latitude"], position["longitude"], 9)
    with engine.begin() as connection:
        connection.execute(
            sa.insert(place_profiles).values(
                h3_index=cell,
                building_types={"apartments": 8},
                land_use={"residential": 1},
                population_density=2400,
                population_samples=1,
                osm_feature_count=9,
                osm_covered=True,
            )
        )
    with engine.connect() as connection:
        place = extract_place(
            position,
            "apartment_fire",
            OBSERVED_AT,
            connection=connection,
        )

    behaviour = extract_behaviour(
        {
            "account_id": None,
            "text": "There is a fire in the apartment building",
        },
        account_created_at=OBSERVED_AT,
        observed_at=OBSERVED_AT,
    )
    score = combine(
        {
            "behaviour": behaviour,
            "location_consistency": GroupResult(
                phi=1.0,
                confidence=1.0,
                available=True,
                reasons=[],
            ),
            "place": place,
        }
    )

    assert behaviour.phi < 0
    assert place.available is True
    assert place.phi > 0
    assert score.label == "credible"
    assert score.value >= 70
    engine.dispose()
