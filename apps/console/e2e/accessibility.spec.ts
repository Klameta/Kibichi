import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page, type WebSocketRoute } from "@playwright/test";

const signals = {
  count: 1,
  items: [{
    signal_id: "a11y-signal",
    received_at: new Date().toISOString(),
    payload: {
      category: "Fire",
      position: { latitude: 42.6977, longitude: 23.3219 },
    },
    call_metadata: {
      cell_site: {
        latitude: 42.698,
        longitude: 23.322,
        azimuth: 90,
        beamwidth: 65,
        radius_m: 1200,
      },
    },
    aml_position: { latitude: 42.6981, longitude: 23.3221 },
    flags: [],
    score: 76,
    label: "credible",
    reasons: [{ message: "Location matches the cell sector.", contribution_points: 12 }],
    missing_groups: ["voice_consistency"],
  }],
};

const configuration = {
  version: "scoring-v4",
  bias: 0,
  weights: { place: 0.8, behaviour: 0.6 },
  thresholds: { credible: 70, needs_verification: 40 },
  retention_periods: { signals_days: 365, transcripts_days: 90, audit_log_days: 2555 },
};

async function setupConsole(
  page: Page,
  role: "operator" | "supervisor" | "admin" = "operator",
  realtimeHandler?: (socket: WebSocketRoute) => void,
) {
  await page.addInitScript(() => {
    sessionStorage.setItem("kibichi_console_access_token", "a11y-token");
    localStorage.setItem("kibichi_console_theme", "light");
  });
  await page.route("**/api/v1/console/me", (route) =>
    route.fulfill({ json: { subject: "a11y-user", role } }),
  );
  await page.route("**/api/v1/signals?*", (route) => route.fulfill({ json: signals }));
  await page.route("**/api/v1/signals/*/question?*", (route) =>
    route.fulfill({ json: { question: "What is the safest nearby landmark?" } }),
  );
  await page.route("**/api/v1/signals/*/decision", (route) =>
    route.fulfill({
      status: 201,
      json: { decision_id: "a11y-decision", outcome: "credible", status: "recorded" },
    }),
  );
  await page.route("**/api/v1/supervisor/overview", (route) =>
    route.fulfill({
      json: {
        window_hours: 24,
        generated_at: new Date().toISOString(),
        correlation_sample_count: 1,
        correlation_sampled: false,
        clusters: [],
        hourly_low_trust: [],
        same_script_candidates: [],
      },
    }),
  );
  await page.route("**/api/v1/admin/config", (route) =>
    route.fulfill({
      json: {
        active: { version: configuration.version, configuration, evaluation_metrics: null },
        pending: [],
        history: [],
        last_evaluation_metrics: null,
      },
    }),
  );
  await page.routeWebSocket("**/ws/v1/stream*", realtimeHandler ?? ((socket) => {
    socket.onMessage((message) => {
      if (typeof message !== "string") return;
      const request = JSON.parse(message) as { type?: string };
      if (request.type === "auth") {
        socket.send(JSON.stringify({ type: "authenticated", seq: "0-0" }));
      }
    });
  }));
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Live Queue" })).toBeVisible();
  await expect(page.getByTestId("signal-card")).toHaveCount(1);
}

async function expectNoSeriousAxeViolations(page: Page) {
  const results = await new AxeBuilder({ page }).analyze();
  const serious = results.violations.filter(
    (violation) => violation.impact === "critical" || violation.impact === "serious",
  );
  expect(serious, JSON.stringify(serious, null, 2)).toEqual([]);
}

test("axe reports no critical or serious violations on every console view", async ({ page }) => {
  await setupConsole(page, "admin");
  await expectNoSeriousAxeViolations(page);

  await page.getByRole("button", { name: "Signal details" }).click();
  await expect(page.getByRole("heading", { name: "Fire" })).toBeVisible();
  await expectNoSeriousAxeViolations(page);

  await page.getByRole("button", { name: "Back to live queue" }).click();
  await page.getByRole("button", { name: "Supervisor", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Signal patterns" })).toBeVisible();
  await expectNoSeriousAxeViolations(page);

  await page.getByRole("button", { name: "Admin", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Scoring configuration" })).toBeVisible();
  await expectNoSeriousAxeViolations(page);
});

test("keyboard-only focus order opens a signal and records a decision", async ({ page }) => {
  await setupConsole(page);

  await page.keyboard.press("Tab");
  await expect(page.locator(":focus")).toHaveClass(/skip-link/);
  await page.keyboard.press("Tab");
  await expect(page.locator(":focus")).toHaveAttribute("aria-label", "Kibichi");

  await page.keyboard.press("j");
  await expect(page.getByTestId("signal-card")).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("heading", { name: "Fire" })).toBeVisible();

  await page.route("**/api/v1/signals/*/decision", async (route) => {
    const body = route.request().postDataJSON() as { outcome: string };
    await route.fulfill({
      status: 201,
      json: { decision_id: "keyboard-decision", outcome: body.outcome, status: "recorded" },
    });
  });
  await page.keyboard.press("c");
  await expect(page.getByRole("status")).toContainText("Decision recorded.");
});

test("new signals use polite and assertive live announcements", async ({ page }) => {
  await setupConsole(page, "operator", (socket) => {
    socket.onMessage((message) => {
      if (typeof message !== "string") return;
      const request = JSON.parse(message) as { type?: string };
      if (request.type !== "auth") return;
      socket.send(JSON.stringify({ type: "authenticated", seq: "0-0" }));
      setTimeout(() => {
        socket.send(JSON.stringify({
          type: "signal.created",
          seq: "1-0",
          signal_id: "a11y-normal",
          payload: { category: "Flood" },
          flags: [],
        }));
      }, 100);
      setTimeout(() => {
        socket.send(JSON.stringify({
          type: "signal.created",
          seq: "2-0",
          signal_id: "a11y-priority",
          payload: { category: "Fire" },
          flags: ["top_priority"],
        }));
      }, 900);
    });
  });

  const polite = page.locator('[aria-live="polite"][role="status"]');
  const assertive = page.locator('[aria-live="assertive"][role="alert"]');
  await expect(polite).toContainText("New signal: Flood.");
  await expect(assertive).toContainText("Top priority signal: Fire.");
});

test("light and dark themes pass axe contrast checks", async ({ page }) => {
  await setupConsole(page);
  await expectNoSeriousAxeViolations(page);
  const lightContrast = await new AxeBuilder({ page }).withRules(["color-contrast"]).analyze();
  expect(lightContrast.violations).toEqual([]);

  await page.getByRole("button", { name: "Switch to dark mode" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await expectNoSeriousAxeViolations(page);
  const darkContrast = await new AxeBuilder({ page }).withRules(["color-contrast"]).analyze();
  expect(darkContrast.violations).toEqual([]);
});

test("200% zoom reflows the queue and reduced-motion preference disables animation", async ({ page }) => {
  await setupConsole(page);
  await page.setViewportSize({ width: 640, height: 480 });
  const horizontalOverflow = await page.evaluate(
    () => document.documentElement.scrollWidth > document.documentElement.clientWidth,
  );
  expect(horizontalOverflow).toBe(false);
  await expectNoSeriousAxeViolations(page);

  await page.emulateMedia({ reducedMotion: "reduce" });
  const motion = await page.evaluate(() => {
    const card = document.querySelector<HTMLElement>("[data-signal-card]");
    return {
      preference: matchMedia("(prefers-reduced-motion: reduce)").matches,
      animationDuration: card ? getComputedStyle(card).animationDuration : "",
      transitionDuration: card ? getComputedStyle(card).transitionDuration : "",
    };
  });
  expect(motion.preference).toBe(true);
  expect(motion.animationDuration.split(",").every((value) => Number.parseFloat(value) <= 0.0001)).toBe(true);
  expect(motion.transitionDuration.split(",").every((value) => Number.parseFloat(value) <= 0.0001)).toBe(true);
});
