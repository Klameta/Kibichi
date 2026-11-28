import logging
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

from redis import Redis

from kibichi_observability import configure_observability, metrics_response

from .antispoof import AntiSpoofAnalyzer, _load_config, run_consumer
from .asr import build_streaming_asr, load_asr_config, run_asr_consumer

logger = logging.getLogger(__name__)


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/metrics":
            body, content_type = metrics_response()
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path != "/healthz":
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"status":"ok"}')

    def log_message(self, format_string, *args):
        return


def main():
    configure_observability("voice-worker")
    server = ThreadingHTTPServer(("0.0.0.0", 8081), HealthHandler)
    health_thread = Thread(target=server.serve_forever, daemon=True)
    health_thread.start()
    configuration = _load_config()
    redis_url = os.environ.get("REDIS_URL", "redis://localhost:6379/0")
    redis_client = Redis.from_url(redis_url, decode_responses=True)
    asr_configuration = load_asr_config()
    asr_redis_client = Redis.from_url(redis_url, decode_responses=True)
    asr_service = build_streaming_asr(
        asr_redis_client,
        configuration=asr_configuration,
    )
    asr_thread = Thread(
        target=run_asr_consumer,
        kwargs={
            "redis_client": asr_redis_client,
            "service": asr_service,
            "input_stream": os.environ.get(
                "VOICE_ASR_INPUT_STREAM",
                asr_configuration["input_stream"],
            ),
            "consumer_group": os.environ.get(
                "VOICE_ASR_CONSUMER_GROUP",
                asr_configuration["consumer_group"],
            ),
            "consumer_name": os.environ.get(
                "VOICE_ASR_CONSUMER_NAME",
                asr_configuration["consumer_name"],
            ),
        },
        daemon=True,
    )
    asr_thread.start()
    analyzer = AntiSpoofAnalyzer()
    try:
        run_consumer(
            redis_client,
            analyzer,
            input_stream=os.environ.get(
                "VOICE_INPUT_STREAM",
                configuration["input_stream"],
            ),
            result_stream=os.environ.get(
                "VOICE_RESULT_STREAM",
                configuration["result_stream"],
            ),
            consumer_group=os.environ.get(
                "VOICE_CONSUMER_GROUP",
                configuration["consumer_group"],
            ),
            consumer_name=os.environ.get(
                "VOICE_CONSUMER_NAME",
                configuration["consumer_name"],
            ),
        )
    except KeyboardInterrupt:
        logger.info("Voice worker is shutting down.")
    finally:
        server.shutdown()
        server.server_close()
        redis_client.close()
        asr_redis_client.close()


if __name__ == "__main__":
    main()
