import json
import logging

from kibichi_observability.instrumentation import PrivacyFormatter
from kibichi_observability.metrics import ScoreDriftMonitor


def test_privacy_formatter_omits_messages_arguments_exceptions_and_extras():
    sentinels = (
        "caller@example.test",
        "+359888123456",
        "42.6977,23.3219",
        "transcript sentinel",
        "secret-token-sentinel",
    )
    try:
        raise RuntimeError(sentinels[-1])
    except RuntimeError:
        import sys

        exception_info = sys.exc_info()

    record = logging.LogRecord(
        name="service.dynamic",
        level=logging.ERROR,
        pathname=__file__,
        lineno=12,
        msg="caller=%s phone=%s location=%s transcript=%s",
        args=sentinels[:4],
        exc_info=exception_info,
    )
    record.transcript = sentinels[3]
    record.authorization = sentinels[4]

    output = PrivacyFormatter("api").format(record)
    parsed = json.loads(output)

    assert set(parsed) == {"timestamp", "severity", "service", "event"}
    assert parsed["service"] == "api"
    assert all(value not in output for value in sentinels)


def test_score_drift_waits_for_an_approved_baseline_and_minimum_sample_count():
    baseline = [0.1] * 10
    unconfigured = ScoreDriftMonitor(None, minimum_samples=2)
    configured = ScoreDriftMonitor(baseline, minimum_samples=2)

    assert unconfigured.observe(50) is None
    assert configured.observe(50) is None
    psi = configured.observe(50)

    assert psi is not None
    assert psi >= 0
    assert configured.sample_count == 2
