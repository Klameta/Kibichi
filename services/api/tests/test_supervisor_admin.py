from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
import sqlalchemy as sa
from sqlalchemy.engine import URL

from kibichi_api.main import app
from kibichi_api.models import audit_log, config_versions, metadata, signals
from kibichi_api.realtime import issue_access_token
from kibichi_api.reports import get_engine
from kibichi_api.scoring.combiner import GroupResult, _load_scoring_config, combine

TOKEN_SECRET = "test-console-secret-longer-than-thirty-two-bytes"


def _token(role="operator", subject="operator-1"):
    return issue_access_token(subject, role, secret=TOKEN_SECRET)


def _config_payload():
    return {
        "bias": 0.1,
        "weights": {
            "device_integrity": 1.2,
            "behaviour": 0.6,
            "cross_source_corroboration": 1.0,
            "place": 0.8,
            "location_consistency": 0.9,
            "report_quality": 0.8,
            "voice_consistency": 0.7,
        },
        "thresholds": {"credible": 72, "needs_verification": 41},
        "retention_periods": {
            "signals_days": 180,
            "transcripts_days": 60,
            "audit_log_days": 2555,
        },
    }


def test_supervisor_overview_correlates_signals_and_rejects_operator(tmp_path, monkeypatch):
    database_path = tmp_path / "supervisor.sqlite3"
    engine = sa.create_engine(URL.create("sqlite", database=str(database_path)))
    metadata.create_all(engine)
    monkeypatch.setenv("CONSOLE_TOKEN_SECRET", TOKEN_SECRET)
    app.dependency_overrides[get_engine] = lambda: engine
    now = datetime.now(timezone.utc)
    script = "Smoke is coming from the east entrance of the apartment building."
    with engine.begin() as connection:
        for index, flags in enumerate((["bad_signature"], [], [])):
            connection.execute(
                sa.insert(signals).values(
                    signal_id=f"signal-{index}",
                    device_id=f"device-{index}",
                    nonce=f"nonce-{index}",
                    observed_at=now - timedelta(minutes=index * 3),
                    received_at=now - timedelta(minutes=index * 3),
                    payload={
                        "category": "fire",
                        "position": {"latitude": 42.6977 + index * 0.001, "longitude": 23.3219},
                        "description": script if index < 2 else script.replace("east", "eastern"),
                    },
                    flags=flags,
                    scoring_evidence=[],
                )
            )

    try:
        with TestClient(app) as client:
            denied = client.get(
                "/v1/supervisor/overview",
                headers={"Authorization": f"Bearer {_token()}"},
            )
            response = client.get(
                "/v1/supervisor/overview",
                headers={"Authorization": f"Bearer {_token('supervisor', 'supervisor-1')}"},
            )
        assert denied.status_code == 403
        assert response.status_code == 200
        overview = response.json()
        assert len(overview["clusters"]) == 1
        assert overview["clusters"][0]["count"] == 3
        assert overview["clusters"][0]["low_trust_count"] == 1
        assert len(overview["same_script_candidates"]) == 1
        assert set(overview["same_script_candidates"][0]["signal_ids"]) == {
            "signal-0",
            "signal-1",
            "signal-2",
        }
        assert sum(bucket["low_trust"] for bucket in overview["hourly_low_trust"]) == 1
        assert sum(bucket["total"] for bucket in overview["hourly_low_trust"]) == 3
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_admin_config_requires_distinct_admin_approval_and_activates_version(
    tmp_path, monkeypatch
):
    database_path = tmp_path / "admin-config.sqlite3"
    database_url = str(URL.create("sqlite", database=str(database_path)))
    engine = sa.create_engine(database_url)
    metadata.create_all(engine)
    monkeypatch.setenv("CONSOLE_TOKEN_SECRET", TOKEN_SECRET)
    monkeypatch.setenv("DATABASE_URL", database_url)
    app.dependency_overrides[get_engine] = lambda: engine

    try:
        with TestClient(app) as client:
            operator_headers = {"Authorization": f"Bearer {_token()}"}
            first_admin = {
                "Authorization": f"Bearer {_token('admin', 'admin-one')}",
            }
            second_admin = {
                "Authorization": f"Bearer {_token('admin', 'admin-two')}",
            }
            denied = client.get("/v1/admin/config", headers=operator_headers)
            initial = client.get("/v1/admin/config", headers=first_admin)
            staged = client.put(
                "/v1/admin/config",
                headers=first_admin,
                json=_config_payload(),
            )

            assert denied.status_code == 403
            assert initial.status_code == 200
            assert staged.status_code == 202
            candidate = staged.json()
            version = candidate["version"]
            assert candidate["status"] == "pending_approval"
            assert candidate["previous_version"] == initial.json()["active"]["version"]
            duplicate = client.put(
                "/v1/admin/config",
                headers=first_admin,
                json=_config_payload(),
            )

            self_approval = client.post(
                f"/v1/admin/config/{version}/approve",
                headers=first_admin,
            )
            pending_review = client.get("/v1/admin/config", headers=second_admin)
            reviewed_candidate = pending_review.json()["pending"][0]
            approved = client.post(
                f"/v1/admin/config/{version}/approve",
                headers=second_admin,
            )
            history = client.get("/v1/admin/config", headers=second_admin).json()["history"]

        assert self_approval.status_code == 403
        assert duplicate.status_code == 409
        assert reviewed_candidate["configuration"]["weights"]["place"] == 0.8
        assert reviewed_candidate["evaluation_metrics"] is None
        assert approved.status_code == 200
        assert approved.json()["approved_by"] == "admin-two"
        assert any(
            row["version"] == version and row["status"] == "active"
            for row in history
        ), history
        assert any(row["action"] == "config.submitted" for row in _audit_actions(engine))
        assert any(row["action"] == "config.activated" for row in _audit_actions(engine))

        active_configuration, _ = _load_scoring_config()
        assert active_configuration["version"] == version
        assert active_configuration["weights"]["place"] == 0.8
        assert active_configuration["thresholds"]["credible"] == 72
        recalculated = combine({
            "place": GroupResult(phi=1, confidence=1, available=True),
        })
        assert recalculated.label == "needs_verification"

        with engine.connect() as connection:
            stored = connection.execute(
                sa.select(config_versions).where(config_versions.c.version == version)
            ).mappings().one()
        assert stored["status"] == "active"
        assert stored["submitted_by"] == "admin-one"
        assert stored["approved_by"] == "admin-two"
        assert stored["approved_at"] is not None
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_supervisor_rate_counts_all_signals_beyond_correlation_sample(
    tmp_path, monkeypatch
):
    database_path = tmp_path / "supervisor-sample.sqlite3"
    engine = sa.create_engine(URL.create("sqlite", database=str(database_path)))
    metadata.create_all(engine)
    monkeypatch.setenv("CONSOLE_TOKEN_SECRET", TOKEN_SECRET)
    app.dependency_overrides[get_engine] = lambda: engine
    now = datetime.now(timezone.utc)
    with engine.begin() as connection:
        connection.execute(
            sa.insert(signals),
            [
                {
                    "signal_id": f"sample-{index}",
                    "device_id": f"device-{index}",
                    "nonce": f"nonce-{index}",
                    "observed_at": now,
                    "received_at": now,
                    "payload": {"category": "fire"},
                    "flags": ["bad_signature"] if index % 10 == 0 else [],
                    "scoring_evidence": [],
                }
                for index in range(501)
            ],
        )

    try:
        with TestClient(app) as client:
            response = client.get(
                "/v1/supervisor/overview",
                headers={
                    "Authorization": f"Bearer {_token('supervisor', 'supervisor-1')}",
                },
            )
        overview = response.json()
        assert response.status_code == 200
        assert overview["correlation_sample_count"] == 500
        assert overview["correlation_sampled"] is True
        assert sum(bucket["total"] for bucket in overview["hourly_low_trust"]) == 501
        assert sum(bucket["low_trust"] for bucket in overview["hourly_low_trust"]) == 51
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def _audit_actions(engine):
    with engine.connect() as connection:
        return connection.execute(
            sa.select(audit_log.c.action, audit_log.c.payload)
        ).mappings().all()
