import { mkdir, readFile, writeFile } from "node:fs/promises";
import { dirname, resolve } from "node:path";

import openapiTS, { astToString } from "openapi-typescript";

const schemaUrl = process.env.OPENAPI_URL ?? "http://127.0.0.1:8000/openapi.json";
const outputPath = resolve("src/api/generated/schema.d.ts");
const args = new Set(process.argv.slice(2));
const readFromStdin = args.has("--stdin");
const checkOnly = args.has("--check");
let schema;

if (readFromStdin) {
  let input = "";
  for await (const chunk of process.stdin) input += chunk;
  schema = JSON.parse(input);
} else {
  const response = await fetch(schemaUrl);

  if (!response.ok) {
    throw new Error(`Could not load OpenAPI schema (${response.status}) from ${schemaUrl}.`);
  }

  schema = await response.json();
}

const references = validateReferences(schema);
const paths = Object.keys(schema.paths ?? {});
const operations = Object.values(schema.paths ?? {}).flatMap((path) =>
  Object.entries(path).filter(([method, operation]) =>
    ["get", "post", "put", "patch", "delete", "options", "head", "trace"].includes(method) &&
    operation?.operationId,
  ),
);
const schemaNames = Object.keys(schema.components?.schemas ?? {});
const types = await openapiTS(schema);
const output = astToString(types);

assertGeneratedContracts(output, paths, operations, schemaNames);

if (checkOnly) {
  const current = await readFile(outputPath, "utf8");
  if (current !== output) {
    throw new Error(
      `Generated API types are out of date. Run the local API type generation command for ${outputPath}.`,
    );
  }

  console.info(
    `API types match OpenAPI: ${paths.length} paths, ${operations.length} operations, ` +
      `${schemaNames.length} component schemas, ${references} local references.`,
  );
} else {
  await mkdir(dirname(outputPath), { recursive: true });
  await writeFile(outputPath, output, "utf8");
  const source = readFromStdin ? "the local backend" : schemaUrl;
  console.info(
    `Generated API types from ${source} at ${outputPath}: ${paths.length} paths, ` +
      `${operations.length} operations, ${schemaNames.length} component schemas, ` +
      `${references} local references.`,
  );
}

function validateReferences(document, value = document, location = "$", count = 0) {
  if (Array.isArray(value)) {
    for (let index = 0; index < value.length; index += 1) {
      count = validateReferences(document, value[index], `${location}[${index}]`, count);
    }
    return count;
  }

  if (value === null || typeof value !== "object") return count;

  if (typeof value.$ref === "string" && value.$ref.startsWith("#/")) {
    let target = document;
    for (const encodedSegment of value.$ref.slice(2).split("/")) {
      const segment = decodeURIComponent(encodedSegment).replace(/~1/g, "/").replace(/~0/g, "~");
      if (
        target === null ||
        typeof target !== "object" ||
        !Object.hasOwn(target, segment)
      ) {
        throw new Error(`Unresolved OpenAPI reference ${value.$ref} at ${location}.`);
      }
      target = target[segment];
    }
    count += 1;
  }

  for (const [key, child] of Object.entries(value)) {
    count = validateReferences(document, child, `${location}.${key}`, count);
  }
  return count;
}

function assertGeneratedContracts(output, paths, operations, schemaNames) {
  const missingPaths = paths.filter((path) => !output.includes(`    ${JSON.stringify(path)}: {`));
  const missingOperations = operations
    .map(([, operation]) => operation.operationId)
    .filter((operationId) => !output.includes(`    ${operationId}: {`));
  const missingSchemas = schemaNames.filter(
    (name) => !new RegExp(`^        ${escapeRegExp(name)}:`, "m").test(output),
  );

  if (missingPaths.length || missingOperations.length || missingSchemas.length) {
    throw new Error(
      `Generated API types omit contracts: paths=[${missingPaths.join(", ")}], ` +
        `operations=[${missingOperations.join(", ")}], schemas=[${missingSchemas.join(", ")}].`,
    );
  }
}

function escapeRegExp(value) {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}