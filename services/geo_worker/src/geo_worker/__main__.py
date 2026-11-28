from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from kibichi_observability import configure_observability, metrics_response, safe_span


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
        with safe_span("geo.worker.health"):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"status":"ok"}')

    def log_message(self, format_string, *args):
        return


def main():
    configure_observability("geo-worker")
    server = ThreadingHTTPServer(("0.0.0.0", 8081), HealthHandler)
    server.serve_forever()


if __name__ == "__main__":
    main()
