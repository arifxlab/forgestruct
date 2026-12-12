export interface StoredFilePurgeOperation {
  operationId: string;
  requestedAt: string;
}

export interface FilePurgeTrackingResult {
  operations: StoredFilePurgeOperation[];
  persisted: boolean;
}

const MAX_STORED_OPERATIONS = 20;

function storageKey(projectId: string): string {
  return `file-purge-operations:${projectId}`;
}

export function getStoredFilePurgeOperations(projectId: string): StoredFilePurgeOperation[] {
  if (!projectId || typeof window === "undefined") {
    return [];
  }

  try {
    const stored = window.localStorage.getItem(storageKey(projectId));
    if (!stored) {
      return [];
    }
    const parsed: unknown = JSON.parse(stored);
    if (!Array.isArray(parsed)) {
      return [];
    }
    return parsed.filter((operation): operation is StoredFilePurgeOperation =>
      typeof operation === "object" &&
      operation !== null &&
      "operationId" in operation &&
      typeof operation.operationId === "string" &&
      "requestedAt" in operation &&
      typeof operation.requestedAt === "string",
    ).slice(0, MAX_STORED_OPERATIONS);
  } catch {
    return [];
  }
}

export function rememberFilePurgeOperation(
  projectId: string,
  operationId: string,
): FilePurgeTrackingResult {
  const operations = [
    { operationId, requestedAt: new Date().toISOString() },
    ...getStoredFilePurgeOperations(projectId).filter(
      (operation) => operation.operationId !== operationId,
    ),
  ].slice(0, MAX_STORED_OPERATIONS);

  if (!projectId || typeof window === "undefined") {
    return { operations, persisted: false };
  }

  try {
    window.localStorage.setItem(storageKey(projectId), JSON.stringify(operations));
    return { operations, persisted: true };
  } catch {
    return { operations, persisted: false };
  }
}