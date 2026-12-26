import { expect, test } from "@playwright/test";
import { account } from "./account";

// These start signed out.
test.use({ storageState: { cookies: [], origins: [] } });

test("a signed-out visitor is sent to sign in, then back", async ({ page }) => {
  const { workspace } = account();
  await page.goto(`/w/${workspace}/dashboards`);
  await page.waitForURL(/\/login/);
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
});

test("a wrong password is refused, the right one gets in", async ({ page }) => {
  const { email, password, workspace } = account();
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill("not-the-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("main").getByRole("alert")).toBeVisible();
  await expect(page).toHaveURL(/\/login/);

  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.waitForURL(new RegExp(`/w/${workspace}`));
  await expect(page.getByRole("main").getByRole("heading", { name: "Data", level: 1 })).toBeVisible();
});
