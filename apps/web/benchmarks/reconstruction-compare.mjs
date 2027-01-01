/**
 * Compares a source site with its reconstruction in a real browser.
 *
 * Usage: node benchmarks/reconstruction-compare.mjs <cases.json> <results.json>
 *
 * The protocol is the same for every case and knows nothing about any of them. It opens each page,
 * uses every visible control in order, follows every internal link, and after each step compares
 * what a person or a script could observe. A difference is reported, never tolerated by name.
 */
import { createServer } from "node:http";
import { readFile, stat, writeFile } from "node:fs/promises";
import { extname, join, normalize, sep } from "node:path";

import { chromium } from "@playwright/test";

const MAX_STEPS = 40;
const MAX_REPORTED_DIFFERENCES = 10;
const CONTENT_TYPES = {
  ".css": "text/css",
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript",
  ".json": "application/json",
  ".mjs": "text/javascript",
  ".png": "image/png",
  ".svg": "image/svg+xml",
};

async function serve(root, { fallback }) {
  const server = createServer(async (request, response) => {
    const path = decodeURIComponent(new URL(request.url, "http://localhost").pathname);
    const file = normalize(join(root, path.endsWith("/") ? `${path}index.html` : path));
    const inside = file.startsWith(normalize(root) + sep);
    const found = inside && (await stat(file).catch(() => null))?.isFile();
    const served = found ? file : fallback ? join(root, "index.html") : null;
    if (served === null) {
      response.writeHead(404).end();
      return;
    }
    response.writeHead(200, {
      "content-type": CONTENT_TYPES[extname(served)] ?? "application/octet-stream",
    });
    response.end(await readFile(served));
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  return { origin: `http://127.0.0.1:${server.address().port}`, close: () => server.close() };
}

/** Runs in the page. React's wrapper and the elements that only load resources are left out. */
function observe() {
  const ignored = new Set(["SCRIPT", "STYLE", "LINK", "NOSCRIPT", "TEMPLATE"]);
  const elements = [];
  const visit = (element, depth) => {
    if (ignored.has(element.tagName)) return;
    const isMount = element.id === "root" && getComputedStyle(element).display === "contents";
    if (!isMount) {
      const style = getComputedStyle(element);
      const box = element.getBoundingClientRect();
      const text = Array.from(element.childNodes)
        .filter((node) => node.nodeType === Node.TEXT_NODE)
        .map((node) => node.data.replace(/\s+/g, " ").trim())
        .filter(Boolean)
        .join("|");
      elements.push({
        element: `${depth}:${element.localName}#${element.id}.${Array.from(element.classList).sort().join(".")}`,
        text,
        state: [
          element.value,
          element.checked,
          element.disabled,
          element.hidden,
          element.open,
          element.getAttribute("role"),
          element.getAttribute("aria-expanded"),
          element.getAttribute("aria-selected"),
          element.localName === "img" && `${element.naturalWidth}x${element.naturalHeight}`,
        ]
          .map(String)
          .join(","),
        style: [
          style.display,
          style.color,
          style.backgroundColor,
          style.backgroundImage === "none" ? "none" : "image",
          style.fontFamily,
          style.fontSize,
          style.fontWeight,
          style.textDecorationLine,
        ].join(";"),
        box: [box.x, box.y, box.width, box.height].map(Math.round).join(","),
      });
    }
    for (const child of element.children) visit(child, isMount ? depth : depth + 1);
  };
  visit(document.body, 0);
  return {
    title: document.title,
    language: document.documentElement.lang,
    rootClass: document.documentElement.className,
    address: location.search + location.hash,
    storage: JSON.stringify(Object.entries(localStorage).sort()),
    elements,
  };
}

const CONTROLS =
  "button, input, select, textarea, summary, a[href^='#'], [onclick]:not(button, input, a)";

async function act(page, step) {
  const controls = page.locator(CONTROLS).filter({ visible: true });
  if (step >= (await controls.count())) return null;
  const control = controls.nth(step);
  const { tag, type, disabled } = await control.evaluate((element) => ({
    tag: element.localName,
    type: element.type ?? "",
    disabled: Boolean(element.disabled),
  }));
  if (disabled) return `${tag} ${step} is disabled`;
  if (tag === "select") {
    const count = await control.locator("option").count();
    await control.selectOption({ index: count - 1 });
  } else if (tag === "textarea" || (tag === "input" && !["checkbox", "radio", "button", "submit", "reset", "file", "range", "color"].includes(type))) {
    const samples = { email: "person@example.com", number: "7", date: "2026-01-02", tel: "5550100" };
    await control.fill(samples[type] ?? "Sample text");
  } else {
    await control.click();
  }
  return `${tag}[${type}] ${step}`;
}

async function open(context, url) {
  const page = await context.newPage();
  const events = [];
  page.on("pageerror", (error) => events.push(`error: ${error.message}`));
  page.on("dialog", (dialog) => {
    events.push(`${dialog.type()}: ${dialog.message()}`);
    void dialog.accept();
  });
  await page.goto(url, { waitUntil: "networkidle" });
  return { page, events };
}

async function settle(page) {
  await page.waitForLoadState("networkidle");
  await page.waitForTimeout(50);
}

function compare(label, source, rebuilt, result) {
  const check = (name, expected, actual) => {
    result.checks += 1;
    if (expected === actual) return;
    result.differences += 1;
    if (result.examples.length < MAX_REPORTED_DIFFERENCES) {
      result.examples.push({ step: label, what: name, source: expected, rebuilt: actual });
    }
  };
  for (const key of ["title", "language", "rootClass", "address", "storage", "events"]) {
    check(key, source[key], rebuilt[key]);
  }
  check("element count", source.elements.length, rebuilt.elements.length);
  const shared = Math.min(source.elements.length, rebuilt.elements.length);
  for (let index = 0; index < shared; index += 1) {
    for (const key of ["element", "text", "state", "style", "box"]) {
      const name = `${key} of ${source.elements[index].element}`;
      check(name, source.elements[index][key], rebuilt.elements[index][key]);
    }
  }
}

async function snapshot({ page, events }) {
  return { ...(await page.evaluate(observe)), events: events.join("\n") };
}

async function comparePage(browser, origins, pagePath, routes, result) {
  const contexts = await Promise.all([browser.newContext(), browser.newContext()]);
  try {
    for (const context of contexts) {
      await context.addInitScript(() => {
        let seed = 7;
        Math.random = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
      });
    }
    const urls = [`${origins.source}/${pagePath}`, `${origins.rebuilt}${routes[pagePath]}`];
    let pages = await Promise.all(contexts.map((context, index) => open(context, urls[index])));
    compare(`${pagePath}: open`, ...(await Promise.all(pages.map(snapshot))), result);

    for (let step = 0; step < MAX_STEPS; step += 1) {
      const before = pages.map(({ page }) => page.url());
      const actions = await Promise.all(pages.map(({ page }) => act(page, step)));
      result.checks += 1;
      if (actions[0] !== actions[1]) {
        result.differences += 1;
        result.examples.push({ step, what: "action", source: actions[0], rebuilt: actions[1] });
        break;
      }
      if (actions[0] === null) break;
      result.steps += 1;
      await Promise.all(pages.map(({ page }) => settle(page)));
      compare(`${pagePath}: ${actions[0]}`, ...(await Promise.all(pages.map(snapshot))), result);
      const left = pages.map(({ page }, index) => page.url().split("#")[0] !== before[index].split("#")[0]);
      if (left[0] || left[1]) {
        await Promise.all(pages.map(({ page }) => page.close()));
        pages = await Promise.all(contexts.map((context, index) => open(context, urls[index])));
      }
    }

    await Promise.all(pages.map(({ page }) => page.close()));
    pages = await Promise.all(contexts.map((context, index) => open(context, urls[index])));
    const links = pages.map(({ page }) => page.locator("a[href]:not([href^='#'])").filter({ visible: true }));
    const count = await links[0].count();
    for (let index = 0; index < count; index += 1) {
      const target = await links[0].nth(index).evaluate((link) => link.href);
      if (!target.startsWith(origins.source)) continue;
      await Promise.all(links.map((link) => link.nth(index).click()));
      await Promise.all(pages.map(({ page }) => settle(page)));
      result.steps += 1;
      compare(`${pagePath}: link ${index}`, ...(await Promise.all(pages.map(snapshot))), result);
      await Promise.all(pages.map(({ page }, side) => page.goto(urls[side], { waitUntil: "networkidle" })));
    }
  } finally {
    await Promise.all(contexts.map((context) => context.close()));
  }
}

async function runCase(browser, testCase) {
  const started = performance.now();
  const result = { case_id: testCase.case_id, strategy: testCase.strategy, steps: 0, checks: 0, differences: 0, examples: [] };
  const source = await serve(testCase.source_root, { fallback: false });
  const rebuilt = await serve(testCase.rebuilt_root, { fallback: true });
  try {
    for (const pagePath of Object.keys(testCase.routes)) {
      await comparePage(browser, { source: source.origin, rebuilt: rebuilt.origin }, pagePath, testCase.routes, result);
    }
  } catch (error) {
    result.differences += 1;
    result.examples.push({ what: "comparison stopped", source: "", rebuilt: String(error.message).slice(0, 500) });
  } finally {
    source.close();
    rebuilt.close();
  }
  return { ...result, duration_ms: Math.round(performance.now() - started) };
}

const [casesPath, resultsPath] = process.argv.slice(2);
const cases = JSON.parse(await readFile(casesPath, "utf8"));
const channel = process.env.RECONSTRUCTION_BENCHMARK_BROWSER_CHANNEL;
const browser = await chromium.launch(channel ? { channel } : {});
try {
  const results = await Promise.all(cases.map((testCase) => runCase(browser, testCase)));
  await writeFile(resultsPath, JSON.stringify({ browser: browser.version(), results }, null, 2));
} finally {
  await browser.close();
}
