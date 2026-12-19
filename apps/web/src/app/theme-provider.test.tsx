import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ThemeProvider } from "@/app/theme-provider";
import { ThemeSelector } from "@/components/ui/theme-selector";

describe("theme preference", () => {
  let systemPreference: MediaQueryList;
  let systemChange: (() => void) | undefined;
  let systemMatches = false;

  beforeEach(() => {
    window.localStorage.clear();
    systemMatches = false;
    systemPreference = {
      get matches() {
        return systemMatches;
      },
      media: "(prefers-color-scheme: dark)",
      onchange: null,
      addEventListener: vi.fn((_event, listener) => {
        systemChange = listener as () => void;
      }),
      removeEventListener: vi.fn(),
      addListener: vi.fn(),
      removeListener: vi.fn(),
      dispatchEvent: vi.fn(),
    };
    vi.stubGlobal("matchMedia", vi.fn(() => systemPreference));
  });

  afterEach(() => {
    document.documentElement.removeAttribute("data-theme");
    vi.unstubAllGlobals();
  });

  it("follows the operating-system preference until a theme is explicitly selected", async () => {
    render(
      <ThemeProvider>
        <ThemeSelector />
      </ThemeProvider>,
    );

    await waitFor(() => expect(document.documentElement.dataset.theme).toBe("light"));
    expect(screen.getByLabelText("Theme")).toHaveValue("system");

    await act(async () => {
      systemMatches = true;
      systemChange?.();
    });
    expect(document.documentElement.dataset.theme).toBe("dark");

    fireEvent.change(screen.getByLabelText("Theme"), { target: { value: "light" } });
    await waitFor(() => expect(document.documentElement.dataset.theme).toBe("light"));
    expect(window.localStorage.getItem("forgestruct-theme")).toBe("light");

    await act(async () => {
      systemMatches = false;
      systemChange?.();
    });
    expect(document.documentElement.dataset.theme).toBe("light");
  });

  it("restores a saved theme preference on the next render", async () => {
    window.localStorage.setItem("forgestruct-theme", "dark");
    systemMatches = false;

    render(
      <ThemeProvider>
        <ThemeSelector />
      </ThemeProvider>,
    );

    await waitFor(() => expect(document.documentElement.dataset.theme).toBe("dark"));
    expect(screen.getByLabelText("Theme")).toHaveValue("dark");
  });
});