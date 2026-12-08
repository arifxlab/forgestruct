import { describe, expect, it } from "vitest";

import { getOperationPollInterval, OPERATION_POLL_INTERVAL_MS } from "@/features/processing/polling";

describe("operation polling", () => {
  it.each(["pending", "processing", "retry_wait"])("continues polling %s operations", (status) => {
    expect(getOperationPollInterval(status)).toBe(OPERATION_POLL_INTERVAL_MS);
  });

  it.each(["completed", "failed", "needs_attention"])("stops polling %s operations", (status) => {
    expect(getOperationPollInterval(status)).toBe(false);
  });

  it("does not start polling without an operation status", () => {
    expect(getOperationPollInterval(undefined)).toBe(false);
  });
});