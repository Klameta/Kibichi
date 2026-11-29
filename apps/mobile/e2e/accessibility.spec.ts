import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

async function expectNoSeriousAxeViolations(page: Page) {
  const results = await new AxeBuilder({ page }).analyze();
  const serious = results.violations.filter(
    (violation) => violation.impact === "critical" || violation.impact === "serious",
  );
  expect(serious, JSON.stringify(serious, null, 2)).toEqual([]);
}

test("axe reports no critical or serious violations on every mobile screen", async ({ page }) => {
  await page.goto("/m/");
  await expect(page.getByRole("heading", { name: "Get help nearby" })).toBeVisible();
  await expectNoSeriousAxeViolations(page);

  await page.getByRole("button", { name: "Continue anonymously" }).click();
  await expect(page.getByRole("heading", { name: "Home" })).toBeVisible();
  await expectNoSeriousAxeViolations(page);

  await page.getByRole("button", { name: /Report emergency/ }).click();
  await expect(page.getByRole("heading", { name: "What is happening?" })).toBeVisible();
  await expectNoSeriousAxeViolations(page);

  await page.getByRole("radio", { name: "Medical emergency" }).click();
  await expect(page.getByRole("heading", { name: "Confirm the location" })).toBeVisible();
  await expect(page.getByRole("region", { name: /Detected position/ })).toContainText("42.69770");
  await expectNoSeriousAxeViolations(page);

  await page.getByRole("button", { name: "Continue", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Add details (optional)" })).toBeVisible();
  await expectNoSeriousAxeViolations(page);

  await page.getByRole("switch", { name: "Text-only mode (no audio)" }).click();
  await page.getByRole("textbox", { name: "What should responders know?" }).fill(
    "A person needs urgent assistance.",
  );
  await page.getByRole("button", { name: "Send emergency report" }).click();
  await expect(page.getByText("Report received", { exact: true })).toBeVisible();
  await expectNoSeriousAxeViolations(page);
});

test("200% zoom reflows the mobile web app without horizontal scrolling", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 720 });
  await page.goto("/m/");
  const hasHorizontalOverflow = await page.evaluate(
    () => document.documentElement.scrollWidth > document.documentElement.clientWidth,
  );
  expect(hasHorizontalOverflow).toBe(false);
  await expectNoSeriousAxeViolations(page);
});
