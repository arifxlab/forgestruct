import { Suspense, useState } from "react";
import { Link, NavLink, Outlet, useLocation } from "react-router-dom";

import { Button } from "@/components/ui/button";
import { Icon, type IconName } from "@/components/ui/icon";
import { ThemeSelector } from "@/components/ui/theme-selector";
import { useAuth } from "@/auth/auth-context";
import { cn } from "@/lib/utils";

const navigation: Array<{ label: string; icon: IconName; to?: string }> = [
  { label: "Overview", icon: "overview", to: "/" },
  { label: "Projects", icon: "projects", to: "/projects" },
  { label: "Files", icon: "files", to: "/files" },
  { label: "Reconstruction", icon: "reconstruction", to: "/reconstruction" },
  { label: "Jobs", icon: "jobs", to: "/jobs" },
  { label: "Settings", icon: "settings", to: "/settings" },
];

function getPageTitle(pathname: string): string {
  if (pathname === "/" || pathname === "/__design-preview") return "Overview";
  if (pathname === "/projects" || /^\/workspaces\/[^/]+\/projects(?:\/[^/]+)?$/.test(pathname)) return "Projects";
  if (pathname === "/files" || /^\/workspaces\/[^/]+\/projects\/[^/]+\/(?:files|file-purges|registrations)(?:\/|$)/.test(pathname)) return "Files";
  if (pathname === "/reconstruction" || pathname.includes("/reconstruction")) return "Reconstruction";
  if (pathname === "/jobs" || pathname.startsWith("/jobs/") || pathname.startsWith("/operations")) return "Jobs";
  if (pathname === "/settings") return "Settings";
  return "ForgeStruct";
}

function isNavigationActive(label: string, pathname: string): boolean {
  if (label === "Overview") return pathname === "/";
  if (label === "Projects") {
    return pathname === "/projects" || /^\/workspaces\/[^/]+\/projects(?:\/[^/]+)?$/.test(pathname);
  }
  if (label === "Files") {
    return pathname === "/files" || /^\/workspaces\/[^/]+\/projects\/[^/]+\/(?:files|file-purges|registrations)(?:\/|$)/.test(pathname);
  }
  if (label === "Reconstruction") return pathname === "/reconstruction" || pathname.includes("/reconstruction");
  if (label === "Jobs") return pathname.startsWith("/jobs") || pathname.startsWith("/operations");
  return pathname === "/settings";
}

export function AppShell() {
  const { user, signOut } = useAuth();
  const { pathname } = useLocation();
  const [mobileNavigationOpen, setMobileNavigationOpen] = useState(false);

  return (
    <div className="min-h-screen md:grid md:grid-cols-[14rem_minmax(0,1fr)]">
      <aside
        className={cn(
          "border-b border-border bg-sidebar text-sidebar-foreground md:sticky md:top-0 md:h-screen md:border-b-0 md:border-r",
          mobileNavigationOpen ? "block" : "hidden md:block",
        )}
        id="primary-navigation"
      >
        <div className="flex items-center justify-between px-5 py-5">
          <Link className="text-lg font-semibold tracking-tight" onClick={() => setMobileNavigationOpen(false)} to="/">
            ForgeStruct
          </Link>
          <Button
            aria-label="Close navigation"
            className="md:hidden"
            onClick={() => setMobileNavigationOpen(false)}
            type="button"
            variant="ghost"
          >
            <Icon className="h-5 w-5" name="close" />
          </Button>
        </div>
        <nav aria-label="Primary" className="space-y-1 px-3 pb-5">
          <p className="px-3 pb-2 pt-1 text-[11px] font-semibold uppercase tracking-[0.12em] text-sidebar-muted">
            Workspace
          </p>
          {navigation.map((item) => item.to ? (
            <Link
              aria-current={isNavigationActive(item.label, pathname) ? "page" : undefined}
              className={cn(
                "flex min-h-10 items-center gap-3 rounded-md px-3 text-sm font-medium transition-colors focus-visible:ring-2 focus-visible:ring-ring",
                isNavigationActive(item.label, pathname)
                  ? "bg-sidebar-foreground/10 text-sidebar-foreground"
                  : "text-sidebar-muted hover:bg-sidebar-foreground/5 hover:text-sidebar-foreground",
              )}
              key={item.label}
              onClick={() => setMobileNavigationOpen(false)}
              to={item.to}
            >
              <Icon className="h-[18px] w-[18px] shrink-0" name={item.icon} />
              {item.label}
            </Link>
          ) : null)}
          {user?.is_platform_operator && (
            <NavLink
              className={({ isActive }) => cn(
                "flex min-h-10 items-center gap-3 rounded-md px-3 text-sm font-medium transition-colors",
                isActive ? "bg-sidebar-foreground/10 text-sidebar-foreground" : "text-sidebar-muted hover:bg-sidebar-foreground/5 hover:text-sidebar-foreground",
              )}
              onClick={() => setMobileNavigationOpen(false)}
              to="/operations"
            >
              <Icon className="h-[18px] w-[18px] shrink-0" name="jobs" />
              Operations
            </NavLink>
          )}
        </nav>
        <div className="border-t border-sidebar-foreground/10 px-5 py-4 md:absolute md:inset-x-0 md:bottom-0">
          <p className="truncate text-xs text-sidebar-muted">{user?.email}</p>
          <Button
            className="mt-3 w-full justify-start px-2 text-sidebar-foreground hover:bg-sidebar-foreground/10"
            onClick={signOut}
            type="button"
            variant="ghost"
          >
            Sign out
          </Button>
        </div>
      </aside>
      <div className="min-w-0">
        <header className="border-b border-border bg-background">
          <div className="flex min-h-[4.5rem] items-center justify-between gap-3 px-4 sm:px-6 lg:px-8">
            <div className="flex min-w-0 items-center gap-2">
              <Button
                aria-controls="primary-navigation"
                aria-expanded={mobileNavigationOpen}
                aria-label={mobileNavigationOpen ? "Close navigation" : "Open navigation"}
                className="shrink-0 px-2 md:hidden"
                onClick={() => setMobileNavigationOpen((isOpen) => !isOpen)}
                type="button"
                variant="ghost"
              >
                <Icon className="h-5 w-5" name={mobileNavigationOpen ? "close" : "menu"} />
              </Button>
              <h1 className="truncate text-lg font-semibold tracking-tight sm:text-xl">{getPageTitle(pathname)}</h1>
            </div>
            <ThemeSelector />
          </div>
        </header>
        <main className="mx-auto w-full max-w-[1440px] px-4 py-6 sm:px-6 sm:py-8 lg:px-8" id="main-content">
          <Suspense fallback={<p className="py-8 text-center text-sm text-muted-foreground" role="status">Loading section…</p>}>
            <Outlet />
          </Suspense>
        </main>
      </div>
    </div>
  );
}