import { describe, expect, it } from "vitest";

import { getProcessingFailureGuidance } from "@/features/processing/failure-guidance";

describe("guidance for failed reconstruction runs", () => {
  it.each([
    ["GENERATED_VALIDATION_BROKER_UNAVAILABLE", /problem with the service, not with your files/],
    ["GENERATED_VALIDATION_INCOMPLETE", /stopped before it finished/],
    ["GENERATED_VALIDATION_FAILED", /did not pass its security, type, or build check/],
    ["GENERATED_PROJECT_FILE_COUNT_LIMIT_EXCEEDED", /A retry of the same files fails again/],
    ["GENERATED_PROJECT_TOTAL_SIZE_LIMIT_EXCEEDED", /A retry of the same files fails again/],
    ["NO_RECONSTRUCTABLE_PAGE", /published nothing/],
    ["SOURCE_APPLICATION_NOT_SUPPORTED", /published nothing/],
  ])("explains %s", (code, guidance) => {
    expect(getProcessingFailureGuidance(code)).toMatch(guidance);
  });

  it("keeps the guidance of document processing", () => {
    expect(getProcessingFailureGuidance("XLSX_OUTPUT_LIMIT_EXCEEDED")).toMatch(/smaller document/);
  });
});
