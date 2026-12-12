import { Link, Outlet } from "react-router-dom";

import { Button } from "@/components/ui/button";
import { useAuth } from "@/auth/auth-context";

export function AppShell() {
  const { user, signOut } = useAuth();

  return (
    <div className="min-h-screen">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-4 px-4 py-4 sm:px-6">
          <Link className="text-lg font-semibold tracking-tight" to="/">ForgeStruct</Link>
          <div className="flex items-center gap-3">
            {user?.is_platform_operator && <Link className="text-sm font-medium text-slate-700 hover:underline" to="/operations">Operations</Link>}
            <span className="max-w-48 truncate text-sm text-slate-600">{user?.email}</span>
            <Button onClick={signOut} type="button" variant="outline">Sign out</Button>
          </div>
        </div>
      </header>
      <main className="mx-auto max-w-6xl px-4 py-8 sm:px-6">
        <Outlet />
      </main>
    </div>
  );
}