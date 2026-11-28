import math

from hypothesis import given, settings, strategies as st
import pytest
import sqlalchemy as sa
from sqlalchemy.engine import URL

from kibichi_api.models import config_versions
from kibichi_api.scoring import GroupResult, Reason, Score, combine, life_threat_override
from kibichi_api.scoring import combiner


@pytest.fixture(autouse=True)
def scoring_without_database(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)


@given(
    phi=st.floats(min_value=-1, max_value=1, allow_nan=False, allow_infinity=False),
    confidence=st.floats(min_value=0, max_value=1, allow_nan=False, allow_infinity=False),
)
@settings(max_examples=100)
def test_score_is_always_bounded(phi, confidence):
    result = combine(
        {
            "device_integrity": GroupResult(
                phi=phi,
                confidence=confidence,
                available=True,
                reasons=[Reason(code="device", message="device evidence")],
            )
        }
    )

    assert 0 <= result.value <= 100
    assert isinstance(result, Score)


@given(
    phi=st.floats(min_value=-1, max_value=1, allow_nan=False, allow_infinity=False),
    confidence=st.floats(min_value=0, max_value=1, allow_nan=False, allow_infinity=False),
)
def test_combination_is_deterministic(phi, confidence):
    groups = {
        "device_integrity": GroupResult(
            phi=phi,
            confidence=confidence,
            available=True,
            reasons=[Reason(code="device", message="device evidence")],
        )
    }

    assert combine(groups) == combine(groups)


@given(
    starting_phi=st.floats(min_value=-1, max_value=1, allow_nan=False, allow_infinity=False),
    starting_confidence=st.floats(
        min_value=0, max_value=1, allow_nan=False, allow_infinity=False
    ),
    corroborating_phi=st.floats(min_value=0, max_value=1, allow_nan=False, allow_infinity=False),
    corroborating_confidence=st.floats(
        min_value=0, max_value=1, allow_nan=False, allow_infinity=False
    ),
)
@settings(max_examples=100)
def test_adding_corroborating_evidence_never_lowers_score(
    starting_phi,
    starting_confidence,
    corroborating_phi,
    corroborating_confidence,
):
    existing = {
        "device_integrity": GroupResult(
            phi=starting_phi,
            confidence=starting_confidence,
            available=True,
        )
    }
    with_corroboration = {
        **existing,
        "location_consistency": GroupResult(
            phi=corroborating_phi,
            confidence=corroborating_confidence,
            available=True,
        ),
    }

    assert combine(with_corroboration).value >= combine(existing).value


@given(
    first_phi=st.floats(min_value=-1, max_value=1, allow_nan=False, allow_infinity=False),
    first_confidence=st.floats(
        min_value=0, max_value=1, allow_nan=False, allow_infinity=False
    ),
    second_phi=st.floats(min_value=-1, max_value=1, allow_nan=False, allow_infinity=False),
    second_confidence=st.floats(
        min_value=0, max_value=1, allow_nan=False, allow_infinity=False
    ),
)
@settings(max_examples=100)
def test_reason_logit_contributions_sum_to_evidence_logit_change(
    first_phi,
    first_confidence,
    second_phi,
    second_confidence,
):
    result = combine(
        {
            "device_integrity": GroupResult(
                phi=first_phi,
                confidence=first_confidence,
                available=True,
                reasons=[
                    Reason(code="key_match", message="device key matches"),
                    Reason(code="device_history", message="device history evidence"),
                ],
            ),
            "location_consistency": GroupResult(
                phi=second_phi,
                confidence=second_confidence,
                available=True,
            ),
        }
    )
    bias = 0.0
    observed_logit = math.log(result.value / (100 - result.value))

    assert sum(reason.logit_contribution for reason in result.reasons) == pytest.approx(
        observed_logit - bias
    )
    assert result.reasons == sorted(
        result.reasons,
        key=lambda reason: (
            -abs(reason.contribution_points),
            reason.group or "",
            reason.code,
            reason.message,
        ),
    )


def test_missing_groups_are_neutral_and_reported():
    result = combine(
        {
            "device_integrity": GroupResult(
                phi=1,
                confidence=1,
                available=False,
            )
        }
    )

    assert result.value == 50
    assert result.label == "insufficient_data"
    assert "device_integrity" in result.missing_groups
    assert "location_consistency" in result.missing_groups


def test_logistic_model_uses_configured_phi_and_label_thresholds():
    assert combine(
        {"device_integrity": GroupResult(phi=1, confidence=0.1, available=True)}
    ).label == "credible"
    assert combine(
        {"device_integrity": GroupResult(phi=0.5, confidence=0, available=True)}
    ).label == "needs_verification"
    assert combine(
        {"device_integrity": GroupResult(phi=-1, confidence=1, available=True)}
    ).label == "likely_false"


def test_fail_open_on_invalid_input_and_configuration_errors(monkeypatch, tmp_path):
    invalid_input = combine(
        {
            "device_integrity": GroupResult(
                phi=2,
                confidence=1,
                available=True,
            )
        }
    )
    assert invalid_input.label == "insufficient_data"

    monkeypatch.setattr(combiner, "SCORING_CONFIG_PATH", tmp_path / "missing.yaml")
    config_error = combine({})
    assert config_error.label == "insufficient_data"
    assert config_error.value == 50

    monkeypatch.setattr(combiner, "SCORING_CONFIG_PATH", combiner.CONFIG_DIRECTORY / "scoring.yaml")

    def fail_persistence(*_):
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(
        combiner,
        "_persist_config_version",
        fail_persistence,
    )
    persistence_error = combine(
        {
            "device_integrity": GroupResult(
                phi=0.5,
                confidence=1,
                available=True,
            )
        }
    )
    assert persistence_error.label == "insufficient_data"


def test_scoring_configuration_is_recorded_in_config_versions(tmp_path, monkeypatch):
    database_path = tmp_path / "config-versions.sqlite3"
    database_url = URL.create("sqlite", database=str(database_path))
    engine = sa.create_engine(database_url)
    config_versions.create(engine)
    engine.dispose()
    monkeypatch.setenv("DATABASE_URL", database_url.render_as_string(hide_password=False))

    result = combine(
        {
            "device_integrity": GroupResult(
                phi=0.5,
                confidence=0.8,
                available=True,
            )
        }
    )

    assert result.config_version == "scoring-v4"
    version_engine = combiner._scoring_engine(
        database_url.render_as_string(hide_password=False)
    )
    try:
        with version_engine.connect() as connection:
            stored = connection.execute(
                sa.select(config_versions).where(
                    config_versions.c.config_name == "scoring"
                )
            ).mappings().one()
        assert stored["version"] == result.config_version
        assert stored["configuration"]["weights"]["device_integrity"] == 1.2
    finally:
        version_engine.dispose()
        combiner._scoring_engine.cache_clear()


def test_life_threat_override_forces_top_priority_independently():
    assert life_threat_override("Caller says, I can't breathe!")
    assert life_threat_override({"transcript": "Обаждащият се не диша."})
    assert not life_threat_override("This is a fictional training sample.")
