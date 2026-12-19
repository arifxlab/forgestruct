import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { useAuth } from "@/auth/auth-context";
import { AppRoutes } from "@/app/routes";
import { ThemeProvider } from "@/app/theme-provider";

vi.mock("@/auth/auth-context", () => ({ useAuth: vi.fn() }));

const timestamp = "2026-01-01T00:00:00Z";
const signOut = vi.fn();

afterEach(() => {
  window.localStorage.clear();
  vi.unstubAllGlobals();
  vi.mocked(useAuth).mockReset();
  signOut.mockReset();
});

describe("application navigation and settings", () => {
  it("routes all main sections, keeps the active item visible, and persists the theme preference", async () => {
    vi.mocked(useAuth).mockReturnValue({
      user: { id: "user-1", email: "member@example.com", created_at: timestamp, is_platform_operator: false },
      isLoading: false,
      signIn: vi.fn(),
      signOut,
    });
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/workspaces") {
        return new Response(JSON.stringify({ items: [{ id: "workspace-1", name: "Research", role: "owner" }] }));
      }
      if (url === "/api/workspaces/workspace-1/projects") {
        return new Response(JSON.stringify({ items: [{
          id: "project-1",
          workspace_id: "workspace-1",
          name: "Research project",
          description: "Source catalog",
          status: "active",
          created_at: timestamp,
          updated_at: timestamp,
        }] }));
      }
      if (url === "/api/projects/project-1/reconstruction-projects") return new Response(JSON.stringify([]));
      if (url === "/api/projects/project-1/modernization-runs") return new Response(JSON.stringify([]));
      throw new Error(`Unexpected request: ${url}`);
    });
    vi.stubGlobal("fetch", fetchMock);
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });

    render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <MemoryRouter initialEntries={["/"]}>
            <AppRoutes />
          </MemoryRouter>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    expect(await screen.findByRole("heading", { name: "Overview" })).toBeVisible();
    fireEvent.click(screen.getByRole("link", { name: /^Projects$/ }));
    expect(await screen.findByRole("link", { name: "Research project" })).toBeVisible();
    expect(screen.getByRole("link", { name: /^Projects$/ })).toHaveAttribute("aria-current", "page");

    fireEvent.click(screen.getAllByRole("link", { name: /^Files$/ }).find((link) =>
      link.getAttribute("href") === "/files",
    )!);
    expect(await screen.findByRole("heading", { name: "Choose a project" })).toBeVisible();
    expect(screen.getByRole("heading", { name: "Files" })).toBeVisible();

    fireEvent.click(screen.getByRole("link", { name: /^Reconstruction$/ }));
    expect(await screen.findByRole("heading", { name: "Reconstruction", level: 1 })).toBeVisible();
    await waitFor(() => expect(screen.getByRole("link", { name: /^Reconstruction$/ })).toHaveAttribute("aria-current", "page"));

    fireEvent.click(screen.getByRole("link", { name: /^Jobs$/ }));
    expect(await screen.findByRole("heading", { name: "Project operations" })).toBeVisible();

    fireEvent.click(screen.getByRole("link", { name: /^Settings$/ }));
    expect(await screen.findByText("member@example.com")).toBeVisible();
    expect(await screen.findByRole("heading", { name: "Preferences and account" })).toBeVisible();
    const themeSelectors = screen.getAllByLabelText("Theme");
    fireEvent.change(themeSelectors[1]!, { target: { value: "dark" } });
    await waitFor(() => expect(document.documentElement).toHaveAttribute("data-theme", "dark"));
    expect(window.localStorage.getItem("forgestruct-theme")).toBe("dark");
    fireEvent.click(screen.getAllByRole("button", { name: "Sign out" })[1]!);
    expect(signOut).toHaveBeenCalledOnce();
  });
});