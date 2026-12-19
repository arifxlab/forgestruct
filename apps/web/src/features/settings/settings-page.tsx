import { useAuth } from "@/auth/auth-context";
import { Button } from "@/components/ui/button";
import { ThemeSelector } from "@/components/ui/theme-selector";

export function SettingsPage() {
  const { user, signOut } = useAuth();

  return (
    <section className="max-w-3xl space-y-6">
      <div>
        <h2 className="text-xl font-semibold tracking-tight">Preferences and account</h2>
        <p className="mt-1 text-sm text-muted-foreground">
          Manage the preferences and session actions available in this application.
        </p>
      </div>
      <section aria-labelledby="appearance-heading" className="rounded-lg border border-border bg-card p-5 shadow-panel">
        <h3 className="font-semibold" id="appearance-heading">Appearance</h3>
        <p className="mt-1 text-sm text-muted-foreground">
          Choose a theme for this browser. Your preference is saved locally on this device.
        </p>
        <div className="mt-4">
          <ThemeSelector id="settings-theme-selector" />
        </div>
      </section>
      <section aria-labelledby="account-heading" className="rounded-lg border border-border bg-card p-5 shadow-panel">
        <h3 className="font-semibold" id="account-heading">Account session</h3>
        {user ? (
          <dl className="mt-4 grid gap-4 text-sm sm:grid-cols-2">
            <div className="min-w-0">
              <dt className="text-muted-foreground">Signed in as</dt>
              <dd className="mt-1 break-all font-medium">{user.email}</dd>
            </div>
            <div>
              <dt className="text-muted-foreground">Account type</dt>
              <dd className="mt-1 font-medium">
                {user.is_platform_operator ? "Platform operator" : "Workspace member"}
              </dd>
            </div>
          </dl>
        ) : (
          <p className="mt-3 text-sm text-muted-foreground">No authenticated account is available.</p>
        )}
        <p className="mt-4 text-xs text-muted-foreground">
          Session credentials are held in memory and are not displayed here.
        </p>
        <Button className="mt-4" onClick={signOut} type="button" variant="outline">Sign out</Button>
      </section>
      <p className="text-sm text-muted-foreground">
        Account profile editing and server-managed preferences are not available in this release.
      </p>
    </section>
  );
}