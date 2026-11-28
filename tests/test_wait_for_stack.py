import unittest
from unittest.mock import patch

from scripts import wait_for_stack


class StackHealthTest(unittest.TestCase):
    def test_waits_until_all_required_services_are_healthy(self):
        containers = [
            {"Service": service, "ID": service}
            for service in wait_for_stack.CORE_SERVICES
        ]

        def state_for(container_id):
            if container_id in wait_for_stack.ONE_SHOT_SERVICES:
                return {"Status": "exited", "ExitCode": 0}
            return {"Status": "running", "Health": {"Status": "healthy"}}

        with (
            patch.object(wait_for_stack, "read_containers", return_value=containers),
            patch.object(wait_for_stack, "inspect_container", side_effect=state_for),
        ):
            self.assertEqual(wait_for_stack.check_health([]), (True, "all expected services are healthy"))

    def test_monitoring_profile_requires_monitoring_services(self):
        containers = [
            {"Service": service, "ID": service}
            for service in wait_for_stack.CORE_SERVICES
        ]

        with patch.object(wait_for_stack, "read_containers", return_value=containers):
            healthy, message = wait_for_stack.check_health(["monitoring"])

        self.assertFalse(healthy)
        self.assertIn("grafana", message)

    def test_wait_retries_then_checks_health_endpoint(self):
        with (
            patch.object(
                wait_for_stack,
                "check_health",
                side_effect=[
                    (False, "waiting for services"),
                    (True, "all expected services are healthy"),
                ],
            ),
            patch.object(wait_for_stack.time, "sleep"),
            patch.object(wait_for_stack, "urlopen") as open_url,
        ):
            wait_for_stack.wait_for_stack([], timeout_seconds=5, interval_seconds=1)
            open_url.return_value.__enter__.return_value.status = 200
            wait_for_stack.check_health_endpoint("http://127.0.0.1:80/healthz", "localhost")
            request = open_url.call_args.args[0]
            self.assertEqual(request.full_url, "http://127.0.0.1:80/healthz")
            self.assertEqual(request.get_header("Host"), "localhost")
            open_url.assert_called_once_with(request, timeout=10)


if __name__ == "__main__":
    unittest.main()
