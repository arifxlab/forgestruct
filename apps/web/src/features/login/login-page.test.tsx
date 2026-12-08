import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { setAccessToken } from "@/api/client";
import { AuthProvider } from "@/auth/auth-context";
import { ProtectedRoute } from "@/auth/protected-route";
import { LoginPage } from "@/features/login/login-page";

function renderWithAuth(initialEntry = "/") {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter
        future={{ v7_startTransition: true, v7_relativeSplatPath: true }}
        initialEntries={[initialEntry]}
      >
        <AuthProvider>
          <Routes>
            <Route path="/login" element={<LoginPage />} />
            <Route
              path="/private"
              element={
                <ProtectedRoute>
                  <h1>Private page</h1>
                </ProtectedRoute>
              }
            />
            <Route path="/" element={<ProtectedRoute><h1>Private page</h1></ProtectedRoute>} />
          </Routes>
        </AuthProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

afterEach(() => {
  setAccessToken(null);
  vi.unstubAllGlobals();
});

describe("login and route protection", () => {
  it("redirects unauthenticated users from protected pages to login", async () => {
    renderWithAuth("/private");

    expect(await screen.findByRole("heading", { name: "Sign in to ForgeStruct" })).toBeVisible();
    expect(screen.queryByRole("heading", { name: "Private page" })).not.toBeInTheDocument();
  });

  it("logs in, verifies /auth/me, and navigates to the requested page", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ access_token: "memory-token", token_type: "bearer", expires_in: 300 }),
          { status: 200 }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ id: "user-1", email: "user@example.com", created_at: "2026-01-01T00:00:00Z" }),
          { status: 200 }),
      );
    vi.stubGlobal("fetch", fetchMock);
    renderWithAuth("/private");

    fireEvent.change(await screen.findByLabelText("Email"), { target: { value: "user@example.com" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "long-enough-password" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));

    expect(await screen.findByRole("heading", { name: "Private page" })).toBeVisible();
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    expect(fetchMock.mock.calls[0][0]).toBe("/api/auth/login");
    expect(fetchMock.mock.calls[1][0]).toBe("/api/auth/me");
    expect(new Headers(fetchMock.mock.calls[1][1].headers).get("Authorization")).toBe("Bearer memory-token");
  });

  it("shows a safe backend error and does not authenticate on failed login", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({
        error: { code: "unauthorized", message: "Unauthorized", request_id: "req-login" },
      }), { status: 401 }),
    );
    vi.stubGlobal("fetch", fetchMock);
    renderWithAuth("/login");

    fireEvent.change(await screen.findByLabelText("Email"), { target: { value: "user@example.com" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "incorrect-password" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Unauthorized");
    expect(fetchMock).toHaveBeenCalledOnce();
  });
});