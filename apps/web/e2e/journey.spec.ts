import { expect, test } from "@playwright/test";
import { account, SAMPLE_CSV } from "./account";

// One user's path through the product, in order: each step uses what the previous one made.
test.describe.configure({ mode: "serial" });

test("upload a file, analyse it, approve the summary and check a number", async ({ page }) => {
  const { workspace } = account();
  await page.goto(`/w/${workspace}`);
  const main = page.getByRole("main");

  // Upload: the worker profiles the file, and the dataset page shows its columns.
  await page.locator("input[type=file]").first().setInputFiles(SAMPLE_CSV);
  await page.waitForURL(/\/datasets\/[0-9a-f-]{36}$/);
  await expect(main.getByRole("heading", { name: "sample_sales", level: 1 })).toBeVisible();
  await expect(main.getByText("Ready", { exact: true })).toBeVisible({ timeout: 60_000 });
  await expect(main.getByText("14 rows")).toBeVisible();
  await expect(main.getByRole("combobox", { name: "Role of revenue" })).toHaveValue("metric"); // shown as "Measure"

  // Analyse: the run page streams progress, then shows the summary and key figures.
  await main.getByRole("button", { name: "Run analysis" }).click();
  await page.waitForURL(/\/runs\/[0-9a-f-]{36}$/);
  await expect(main.getByRole("heading", { name: "Analysis", level: 1 })).toBeVisible();
  const approve = main.getByRole("button", { name: "Approve summary" });
  const complete = main.getByText("Complete", { exact: true });
  await expect(approve.or(complete)).toBeVisible({ timeout: 120_000 });

  // A summary with many unusual records waits for a person: approve it.
  if (await approve.isVisible()) {
    await approve.click();
  }
  await expect(complete).toBeVisible();
  await expect(main.getByRole("region", { name: "Key figures" })).toContainText("$604.0K");

  // Every number in the summary opens its source: the exact value and the result it came from.
  const total = main.getByRole("button", { name: "604.0K" }).first();
  await total.click();
  await expect(total).toHaveAttribute("aria-expanded", "true");
  await expect(main.getByText("kpi.total.revenue")).toBeVisible();
  await expect(main.getByRole("button", { name: "Download PDF" })).toBeVisible();
});

test("the analysis is listed on the dataset and on the Data page", async ({ page }) => {
  const { workspace } = account();
  await page.goto(`/w/${workspace}`);
  const main = page.getByRole("main");
  // The datasets table (Recent activity also links to alerts that name the file).
  const row = main.getByRole("table").getByRole("link", { name: /sample_sales/ }).first();
  await expect(row).toBeVisible();
  await row.click();
  await page.waitForURL(/\/datasets\//);
  await expect(main.getByRole("region", { name: "Analyses" })).toContainText(/complete/i);
});

test("create a dashboard", async ({ page }) => {
  const { workspace } = account();
  await page.goto(`/w/${workspace}/dashboards`);
  const main = page.getByRole("main");
  const create = main.getByRole("button", { name: "New dashboard" });
  await expect(create).toBeDisabled(); // needs a name first

  await main.getByRole("textbox", { name: "Dashboard name" }).fill("E2E revenue board");
  await create.click();
  await expect(page.getByRole("main").getByText("E2E revenue board").first()).toBeVisible();
});

test("every page in the sidebar opens", async ({ page }) => {
  const { workspace } = account();
  await page.goto(`/w/${workspace}`);
  const pages: [string, string][] = [
    ["Data sources", "Data sources"],
    ["Conversations", "Conversations"],
    ["Dashboards", "Dashboards"],
    ["Alerts", "Alerts"],
    ["Team", "Team"],
    ["AI usage", "AI usage"],
    ["API keys", "API keys"],
    ["Audit log", "Audit log"],
    ["Data", "Data"],
  ];
  const sidebar = page.getByRole("navigation", { name: "Workspace", exact: true });
  for (const [link, heading] of pages) {
    // The exact name; only Alerts adds its unread count ("Alerts 5 unread").
    await sidebar.getByRole("link", { name: new RegExp(`^${link}($| \\d)`) }).click();
    await expect(page.getByRole("main").getByRole("heading", { name: heading, level: 1 })).toBeVisible();
  }
});
