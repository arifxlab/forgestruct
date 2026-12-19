import type { ReactNode } from "react";

import { Icon } from "@/components/ui/icon";

export function DropdownMenu({ label, children }: { label: string; children: ReactNode }) {
  return (
    <details className="group relative inline-block">
      <summary className="flex min-h-10 cursor-pointer list-none items-center gap-2 rounded-md border border-border bg-card px-3 text-sm font-medium text-foreground hover:bg-muted focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring [&::-webkit-details-marker]:hidden">
        {label}
        <Icon className="h-4 w-4 text-muted-foreground transition-transform group-open:rotate-180" name="chevronDown" />
      </summary>
      <div className="absolute right-0 top-full z-20 mt-2 min-w-48 rounded-md border border-border bg-popover p-1 text-popover-foreground shadow-lg">
        {children}
      </div>
    </details>
  );
}