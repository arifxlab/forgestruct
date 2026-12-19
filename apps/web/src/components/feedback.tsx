import { ApiError } from "@/api/client";
import { Button } from "@/components/ui/button";

export function LoadingState({ label }: { label: string }) {
  return <p className="py-8 text-center text-sm text-muted-foreground" role="status">{label}</p>;
}

export function EmptyState({ children }: { children: string }) {
  return (
    <p className="rounded-lg border border-dashed border-border bg-muted px-4 py-8 text-center text-sm text-muted-foreground" role="status">
      {children}
    </p>
  );
}

export function ErrorState({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  const message = error instanceof ApiError
    ? error.message
    : "We could not load or complete this request. Please try again.";
  const requestId = error instanceof ApiError ? error.requestId : undefined;

  return (
    <div className="space-y-3 rounded-lg border border-destructive/40 bg-destructive/5 p-4" role="alert">
      <p className="text-sm text-destructive">{message}</p>
      {requestId && <p className="text-xs text-destructive">For support, provide request ID: {requestId}</p>}
      {onRetry && <Button onClick={() => void onRetry()} type="button" variant="outline">Retry</Button>}
    </div>
  );
}