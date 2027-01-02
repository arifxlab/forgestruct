export function getProcessingFailureGuidance(errorCode: string | null): string {
  const code = errorCode?.toUpperCase() ?? "";
  if (code === "GENERATED_VALIDATION_BROKER_UNAVAILABLE") {
    return "The isolated validation service did not answer. This is a problem with the service, not with your files. An administrator must check that the validation broker is running.";
  }
  if (code === "GENERATED_VALIDATION_INCOMPLETE") {
    return "An isolated check stopped before it finished. This does not say that your files are wrong. If the run does not succeed after its retries, contact your workspace administrator.";
  }
  if (code === "GENERATED_VALIDATION_FAILED") {
    return "The rebuilt project did not pass its security, type, or build check, so it was not published. The results of each check are on the page of the reconstruction run.";
  }
  if (/^GENERATED_PROJECT_\w+_LIMIT_EXCEEDED$/.test(code)) {
    return "The rebuilt project is larger than the isolated checks allow. The reconstruction run names the limit and the files. A retry of the same files fails again.";
  }
  if (code === "NO_RECONSTRUCTABLE_PAGE" || code === "SOURCE_PAGE_BLANK" || code === "SOURCE_APPLICATION_NOT_SUPPORTED") {
    return "ForgeStruct could not rebuild a page that works from this source, so it published nothing. The reconstruction run says why.";
  }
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
