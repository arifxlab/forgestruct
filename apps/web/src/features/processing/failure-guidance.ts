export function getProcessingFailureGuidance(errorCode: string | null): string {
  const code = errorCode?.toUpperCase() ?? "";
  if (code.includes("LIMIT_EXCEEDED") || code.includes("OUTPUT_LIMIT") || code.includes("TIMEOUT")) {
    return "This file exceeds a configured processing limit. Use a smaller document or contact your workspace administrator.";
  }
  if (
    code.includes("MALFORMED")
    || code.includes("INVALID")
    || code.includes("UNSUPPORTED")
    || code.includes("ENCRYPTED")
    || code.includes("PARSE_FAILED")
  ) {
    return "The file may be malformed, encrypted, or in an unsupported format. Check the original file and try a valid copy.";
  }
  if (code.includes("INTEGRITY")) {
    return "The file or its stored extraction result is inconsistent. Contact your workspace administrator.";
  }
  if (code.includes("OVERLOADED") || code.includes("INFRASTRUCTURE") || code.endsWith("_FAILED")) {
    return "Processing could not finish because of a temporary system issue. If the operation is still retrying, it will resume automatically; otherwise check file activity or contact your workspace administrator.";
  }
  return "Processing did not produce an extraction result. Check file activity for the status and contact your workspace administrator if the problem persists.";
}
