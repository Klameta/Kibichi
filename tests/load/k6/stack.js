import http from "k6/http";
import { check, sleep } from "k6";
import ws from "k6/ws";

const BASE_URL = __ENV.KIBICHI_BASE_URL || "http://127.0.0.1:8080";
const target = new URL(BASE_URL);
if (
  !["http:", "https:"].includes(target.protocol) ||
  !["127.0.0.1", "localhost", "::1"].includes(target.hostname) ||
  target.username ||
  target.password ||
  target.pathname !== "/" ||
  target.search ||
  target.hash
) {
  throw new Error("Load tests are restricted to a loopback KIBICHI_BASE_URL.");
}

const CALL_BASE_URL = BASE_URL.replace(/^http/, "ws");

export const options = {
  scenarios: {
    console_users: {
      executor: "per-vu-iterations",
      vus: 1000,
      iterations: 1,
      maxDuration: "2m",
      exec: "consoleUser",
    },
    report_submitters: {
      executor: "per-vu-iterations",
      vus: 30,
      iterations: 1,
      maxDuration: "2m",
      exec: "reportSubmitter",
    },
    concurrent_calls: {
      executor: "per-vu-iterations",
      vus: 5,
      iterations: 1,
      maxDuration: "30s",
      exec: "callConnection",
    },
  },
  thresholds: {
    http_req_duration: ["p(95)<=2000"],
    ws_connecting: ["p(95)<=2000"],
    checks: ["rate==1"],
  },
};

function assertHealthy(response) {
  check(response, {
    "API health responds 200": (res) => res.status === 200,
    "API health reports ok": (res) => res.json("status") === "ok",
  });
}

export function setup() {
  const response = http.get(`${BASE_URL}/healthz`, { tags: { name: "healthz" } });
  assertHealthy(response);
}

export function consoleUser() {
  const response = http.get(`${BASE_URL}/healthz`, {
    tags: { name: "console-user-health" },
  });
  assertHealthy(response);
}

export function reportSubmitter() {
  const identity = `${__VU}-${__ITER}-${Date.now()}`;
  const now = Math.floor(Date.now() / 1000);
  const response = http.post(
    `${BASE_URL}/v1/reports`,
    JSON.stringify({
      device_id: `k6-synthetic-device-${__VU}`,
      nonce: `k6-${identity}`,
      timestamp: now,
      report: {
        synthetic: true,
        scenario: "load-test-no-real-incident",
        seed: 42,
        sequence: __VU,
      },
    }),
    {
      headers: {
        "Content-Type": "application/json",
        "Idempotency-Key": `k6-synthetic-${identity}`,
      },
      tags: { name: "synthetic-report-submit" },
    },
  );
  check(response, {
    "synthetic report is accepted": (res) => res.status === 202,
    "accepted response contains signal id": (res) =>
      res.status === 202 && Boolean(res.json("signal_id")),
  });
}

export function callConnection() {
  const suffix = String(__VU).padStart(12, "0");
  const callId = `00000000-0000-4000-8000-${suffix}`;
  const response = ws.connect(
    `${CALL_BASE_URL}/v1/calls/${callId}/stream`,
    {},
    (socket) => {
      socket.on("open", () => {
        socket.setTimeout(() => socket.close(), 5000);
      });
      socket.on("error", () => {
        check(false, { "call stream stays connected for five seconds": () => false });
      });
    },
  );
  check(response, {
    "call stream websocket upgrades": (res) => res && res.status === 101,
  });
  sleep(0.1);
}
