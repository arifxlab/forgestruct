import { mkdir, writeFile } from "node:fs/promises";
import { dirname, resolve } from "node:path";

import openapiTS, { astToString } from "openapi-typescript";

const schemaUrl = process.env.OPENAPI_URL ?? "http://127.0.0.1:8000/openapi.json";
const outputPath = resolve("src/api/generated/schema.d.ts");
const response = await fetch(schemaUrl);

if (!response.ok) {
  throw new Error(`Could not load OpenAPI schema (${response.status}) from ${schemaUrl}.`);
}

const schema = await response.json();
const types = await openapiTS(schema);
await mkdir(dirname(outputPath), { recursive: true });
await writeFile(outputPath, astToString(types), "utf8");
console.info(`Generated API types from ${schemaUrl} at ${outputPath}.`);