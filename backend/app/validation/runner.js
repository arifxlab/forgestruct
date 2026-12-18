"use strict";

const fs = require("node:fs");
const path = require("node:path");
const ts = require("typescript");

const ROOT = "/workspace";
const MAX_FILES = 256;
const MAX_FILE_BYTES = 4 * 1024 * 1024;
const MAX_TOTAL_BYTES = 16 * 1024 * 1024;
const MAX_DIAGNOSTICS = 80;
const MAX_DIAGNOSTIC_CHARS = 320;
const PROFILE_VERSION = "fixed-static-profile-v1";
const PROFILE_SUFFIXES = Object.freeze({
  frontend_manifest: new Set(["package.json"]),
  javascript_syntax: new Set([".js", ".jsx", ".mjs"]),
  typescript_syntax: new Set([".ts", ".tsx"]),
});

function collectFiles(directory, relativeDirectory, output) {
  const entries = fs.readdirSync(directory, { withFileTypes: true });
  entries.sort((left, right) => (left.name < right.name ? -1 : left.name > right.name ? 1 : 0));
  for (const entry of entries) {
    const relativePath = relativeDirectory
      ? `${relativeDirectory}/${entry.name}`
      : entry.name;
    const absolutePath = path.join(directory, entry.name);
    const info = fs.lstatSync(absolutePath);
    if (info.isSymbolicLink() || (!info.isDirectory() && !info.isFile())) {
      throw new Error("Input contains a non-regular filesystem entry.");
    }
    if (info.isDirectory()) {
      collectFiles(absolutePath, relativePath, output);
      continue;
    }
    if (output.length >= MAX_FILES || info.size > MAX_FILE_BYTES) {
      throw new Error("Input exceeds the fixed file limits.");
    }
    output.push({ path: relativePath, absolutePath, size: info.size });
  }
}

function decodeUtf8(file) {
  const buffer = fs.readFileSync(file.absolutePath);
  const text = buffer.toString("utf8");
  if (!Buffer.from(text, "utf8").equals(buffer)) {
    return null;
  }
  return text;
}

function addDiagnostic(diagnostics, message) {
  if (diagnostics.length < MAX_DIAGNOSTICS) {
    diagnostics.push(message.slice(0, MAX_DIAGNOSTIC_CHARS));
  }
}

function manifestDiagnostics(files, diagnostics) {
  for (const file of files) {
    const text = decodeUtf8(file);
    if (text === null) {
      addDiagnostic(diagnostics, `${file.path}: manifest is not valid UTF-8.`);
      continue;
    }
    try {
      const value = JSON.parse(text);
      if (value === null || Array.isArray(value) || typeof value !== "object") {
        addDiagnostic(diagnostics, `${file.path}: manifest root must be a JSON object.`);
      }
    } catch {
      addDiagnostic(diagnostics, `${file.path}: package manifest is not valid JSON.`);
    }
  }
}

function syntaxDiagnostics(files, profile, diagnostics) {
  for (const file of files) {
    const text = decodeUtf8(file);
    if (text === null) {
      addDiagnostic(diagnostics, `${file.path}: source is not valid UTF-8.`);
      continue;
    }
    const suffix = path.posix.extname(file.path).toLowerCase();
    const kind =
      profile === "javascript_syntax"
        ? suffix === ".jsx"
          ? ts.ScriptKind.JSX
          : ts.ScriptKind.JS
        : suffix === ".tsx"
          ? ts.ScriptKind.TSX
          : ts.ScriptKind.TS;
    const sourceFile = ts.createSourceFile(
      file.path,
      text,
      ts.ScriptTarget.Latest,
      true,
      kind,
    );
    for (const diagnostic of sourceFile.parseDiagnostics) {
      const offset = diagnostic.start ?? 0;
      const position = sourceFile.getLineAndCharacterOfPosition(offset);
      const message = ts.flattenDiagnosticMessageText(diagnostic.messageText, " ");
      addDiagnostic(
        diagnostics,
        `${file.path}:${position.line + 1}:${position.character + 1}: ${message}`,
      );
    }
  }
}

function main() {
  const profile = process.argv[2];
  const suffixes = PROFILE_SUFFIXES[profile];
  if (!suffixes) {
    throw new Error("Unsupported fixed validation profile.");
  }

  const files = [];
  collectFiles(ROOT, "", files);
  const totalBytes = files.reduce((total, file) => total + file.size, 0);
  if (totalBytes > MAX_TOTAL_BYTES) {
    throw new Error("Input exceeds the fixed aggregate file limit.");
  }

  const matchingFiles = files.filter((file) => {
    const filename = path.posix.basename(file.path).toLowerCase();
    return profile === "frontend_manifest"
      ? suffixes.has(filename)
      : suffixes.has(path.posix.extname(filename));
  });
  if (matchingFiles.length === 0) {
    throw new Error("No files match the selected validation profile.");
  }

  const diagnostics = [];
  if (profile === "frontend_manifest") {
    manifestDiagnostics(matchingFiles, diagnostics);
  } else {
    syntaxDiagnostics(matchingFiles, profile, diagnostics);
  }

  process.stdout.write(
    `${JSON.stringify({
      profile_version: PROFILE_VERSION,
      files_checked: matchingFiles.length,
      diagnostics,
    })}\n`,
  );
  process.exitCode = diagnostics.length > 0 ? 1 : 0;
}

try {
  main();
} catch {
  process.stderr.write("Fixed validation profile failed safely.\n");
  process.exitCode = 2;
}