/**
 * Visits built projects through their own `npm run preview` in a real browser.
 *
 * Usage: node benchmarks/generated-preview-check.mjs <projects.json> <results.json> [screenshots]
 *
 * A visit opens an address directly, as a bookmark or a reload does, then follows its steps. After
 * each of them the page must show its text, load all its images, and report no error. Every visited
 * address must be answered with the app itself, never with a source file of the same name.
 */
import { spawn } from "node:child_process";
import { readFile, writeFile } from "node:fs/promises";
import { createServer } from "node:net";
import { join } from "node:path";

import { chromium } from "@playwright/test";

const START_TIMEOUT_MS = 30_000;
const STEP_TIMEOUT_MS = 5_000;

async function freePort() {
  const server = createServer();
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const { port } = server.address();
  await new Promise((resolve) => server.close(resolve));
  return port;
}

async function startPreview(project) {
  const port = await freePort();
  const command = ["run", "preview", "--", "--host", "127.0.0.1", "--port", String(port), "--strictPort"];
  // Its own process group, so that stopping npm also stops the server that npm started.
  const server = spawn("npm", command, { cwd: project, stdio: "ignore", detached: true });
  const origin = `http://127.0.0.1:${port}`;
  const stop = () => {
    try {
      process.kill(-server.pid, "SIGTERM");
    } catch {
      // The server has already stopped.
    }
  };
  const deadline = Date.now() + START_TIMEOUT_MS;
  while (Date.now() < deadline) {
    if (await fetch(origin).then(() => true, () => false)) return { origin, stop };
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  stop();
  throw new Error("The preview server did not start.");
}

function scope(page, step) {
  return step.frame ? page.frameLocator("iframe") : page.locator("body");
}

async function verify(page, step, label, result) {
  const check = async (description, attempt) => {
    result.checks += 1;
    try {
      await attempt();
    } catch (error) {
      result.problems.push(`${label}: ${description} (${String(error.message).split("\n")[0]})`);
    }
  };
  for (const text of [step.shows ?? []].flat()) {
    await check(`does not show ${JSON.stringify(text)}`, () =>
      scope(page, step).getByText(text).first().waitFor({ timeout: STEP_TIMEOUT_MS }),
    );
  }
  for (const text of [step.hides ?? []].flat()) {
    await check(`shows ${JSON.stringify(text)}`, async () => {
      if (await scope(page, step).getByText(text).count()) throw new Error("found");
    });
  }
  if (step.address) {
    await check("has another address", async () => {
      const { pathname, search, hash } = new URL(page.url());
      const address = decodeURIComponent(pathname + search + hash);
      if (address !== step.address) throw new Error(address);
    });
  }
  if (step.images !== undefined) {
    await check("did not load its images", async () => {
      await page.waitForLoadState("networkidle");
      const widths = await scope(page, step)
        .locator("img")
        .evaluateAll((images) => images.map((image) => image.naturalWidth));
      const loaded = widths.filter((width) => width > 1).length;
      if (loaded !== step.images || widths.length !== step.images) {
        throw new Error(`${loaded} of ${widths.length} loaded, ${step.images} expected`);
      }
    });
  }
}

async function visitPage(browser, origin, visit, result, picture) {
  // Every address that is not a published file gets the app. A source page at that address would
  // look right, but it would take the place of the generated page.
  const [served, app] = await Promise.all(
    [visit.open, "/"].map((path) => fetch(origin + path).then((response) => response.text())),
  );
  result.checks += 1;
  if (served !== app) result.problems.push(`${visit.open}: serves a source file, not the app`);
  if (visit.not_served) return;
  const page = await browser.newPage({ deviceScaleFactor: 2, viewport: { width: 900, height: 500 } });
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  page.on("console", (message) => message.type() === "error" && errors.push(message.text()));
  await page.goto(origin + visit.open, { waitUntil: "networkidle" });
  await verify(page, visit, visit.open, result);
  for (const step of visit.steps ?? []) {
    const label = `${visit.open}, click ${JSON.stringify(step.click)}`;
    const target = scope(page, visit).locator("a, button").filter({ hasText: step.click }).first();
    try {
      await target.click({ timeout: STEP_TIMEOUT_MS });
    } catch (error) {
      result.problems.push(`${label}: ${String(error.message).split("\n")[0]}`);
      break;
    }
    await verify(page, { frame: visit.frame, ...step }, label, result);
  }
  if (picture) await page.screenshot({ path: picture });
  result.checks += 1;
  // A page kept as its source document is inert on purpose, and the browser reports that.
  const unexpected = errors.filter((error) => !(visit.frame && error.startsWith("Blocked script execution")));
  if (unexpected.length) result.problems.push(`${visit.open}: ${unexpected.join("; ")}`);
  await page.close();
}

const [projectsPath, resultsPath, screenshots] = process.argv.slice(2);
const projects = JSON.parse(await readFile(projectsPath, "utf8"));
const channel = process.env.RECONSTRUCTION_BENCHMARK_BROWSER_CHANNEL;
const browser = await chromium.launch(channel ? { channel } : {});
const results = {};
try {
  for (const { case_id: caseId, project, visits } of projects) {
    const result = (results[caseId] = { checks: 0, problems: [] });
    const { origin, stop } = await startPreview(project);
    try {
      for (const [index, visit] of visits.entries()) {
        const picture = screenshots && join(screenshots, `${caseId}-${index + 1}.png`);
        await visitPage(browser, origin, visit, result, picture);
      }
    } finally {
      stop();
    }
  }
  await writeFile(resultsPath, JSON.stringify({ version: browser.version(), results }, null, 2));
} finally {
  await browser.close();
}
