import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { account, STATE_FILE } from "./account";

// Every page, in both themes, against WCAG 2.2 A and AA (the rules axe can check automatically).
const TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"];
const THEMES = ["light", "dark"] as const;

async function scan(page: Page, path: string, theme: (typeof THEMES)[number]) {
  await page.addInitScript((t) => localStorage.setItem("cbi-theme", t), theme);
  await page.goto(path);
  await expect(page.locator("h1:visible").first()).toBeVisible();
  await page.waitForTimeout(1200); // let charts, fonts and entrance animations settle
  const { violations } = await new AxeBuilder({ page }).withTags(TAGS).analyze();
  const report = violations.map(
    (v) =>
      `${v.impact}: ${v.id} (${v.help})\n` +
      v.nodes
        .slice(0, 5)
        .map((n) => `    ${n.target.join(" ")}\n      ${n.failureSummary?.split("\n").slice(1).join(" ")}`)
        .join("\n"),
  );
  expect(report, `${path} (${theme})`).toEqual([]);
}

test.describe("signed out", () => {
  test.use({ storageState: { cookies: [], origins: [] } });
  const PUBLIC = ["/", "/login", "/signup", "/invite/not-a-real-token", "/share/not-a-real-token"];
  for (const theme of THEMES) {
    for (const path of PUBLIC) {
      test(`${path} (${theme})`, async ({ page }) => scan(page, path, theme));
    }
  }
});

test.describe("signed in", () => {
  // The dataset, analysis and dashboard the journey created, found by following links.
  const found: Record<string, string> = {};

  test.beforeAll(async ({ browser }) => {
    const ws = `/w/${account().workspace}`;
    const context = await browser.newContext({
      storageState: STATE_FILE,
      baseURL: test.info().project.use.baseURL,
    });
    const page = await context.newPage();
    const main = page.getByRole("main");
    await page.goto(ws);
    await main.getByRole("table").getByRole("link", { name: /sample_sales/ }).first().click();
    await page.waitForURL(/\/datasets\//);
    found.dataset = new URL(page.url()).pathname;
    await main.getByRole("region", { name: "Analyses" }).getByRole("link").first().click();
    await page.waitForURL(/\/runs\//);
    found.run = new URL(page.url()).pathname;
    await page.goto(`${ws}/dashboards`);
    await main.getByRole("link", { name: "E2E revenue board" }).first().click();
    await page.waitForURL(/\/dashboards\/[0-9a-f-]{36}/);
    found.dashboard = new URL(page.url()).pathname;
    await context.close();
  });

  const PAGES = [
    "",
    "/dataset",
    "/run",
    "/sources",
    "/ask",
    "/dashboards",
    "/dashboard",
    "/alerts",
    "/alerts/notifications",
    "/team",
    "/usage",
    "/api-keys",
    "/audit",
  ];
  for (const theme of THEMES) {
    for (const p of PAGES) {
      test(`workspace${p || " home"} (${theme})`, async ({ page }) => {
        const key = p.slice(1);
        const path = found[key] ?? `/w/${account().workspace}${p}`;
        await scan(page, path, theme);
      });
    }
  }
});
