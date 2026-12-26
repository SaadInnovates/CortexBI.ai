import { expect, test as setup } from "@playwright/test";
import { mkdirSync, writeFileSync } from "node:fs";
import { ACCOUNT_FILE, AUTH_DIR, STATE_FILE } from "./account";

setup("sign up a fresh account", async ({ page }) => {
  const email = `e2e-${Date.now()}@example.com`;
  const password = "correct-horse-battery";

  await page.goto("/signup");
  await expect(page.getByRole("heading", { name: "Create your account" })).toBeVisible();
  await page.getByLabel("Name").fill("E2E Tester");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Create account" }).click();

  // A new account gets a workspace of its own and lands on its empty Data page.
  await page.waitForURL(/\/w\/[0-9a-f-]{36}$/);
  await expect(page.getByRole("heading", { name: "Start with a file" })).toBeVisible();
  const workspace = new URL(page.url()).pathname.split("/")[2];

  mkdirSync(AUTH_DIR, { recursive: true });
  writeFileSync(ACCOUNT_FILE, JSON.stringify({ email, password, workspace }));
  await page.context().storageState({ path: STATE_FILE });
});
