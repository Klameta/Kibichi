import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

const signals = {
  count: 2,
  items: [
    {
      signal_id: "e2e-low-trust",
      received_at: new Date().toISOString(),
      payload: { category: "Fire", position: { latitude: 42.6977, longitude: 23.3219 } },
      call_metadata: {
        cell_id: "sofia-cell-17",
        cell_site: {
          latitude: 42.698,
          longitude: 23.322,
          azimuth: 90,
          beamwidth: 65,
          radius_m: 1200,
        },
      },
      aml_position: { latitude: 42.6981, longitude: 23.3221 },
      flags: ["bad_signature"],
      score: 72,
      label: "credible",
      reasons: [{ message: "Location matches the cell sector.", contribution_points: 12 }],
      missing_groups: ["voice_consistency"],
    },
    {
      signal_id: "e2e-traffic",
      received_at: new Date().toISOString(),
      payload: { category: "Traffic collision" },
      flags: [],
      score: 51,
      label: "needs_verification",
      reasons: ["A witness reported a collision."],
    },
  ],
};

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => sessionStorage.setItem("kibichi_console_access_token", "e2e-token"));
  await page.route("**/api/v1/console/me", (route) =>
    route.fulfill({ json: { subject: "operator-1", role: "operator" } }),
  );
  await page.route("**/api/v1/supervisor/overview", (route) =>
    route.fulfill({
      json: {
        window_hours: 24,
        generated_at: new Date().toISOString(),
        clusters: [],
        hourly_low_trust: [],
        same_script_candidates: [],
      },
    }),
  );
  await page.route("**/api/v1/admin/config", (route) =>
    route.fulfill({ status: 403, json: { detail: "Admin access is required." } }),
  );
  await page.route("**/api/v1/signals?*", (route) =>
    route.fulfill({ json: signals }),
  );
  await page.route("**/api/v1/signals/*/question?*", (route) =>
    route.fulfill({ json: { question: "What is the safest nearby landmark?" } }),
  );
  await page.routeWebSocket("**/ws/v1/stream", (socket) => {
    socket.onMessage((message) => {
      if (typeof message !== "string") return;
      const request = JSON.parse(message) as { type?: string };
      if (request.type === "auth") {
        socket.send(JSON.stringify({ type: "authenticated", seq: "0-0" }));
        socket.send(JSON.stringify({
          type: "transcript.partial",
          signal_id: "e2e-low-trust",
          seq: "1-0",
          language: "en",
          transcript: "Caller reports smoke near the east entrance.",
        }));
      }
    });
  });
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Live Queue" })).toBeVisible();
});

test("keeps low-trust reports in the queue and navigates to signal details", async ({ page }) => {
  await expect(page.getByTestId("signal-card")).toHaveCount(2);
  await expect(page.getByText("Low trust")).toBeVisible();
  await page.keyboard.press("j");
  await expect(page.getByTestId("signal-card").first()).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("heading", { name: "Fire" })).toBeVisible();
});

test("has no critical axe violations", async ({ page }) => {
  const results = await new AxeBuilder({ page }).analyze();
  expect(results.violations.filter((violation) => violation.impact === "critical")).toEqual([]);
  expect(results.violations.filter((violation) => violation.id === "color-contrast")).toEqual([]);
});

test("reads location, live transcript, evidence, and performs all four decisions", async ({ page }) => {
  const decisions: Array<{ outcome: string; reason?: string }> = [];
  await page.route("**/api/v1/signals/*/decision", async (route) => {
    const body = route.request().postDataJSON() as { outcome: string; reason?: string };
    decisions.push(body);
    await route.fulfill({
      status: 201,
      json: {
        decision_id: `decision-${decisions.length}`,
        outcome: body.outcome,
        status: "recorded",
      },
    });
  });

  await page.getByRole("button", { name: "Signal details" }).first().click();
  await expect(page.getByRole("heading", { name: "Fire" })).toBeVisible();
  await expect(page.getByRole("log", { name: "Live transcript updates" })).toContainText(
    "Caller reports smoke near the east entrance.",
  );
  await expect(page.getByText("What is the safest nearby landmark?")).toBeVisible();
  await expect(page.getByRole("region", { name: "Signal location map" })).toBeVisible();
  const locationList = page.getByRole("list", { name: "Map locations and distances" });
  await expect(locationList.getByRole("listitem")).toHaveCount(3);
  await expect(locationList).toContainText("Stated place");
  await expect(locationList).toContainText("Cell sector");
  await expect(locationList).toContainText("Device / AML position");
  await expect(page.getByRole("heading", { name: "Missing evidence" })).toBeVisible();

  await page.getByRole("textbox", { name: /Decision reason/ }).fill("Operator verified location.");
  for (const [label, expectedOutcome] of [
    ["Credible", "credible"],
    ["False", "false"],
    ["Request callback", "request_callback"],
    ["Escalate", "escalate"],
  ] as const) {
    await page.getByRole("button", { name: label }).click();
    await expect(page.getByRole("status")).toContainText("Decision recorded.");
    expect(decisions.at(-1)).toEqual({
      outcome: expectedOutcome,
      reason: "Operator verified location.",
    });
  }
  expect(decisions.map((decision) => decision.outcome)).toEqual([
    "credible",
    "false",
    "request_callback",
    "escalate",
  ]);
});

test("rolls back optimistic decision state after a failed request and supports shortcuts", async ({ page }) => {
  await page.route("**/api/v1/signals/*/decision", async (route) => {
    await new Promise((resolve) => setTimeout(resolve, 150));
    await route.fulfill({ status: 503, json: { detail: "Decision service unavailable" } });
  });
  await page.getByRole("button", { name: "Signal details" }).first().click();
  await page.keyboard.press("c");
  await expect(page.getByRole("status")).toContainText("Saving decision");
  await expect(page.getByRole("alert")).toContainText("Your previous state was restored");
  await expect(page.getByRole("status")).toBeEmpty();
});

test("detail view has no critical axe violations", async ({ page }) => {
  await page.getByRole("button", { name: "Signal details" }).first().click();
  await expect(page.getByRole("heading", { name: "Fire" })).toBeVisible();
  const results = await new AxeBuilder({ page }).analyze();
  expect(results.violations.filter((violation) => violation.impact === "critical")).toEqual([]);
  expect(results.violations.filter((violation) => violation.id === "color-contrast")).toEqual([]);
});

test("operator cannot open the supervisor or admin workspaces", async ({ page }) => {
  await expect(page.getByRole("button", { name: "Admin", exact: true })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Supervisor", exact: true })).toHaveCount(0);
  const denied = await page.evaluate(async () => {
    const response = await fetch("/api/v1/admin/config", {
      headers: { Authorization: "Bearer e2e-token" },
    });
    return response.status;
  });
  expect(denied).toBe(403);
});

test("supervisor sees cluster map, correlated signals, hourly trust rates and script candidates", async ({ page }) => {
  await page.unroute("**/api/v1/console/me");
  await page.unroute("**/api/v1/supervisor/overview");
  await page.route("**/api/v1/console/me", (route) =>
    route.fulfill({ json: { subject: "supervisor-1", role: "supervisor" } }),
  );
  await page.route("**/api/v1/supervisor/overview", (route) =>
    route.fulfill({
      json: {
        window_hours: 24,
        generated_at: new Date().toISOString(),
        clusters: [{
          cluster_id: "cluster-1",
          incident_type: "Fire",
          count: 2,
          low_trust_count: 1,
          centroid: { latitude: 42.6977, longitude: 23.3219 },
          first_seen: new Date().toISOString(),
          last_seen: new Date().toISOString(),
          signals: [
            {
              signal_id: "signal-a",
              received_at: new Date().toISOString(),
              low_trust: true,
              text: "Smoke is coming from the east entrance.",
              position: { latitude: 42.6977, longitude: 23.3219 },
            },
            {
              signal_id: "signal-b",
              received_at: new Date().toISOString(),
              low_trust: false,
              text: "Smoke is coming from the east entrance.",
              position: { latitude: 42.698, longitude: 23.3219 },
            },
          ],
        }],
        hourly_low_trust: [{
          hour: new Date().toISOString(),
          total: 4,
          low_trust: 1,
          rate: 0.25,
        }],
        same_script_candidates: [{
          candidate_id: "candidate-1",
          signal_ids: ["signal-a", "signal-b"],
          count: 2,
          sample: "Smoke is coming from the east entrance.",
          similarity_rule: "token overlap >= 0.80 or 3-word phrase overlap >= 0.70",
          first_seen: new Date().toISOString(),
          last_seen: new Date().toISOString(),
        }],
      },
    }),
  );
  await page.reload();
  await page.getByRole("button", { name: "Supervisor", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Signal patterns" })).toBeVisible();
  await expect(page.getByRole("img", { name: "Correlated signal clusters" })).toBeVisible();
  await expect(page.getByRole("table", { name: "Correlated signals" })).toContainText("signal-a");
  await expect(page.getByRole("table", { name: "Hourly low-trust signal counts and rates" })).toContainText("25.0%");
  await expect(page.getByRole("table", { name: "Possible same-script reports" })).toContainText("3-word phrase overlap");
});

test("admin stages a config, reviews the diff and metrics, then requires another admin to approve", async ({ page }) => {
  let currentSubject = "admin-one";
  await page.unroute("**/api/v1/console/me");
  await page.unroute("**/api/v1/admin/config");
  await page.route("**/api/v1/console/me", (route) =>
    route.fulfill({ json: { subject: currentSubject, role: "admin" } }),
  );

  const activeConfiguration = {
    version: "scoring-v4",
    bias: 0,
    weights: { place: 0.7, behaviour: 0.6 },
    thresholds: { credible: 70, needs_verification: 40 },
    retention_periods: { signals_days: 365, transcripts_days: 90, audit_log_days: 2555 },
  };
  const activeVersion = {
    version: "scoring-v4",
    configuration: activeConfiguration,
    checksum: "active-checksum",
    status: "active",
    submitted_by: null,
    approved_by: null,
    approved_at: null,
    previous_version: null,
    evaluation_metrics: { precision: 0.91, recall: 0.84 },
    created_at: new Date().toISOString(),
  };
  let state = {
    active: {
      version: "scoring-v4",
      configuration: activeConfiguration,
      evaluation_metrics: { precision: 0.91, recall: 0.84 },
    },
    pending: [] as Array<Record<string, unknown>>,
    history: [activeVersion],
    last_evaluation_metrics: {
      metrics: { precision: 0.91, recall: 0.84 },
      created_at: new Date().toISOString(),
    },
  };
  await page.route("**/api/v1/admin/config", async (route) => {
    if (route.request().method() === "GET") {
      await route.fulfill({ json: state });
      return;
    }
    const configuration = route.request().postDataJSON() as typeof activeConfiguration;
    const version = "admin-v5";
    const candidate = {
      version,
      configuration: { ...configuration, version },
      checksum: "candidate-checksum",
      status: "pending_approval" as const,
      submitted_by: currentSubject,
      approved_by: null,
      approved_at: null,
      previous_version: "scoring-v4",
      evaluation_metrics: { precision: 0.91, recall: 0.84 },
      created_at: new Date().toISOString(),
    };
    state = {
      ...state,
      pending: [candidate],
      history: [candidate, ...state.history],
    };
    await route.fulfill({
      status: 202,
      json: {
        version,
        previous_version: "scoring-v4",
        status: "pending_approval",
        configuration: candidate.configuration,
        evaluation_metrics: candidate.evaluation_metrics,
        submitted_by: currentSubject,
      },
    });
  });
  await page.route("**/api/v1/admin/config/admin-v5/approve", async (route) => {
    const approvedBy = currentSubject;
    const candidate = state.pending[0] as Record<string, unknown>;
    const configuration = candidate.configuration as typeof activeConfiguration;
    const activated = {
      ...candidate,
      status: "active",
      approved_by: approvedBy,
      approved_at: new Date().toISOString(),
    };
    state = {
      ...state,
      active: {
        version: "admin-v5",
        configuration,
        evaluation_metrics: { precision: 0.91, recall: 0.84 },
      },
      pending: [],
      history: [activated, ...state.history.slice(1)],
    };
    await route.fulfill({
      json: { version: "admin-v5", status: "active", approved_by: approvedBy },
    });
  });

  await page.reload();
  await page.getByRole("button", { name: "Admin", exact: true }).click();
  await page.getByRole("spinbutton", { name: "place weight" }).fill("1.4");
  await page.getByRole("button", { name: "Stage changes for approval" }).click();
  const diff = page.getByRole("table", { name: "Old versus proposed weights" });
  await expect(diff.getByRole("row", { name: /place 0.7 1.4 \+0.70/ })).toBeVisible();
  await expect(page.getByText("Last evaluation metrics before approval")).toBeVisible();
  await expect(page.getByText("precision")).toBeVisible();
  await expect(page.getByText("0.910")).toBeVisible();
  await expect(page.getByText("A different admin must approve this change.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Approve and activate" })).toHaveCount(0);

  currentSubject = "admin-two";
  await page.reload();
  await page.getByRole("button", { name: "Admin", exact: true }).click();
  await page.getByRole("button", { name: "Approve and activate" }).click();
  await expect(page.getByText("Configuration approved and activated.")).toBeVisible();
  await expect(page.getByRole("table", { name: "Configuration change history" })).toContainText("admin-two");
});
