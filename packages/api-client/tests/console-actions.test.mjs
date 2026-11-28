import assert from "node:assert/strict";
import test from "node:test";
import { KibichiApiClient } from "../dist/index.js";

test("verification questions and operator decisions use authenticated signal endpoints", async () => {
  const originalFetch = globalThis.fetch;
  const requests = [];
  globalThis.fetch = async (input, init) => {
    requests.push({ url: String(input), init });
    if (init?.method === "POST") {
      return Response.json({
        decision_id: "decision-1",
        outcome: "request_callback",
        status: "recorded",
      });
    }
    return Response.json({ question: "What is the safest nearby landmark?" });
  };
  try {
    const client = new KibichiApiClient({
      baseUrl: "https://console.example",
      getAccessToken: () => "console-token",
      storage: null,
    });
    const question = await client.getSignalQuestion("signal/one", "bg");
    const decision = await client.submitDecision("signal/one", {
      outcome: "request_callback",
      reason: "Confirm access route.",
    });

    assert.equal(question.question, "What is the safest nearby landmark?");
    assert.equal(decision.status, "recorded");
    assert.equal(requests[0].url, "https://console.example/v1/signals/signal%2Fone/question?locale=bg");
    assert.equal(requests[0].init.headers.Authorization, "Bearer console-token");
    assert.equal(requests[1].init.method, "POST");
    assert.deepEqual(JSON.parse(requests[1].init.body), {
      outcome: "request_callback",
      reason: "Confirm access route.",
    });
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("admin configuration client stages with PUT and approves a version separately", async () => {
  const originalFetch = globalThis.fetch;
  const requests = [];
  globalThis.fetch = async (input, init) => {
    requests.push({ url: String(input), init });
    if (init?.method === "PUT") {
      return Response.json({
        version: "admin-v2",
        previous_version: "scoring-v1",
        status: "pending_approval",
        configuration: {
          version: "admin-v2",
          bias: 0,
          weights: { place: 1.1 },
          thresholds: { credible: 72, needs_verification: 40 },
          retention_periods: {
            signals_days: 180,
            transcripts_days: 60,
            audit_log_days: 2555,
          },
        },
        evaluation_metrics: null,
        submitted_by: "admin-one",
      });
    }
    return Response.json({
      version: "admin-v2",
      status: "active",
      approved_by: "admin-two",
    });
  };
  try {
    const client = new KibichiApiClient({
      baseUrl: "https://console.example",
      getAccessToken: () => "console-token",
      storage: null,
    });
    const submission = {
      bias: 0,
      weights: { place: 1.1 },
      thresholds: { credible: 72, needs_verification: 40 },
      retention_periods: {
        signals_days: 180,
        transcripts_days: 60,
        audit_log_days: 2555,
      },
    };
    const staged = await client.submitAdminConfig(submission);
    const approved = await client.approveAdminConfig(staged.version);

    assert.equal(staged.status, "pending_approval");
    assert.equal(approved.approved_by, "admin-two");
    assert.equal(requests[0].url, "https://console.example/v1/admin/config");
    assert.equal(requests[0].init.method, "PUT");
    assert.deepEqual(JSON.parse(requests[0].init.body), submission);
    assert.equal(requests[1].url, "https://console.example/v1/admin/config/admin-v2/approve");
    assert.equal(requests[1].init.method, "POST");
    assert.equal(requests[1].init.headers.Authorization, "Bearer console-token");
  } finally {
    globalThis.fetch = originalFetch;
  }
});
