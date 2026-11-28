import unittest

from fastapi.testclient import TestClient

from kibichi_api.main import app, healthz


class ApiSmokeTest(unittest.TestCase):
    def test_application_is_initialized(self):
        self.assertEqual(app.title, "Kibichi API")

    def test_health_endpoint_is_registered_and_healthy(self):
        with TestClient(app) as client:
            response = client.get("/healthz")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})
        self.assertEqual(healthz(), {"status": "ok"})

    def test_metrics_endpoint_uses_route_templates_not_query_values(self):
        private_value = "contact-sentinel@example.test"
        with TestClient(app) as client:
            client.get(f"/healthz?email={private_value}")
            response = client.get("/metrics")

        self.assertEqual(response.status_code, 200)
        self.assertIn("text/plain", response.headers["content-type"])
        self.assertIn('route="/healthz"', response.text)
        self.assertNotIn(private_value, response.text)


if __name__ == "__main__":
    unittest.main()
