import { Badge } from "@/components/ui/badge";

function label(value: string): string {
  return value.replaceAll("_", " ");
}

export function OperationStatus({
  status,
  outcome,
}: {
  status: string;
  outcome?: string | null;
}) {
  const variant = status === "succeeded" || status === "completed"
    ? "success"
    : status === "failed"
      ? "warning"
      : "outline";

  return (
    <div aria-label={`Operation status: ${label(status)}${outcome ? `, outcome: ${label(outcome)}` : ""}`} className="flex flex-wrap gap-1">
      <Badge variant={variant}>Status: {label(status)}</Badge>
      {outcome && <Badge variant="outline">Outcome: {label(outcome)}</Badge>}
    </div>
  );
}