"use strict";

const fs = require("node:fs");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const ts = require("typescript");

const ROOT = "/workspace";
const TOOLCHAIN_ROOT = "/opt/validator/node_modules";
const MAX_FILES = 256;
const MAX_FILE_BYTES = 4 * 1024 * 1024;
const MAX_TOTAL_BYTES = 16 * 1024 * 1024;
const MAX_DIAGNOSTICS = 80;
const MAX_DIAGNOSTIC_CHARS = 320;
const PROFILE_VERSIONS = Object.freeze({
  frontend_manifest: "fixed-static-profile-v1",
  javascript_syntax: "fixed-static-profile-v1",
  typescript_syntax: "fixed-static-profile-v1",
  generated_project_security: "generated-project-profile-v2",
  generated_project_typecheck: "generated-project-profile-v2",
  generated_project_build: "generated-project-profile-v2",
});
const PROFILE_SUFFIXES = Object.freeze({
  frontend_manifest: new Set(["package.json"]),
  javascript_syntax: new Set([".js", ".jsx", ".mjs"]),
  typescript_syntax: new Set([".ts", ".tsx"]),
});
const GENERATED_PROJECT_PROFILES = new Set([
  "generated_project_security",
  "generated_project_typecheck",
  "generated_project_build",
]);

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

function generatedTypeDiagnostics(files, diagnostics) {
  const sourceFiles = files
    .filter((file) => file.path.startsWith("src/") && /\.(ts|tsx)$/i.test(file.path))
    .map((file) => path.join(ROOT, file.path));
  if (sourceFiles.length === 0) {
    addDiagnostic(diagnostics, "Generated project has no TypeScript source files.");
    return;
  }
  const typeRoot = path.join(TOOLCHAIN_ROOT, "@types");
  const program = ts.createProgram(sourceFiles, {
    allowImportingTsExtensions: true,
    allowSyntheticDefaultImports: true,
    baseUrl: TOOLCHAIN_ROOT,
    esModuleInterop: true,
    forceConsistentCasingInFileNames: true,
    jsx: ts.JsxEmit.ReactJSX,
    lib: ["lib.es2022.d.ts", "lib.dom.d.ts", "lib.dom.iterable.d.ts"],
    module: ts.ModuleKind.ESNext,
    moduleResolution: ts.ModuleResolutionKind.Bundler,
    noEmit: true,
    paths: {
      react: ["@types/react/index.d.ts"],
      "react-dom": ["@types/react-dom/index.d.ts"],
      "react/*": ["@types/react/*"],
      "react-dom/*": ["@types/react-dom/*"],
    },
    skipLibCheck: true,
    strict: true,
    target: ts.ScriptTarget.ES2022,
    typeRoots: [typeRoot],
    types: ["react", "react-dom"],
  });
  for (const diagnostic of ts.getPreEmitDiagnostics(program)) {
    const message = ts.flattenDiagnosticMessageText(diagnostic.messageText, " ");
    if (diagnostic.file === undefined) {
      addDiagnostic(diagnostics, `Type-check failed: ${message}`);
      continue;
    }
    const relativePath = path.relative(ROOT, diagnostic.file.fileName).replaceAll("\\", "/");
    const safePath = relativePath.startsWith("../") ? "[toolchain]" : relativePath;
    const position = diagnostic.file.getLineAndCharacterOfPosition(diagnostic.start ?? 0);
    addDiagnostic(
      diagnostics,
      `${safePath}:${position.line + 1}:${position.character + 1}: ${message}`,
    );
  }
}

function sameObject(actual, expected) {
  if (actual === null || typeof actual !== "object" || Array.isArray(actual)) {
    return false;
  }
  const actualKeys = Object.keys(actual).sort();
  const expectedKeys = Object.keys(expected).sort();
  return (
    actualKeys.length === expectedKeys.length &&
    actualKeys.every((key, index) => key === expectedKeys[index] && actual[key] === expected[key])
  );
}

function generatedSecurityDiagnostics(files, diagnostics) {
  const forbiddenSegments = new Set([
    ".git",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".venv",
    "__pycache__",
    "node_modules",
  ]);
  const privateKey = /-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----/;
  const secretToken = /\b(?:AKIA[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9]{30,}|sk-[A-Za-z0-9]{24,}|xox[baprs]-[A-Za-z0-9-]{20,})\b/;
  const secretAssignment = /\b(?:password|secret(?:[_-]?key)?|access[_-]?token|refresh[_-]?token|api[_-]?key)\b\s*[:=]\s*["']?([A-Za-z0-9._~+/=-]{16,})/gi;
  const containsSecretAssignment = (text) => {
    for (const match of text.matchAll(secretAssignment)) {
      const value = (match[1] ?? "").toLowerCase();
      if (
        value.startsWith("process.env.") ||
        value.startsWith("import.meta.env.") ||
        value.startsWith("document.") ||
        value.startsWith("window.") ||
        value.startsWith("config.") ||
        value.startsWith("os.getenv(") ||
        value.startsWith("os.environ") ||
        value.startsWith("${") ||
        value.startsWith("your-") ||
        value.startsWith("your_") ||
        ["example", "placeholder", "changeme", "change_me", "test", "todo"].includes(value)
      ) {
        continue;
      }
      return true;
    }
    return false;
  };
  const expectedScripts = {
    build: "tsc -b && vite build",
    dev: "vite",
    preview: "vite preview",
  };
  const expectedDependencies = { react: "18.3.1", "react-dom": "18.3.1" };
  const expectedDevDependencies = {
    "@types/react": "18.3.12",
    "@types/react-dom": "18.3.1",
    typescript: "5.8.3",
    vite: "6.0.1",
  };
  const expectedViteConfig =
    'import { defineConfig } from "vite";\n' +
    'export default defineConfig({\n' +
    '  publicDir: "public",\n' +
    '  esbuild: { jsx: "automatic", jsxImportSource: "react" },\n' +
    '});\n';
  const required = new Map(files.map((file) => [file.path, file]));
  const packageFile = required.get("package.json");
  if (packageFile === undefined) {
    addDiagnostic(diagnostics, "Generated package manifest is missing.");
  } else {
    const packageText = decodeUtf8(packageFile);
    try {
      const manifest = packageText === null ? null : JSON.parse(packageText);
      const keys = ["dependencies", "devDependencies", "name", "private", "scripts", "type", "version"];
      if (
        manifest === null ||
        Object.keys(manifest).sort().join("\0") !== keys.sort().join("\0") ||
        !["faithful-reconstruction", "modernized-reconstruction"].includes(manifest.name) ||
        manifest.private !== true ||
        manifest.version !== "0.0.0" ||
        manifest.type !== "module" ||
        !sameObject(manifest.scripts, expectedScripts) ||
        !sameObject(manifest.dependencies, expectedDependencies) ||
        !sameObject(manifest.devDependencies, expectedDevDependencies)
      ) {
        addDiagnostic(diagnostics, "Generated package manifest contains unapproved configuration.");
      }
    } catch {
      addDiagnostic(diagnostics, "Generated package manifest is not valid JSON.");
    }
  }
  const viteConfig = required.get("vite.config.ts");
  if (viteConfig === undefined || decodeUtf8(viteConfig) !== expectedViteConfig) {
    addDiagnostic(diagnostics, "Generated Vite configuration differs from the trusted template.");
  }
  for (const file of files) {
    const pathSegments = file.path.toLowerCase().split("/");
    const name = path.posix.basename(file.path).toLowerCase();
    if (
      pathSegments.some((segment) => forbiddenSegments.has(segment)) ||
      name === ".env" ||
      (name.startsWith(".env.") && name !== ".env.example") ||
      /\.(?:bak|db|key|log|p12|pem|pfx|sqlite3?|swp|tmp)$/i.test(name)
    ) {
      addDiagnostic(diagnostics, "Generated project contains a forbidden runtime or secret file.");
    }
    const text = decodeUtf8(file);
    if (
      text !== null &&
      (privateKey.test(text) || secretToken.test(text) || containsSecretAssignment(text))
    ) {
      addDiagnostic(diagnostics, "Generated project contains secret-like source content.");
    }
  }
}

async function generatedBuildDiagnostics(diagnostics) {
  try {
    const viteUrl = pathToFileURL(path.join(TOOLCHAIN_ROOT, "vite", "dist", "node", "index.js"));
    const viteModule = await import(viteUrl.href);
    const vite = viteModule.build === undefined ? viteModule.default : viteModule;
    await vite.build({
      base: "/",
      configFile: false,
      envDir: false,
      esbuild: { jsx: "automatic", jsxImportSource: "react" },
      logLevel: "silent",
      optimizeDeps: { noDiscovery: true, include: [] },
      publicDir: path.join(ROOT, "public"),
      resolve: {
        alias: [
          {
            find: "react/jsx-runtime",
            replacement: path.join(TOOLCHAIN_ROOT, "react", "jsx-runtime.js"),
          },
          {
            find: "react-dom/client",
            replacement: path.join(TOOLCHAIN_ROOT, "react-dom", "client.js"),
          },
          {
            find: "react-dom",
            replacement: path.join(TOOLCHAIN_ROOT, "react-dom", "index.js"),
          },
          { find: "react", replacement: path.join(TOOLCHAIN_ROOT, "react", "index.js") },
        ],
      },
      root: ROOT,
      build: {
        cssMinify: false,
        emptyOutDir: true,
        minify: false,
        outDir: "/tmp/forgestruct-generated-build",
        reportCompressedSize: false,
        sourcemap: false,
      },
    });
  } catch (error) {
    const detail = String(error?.message ?? "")
      .replace(/\u001b\[[0-9;]*m/g, "")
      .replaceAll(`${ROOT}/`, "")
      .replace(/\s+/g, " ")
      .trim();
    addDiagnostic(
      diagnostics,
      `Generated project build failed under the fixed Vite profile. ${detail}`.trim(),
    );
  }
}

function matchesProfile(file, profile) {
  if (GENERATED_PROJECT_PROFILES.has(profile)) {
    return true;
  }
  const suffixes = PROFILE_SUFFIXES[profile];
  if (!suffixes) {
    return false;
  }
  const filename = path.posix.basename(file.path).toLowerCase();
  return profile === "frontend_manifest"
    ? suffixes.has(filename)
    : suffixes.has(path.posix.extname(filename));
}

async function main() {
  const profile = process.argv[2];
  const profileVersion = PROFILE_VERSIONS[profile];
  if (!profileVersion) {
    throw new Error("Unsupported fixed validation profile.");
  }

  const files = [];
  collectFiles(ROOT, "", files);
  const totalBytes = files.reduce((total, file) => total + file.size, 0);
  if (totalBytes > MAX_TOTAL_BYTES) {
    throw new Error("Input exceeds the fixed aggregate file limit.");
  }

  const matchingFiles = files.filter((file) => matchesProfile(file, profile));
  if (matchingFiles.length === 0) {
    throw new Error("No files match the selected validation profile.");
  }

  const diagnostics = [];
  if (profile === "frontend_manifest") {
    manifestDiagnostics(matchingFiles, diagnostics);
  } else if (profile === "javascript_syntax" || profile === "typescript_syntax") {
    syntaxDiagnostics(matchingFiles, profile, diagnostics);
  } else if (profile === "generated_project_security") {
    generatedSecurityDiagnostics(matchingFiles, diagnostics);
  } else if (profile === "generated_project_typecheck") {
    generatedTypeDiagnostics(matchingFiles, diagnostics);
  } else if (profile === "generated_project_build") {
    await generatedBuildDiagnostics(diagnostics);
  }

  process.stdout.write(
    `${JSON.stringify({
      profile_version: profileVersion,
      files_checked: matchingFiles.length,
      diagnostics,
    })}\n`,
  );
  process.exitCode = diagnostics.length > 0 ? 1 : 0;
}

main().catch(() => {
  process.stderr.write("Fixed validation profile failed safely.\n");
  process.exitCode = 2;
});