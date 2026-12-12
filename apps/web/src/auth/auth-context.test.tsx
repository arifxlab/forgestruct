import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { getAccessToken, setAccessToken } from "@/api/client";
import { AuthProvider, useAuth } from "@/auth/auth-context";

let signInAttempt: Promise<void> | null = null;

function AuthControls() {
  const { user, isLoading, signIn, signOut } = useAuth();
  const [hasSignInError, setHasSignInError] = useState(false);

  function startSignIn() {
    signInAttempt = signIn("user@example.com", "correct horse battery staple");
    void signInAttempt.catch(() => setHasSignInError(true));
  }

  return (
    <div>
      <p data-testid="authenticated-user">{user?.email ?? "signed out"}</p>
      <p data-testid="auth-loading">{isLoading ? "loading" : "ready"}</p>
      {hasSignInError && <p role="alert">Sign in failed</p>}
      <button onClick={startSignIn} type="button">Sign in</button>
      <button onClick={signOut} type="button">Sign out</button>
    </div>
  );
}

function renderAuth() {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { gcTime: Infinity, retry: false },
    },
  });
  const view = render(
    <QueryClientProvider client={queryClient}>
      <AuthProvider>
        <AuthControls />
      </AuthProvider>
    </QueryClientProvider>,
  );
  return { ...view, queryClient };
}

function mockSuccessfulLogin(expiresIn: unknown, email = "user@example.com") {
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(
      new Response(
        JSON.stringify({ access_token: `token-${email}`, token_type: "bearer", expires_in: expiresIn }),
        { status: 200 },
      ),
    )
    .mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          id: `id-${email}`,
          email,
          created_at: "2026-01-01T00:00:00Z",
          is_platform_operator: false,
        }),
        { status: 200 },
      ),
    );
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

async function flushMicrotasks() {
  for (let index = 0; index < 10; index += 1) {
    await Promise.resolve();
  }
}

async function signIn() {
  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    await signInAttempt?.catch(() => undefined);
  });
}

afterEach(() => {
  signInAttempt = null;
  setAccessToken(null);
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("auth token expiration", () => {
  it("clears the token and authenticated user when the token expires", async () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-01-01T00:00:00Z"));
    mockSuccessfulLogin(5);
    renderAuth();

    await signIn();
    expect(screen.getByTestId("authenticated-user")).toHaveTextContent("user@example.com");
    expect(getAccessToken()).toBe("token-user@example.com");

    await act(async () => {
      await vi.advanceTimersByTimeAsync(4999);
    });
    expect(screen.getByTestId("authenticated-user")).toHaveTextContent("user@example.com");

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(screen.getByTestId("authenticated-user")).toHaveTextContent("signed out");
    expect(screen.getByTestId("auth-loading")).toHaveTextContent("ready");
    expect(getAccessToken()).toBeNull();
  });

  it("clears cached private query data at expiration", async () => {
    vi.useFakeTimers();
    mockSuccessfulLogin(3);
    const { queryClient } = renderAuth();

    await signIn();
    queryClient.setQueryData(["private", "workspaces"], [{ id: "private-workspace" }]);
    expect(queryClient.getQueryData(["private", "workspaces"])).toBeDefined();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(3000);
    });
    expect(queryClient.getQueryData(["private", "workspaces"])).toBeUndefined();
  });

  it("cancels the expiration timer when the user signs out", async () => {
    vi.useFakeTimers();
    mockSuccessfulLogin(30);
    renderAuth();

    await signIn();
    expect(vi.getTimerCount()).toBe(1);

    fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
    expect(getAccessToken()).toBeNull();
    expect(screen.getByTestId("authenticated-user")).toHaveTextContent("signed out");
    expect(vi.getTimerCount()).toBe(0);
  });

  it("ignores a stale expiration callback after a replacement login", async () => {
    vi.useFakeTimers();
    const setTimeoutSpy = vi.spyOn(window, "setTimeout");
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ access_token: "first-token", token_type: "bearer", expires_in: 5 }),
          { status: 200 }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ id: "first-user", email: "first@example.com", created_at: "2026-01-01T00:00:00Z" }),
          { status: 200 }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ access_token: "second-token", token_type: "bearer", expires_in: 20 }),
          { status: 200 }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ id: "second-user", email: "second@example.com", created_at: "2026-01-01T00:00:00Z" }),
          { status: 200 }),
      );
    vi.stubGlobal("fetch", fetchMock);
    renderAuth();

    await signIn();
    const oldExpirationCallback = setTimeoutSpy.mock.calls
      .find(([, delay]) => delay === 5000)?.[0];
    expect(oldExpirationCallback).toEqual(expect.any(Function));

    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
      await signInAttempt?.catch(() => undefined);
    });
    expect(getAccessToken()).toBe("second-token");
    expect(screen.getByTestId("authenticated-user")).toHaveTextContent("second@example.com");

    act(() => (oldExpirationCallback as () => void)());
    expect(getAccessToken()).toBe("second-token");
    expect(screen.getByTestId("authenticated-user")).toHaveTextContent("second@example.com");
  });

  it("clears the token and timer when the provider unmounts", async () => {
    vi.useFakeTimers();
    mockSuccessfulLogin(30);
    const { unmount } = renderAuth();

    await signIn();
    expect(getAccessToken()).toBe("token-user@example.com");
    expect(vi.getTimerCount()).toBe(1);

    unmount();
    expect(getAccessToken()).toBeNull();
    expect(vi.getTimerCount()).toBe(0);
  });

  it.each([
    ["zero", 0],
    ["negative", -1],
    ["non-numeric", "not-a-number"],
    ["missing", null],
  ])("rejects an invalid %s expiration value", async (_label, expiresIn) => {
    vi.useFakeTimers();
    const fetchMock = mockSuccessfulLogin(expiresIn);
    renderAuth();

    await signIn();
    expect(screen.getByRole("alert")).toBeVisible();
    expect(fetchMock).toHaveBeenCalledOnce();
    expect(getAccessToken()).toBeNull();
    expect(screen.getByTestId("authenticated-user")).toHaveTextContent("signed out");
    expect(vi.getTimerCount()).toBe(0);
  });

  it("does not authenticate if expiration is reached while /auth/me is pending", async () => {
    vi.useFakeTimers();
    let resolveMe!: (response: Response) => void;
    const meResponse = new Promise<Response>((resolve) => {
      resolveMe = resolve;
    });
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ access_token: "short-lived-token", token_type: "bearer", expires_in: 1 }),
          { status: 200 }),
      )
      .mockReturnValueOnce(meResponse);
    vi.stubGlobal("fetch", fetchMock);
    renderAuth();

    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
      await flushMicrotasks();
    });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(getAccessToken()).toBe("short-lived-token");

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1000);
    });
    await act(async () => {
      resolveMe(new Response(
        JSON.stringify({ id: "late-user", email: "late@example.com", created_at: "2026-01-01T00:00:00Z" }),
        { status: 200 },
      ));
      await flushMicrotasks();
    });

    expect(getAccessToken()).toBeNull();
    expect(screen.getByTestId("authenticated-user")).toHaveTextContent("signed out");
  });
});