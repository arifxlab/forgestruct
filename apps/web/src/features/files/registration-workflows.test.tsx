import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { BatchUploadPanel } from "@/features/files/batch-upload-panel";
import { RegistrationList } from "@/features/files/registration-list";
import { StorageFindingsCard } from "@/features/operations/storage-panels";
import { FakeXMLHttpRequest } from "@/test/fake-xhr";

const registration = {
  id: "operation-1",
  project_id: "project-1",
  ingestion_batch_id: null,
  file_asset_id: null,
  status: "needs_attention",
  original_filename: "plan.pdf",
  relative_path: null,
  size_bytes: 2048,
  sha256: "a".repeat(64),
  attempt_count: 8,
  recovery_count: 0,
  last_recovered_at: null,
  next_attempt_at: null,
  last_error_code: "storage_unavailable",
  last_error: null,
  detected_format: "pdf",
  detected_media_type: "application/pdf",
  file_category: "document",
  extension_mismatch: false,
  scan_status: "not_scanned",
  scan_engine: null,
  scan_signature: null,
  scanned_at: null,
};
const quarantined = {
  ...registration,
  id: "operation-2",
  status: "quarantined",
  original_filename: "invoice.exe",
  last_error_code: "malware_detected",
  scan_status: "infected",
  scan_signature: "Eicar-Test-Signature",
};

let requests: Array<{ method: string; url: string; body: unknown }>;

function stubFetch(handle: (url: string, method: string) => unknown) {
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method ?? "GET";
    requests.push({ method, url, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    const payload = handle(url, method);
    return payload instanceof Response ? payload : new Response(JSON.stringify(payload));
  }));
}

function show(element: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>{element}</MemoryRouter>
    </QueryClientProvider>,
  );
}

function showList(canManageQuarantine: boolean, canWrite = true) {
  stubFetch((_url, method) => method === "POST"
    ? { ...registration, status: "pending" }
    : { items: [registration, quarantined], total: 2, limit: 25, offset: 0 });
  show(
    <RegistrationList
      canManageQuarantine={canManageQuarantine}
      canWrite={canWrite}
      scope={{ projectId: "project-1" }}
      workspaceId="workspace-1"
    />,
  );
}

beforeEach(() => {
  requests = [];
  FakeXMLHttpRequest.instances = [];
  vi.stubGlobal("XMLHttpRequest", FakeXMLHttpRequest);
});
afterEach(() => vi.unstubAllGlobals());

describe("registration list", () => {
  it("retries a stopped registration with a reason", async () => {
    showList(true);
    fireEvent.click(await screen.findByRole("button", { name: "Retry plan.pdf" }));
    fireEvent.change(screen.getByLabelText(/^Reason/), { target: { value: " Disk replaced " } });
    fireEvent.click(screen.getByRole("button", { name: "Confirm retry" }));

    await waitFor(() => expect(requests.find(({ method }) => method === "POST")).toEqual({
      method: "POST",
      url: "/api/projects/project-1/file-registrations/operation-1/retry",
      body: { reason: "Disk replaced" },
    }));
    await waitFor(() => expect(screen.queryByLabelText(/^Reason/)).toBeNull());
  });

  it("shows why a file is quarantined and lets only managers decide", async () => {
    showList(false);
    const item = (await screen.findByText("invoice.exe")).closest("li");
    expect(item).not.toBeNull();
    const entry = within(item as HTMLElement);
    expect(entry.getByText(/Malware found: Eicar-Test-Signature/)).toBeVisible();
    expect(entry.getByText(/locked in quarantine/)).toBeVisible();
    expect(entry.getByText(/owner or admin decides/)).toBeVisible();
    expect(entry.queryByRole("button")).toBeNull();
  });

  it("offers managers a new scan or permanent deletion", async () => {
    showList(true);
    expect(await screen.findByRole("button", { name: "Scan again invoice.exe" })).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Discard invoice.exe" }));
    expect(screen.getByText(/permanently deleted and cannot be recovered/)).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(requests.some(({ method }) => method === "POST")).toBe(false);
  });

  it("gives read-only members no actions and filters by status", async () => {
    showList(false, false);
    await screen.findByText("plan.pdf");
    expect(screen.queryByRole("button", { name: /plan.pdf/ })).toBeNull();
    fireEvent.change(screen.getByLabelText("Show"), { target: { value: "stopped" } });
    await waitFor(() => expect(requests.at(-1)?.url).toContain("status=needs_attention&status=failed"));
  });
});

describe("batch upload", () => {
  function folderFile(path: string): File {
    const file = new File([path], path.split("/").at(-1) ?? path);
    Object.defineProperty(file, "webkitRelativePath", { value: path });
    return file;
  }

  it("keeps folder paths, reports each file, and retries only the failed one", async () => {
    stubFetch((url) => ({ id: "batch-1", status: url.endsWith("/complete") ? "completed" : "pending" }));
    const bodies: FormData[] = [];
    vi.spyOn(FakeXMLHttpRequest.prototype, "send").mockImplementation((body) => { bodies.push(body); });
    show(<BatchUploadPanel projectId="project-1" workspaceId="workspace-1" />);

    fireEvent.change(screen.getByLabelText("Select a folder"), {
      target: { files: ["site/a/x.txt", "site/b/x.txt", "site/c.txt"].map(folderFile) },
    });
    fireEvent.click(screen.getByRole("button", { name: "Upload 3 files" }));

    await waitFor(() => expect(FakeXMLHttpRequest.instances).toHaveLength(2));
    expect(requests[0]?.body).toEqual({ source_type: "directory", name: "site", expected_file_count: 3 });
    expect(bodies.map((body) => body.get("relative_path"))).toEqual(["site/a/x.txt", "site/b/x.txt"]);
    expect(bodies[0]?.get("ingestion_batch_id")).toBe("batch-1");
    await act(async () => FakeXMLHttpRequest.instances[0]?.respond(202, { id: "r1" }));
    await waitFor(() => expect(FakeXMLHttpRequest.instances).toHaveLength(3));
    await act(async () => {
      FakeXMLHttpRequest.instances[1]?.respond(413, {});
      FakeXMLHttpRequest.instances[2]?.respond(202, { id: "r3" });
    });

    expect(await screen.findByText("2 of 3 files uploaded, 1 failed")).toBeVisible();
    expect(screen.getByText("Failed: The file is larger than this server accepts.")).toBeVisible();
    expect(requests.some(({ url }) => url.endsWith("/complete"))).toBe(false);

    fireEvent.click(screen.getByRole("button", { name: "Retry failed files" }));
    await waitFor(() => expect(FakeXMLHttpRequest.instances).toHaveLength(4));
    // The same key makes the retry safe if the first attempt was accepted after all.
    expect(FakeXMLHttpRequest.instances[3]?.headers.get("idempotency-key"))
      .toBe(FakeXMLHttpRequest.instances[1]?.headers.get("idempotency-key"));
    await act(async () => FakeXMLHttpRequest.instances[3]?.respond(202, { id: "r2" }));
    expect(await screen.findByText(/3 of 3 files uploaded.*batch is complete/)).toBeVisible();
    expect(requests.filter(({ url }) => url.endsWith("/ingestion-batches"))).toHaveLength(1);
    expect(screen.getByRole("link", { name: "View batch" })).toHaveAttribute(
      "href",
      "/workspaces/workspace-1/projects/project-1/batches/batch-1",
    );
  });

  it("waits as long as a busy server asks, then sends the file again with the same key", async () => {
    stubFetch(() => ({ id: "batch-1", status: "pending" }));
    show(<BatchUploadPanel projectId="project-1" workspaceId="workspace-1" />);
    fireEvent.change(screen.getByLabelText("Select several files"), {
      target: { files: [new File(["a"], "a.txt")] },
    });
    fireEvent.click(screen.getByRole("button", { name: "Upload 1 file" }));
    await waitFor(() => expect(FakeXMLHttpRequest.instances).toHaveLength(1));

    vi.useFakeTimers();
    try {
      for (const [attempt, status] of [429, 503].entries()) {
        await act(async () => FakeXMLHttpRequest.instances[attempt]?.respond(status, {}, "7"));
        expect(screen.getByText("Waiting")).toBeVisible();
        await act(async () => vi.advanceTimersByTimeAsync(6_900));
        expect(FakeXMLHttpRequest.instances).toHaveLength(attempt + 1);
        await act(async () => vi.advanceTimersByTimeAsync(200));
        expect(FakeXMLHttpRequest.instances).toHaveLength(attempt + 2);
      }
      const keys = FakeXMLHttpRequest.instances.map(({ headers }) => headers.get("idempotency-key"));
      expect(new Set(keys).size).toBe(1);

      // A server that stays busy must not keep the page waiting forever.
      for (let attempt = 2; attempt < 5; attempt += 1) {
        await act(async () => FakeXMLHttpRequest.instances[attempt]?.respond(429, {}, "3600"));
        await act(async () => vi.advanceTimersByTimeAsync(60_000));
      }
      expect(FakeXMLHttpRequest.instances).toHaveLength(5);
      expect(screen.getByText("0 of 1 files uploaded, 1 failed")).toBeVisible();
    } finally {
      vi.useRealTimers();
    }
  });

  it("can finish a batch without its failed files", async () => {
    stubFetch(() => ({ id: "batch-1", status: "pending" }));
    show(<BatchUploadPanel projectId="project-1" workspaceId="workspace-1" />);
    fireEvent.change(screen.getByLabelText("Select several files"), {
      target: { files: [new File(["a"], "a.txt"), new File(["b"], "b.txt")] },
    });
    fireEvent.click(screen.getByRole("button", { name: "Upload 2 files" }));
    await waitFor(() => expect(FakeXMLHttpRequest.instances).toHaveLength(2));
    await act(async () => {
      FakeXMLHttpRequest.instances[0]?.respond(202, { id: "r1" });
      FakeXMLHttpRequest.instances[1]?.respond(409, {
        error: { code: "batch_file_rejected", message: "The batch is full." },
      });
    });
    expect(await screen.findByText("Failed: The batch is full.")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Finish without failed files" }));
    await waitFor(() => expect(requests.at(-1)?.url).toMatch(/batch-1\/complete$/));
    expect(await screen.findByText(/batch is complete/)).toBeVisible();
  });

  it("closes a finished batch even if the page was left meanwhile", async () => {
    stubFetch(() => ({ id: "batch-1", status: "pending" }));
    const { unmount } = show(<BatchUploadPanel projectId="project-1" workspaceId="workspace-1" />);
    fireEvent.change(screen.getByLabelText("Select several files"), {
      target: { files: [new File(["a"], "a.txt")] },
    });
    fireEvent.click(screen.getByRole("button", { name: "Upload 1 file" }));
    await waitFor(() => expect(FakeXMLHttpRequest.instances).toHaveLength(1));
    expect(screen.queryByRole("link", { name: "View batch" })).toBeNull();
    unmount();
    await act(async () => FakeXMLHttpRequest.instances[0]?.respond(202, { id: "r1" }));
    await waitFor(() => expect(requests.at(-1)?.url).toMatch(/batch-1\/complete$/));
  });

  it("uploads nothing when the batch cannot be created", async () => {
    stubFetch(() => new Response(
      JSON.stringify({ error: { code: "batch_too_large", message: "A batch can hold at most 1 files." } }),
      { status: 422 },
    ));
    show(<BatchUploadPanel projectId="project-1" workspaceId="workspace-1" />);
    fireEvent.change(screen.getByLabelText("Select several files"), {
      target: { files: [new File(["a"], "a.txt"), new File(["b"], "b.txt")] },
    });
    fireEvent.click(screen.getByRole("button", { name: "Upload 2 files" }));
    expect(await screen.findByText("A batch can hold at most 1 files.")).toBeVisible();
    expect(FakeXMLHttpRequest.instances).toHaveLength(0);
  });
});

describe("storage findings", () => {
  it("never presents storage as healthy before it was checked", async () => {
    stubFetch(() => ({ last_run: null, items: [], total: 0, limit: 25, offset: 0 }));
    show(<StorageFindingsCard />);
    expect(await screen.findByText(/never been checked/)).toBeVisible();
    expect(screen.queryByText(/No missing files/)).toBeNull();
  });
});
