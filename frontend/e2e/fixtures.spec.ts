import { randomUUID } from "node:crypto";
import { expect, test } from "@playwright/test";

test("public fixture streams the review and citations at mobile width", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const pageErrors: string[] = [];
  page.on("pageerror", (error) => pageErrors.push(error.message));

  await page.goto("/");
  await page.getByRole("button", { name: "Run sample", exact: true }).click();
  const timeline = page.getByRole("list", { name: "Execution events", exact: true });
  await expect(timeline.getByText("Run completed", { exact: true })).toBeVisible();
  await expect(timeline.getByText("research to draft · hop 1", { exact: true })).toBeVisible();
  await expect(timeline.getByText("draft to review · hop 2", { exact: true })).toBeVisible();
  const sources = page.getByRole("complementary", { name: "Cited sources" });
  await expect(sources.getByText("cache-aside", { exact: true })).toBeVisible();
  await expect(sources.getByText("write-through", { exact: true })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
  expect(pageErrors).toEqual([]);
});

test("operator can review and approve a fixture using an in-memory credential", async ({ page }) => {
  await page.goto("/operator");
  const token = page.getByLabel("Operator token");
  const unlock = page.getByRole("button", { name: "Unlock console" });
  await token.fill("incorrect-browser-test-token");
  await unlock.click();
  await expect(page.getByRole("alert").filter({ hasText: "Operator authentication failed" })).toBeVisible();

  await token.fill(process.env.AGENTMESH_E2E_OPERATOR_TOKEN!);
  await unlock.click();
  await page.getByRole("button", { name: "Start approval sample" }).click();
  const status = page.getByRole("status").filter({ hasText: "Awaiting approval" });
  await expect(status).toBeVisible();
  await page.getByText("Agent handoffs (3)", { exact: true }).click();
  const handoffs = page.getByRole("list", { name: "Agent handoffs", exact: true });
  await expect(handoffs.getByRole("listitem")).toHaveCount(3);
  await page.getByRole("button", { name: "Approve and publish" }).click();
  await expect(page.getByRole("status").filter({ hasText: "Succeeded" })).toBeVisible();
  await expect(page.getByText("cache-aside, write-through", { exact: true })).toBeVisible();
  await page.reload();
  await expect(token).toBeVisible();
  expect(await page.evaluate(() => [localStorage.length, sessionStorage.length])).toEqual([0, 0]);
});

test("builder rejects a cycle and runs a saved parallel MCP workflow", async ({ page }) => {
  const workflowId = `browser-catalog-${randomUUID()}`;
  const title = "Browser catalog comparison";
  await page.goto("/builder");
  const unlock = async () => {
    await page.getByLabel("Operator token").fill(process.env.AGENTMESH_E2E_OPERATOR_TOKEN!);
    await page.getByRole("button", { name: "Unlock builder" }).click();
  };
  await unlock();
  await page.getByLabel("Template", { exact: true }).selectOption("builtin/parallel-catalog");
  await page.getByLabel("Workflow title").fill(title);
  await page.getByLabel("Workflow ID").fill(workflowId);
  await page.getByLabel("From", { exact: true }).selectOption("evidence");
  await page.getByLabel("To", { exact: true }).selectOption("cache-aside");
  await page.getByRole("button", { name: "Add dependency" }).click();
  const validate = page.getByRole("button", { name: "Validate", exact: true });
  await validate.click();
  await expect(page.getByRole("alert").filter({ hasText: "contains a cycle" })).toBeVisible();
  await page.getByRole("button", { name: "Remove dependency Collect evidence to Primary strategy" }).click();
  await page.getByLabel("Publish as template").check();
  await validate.click();
  await expect(page.getByText("Graph is valid.", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Save version" }).click();
  await expect(page.getByText("Saved version 1 and published its template.", { exact: true })).toBeVisible();

  await page.getByRole("button", { name: "Run version 1" }).click();
  await expect(page.getByText("2 catalog sources collected", { exact: true })).toBeVisible();
  await page.getByText("Execution events (13)", { exact: true }).click();
  const lineage = page.getByRole("list", { name: "Agent handoffs", exact: true });
  await expect(lineage.getByText("cache-aside to evidence · hop 1", { exact: true })).toBeVisible();
  await expect(lineage.getByText("write-through to evidence · hop 1", { exact: true })).toBeVisible();

  await page.reload();
  await unlock();
  await page.getByLabel("Saved version").selectOption(`${workflowId}/1`);
  await expect(page.getByLabel("Workflow title")).toHaveValue(title);
});
