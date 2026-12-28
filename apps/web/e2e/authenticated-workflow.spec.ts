import { mkdir, mkdtemp, rm, stat, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { expect, test, type Page } from "@playwright/test";

const email = process.env.BROWSER_E2E_EMAIL;
const password = process.env.BROWSER_E2E_PASSWORD;
const secondEmail = process.env.BROWSER_E2E_SECOND_EMAIL;
const secondPassword = process.env.BROWSER_E2E_SECOND_PASSWORD;
const workspaceName = process.env.BROWSER_E2E_WORKSPACE_NAME;
const projectName = process.env.BROWSER_E2E_PROJECT_NAME;

if (!email || !password || !secondEmail || !secondPassword || !workspaceName || !projectName) {
  throw new Error("Synthetic browser E2E account and project environment are required.");
}

async function registerTransformationAsset(
  page: Page,
  projectId: string,
  accessToken: string,
  filename: string,
  mediaType: string,
  contents: Buffer,
): Promise<{ assetId: string; registrationId: string }> {
  const registration = await page.evaluate(async ({
    targetProjectId,
    token,
    targetFilename,
    targetMediaType,
    contentBase64,
  }) => {
    const binary = atob(contentBase64);
    const bytes = Uint8Array.from(binary, (character) => character.charCodeAt(0));
    const formData = new FormData();
    formData.append("upload", new File([bytes], targetFilename, { type: targetMediaType }));
    const response = await fetch(`/api/projects/${targetProjectId}/files`, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${token}`,
        "Idempotency-Key": crypto.randomUUID(),
      },
      body: formData,
    });
    return {
      status: response.status,
      payload: await response.json() as { id?: unknown },
    };
  }, {
    targetProjectId: projectId,
    token: accessToken,
    targetFilename: filename,
    targetMediaType: mediaType,
    contentBase64: contents.toString("base64"),
  });
  expect(registration.status).toBe(202);
  if (typeof registration.payload.id !== "string") {
    throw new Error(`Registration did not return an ID for ${filename}.`);
  }
  const registrationId = registration.payload.id;
  await expect.poll(async () => page.evaluate(async ({ targetProjectId, targetRegistrationId, token }) => {
    const response = await fetch(
      `/api/projects/${targetProjectId}/file-registrations/${targetRegistrationId}`,
      { headers: { Authorization: `Bearer ${token}` } },
    );
    if (!response.ok) {
      return `HTTP ${response.status}`;
    }
    const payload = await response.json() as { status?: unknown };
    return typeof payload.status === "string" ? payload.status : "invalid";
  }, { targetProjectId: projectId, targetRegistrationId: registrationId, token: accessToken }), {
    timeout: 120_000,
  }).toBe("completed");

  const listing = await page.evaluate(async ({ targetProjectId, token }) => {
    const response = await fetch(`/api/projects/${targetProjectId}/files`, {
      headers: { Authorization: `Bearer ${token}` },
    });
    return {
      status: response.status,
      payload: await response.json() as { items?: Array<{ id?: unknown; original_filename?: unknown }> },
    };
  }, { targetProjectId: projectId, token: accessToken });
  expect(listing.status).toBe(200);
  const assetId = listing.payload.items?.find((item) => item.original_filename === filename)?.id;
  if (typeof assetId !== "string") {
    throw new Error(`Registered asset ${filename} was not listed in its project.`);
  }
  return { assetId, registrationId };
}

async function uploadFolder(page: Page): Promise<void> {
  const parent = await mkdtemp(join(tmpdir(), "forgestruct-e2e-"));
  try {
    for (const site of ["north", "south"]) {
      await mkdir(join(parent, "survey", site), { recursive: true });
      await writeFile(join(parent, "survey", site, "readings.txt"), `Readings of the ${site} site.`);
    }
    await page.getByLabel("Select a folder").setInputFiles(join(parent, "survey"));
    await page.getByRole("button", { name: "Upload 2 files" }).click();
    await expect(page.getByText(/^2 of 2 files uploaded\./)).toBeVisible({ timeout: 60_000 });
  } finally {
    await rm(parent, { recursive: true });
  }
  await page.getByRole("link", { name: "View batch" }).click();
  await expect(page.getByRole("heading", { name: "survey", exact: true })).toBeVisible();
  const registrations = page.getByRole("list", { name: "File registrations" });
  for (const site of ["north", "south"]) {
    const item = registrations.getByRole("listitem").filter({ hasText: `survey/${site}/readings.txt` });
    await expect(item.getByText("completed", { exact: true })).toBeVisible({ timeout: 120_000 });
    await expect(item).toContainText("No malware found");
  }
}

/** The scanner is real; its harmless test file is joined here so that nobody's antivirus reacts. */
async function uploadMalwareAndDiscard(
  page: Page,
  projectId: string,
  accessToken: string,
): Promise<void> {
  const eicar = ["X5O!P%@AP[4\\PZX54(P^)7CC)7}", "$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!", "$H+H*"].join("");
  await page.getByLabel("Select several files").setInputFiles([
    { name: "harmless.txt", mimeType: "text/plain", buffer: Buffer.from("A harmless neighbour.") },
    { name: "infected.txt", mimeType: "text/plain", buffer: Buffer.from(eicar) },
  ]);
  await page.getByRole("button", { name: "Upload 2 files" }).click();
  await page.getByRole("link", { name: "View batch" }).click();
  const registrations = page.getByRole("list", { name: "File registrations" });
  const infected = registrations.getByRole("listitem").filter({ hasText: "infected.txt" });
  await expect(infected.getByText("quarantined", { exact: true })).toBeVisible({ timeout: 120_000 });
  await expect(infected).toContainText("Malware found: Eicar");
  await expect(
    registrations.getByRole("listitem").filter({ hasText: "harmless.txt" })
      .getByText("completed", { exact: true }),
  ).toBeVisible({ timeout: 120_000 });

  const listing = await page.evaluate(async ({ targetProjectId, token }) => {
    const response = await fetch(`/api/projects/${targetProjectId}/files`, {
      headers: { Authorization: `Bearer ${token}` },
    });
    const payload = await response.json() as { items: Array<{ original_filename: string }> };
    return payload.items.map((item) => item.original_filename);
  }, { targetProjectId: projectId, token: accessToken });
  expect(listing).toContain("harmless.txt");
  expect(listing).not.toContain("infected.txt");

  await infected.getByRole("button", { name: "Discard infected.txt" }).click();
  await page.getByLabel(/^Reason/).fill("Browser acceptance");
  await page.getByRole("button", { name: "Discard permanently" }).click();
  await expect(infected.getByText("discarded", { exact: true })).toBeVisible();
  await infected.getByRole("link", { name: "infected.txt" }).click();
  await expect(page.getByRole("heading", { name: "Decisions" })).toBeVisible();
  await expect(page.getByText("Browser acceptance")).toBeVisible();
}

async function anonymousUploadStatus(
  page: Page,
  projectId: string,
  sizeBytes: number,
): Promise<number> {
  const response = await page.context().request.post(`/api/projects/${projectId}/files`, {
    headers: { "Idempotency-Key": crypto.randomUUID() },
    multipart: {
      upload: { name: "anonymous.txt", mimeType: "text/plain", buffer: Buffer.alloc(sizeBytes, "x") },
    },
  });
  return response.status();
}

async function waitForProcessingOperation(
  page: Page,
  operationId: string,
  accessToken: string,
): Promise<void> {
  await expect.poll(async () => page.evaluate(async ({ targetOperationId, token }) => {
    const response = await fetch(`/api/processing-operations/${targetOperationId}`, {
      headers: { Authorization: `Bearer ${token}` },
    });
    if (!response.ok) {
      return `HTTP ${response.status}`;
    }
    const payload = await response.json() as { status?: unknown };
    return typeof payload.status === "string" ? payload.status : "invalid";
  }, { targetOperationId: operationId, token: accessToken }), { timeout: 120_000 }).toBe("completed");
}

async function extractFirstXlsxWorksheet(
  page: Page,
  fileAssetId: string,
  accessToken: string,
): Promise<string> {
  const admission = await page.evaluate(async ({ assetId, token }) => {
    const response = await fetch(`/api/files/${assetId}/xlsx-extraction`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
    });
    return {
      status: response.status,
      payload: await response.json() as { id?: unknown },
    };
  }, { assetId: fileAssetId, token: accessToken });
  expect(admission.status).toBe(202);
  if (typeof admission.payload.id !== "string") {
    throw new Error("XLSX extraction did not return a processing operation ID.");
  }
  await waitForProcessingOperation(page, admission.payload.id, accessToken);

  const extraction = await page.evaluate(async ({ assetId, token }) => {
    const response = await fetch(`/api/files/${assetId}/xlsx-extraction`, {
      headers: { Authorization: `Bearer ${token}` },
    });
    return {
      status: response.status,
      payload: await response.json() as { worksheets?: Array<{ id?: unknown }> },
    };
  }, { assetId: fileAssetId, token: accessToken });
  expect(extraction.status).toBe(200);
  const worksheetId = extraction.payload.worksheets?.[0]?.id;
  if (typeof worksheetId !== "string") {
    throw new Error("XLSX extraction did not return a worksheet ID.");
  }
  return worksheetId;
}

async function runAndVerifyTransformation(
  page: Page,
  sourceAssetId: string,
  route: string,
  requestBody: Record<string, unknown>,
  accessToken: string,
  expectedMediaType: string,
  expectedText: string | null,
): Promise<string> {
  const admission = await page.evaluate(async ({ fileAssetId, routeSuffix, payload, token }) => {
    const response = await fetch(`/api/files/${fileAssetId}/${routeSuffix}`, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${token}`,
        "Content-Type": "application/json",
        "Idempotency-Key": crypto.randomUUID(),
      },
      body: JSON.stringify(payload),
    });
    return {
      status: response.status,
      payload: await response.json() as { id?: unknown; processing_operation_id?: unknown },
    };
  }, { fileAssetId: sourceAssetId, routeSuffix: route, payload: requestBody, token: accessToken });
  expect(admission.status).toBe(202);
  if (typeof admission.payload.id !== "string"
    || typeof admission.payload.processing_operation_id !== "string") {
    throw new Error(`Transformation ${route} did not return persisted operation IDs.`);
  }
  const transformationId = admission.payload.id;
  await waitForProcessingOperation(page, admission.payload.processing_operation_id, accessToken);

  const transformationStatus = await page.evaluate(async ({ fileAssetId, routeSuffix, id, token }) => {
    const response = await fetch(`/api/files/${fileAssetId}/${routeSuffix}/${id}`, {
      headers: { Authorization: `Bearer ${token}` },
    });
    return {
      status: response.status,
      payload: await response.json() as {
        processing_operation_status?: unknown;
        output_file_asset?: {
          id?: unknown;
          status?: unknown;
          declared_media_type?: unknown;
        } | null;
      },
    };
  }, { fileAssetId: sourceAssetId, routeSuffix: route, id: transformationId, token: accessToken });
  expect(transformationStatus.status).toBe(200);
  expect(transformationStatus.payload.processing_operation_status).toBe("completed");
  expect(transformationStatus.payload.output_file_asset?.status).toBe("available");
  expect(transformationStatus.payload.output_file_asset?.declared_media_type).toBe(expectedMediaType);

  const downloadedOutput = await page.evaluate(async ({ fileAssetId, routeSuffix, id, token, decodeText }) => {
    const response = await fetch(`/api/files/${fileAssetId}/${routeSuffix}/${id}/content`, {
      headers: { Authorization: `Bearer ${token}` },
    });
    const bytes = new Uint8Array(await response.arrayBuffer());
    return {
      status: response.status,
      mediaType: response.headers.get("content-type")?.split(";")[0] ?? null,
      byteLength: bytes.byteLength,
      text: decodeText ? new TextDecoder().decode(bytes) : null,
    };
  }, {
    fileAssetId: sourceAssetId,
    routeSuffix: route,
    id: transformationId,
    token: accessToken,
    decodeText: expectedText !== null,
  });
  expect(downloadedOutput.status).toBe(200);
  expect(downloadedOutput.mediaType).toBe(expectedMediaType);
  expect(downloadedOutput.byteLength).toBeGreaterThan(0);
  if (expectedText !== null) {
    expect(downloadedOutput.text).toContain(expectedText);
  }
  const outputAssetId = transformationStatus.payload.output_file_asset?.id;
  if (typeof outputAssetId !== "string") {
    throw new Error(`Transformation ${route} did not publish an output file asset.`);
  }
  return outputAssetId;
}

test("authenticates, verifies file roles and purge, and executes all registered transformations", async ({
  page,
  browser,
}) => {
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
  const loginResponse = await loginResponsePromise;
  expect(loginResponse.status()).toBe(200);
  const loginPayload = (await loginResponse.json()) as { access_token?: unknown };
  if (typeof loginPayload.access_token !== "string") {
    throw new Error("The synthetic owner did not receive an access token.");
  }
  const ownerAccessToken = loginPayload.access_token;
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
  const projectFilesHref = await projectCard.getByRole("link", { name: "Files", exact: true })
    .getAttribute("href");
  const projectId = projectFilesHref?.match(
    /^\/workspaces\/[0-9a-f-]+\/projects\/([0-9a-f-]+)\/files$/i,
  )?.[1];
  if (!projectId) {
    throw new Error("The synthetic project route did not contain an ID.");
  }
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
  await expect(page.getByRole("rowheader", { name: "index.html" })).toBeVisible();
  await page.getByLabel("Choose file").setInputFiles({
    name: "private-notes.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("Private cross-account extraction result."),
  });
  const registrationResponsePromise = page.waitForResponse((response) => {
    const request = response.request();
    return new URL(response.url()).pathname === `/api/projects/${projectId}/files`
      && request.method() === "POST";
  });
  await page.getByRole("button", { name: "Upload" }).click();
  const registrationResponse = await registrationResponsePromise;
  expect(registrationResponse.status()).toBe(202);
  const registrationPayload = (await registrationResponse.json()) as { id?: unknown };
  if (typeof registrationPayload.id !== "string") {
    throw new Error("The synthetic TXT registration did not return an ID.");
  }
  const registrationId = registrationPayload.id;
  await expect(page.getByRole("heading", { name: "File registration" })).toBeVisible();
  await expect(page.getByText("Status: completed", { exact: true })).toBeVisible({ timeout: 120_000 });
  await page.getByRole("link", { name: "Back to project files" }).click();
  const fileListing = await page.evaluate(async ({ targetProjectId, accessToken }) => {
    const response = await fetch(`/api/projects/${targetProjectId}/files`, {
      headers: { Authorization: `Bearer ${accessToken}` },
    });
    return {
      status: response.status,
      payload: await response.json() as {
        items?: Array<{ id?: unknown; original_filename?: unknown }>;
      },
    };
  }, { targetProjectId: projectId, accessToken: ownerAccessToken });
  expect(fileListing.status).toBe(200);
  const txtAssetId = fileListing.payload.items?.find(
    (item) => item.original_filename === "private-notes.txt",
  )?.id;
  if (typeof txtAssetId !== "string") {
    throw new Error("The registered TXT asset was not present in the project file list.");
  }
  const txtAdmission = await page.evaluate(async ({ fileAssetId, accessToken }) => {
    const response = await fetch(`/api/files/${fileAssetId}/txt-extraction`, {
      method: "POST",
      headers: { Authorization: `Bearer ${accessToken}` },
    });
    return {
      status: response.status,
      payload: await response.json() as { id?: unknown },
    };
  }, { fileAssetId: txtAssetId, accessToken: ownerAccessToken });
  expect(txtAdmission.status).toBe(202);
  if (typeof txtAdmission.payload.id !== "string") {
    throw new Error("The TXT extraction operation did not return an ID.");
  }
  const txtProcessingOperationId = txtAdmission.payload.id;
  await expect.poll(async () => page.evaluate(async ({ operationId, accessToken }) => {
    const response = await fetch(`/api/processing-operations/${operationId}`, {
      headers: { Authorization: `Bearer ${accessToken}` },
    });
    if (!response.ok) {
      return `HTTP ${response.status}`;
    }
    const payload = await response.json() as { status?: unknown };
    return typeof payload.status === "string" ? payload.status : "invalid";
  }, { operationId: txtProcessingOperationId, accessToken: ownerAccessToken }), {
    timeout: 120_000,
  }).toBe("completed");
  const txtResult = await page.evaluate(async ({ fileAssetId, accessToken }) => {
    const response = await fetch(`/api/files/${fileAssetId}/txt-extraction`, {
      headers: { Authorization: `Bearer ${accessToken}` },
    });
    return {
      status: response.status,
      payload: await response.json() as { items?: Array<{ text?: unknown }> },
    };
  }, { fileAssetId: txtAssetId, accessToken: ownerAccessToken });
  expect(txtResult.status).toBe(200);
  expect(txtResult.payload.items?.map((item) => item.text)).toContain(
    "Private cross-account extraction result.",
  );
  const projectSearchResponsePromise = page.waitForResponse((response) => {
    const request = response.request();
    return new URL(response.url()).pathname === `/api/projects/${projectId}/search`
      && request.method() === "POST";
  });
  await page.getByLabel("Search terms").fill("Private cross-account extraction result");
  await page.getByLabel("File format").selectOption("txt");
  await page.getByRole("button", { name: "Search", exact: true }).click();
  const projectSearchResponse = await projectSearchResponsePromise;
  expect(projectSearchResponse.status()).toBe(200);
  const projectSearchPayload = await projectSearchResponse.json() as {
    format?: unknown;
    items?: Array<{
      file_id?: unknown;
      file_name?: unknown;
      format?: unknown;
      location?: unknown;
    }>;
  };
  expect(projectSearchPayload.format).toBe("txt");
  expect(projectSearchPayload.items).toHaveLength(1);
  expect(projectSearchPayload.items?.[0]).toMatchObject({
    file_id: txtAssetId,
    file_name: "private-notes.txt",
    format: "txt",
    location: "Line 1",
  });
  const searchResults = page.getByRole("list", { name: "Project search results" });
  await expect(searchResults.getByRole("heading", { name: "private-notes.txt" })).toBeVisible();
  await expect(searchResults).toContainText("Private cross-account extraction result.");
  await expect(
    searchResults.getByRole("link", { name: "Open extraction results for private-notes.txt" }),
  ).toHaveAttribute(
    "href",
    `/workspaces/${workspaceId}/projects/${projectId}/files/${txtAssetId}/extractions/txt`,
  );
  const ownerResourceStatuses = await page.evaluate(async ({
    projectId: targetProjectId,
    registrationId: targetRegistrationId,
    fileAssetId,
    accessToken,
  }) => {
    const headers = { Authorization: `Bearer ${accessToken}` };
    const paths = [
      `/api/projects/${targetProjectId}/file-registrations/${targetRegistrationId}`,
      `/api/files/${fileAssetId}`,
      `/api/files/${fileAssetId}/content`,
    ];
    return Promise.all(paths.map(async (path) => (await fetch(path, { headers })).status));
  }, {
    projectId,
    registrationId,
    fileAssetId: txtAssetId,
    accessToken: ownerAccessToken,
  });
  expect(ownerResourceStatuses).toEqual([200, 200, 200]);
  const originalDownload = page.waitForEvent("download");
  await page.getByRole("button", { name: "Download private-notes.txt" }).click();
  expect((await originalDownload).suggestedFilename()).toBe("private-notes.txt");
  const projectFilesUrl = page.url();
  await uploadFolder(page);
  await page.getByRole("link", { name: "← Uploads and quarantine" }).click();
  await page.getByRole("link", { name: "← Project files" }).click();
  await expect(page).toHaveURL(projectFilesUrl);
  await expect(page.getByRole("rowheader", { name: "survey/north/readings.txt" })).toBeVisible();
  await uploadMalwareAndDiscard(page, projectId, ownerAccessToken);
  await page.getByRole("link", { name: "Back to project files" }).click();
  const csvSource = await registerTransformationAsset(
    page,
    projectId,
    ownerAccessToken,
    "transformation-records.csv",
    "text/csv",
    Buffer.from("name,score\r\nAda,17\r\n", "utf-8"),
  );
  const jsonSource = await registerTransformationAsset(
    page,
    projectId,
    ownerAccessToken,
    "transformation-records.json",
    "application/json",
    Buffer.from('[{"name":"Ada","score":17}]', "utf-8"),
  );
  const capabilityResponse = await page.evaluate(async ({ targetProjectId, accessToken }) => {
    const response = await fetch(`/api/projects/${targetProjectId}/transformation-capabilities`, {
      headers: { Authorization: `Bearer ${accessToken}` },
    });
    return {
      status: response.status,
      payload: await response.json() as {
        items?: Array<{ identifier?: unknown; output_media_type?: unknown }>;
      },
    };
  }, { targetProjectId: projectId, accessToken: ownerAccessToken });
  expect(capabilityResponse.status).toBe(200);
  const capabilityMediaTypes = new Map(
    (capabilityResponse.payload.items ?? []).flatMap((capability) =>
      typeof capability.identifier === "string" && typeof capability.output_media_type === "string"
        ? [[capability.identifier, capability.output_media_type] as const]
        : [],
    ),
  );
  const requiredTransformations = [
    "xlsx-to-csv",
    "csv-to-json",
    "json-to-csv",
    "csv-to-xlsx",
    "json-to-xlsx",
    "xlsx-to-json",
    "json-to-html",
    "csv-to-html",
  ];
  expect([...capabilityMediaTypes.keys()].sort()).toEqual([...requiredTransformations].sort());
  const outputMediaType = (identifier: string): string => {
    const mediaType = capabilityMediaTypes.get(identifier);
    if (!mediaType) {
      throw new Error(`Missing registered transformation capability ${identifier}.`);
    }
    return mediaType;
  };

  await runAndVerifyTransformation(
    page,
    csvSource.assetId,
    "csv-json-transformations",
    { encoding: "utf-8-sig", delimiter: ",", has_header: true },
    ownerAccessToken,
    outputMediaType("csv-to-json"),
    "Ada",
  );
  await runAndVerifyTransformation(
    page,
    jsonSource.assetId,
    "json-csv-transformations",
    { encoding: "utf-8-sig", delimiter: ",", include_header: true },
    ownerAccessToken,
    outputMediaType("json-to-csv"),
    "Ada",
  );
  const csvToXlsxAssetId = await runAndVerifyTransformation(
    page,
    csvSource.assetId,
    "transformations",
    {
      transformation_identifier: "csv-to-xlsx",
      worksheet_id: null,
      options: { encoding: "utf-8-sig", delimiter: "," },
    },
    ownerAccessToken,
    outputMediaType("csv-to-xlsx"),
    null,
  );
  const jsonToXlsxAssetId = await runAndVerifyTransformation(
    page,
    jsonSource.assetId,
    "transformations",
    {
      transformation_identifier: "json-to-xlsx",
      worksheet_id: null,
      options: { encoding: "utf-8-sig" },
    },
    ownerAccessToken,
    outputMediaType("json-to-xlsx"),
    null,
  );

  const csvWorkbookWorksheetId = await extractFirstXlsxWorksheet(
    page,
    csvToXlsxAssetId,
    ownerAccessToken,
  );
  await extractFirstXlsxWorksheet(
    page,
    jsonToXlsxAssetId,
    ownerAccessToken,
  );
  await runAndVerifyTransformation(
    page,
    csvToXlsxAssetId,
    "xlsx-csv-transformations",
    { worksheet_id: csvWorkbookWorksheetId },
    ownerAccessToken,
    outputMediaType("xlsx-to-csv"),
    "Ada",
  );
  await runAndVerifyTransformation(
    page,
    jsonToXlsxAssetId,
    "transformations",
    {
      transformation_identifier: "xlsx-to-json",
      worksheet_id: null,
      options: {},
    },
    ownerAccessToken,
    outputMediaType("xlsx-to-json"),
    "Ada",
  );
  await runAndVerifyTransformation(
    page,
    jsonSource.assetId,
    "transformations",
    {
      transformation_identifier: "json-to-html",
      worksheet_id: null,
      options: { encoding: "utf-8-sig" },
    },
    ownerAccessToken,
    outputMediaType("json-to-html"),
    "Ada",
  );
  await runAndVerifyTransformation(
    page,
    csvSource.assetId,
    "transformations",
    {
      transformation_identifier: "csv-to-html",
      worksheet_id: null,
      options: { encoding: "utf-8-sig", delimiter: ",", has_header: true },
    },
    ownerAccessToken,
    outputMediaType("csv-to-html"),
    "Ada",
  );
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

  const ownerManagementLogin = await page.evaluate(async ({ ownerEmail, ownerPassword }) => {
    const response = await fetch("/api/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email: ownerEmail, password: ownerPassword }),
    });
    return {
      status: response.status,
      payload: await response.json() as { access_token?: unknown },
    };
  }, { ownerEmail: email, ownerPassword: password });
  expect(ownerManagementLogin.status).toBe(200);
  if (typeof ownerManagementLogin.payload.access_token !== "string") {
    throw new Error("The owner could not refresh credentials for membership management.");
  }
  const ownerManagementToken = ownerManagementLogin.payload.access_token;

  const outsiderContext = await browser.newContext({
    baseURL: process.env.BROWSER_E2E_BASE_URL ?? "http://127.0.0.1:18080",
  });
  try {
    const outsiderLogin = await outsiderContext.request.post("/api/auth/login", {
      data: { email: secondEmail, password: secondPassword },
    });
    expect(outsiderLogin.status()).toBe(200);
    const outsiderLoginPayload = await outsiderLogin.json() as { access_token?: unknown };
    if (typeof outsiderLoginPayload.access_token !== "string") {
      throw new Error("The isolated second owner did not receive an access token.");
    }
    const outsiderSearch = await outsiderContext.request.post(
      `/api/projects/${projectId}/search`,
      {
        headers: { Authorization: `Bearer ${outsiderLoginPayload.access_token}` },
        data: {
          query: "Private cross-account extraction result",
          format: "txt",
        },
      },
    );
    expect(outsiderSearch.status()).toBe(404);
    const outsiderReconstructionProjects = await outsiderContext.request.get(
      `/api/projects/${projectId}/reconstruction-projects`,
      { headers: { Authorization: `Bearer ${outsiderLoginPayload.access_token}` } },
    );
    expect(outsiderReconstructionProjects.status()).toBe(404);
  } finally {
    await outsiderContext.close();
  }

  const viewerMembership = await page.evaluate(async ({ ownerWorkspaceId, viewerEmail, accessToken }) => {
    const response = await fetch(`/api/workspaces/${ownerWorkspaceId}/members`, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${accessToken}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ email: viewerEmail, role: "viewer" }),
    });
    return {
      status: response.status,
      payload: await response.json() as { id?: unknown },
    };
  }, { ownerWorkspaceId: workspaceId, viewerEmail: secondEmail, accessToken: ownerManagementToken });
  expect(viewerMembership.status).toBe(201);
  if (typeof viewerMembership.payload.id !== "string") {
    throw new Error("The owner could not add the synthetic viewer to the project workspace.");
  }
  const viewerMembershipId = viewerMembership.payload.id;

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
  const secondAccessToken = secondLoginPayload.access_token;
  await expect(page.getByText(secondEmail, { exact: true })).toBeVisible();

  const viewerReadState = await page.evaluate(async ({ workspaceId: ownerWorkspaceId,
    projectId: ownerProjectId, registrationId: ownerRegistrationId, fileAssetId, operationId,
    accessToken }) => {
    const headers = { Authorization: `Bearer ${accessToken}` };
    const reconstructionProjectsResponse = await fetch(
      `/api/projects/${ownerProjectId}/reconstruction-projects`,
      { headers },
    );
    const reconstructionProjects = await reconstructionProjectsResponse.json() as unknown[];
    const paths = [
      `/api/workspaces/${ownerWorkspaceId}/projects`,
      `/api/projects/${ownerProjectId}/files`,
      `/api/projects/${ownerProjectId}/file-registrations/${ownerRegistrationId}`,
      `/api/files/${fileAssetId}`,
      `/api/files/${fileAssetId}/content`,
      `/api/files/${fileAssetId}/txt-extraction`,
      `/api/processing-operations/${operationId}`,
    ];
    return {
      statuses: await Promise.all(paths.map(async (path) => (await fetch(path, { headers })).status)),
      reconstructionProjectsStatus: reconstructionProjectsResponse.status,
      reconstructionProjectCount: reconstructionProjects.length,
    };
  }, {
    workspaceId,
    projectId,
    registrationId,
    fileAssetId: txtAssetId,
    operationId: txtProcessingOperationId,
    accessToken: secondAccessToken,
  });
  expect(viewerReadState.statuses).toEqual(Array(7).fill(200));
  expect(viewerReadState.reconstructionProjectsStatus).toBe(200);
  expect(viewerReadState.reconstructionProjectCount).toBeGreaterThan(0);
  const viewerSearchResult = await page.evaluate(async ({ projectId: ownerProjectId, accessToken }) => {
    const response = await fetch(`/api/projects/${ownerProjectId}/search`, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${accessToken}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        query: "Private cross-account extraction result",
        format: "txt",
      }),
    });
    return {
      status: response.status,
      payload: await response.json() as {
        format?: unknown;
        items?: Array<{ file_id?: unknown }>;
      },
    };
  }, { projectId, accessToken: secondAccessToken });
  expect(viewerSearchResult.status).toBe(200);
  expect(viewerSearchResult.payload.format).toBe("txt");
  expect(viewerSearchResult.payload.items?.some((item) => item.file_id === txtAssetId)).toBe(true);

  const viewerWriteStatuses = await page.evaluate(async ({ workspaceId: ownerWorkspaceId,
    fileAssetId, accessToken }) => {
    const headers = { Authorization: `Bearer ${accessToken}` };
    const extractionResponse = await fetch(`/api/files/${fileAssetId}/txt-extraction`, {
      method: "POST",
      headers,
    });
    const deletionResponse = await fetch(`/api/files/${fileAssetId}`, {
      method: "DELETE",
      headers,
    });
    const membershipResponse = await fetch(`/api/workspaces/${ownerWorkspaceId}/members`, {
      method: "POST",
      headers: { ...headers, "Content-Type": "application/json" },
      body: JSON.stringify({ email: "unprovisioned@example.test", role: "viewer" }),
    });
    return [extractionResponse.status, deletionResponse.status, membershipResponse.status];
  }, {
    workspaceId,
    fileAssetId: txtAssetId,
    accessToken: secondAccessToken,
  });
  expect(viewerWriteStatuses).toEqual([403, 403, 403]);

  const removedViewerStatus = await page.evaluate(async ({ ownerWorkspaceId,
    membershipId, ownerAccessToken }) => {
    const response = await fetch(`/api/workspaces/${ownerWorkspaceId}/members/${membershipId}`, {
      method: "DELETE",
      headers: { Authorization: `Bearer ${ownerAccessToken}` },
    });
    return response.status;
  }, {
    ownerWorkspaceId: workspaceId,
    membershipId: viewerMembershipId,
    ownerAccessToken: ownerManagementToken,
  });
  expect(removedViewerStatus).toBe(204);
  const revokedViewerSearchStatus = await page.evaluate(async ({ projectId: ownerProjectId, accessToken }) => {
    const response = await fetch(`/api/projects/${ownerProjectId}/search`, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${accessToken}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        query: "Private cross-account extraction result",
        format: "txt",
      }),
    });
    return response.status;
  }, { projectId, accessToken: secondAccessToken });
  expect(revokedViewerSearchStatus).toBe(404);

  const crossTenantStatuses = await page.evaluate(
    async ({ workspaceId: ownerWorkspaceId, projectId: ownerProjectId, registrationId: ownerRegistrationId,
      fileAssetId, operationId, accessToken }) => {
      const request = async (path: string, method = "GET"): Promise<number> => {
        const response = await fetch(path, {
          method,
          headers: { Authorization: `Bearer ${accessToken}` },
        });
        return response.status;
      };
      return Promise.all([
        request(`/api/workspaces/${ownerWorkspaceId}/projects`),
        request("/api/workspaces/00000000-0000-4000-8000-000000000001/projects"),
        request(`/api/projects/${ownerProjectId}/files`),
        request(`/api/projects/${ownerProjectId}/reconstruction-projects`),
        request(`/api/projects/${ownerProjectId}/file-registrations/${ownerRegistrationId}`),
        request(`/api/files/${fileAssetId}`),
        request(`/api/files/${fileAssetId}/content`),
        request(`/api/files/${fileAssetId}/txt-extraction`),
        request(`/api/processing-operations/${operationId}`),
        request(`/api/files/${fileAssetId}/txt-extraction`, "POST"),
        request(`/api/files/${fileAssetId}`, "DELETE"),
      ]);
    },
    {
      workspaceId,
      projectId,
      registrationId,
      fileAssetId: txtAssetId,
      operationId: txtProcessingOperationId,
      accessToken: secondAccessToken,
    },
  );
  expect(crossTenantStatuses).toEqual(Array(11).fill(404));

  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page).toHaveURL(/\/login$/);
  await page.reload();
  await expect(page.getByRole("heading", { name: "Sign in to ForgeStruct" })).toBeVisible();

  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  const purgeOwnerLoginPromise = page.waitForResponse((response) => {
    const request = response.request();
    return new URL(response.url()).pathname === "/api/auth/login" && request.method() === "POST";
  });
  await page.getByRole("button", { name: "Sign in" }).click();
  const purgeOwnerLogin = await purgeOwnerLoginPromise;
  expect(purgeOwnerLogin.status()).toBe(200);
  const purgeOwnerLoginPayload = (await purgeOwnerLogin.json()) as { access_token?: unknown };
  if (typeof purgeOwnerLoginPayload.access_token !== "string") {
    throw new Error("The owner could not reauthenticate to purge the synthetic file.");
  }
  const purgeOwnerAccessToken = purgeOwnerLoginPayload.access_token;
  await expect(page.getByText(email, { exact: true })).toBeVisible();
  await page.getByRole("link", { name: "Projects", exact: true }).click();
  await page.getByRole("link", { name: workspaceName, exact: true }).click();
  const purgeProjectCard = page.locator("li").filter({
    has: page.getByRole("link", { name: projectName, exact: true }),
  });
  await purgeProjectCard.getByRole("link", { name: "Files", exact: true }).click();
  const refreshedFileList = await page.evaluate(async ({ targetProjectId, accessToken }) => {
    const response = await fetch(`/api/projects/${targetProjectId}/files`, {
      headers: { Authorization: `Bearer ${accessToken}` },
    });
    return {
      status: response.status,
      payload: await response.json() as { items?: Array<{ original_filename?: unknown }> },
    };
  }, { targetProjectId: projectId, accessToken: purgeOwnerAccessToken });
  expect(refreshedFileList.status).toBe(200);
  expect(refreshedFileList.payload.items?.some(
    (item) => item.original_filename === "private-notes.txt",
  )).toBe(true);
  await expect(page.getByRole("rowheader", { name: "private-notes.txt", exact: true })).toBeVisible();

  const deletionResponsePromise = page.waitForResponse((response) => {
    const request = response.request();
    return new URL(response.url()).pathname === `/api/files/${txtAssetId}`
      && request.method() === "DELETE";
  });
  await page.getByRole("button", { name: "Delete private-notes.txt" }).click();
  const deleteDialog = page.getByRole("alertdialog", { name: "Delete private-notes.txt?" });
  await expect(deleteDialog).toBeVisible();
  await deleteDialog.getByRole("button", { name: "Delete file" }).click();
  const deletionResponse = await deletionResponsePromise;
  expect(deletionResponse.status()).toBe(202);
  await expect(page).toHaveURL(
    new RegExp(`/workspaces/${workspaceId}/projects/${projectId}/file-purges/[0-9a-f-]+$`, "i"),
  );
  await expect(page.getByText("Status: Completed", { exact: true })).toBeVisible({ timeout: 120_000 });
  await expect(
    page.getByText("Stored file content and derived data have been removed.", { exact: true }),
  ).toBeVisible();
  await page.getByRole("link", { name: "Back to project files" }).click();
  await expect(page.getByRole("rowheader", { name: "private-notes.txt", exact: true })).toHaveCount(0);

  const purgedOwnerResourceStatuses = await page.evaluate(async ({ fileAssetId, accessToken }) => {
    const headers = { Authorization: `Bearer ${accessToken}` };
    const paths = [
      `/api/files/${fileAssetId}`,
      `/api/files/${fileAssetId}/content`,
      `/api/files/${fileAssetId}/txt-extraction`,
    ];
    return Promise.all(paths.map(async (path) => (await fetch(path, { headers })).status));
  }, { fileAssetId: txtAssetId, accessToken: purgeOwnerAccessToken });
  expect(purgedOwnerResourceStatuses).toEqual([404, 404, 404]);

  // Larger than the 1 MiB general request limit, which the proxied upload route must not inherit.
  const largeUpload = Buffer.alloc(3 * 1024 * 1024, "large upload line\n");
  await registerTransformationAsset(
    page,
    projectId,
    purgeOwnerAccessToken,
    "large-notes.txt",
    "text/plain",
    largeUpload,
  );
  const anonymousUpload = await anonymousUploadStatus(page, projectId, largeUpload.length);
  expect(anonymousUpload).toBe(401);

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