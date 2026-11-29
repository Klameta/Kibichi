import os

from fastapi import FastAPI, Response
from kibichi_crypto.policy import initialize_crypto_policy

from kibichi_observability import (
    MetricsTracingMiddleware,
    configure_observability,
    metrics_response,
)

from .admin_config import router as admin_config_router
from audit.api import router as audit_router
from .call_stream import router as call_stream_router
from .console_actions import router as console_actions_router
from .demo_auth import router as demo_auth_router
from .reports import ReportBodyLimitMiddleware, router as reports_router
from .realtime import router as realtime_router
from .supervisor import router as supervisor_router

configure_observability("api", include_costs=True)
crypto_policy = initialize_crypto_policy()

app = FastAPI(
    title="Kibichi API",
    version="0.1.0",
    root_path=os.environ.get("ROOT_PATH", "/api"),
)
app.include_router(reports_router)
app.include_router(call_stream_router)
app.include_router(console_actions_router)
app.include_router(demo_auth_router)
app.include_router(realtime_router)
app.include_router(admin_config_router)
app.include_router(supervisor_router)
app.include_router(audit_router)
app.add_middleware(ReportBodyLimitMiddleware)
app.add_middleware(MetricsTracingMiddleware, service_name="api")


@app.get("/healthz", include_in_schema=False)
def healthz():
    return {"status": "ok"}


@app.get("/metrics", include_in_schema=False)
def metrics():
    body, content_type = metrics_response()
    return Response(content=body, media_type=content_type)
