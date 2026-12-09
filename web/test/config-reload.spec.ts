import { expect, test } from "@playwright/test";

test("reloads the sidebar without discarding the chat draft", async ({
  page,
}) => {
  let busy = true;
  let reloaded = false;
  await page.route("**/api/config/reload", async (route) => {
    expect(route.request().method()).toBe("POST");
    if (busy) {
      await route.fulfill({
        status: 409,
        json: { error: "Wait for agents to finish." },
      });
      return;
    }
    reloaded = true;
    await route.fulfill({ json: { status: "ok" } });
  });
  await page.route("**/api/agents", (route) =>
    route.fulfill({ json: { agents: [reloaded ? "new agent" : "old agent"] } }),
  );
  await page.route("**/api/artifacts", (route) =>
    route.fulfill({
      json: { artifacts: reloaded ? { "new.sxpb": "(new)" } : {} },
    }),
  );
  await page.route("**/api/history", (route) =>
    route.fulfill({ json: { history: [] } }),
  );
  await page.route("**/api/health", (route) =>
    route.fulfill({ json: { user_role: "User" } }),
  );
  await page.goto("/");
  const draft = page.locator("#user-input");
  const reload = page.getByRole("button", { name: "Reload config" });
  await expect(page.getByText("old agent", { exact: true })).toBeVisible();
  await draft.fill("Still working on this");
  await reload.click();
  await expect(page.getByRole("status")).toHaveText(
    "Wait for agents to finish.",
  );
  busy = false;
  await reload.click();
  await expect(page.getByRole("status")).toHaveText("Config reloaded.");
  await expect(page.getByText("new agent", { exact: true })).toBeVisible();
  await expect(page.getByText("new.sxpb", { exact: true })).toBeVisible();
  await expect(draft).toHaveValue("Still working on this");
});
