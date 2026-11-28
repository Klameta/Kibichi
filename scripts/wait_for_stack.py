import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen

CORE_SERVICES = {
    "api",
    "caddy",
    "console",
    "geo-worker",
    "init",
    "minio",
    "postgres",
    "redis",
    "voice-worker",
}
MONITORING_SERVICES = {"grafana", "loki", "prometheus"}
ONE_SHOT_SERVICES = {"console", "init"}


def compose_profiles(cli_profiles):
    configured = {
        profile.strip()
        for profile in os.environ.get("COMPOSE_PROFILES", "").split(",")
        if profile.strip()
    }
    return sorted(configured.union(cli_profiles))


def read_containers(profiles):
    command = ["docker", "compose"]
    for profile in profiles:
        command.extend(["--profile", profile])
    command.extend(["ps", "--all", "--format", "json"])
    result = subprocess.run(command, check=True, capture_output=True, text=True, timeout=10)
    if not result.stdout.strip():
        return []
    try:
        parsed = json.loads(result.stdout)
        return parsed if isinstance(parsed, list) else [parsed]
    except json.JSONDecodeError:
        return [json.loads(line) for line in result.stdout.splitlines() if line.strip()]


def inspect_container(container_id):
    result = subprocess.run(
        ["docker", "inspect", container_id],
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    )
    return json.loads(result.stdout)[0]["State"]


def check_health(profiles):
    containers = read_containers(profiles)
    by_service = {container["Service"]: container for container in containers}
    expected = set(CORE_SERVICES)
    if "monitoring" in profiles or MONITORING_SERVICES.intersection(by_service):
        expected.update(MONITORING_SERVICES)

    missing = expected.difference(by_service)
    if missing:
        return False, f"waiting for containers: {', '.join(sorted(missing))}"

    for service in sorted(expected):
        container = by_service[service]
        state = inspect_container(container["ID"])
        if service in ONE_SHOT_SERVICES:
            if state["Status"] != "exited" or state["ExitCode"] != 0:
                return False, f"{service} has not completed successfully"
            continue

        health = state.get("Health", {}).get("Status")
        if state["Status"] != "running" or health != "healthy":
            return False, f"{service} is {state['Status']} ({health or 'no healthcheck'})"

    return True, "all expected services are healthy"


def wait_for_stack(profiles, timeout_seconds, interval_seconds):
    deadline = time.monotonic() + timeout_seconds
    while True:
        try:
            healthy, message = check_health(profiles)
        except (
            subprocess.CalledProcessError,
            subprocess.TimeoutExpired,
            KeyError,
            json.JSONDecodeError,
        ) as error:
            healthy, message = False, str(error)
        if healthy:
            print(message)
            return
        if time.monotonic() >= deadline:
            raise TimeoutError(f"Stack did not become healthy within {timeout_seconds}s: {message}")
        print(message)
        time.sleep(interval_seconds)


def check_health_endpoint(url, host=None):
    request = Request(url)
    if host:
        request.add_header("Host", host)
    with urlopen(request, timeout=10) as response:
        if response.status != 200:
            raise RuntimeError(f"GET {url} returned HTTP {response.status}")
    print(f"GET {url} returned HTTP 200")


def main():
    parser = argparse.ArgumentParser(
        description="Wait for Compose healthchecks, then GET the API health endpoint through Caddy."
    )
    parser.add_argument("--profile", action="append", default=[], help="Compose profile to include.")
    parser.add_argument("--timeout", type=int, default=300, help="Maximum wait time in seconds.")
    parser.add_argument("--interval", type=int, default=5, help="Healthcheck polling interval in seconds.")
    parser.add_argument(
        "--url",
        default=None,
        help="Health URL; defaults to the Caddy HTTP port from .env (or port 80).",
    )
    args = parser.parse_args()

    env_values = {}
    env_path = Path(".env")
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                env_values[key] = value
    port = env_values.get("CADDY_HTTP_PORT", "80")
    url = args.url or f"http://127.0.0.1:{port}/healthz"
    host = None if args.url else env_values.get("DOMAIN", "localhost")

    try:
        wait_for_stack(compose_profiles(args.profile), args.timeout, args.interval)
        check_health_endpoint(url, host)
    except (OSError, RuntimeError, TimeoutError, URLError, subprocess.CalledProcessError) as error:
        print(f"Stack health check failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
