import { ApiError } from "@/api/client";
import { Button } from "@/components/ui/button";

export function LoadingState({ label }: { label: string }) {
  return <p className="py-8 text-center text-sm text-slate-600" role="status">{label}</p>;
}

export function EmptyState({ children }: { children: string }) {
  return (
    <p className="rounded-lg border border-dashed border-slate-300 bg-white px-4 py-10 text-center text-sm text-slate-600" role="status">
      {children}
    </p>
  );
}

export function ErrorState({ error, onRetry }: { error: unknown; onRetry: () => void }) {
  const message = error instanceof ApiError
    ? error.message
    : "We could not load this information. Please try again.";
  const requestId = error instanceof ApiError ? error.requestId : undefined;

  return (
    <div className="space-y-3 rounded-lg border border-red-200 bg-red-50 p-4" role="alert">
      <p className="text-sm text-red-900">{message}</p>
      {requestId && <p className="text-xs text-red-800">For support, provide request ID: {requestId}</p>}
      <Button onClick={() => void onRetry()} type="button" variant="outline">Retry</Button>
    </div>
  );
}