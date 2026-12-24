import { stat } from "node:fs/promises";

import { expect, test } from "@playwright/test";

const email = process.env.BROWSER_E2E_EMAIL;
const password = process.env.BROWSER_E2E_PASSWORD;
const secondEmail = process.env.BROWSER_E2E_SECOND_EMAIL;
const secondPassword = process.env.BROWSER_E2E_SECOND_PASSWORD;
const workspaceName = process.env.BROWSER_E2E_WORKSPACE_NAME;
const projectName = process.env.BROWSER_E2E_PROJECT_NAME;

if (!email || !password || !secondEmail || !secondPassword || !workspaceName || !projectName) {
  throw new Error("Synthetic browser E2E account and project environment are required.");
}

test("authenticates, uploads and reconstructs a project, downloads results, and logs out", async ({ page }) => {
  test.setTimeout(20 * 60 * 1000);

  const reconstructionStatuses = new Set<string>();
  page.on("response", (response) => {
    const url = new URL(response.url());
    if (!response.ok() || !url.pathname.startsWith("/api/") || !url.pathname.includes("/jobs/")) {
      return;
    }

    void response.json().then((payload: unknown) => {
      if (
        typeof payload === "object" && payload !== null &&
        "status" in payload && typeof payload.status === "string"
      ) {
        reconstructionStatuses.add(payload.status);
      }
    }).catch(() => undefined);
  });

  await page.goto("/");
  await expect(page).toHaveURL(/\/login$/);
  await expect(page.getByRole("heading", { name: "Sign in to ForgeStruct" })).toBeVisible();
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);

  const loginResponsePromise = page.waitForResponse((response) => {
    const request = response.request();
    return new URL(response.url()).pathname === "/api/auth/login" && request.method() === "POST";
  });
  await page.getByRole("button", { name: "Sign in" }).click();
  expect((await loginResponsePromise).status()).toBe(200);
  await expect(page).not.toHaveURL(/\/login$/);
  await expect(page.getByRole("navigation", { name: "Primary" })).toBeVisible();
  await expect(page.getByText(email, { exact: true })).toBeVisible();

  await page.getByRole("link", { name: "Projects", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Projects", exact: true }).first()).toBeVisible();
  const workspaceLink = page.getByRole("link", { name: workspaceName, exact: true });
  const workspaceHref = await workspaceLink.getAttribute("href");
  const workspaceId = workspaceHref?.match(/^\/workspaces\/([0-9a-f-]+)\/projects$/i)?.[1];
  if (!workspaceId) {
    throw new Error("The synthetic owner's workspace route did not contain an ID.");
  }
  await workspaceLink.click();
  await page.getByLabel("Project name").fill(projectName);
  await page.getByLabel("Description").fill("Disposable authenticated browser E2E project.");
  await page.getByRole("button", { name: "Create project" }).click();
  await expect(page.getByRole("status").getByText("Project created.")).toBeVisible();

  const projectCard = page.locator("li").filter({
    has: page.getByRole("link", { name: projectName, exact: true }),
  });
  await projectCard.getByRole("link", { name: "Files", exact: true }).click();
  await expect(page.getByRole("heading", { name: projectName })).toBeVisible();
  await page.getByLabel("Choose file").setInputFiles({
    name: "index.html",
    mimeType: "text/html",
    buffer: Buffer.from(
      "<!doctype html><html><head><title>Browser E2E source</title></head>" +
      "<body><main><h1>Isolated reconstruction acceptance</h1>" +
      "<form><label for='email'>Email</label><input id='email' type='email'></form>" +
      "</main></body></html>",
    ),
  });
  await page.getByRole("button", { name: "Upload" }).click();
  await expect(page.getByRole("heading", { name: "File registration" })).toBeVisible();
  await expect(page.getByText("Status: completed", { exact: true })).toBeVisible({ timeout: 120_000 });

  await page.getByRole("link", { name: "Back to project files" }).click();
  await expect(page.getByText("index.html", { exact: true })).toBeVisible();
  await page.getByRole("link", { name: "← All projects" }).click();
  const createdProject = page.locator("li").filter({
    has: page.getByRole("link", { name: projectName, exact: true }),
  });
  await createdProject.getByRole("link", { name: "Reconstruction", exact: true }).click();
  await expect(
    page.getByRole("main").getByRole("heading", { name: "Reconstruction", exact: true }),
  ).toBeVisible();
  await page.getByLabel("New session name").fill("Authenticated browser acceptance");
  await page.getByRole("button", { name: "Create session" }).click();
  await expect(page.getByText("Authenticated browser acceptance", { exact: true }).first()).toBeVisible();
  await page.getByRole("checkbox", { name: "Select index.html" }).check();
  await page.getByLabel("Run mode").selectOption("reconstruction");
  await page.getByRole("button", { name: "Start run" }).click();
  await expect(page.getByRole("heading", { name: "Reconstruction run" })).toBeVisible();

  await expect.poll(
    () => [...reconstructionStatuses].some((status) => ["queued", "running", "succeeded"].includes(status)),
    { timeout: 60_000 },
  ).toBe(true);
  await expect(page.getByText("Status: succeeded", { exact: true })).toBeVisible({ timeout: 15 * 60_000 });
  await expect.poll(() => reconstructionStatuses.has("succeeded"), { timeout: 30_000 }).toBe(true);
  await expect(page.getByRole("heading", { name: "Analysis report and reconstruction plan" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Generated revisions and output packages" })).toBeVisible();
  const generatedRevision = page.locator("article").filter({
    has: page.getByRole("heading", { name: "Generated revision 1", exact: true }),
  });
  await expect(
    generatedRevision.getByRole("button", { name: "Download generated revision" }),
  ).toBeVisible();

  const downloadPromise = page.waitForEvent("download");
  await generatedRevision.getByRole("button", { name: "Download generated revision" }).click();
  const download = await downloadPromise;
  expect(download.suggestedFilename()).toMatch(/\.zip$/i);
  const downloadPath = await download.path();
  expect(downloadPath).not.toBeNull();
  expect((await stat(downloadPath as string)).size).toBeGreaterThan(0);

  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page).toHaveURL(/\/login$/);
  await expect(page.getByRole("heading", { name: "Sign in to ForgeStruct" })).toBeVisible();

  await page.getByLabel("Email").fill(secondEmail);
  await page.getByLabel("Password").fill(secondPassword);
  const secondLoginResponsePromise = page.waitForResponse((response) => {
    const request = response.request();
    return new URL(response.url()).pathname === "/api/auth/login" && request.method() === "POST";
  });
  await page.getByRole("button", { name: "Sign in" }).click();
  const secondLoginResponse = await secondLoginResponsePromise;
  expect(secondLoginResponse.status()).toBe(200);
  const secondLoginPayload = (await secondLoginResponse.json()) as { access_token?: unknown };
  if (typeof secondLoginPayload.access_token !== "string") {
    throw new Error("The isolated second synthetic user did not receive an access token.");
  }
  await expect(page.getByText(secondEmail, { exact: true })).toBeVisible();

  const crossTenantStatuses = await page.evaluate(
    async ({ workspaceId: ownerWorkspaceId, accessToken }) => {
      const request = async (targetWorkspaceId: string): Promise<number> => {
        const response = await fetch(`/api/workspaces/${targetWorkspaceId}/projects`, {
          headers: { Authorization: `Bearer ${accessToken}` },
        });
        return response.status;
      };
      return Promise.all([
        request(ownerWorkspaceId),
        request("00000000-0000-4000-8000-000000000001"),
      ]);
    },
    { workspaceId, accessToken: secondLoginPayload.access_token },
  );
  expect(crossTenantStatuses).toEqual([404, 404]);

  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page).toHaveURL(/\/login$/);
  const unauthorizedResponse = await page.evaluate(async () => {
    const response = await fetch("/api/workspaces");
    return response.status;
  });
  expect(unauthorizedResponse).toBe(401);
  await page.goto("/projects");
  await expect(page).toHaveURL(/\/login$/);
});