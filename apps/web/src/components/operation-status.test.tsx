import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { OperationStatus } from "@/components/operation-status";

describe("operation status and outcome", () => {
  it.each([
    ["succeeded", "partial"],
    ["failed", null],
    ["canceled", "canceled"],
    ["running", null],
    ["succeeded", "analysis_only"],
  ])("shows backend status %s separately from outcome %s", (status, outcome) => {
    render(<OperationStatus outcome={outcome} status={status} />);

    expect(screen.getByLabelText(
      `Operation status: ${status.replaceAll("_", " ")}${outcome ? `, outcome: ${outcome.replaceAll("_", " ")}` : ""}`,
    )).toBeVisible();
    expect(screen.getByText(`Status: ${status.replaceAll("_", " ")}`)).toBeVisible();
    if (outcome) expect(screen.getByText(`Outcome: ${outcome.replaceAll("_", " ")}`)).toBeVisible();
    else expect(screen.queryByText(/^Outcome:/)).not.toBeInTheDocument();
  });
});