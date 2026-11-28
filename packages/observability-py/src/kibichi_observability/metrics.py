from collections import deque
import json
import math
import os
from threading import Lock
from typing import Any

from prometheus_client import Counter, Gauge, Histogram

HTTP_REQUESTS = Counter(
    "kibichi_http_requests_total",
    "HTTP and WebSocket requests handled by the service.",
    ("service", "route", "method", "status"),
)
HTTP_REQUEST_DURATION = Histogram(
    "kibichi_http_request_duration_seconds",
    "HTTP and WebSocket request duration.",
    ("service", "route", "method"),
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30),
)
WEBSOCKET_CONNECTION_DURATION = Histogram(
    "kibichi_websocket_connection_duration_seconds",
    "WebSocket connection lifetime, separate from HTTP request latency.",
    ("service", "route"),
    buckets=(1, 5, 15, 30, 60, 120, 300, 900, 1800),
)
FIRST_SCORE_DURATION = Histogram(
    "kibichi_call_first_score_seconds",
    "Elapsed time from call WebSocket connection to its first score.",
    buckets=(0.1, 0.25, 0.5, 1, 1.5, 2, 2.5, 3, 4, 5, 10, 30),
)
SCORE_EVENTS = Counter(
    "kibichi_score_events_total",
    "Recorded scoring outcomes.",
    ("trigger", "label"),
)
SCORE_VALUE = Histogram(
    "kibichi_score_value",
    "Score values from 0 to 100.",
    buckets=(0, 10, 20, 30, 40, 50, 60, 70, 80, 90, 100),
)
INSUFFICIENT_DATA = Counter(
    "kibichi_insufficient_data_score_events_total",
    "Score events labeled insufficient_data.",
)
DECISIONS = Counter(
    "kibichi_operator_decisions_total",
    "Operator decisions recorded.",
    ("outcome",),
)
OVERRIDES = Counter(
    "kibichi_operator_overrides_total",
    "Decisions conflicting with the latest model label.",
    ("outcome",),
)
EXTRACTOR_RUNS = Counter(
    "kibichi_extractor_runs_total",
    "Voice extraction attempts.",
    ("extractor",),
)
EXTRACTOR_TIMEOUTS = Counter(
    "kibichi_extractor_timeouts_total",
    "Voice extraction attempts that exceeded their configured deadline.",
    ("extractor",),
)
QUEUE_DEPTH = Gauge(
    "kibichi_redis_stream_queue_depth",
    "Current Redis Stream length.",
    ("stream",),
)
SCORE_PSI = Gauge(
    "kibichi_score_distribution_psi",
    "Population Stability Index against the configured score baseline.",
    ("baseline",),
)
SCORE_PSI_CONFIGURED = Gauge(
    "kibichi_score_psi_baseline_configured",
    "One when a valid score PSI baseline is configured.",
)
SCORE_PSI_SAMPLES = Gauge(
    "kibichi_score_psi_sample_count",
    "Number of recent scores used for the PSI calculation.",
)
SMS_MESSAGES = Counter(
    "kibichi_sms_messages_total",
    "SMS messages sent, when an SMS provider is integrated.",
)
LLM_TOKENS = Counter(
    "kibichi_llm_tokens_total",
    "LLM tokens consumed, when a provider is integrated.",
)
COST_PRICE = Gauge(
    "kibichi_cost_price_eur",
    "Configured unit price for a cost component in EUR.",
    ("component",),
)
COST_PRICE_CONFIGURED = Gauge(
    "kibichi_cost_price_configured",
    "One when a cost component has an explicit non-negative price.",
    ("component",),
)
COST_STORAGE_GB = Gauge(
    "kibichi_cost_storage_gb",
    "Configured billable storage in GB.",
)
COST_STORAGE_CONFIGURED = Gauge(
    "kibichi_cost_storage_configured",
    "One when billable storage capacity is configured.",
)


def _read_optional_number(name: str) -> float | None:
    value = os.environ.get(name, "").strip()
    if not value:
        return None
    try:
        result = float(value)
    except ValueError as error:
        raise ValueError(f"{name} must be a non-negative number.") from error
    if not math.isfinite(result) or result < 0:
        raise ValueError(f"{name} must be a non-negative number.")
    return result


def _configure_cost_metrics() -> None:
    price_names = {
        "server_vcpu_hour": "COST_SERVER_EUR_PER_VCPU_HOUR",
        "storage_gb_month": "COST_STORAGE_EUR_PER_GB_MONTH",
        "sms_message": "COST_SMS_EUR_PER_MESSAGE",
        "llm_1k_tokens": "COST_LLM_EUR_PER_1000_TOKENS",
    }
    for component, variable in price_names.items():
        value = _read_optional_number(variable)
        COST_PRICE_CONFIGURED.labels(component=component).set(value is not None)
        if value is not None:
            COST_PRICE.labels(component=component).set(value)
    storage_gb = _read_optional_number("COST_STORAGE_GB")
    COST_STORAGE_CONFIGURED.set(storage_gb is not None)
    if storage_gb is not None:
        COST_STORAGE_GB.set(storage_gb)


class ScoreDriftMonitor:
    def __init__(
        self,
        baseline: list[float] | None,
        *,
        sample_limit: int = 2000,
        minimum_samples: int = 100,
    ) -> None:
        self._baseline = baseline
        self._scores: deque[float] = deque(maxlen=sample_limit)
        self._minimum_samples = minimum_samples
        self._lock = Lock()

    @property
    def sample_count(self) -> int:
        with self._lock:
            return len(self._scores)

    def observe(self, score: float) -> float | None:
        if not math.isfinite(score) or not 0 <= score <= 100:
            return None
        with self._lock:
            self._scores.append(score / 100)
            if self._baseline is None or len(self._scores) < self._minimum_samples:
                return None
            actual = [0] * len(self._baseline)
            for value in self._scores:
                actual[min(int(value * len(actual)), len(actual) - 1)] += 1
            total = len(self._scores)
            epsilon = 1e-6
            psi = 0.0
            for index, baseline_share in enumerate(self._baseline):
                actual_share = actual[index] / total
                expected = max(baseline_share, epsilon)
                observed = max(actual_share, epsilon)
                psi += (observed - expected) * math.log(observed / expected)
            return psi


def _load_score_baseline() -> list[float] | None:
    raw = os.environ.get("SCORE_PSI_BASELINE_JSON", "").strip()
    if not raw:
        return None
    try:
        values: Any = json.loads(raw)
    except json.JSONDecodeError as error:
        raise ValueError("SCORE_PSI_BASELINE_JSON must be a JSON array.") from error
    if (
        not isinstance(values, list)
        or len(values) != 10
        or any(
            not isinstance(value, (int, float))
            or isinstance(value, bool)
            or not math.isfinite(value)
            or value <= 0
            for value in values
        )
        or not math.isclose(sum(values), 1.0, rel_tol=0, abs_tol=0.001)
    ):
        raise ValueError(
            "SCORE_PSI_BASELINE_JSON must contain 10 positive proportions summing to 1."
        )
    return [float(value) for value in values]


_drift_monitor: ScoreDriftMonitor | None = None


def configure_metrics(*, include_costs: bool) -> None:
    global _drift_monitor
    for label in (
        "credible",
        "needs_verification",
        "likely_false",
        "insufficient_data",
    ):
        for trigger in ("metadata", "interval", "audio", "manual"):
            SCORE_EVENTS.labels(trigger=trigger, label=label).inc(0)
    for outcome in ("credible", "false", "request_callback", "escalate"):
        DECISIONS.labels(outcome=outcome).inc(0)
        OVERRIDES.labels(outcome=outcome).inc(0)
    for extractor in ("antispoof", "asr"):
        EXTRACTOR_RUNS.labels(extractor=extractor).inc(0)
        EXTRACTOR_TIMEOUTS.labels(extractor=extractor).inc(0)
    baseline = _load_score_baseline()
    _drift_monitor = ScoreDriftMonitor(baseline)
    SCORE_PSI_CONFIGURED.set(baseline is not None)
    SCORE_PSI_SAMPLES.set(0)
    if include_costs:
        _configure_cost_metrics()


def observe_http_request(
    service: str,
    route: str,
    method: str,
    status: int,
    duration: float,
) -> None:
    safe_route = route if route.startswith("/") else "unmatched"
    safe_method = method if method in {"GET", "POST", "PUT", "PATCH", "DELETE", "WS"} else "OTHER"
    safe_status = str(status) if 100 <= status <= 599 else "500"
    HTTP_REQUESTS.labels(
        service=service,
        route=safe_route,
        method=safe_method,
        status=safe_status,
    ).inc()
    HTTP_REQUEST_DURATION.labels(
        service=service,
        route=safe_route,
        method=safe_method,
    ).observe(max(duration, 0))


def observe_websocket_connection(service: str, route: str, duration: float) -> None:
    safe_route = route if route.startswith("/") else "unmatched"
    WEBSOCKET_CONNECTION_DURATION.labels(
        service=service,
        route=safe_route,
    ).observe(max(duration, 0))


def observe_first_score(duration: float) -> None:
    FIRST_SCORE_DURATION.observe(max(duration, 0))


def record_score(score: float, label: str, trigger: str) -> None:
    safe_labels = {"credible", "needs_verification", "likely_false", "insufficient_data"}
    safe_triggers = {"metadata", "interval", "audio", "manual"}
    safe_label = label if label in safe_labels else "other"
    safe_trigger = trigger if trigger in safe_triggers else "other"
    SCORE_EVENTS.labels(trigger=safe_trigger, label=safe_label).inc()
    if safe_label == "insufficient_data":
        INSUFFICIENT_DATA.inc()
    if math.isfinite(score) and 0 <= score <= 100:
        SCORE_VALUE.observe(score)
        if _drift_monitor is not None:
            psi = _drift_monitor.observe(score)
            SCORE_PSI_SAMPLES.set(_drift_monitor.sample_count)
            if psi is not None:
                SCORE_PSI.labels(baseline="approved").set(psi)


def record_decision(outcome: str, model_label: str | None) -> None:
    allowed_outcomes = {"credible", "false", "request_callback", "escalate"}
    safe_outcome = outcome if outcome in allowed_outcomes else "other"
    DECISIONS.labels(outcome=safe_outcome).inc()
    overridden = (
        (safe_outcome == "credible" and model_label == "likely_false")
        or (safe_outcome == "false" and model_label == "credible")
    )
    if overridden:
        OVERRIDES.labels(outcome=safe_outcome).inc()


def record_extractor_run(extractor: str, *, timed_out: bool = False) -> None:
    safe_extractor = extractor if extractor in {"antispoof", "asr"} else "other"
    EXTRACTOR_RUNS.labels(extractor=safe_extractor).inc()
    if timed_out:
        EXTRACTOR_TIMEOUTS.labels(extractor=safe_extractor).inc()


def record_extractor_timeout(extractor: str) -> None:
    safe_extractor = extractor if extractor in {"antispoof", "asr"} else "other"
    EXTRACTOR_TIMEOUTS.labels(extractor=safe_extractor).inc()


def update_queue_depth(redis_client: Any, stream: str) -> None:
    safe_stream = stream if stream in {"voice.audio", "voice.antispoof.results"} else "other"
    try:
        QUEUE_DEPTH.labels(stream=safe_stream).set(max(0, int(redis_client.xlen(stream))))
    except Exception:
        # Metrics must not interrupt a worker when its optional queue probe fails.
        return


def record_sms_message(count: int = 1) -> None:
    SMS_MESSAGES.inc(max(0, count))


def record_llm_tokens(count: int) -> None:
    LLM_TOKENS.inc(max(0, count))
