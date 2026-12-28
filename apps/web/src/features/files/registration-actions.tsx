import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import {
  registrationsApi,
  type Registration,
  type RegistrationAction,
  type RegistrationScope,
  type RegistrationStatus,
} from "@/api/registrations";
import { ErrorState } from "@/components/feedback";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";

const RETRYABLE = new Set<RegistrationStatus>(["needs_attention", "failed", "quarantined"]);
const DISCARDABLE = new Set<RegistrationStatus>([
  "pending", "retry_wait", "needs_attention", "failed", "quarantined",
]);

interface RegistrationActionsProps {
  registration: Registration;
  scope: RegistrationScope;
  canWrite: boolean;
  /** Workspace owners and admins, and platform operators, decide about quarantined files. */
  canManageQuarantine: boolean;
}

export function RegistrationActions({
  registration,
  scope,
  canWrite,
  canManageQuarantine,
}: RegistrationActionsProps) {
  const queryClient = useQueryClient();
  const [pending, setPending] = useState<RegistrationAction | null>(null);
  const [reason, setReason] = useState("");
  const action = useMutation({
    mutationFn: (chosen: RegistrationAction) =>
      registrationsApi.act(scope, registration.id, chosen, reason),
    onSuccess: () => close(),
    onSettled: () => {
      for (const key of ["registrations", "file-registration", "registration-events", "batch"]) {
        void queryClient.invalidateQueries({ queryKey: [key] });
      }
    },
  });

  function close() {
    setPending(null);
    setReason("");
    action.reset();
  }

  const quarantined = registration.status === "quarantined";
  if (!canWrite) return null;
  if (quarantined && !canManageQuarantine) {
    return (
      <p className="text-sm text-muted-foreground">
        A workspace owner or admin decides about quarantined files.
      </p>
    );
  }
  const retryLabel = quarantined ? "Scan again" : "Retry";
  const canRetry = RETRYABLE.has(registration.status);
  const canDiscard = DISCARDABLE.has(registration.status);
  if (!canRetry && !canDiscard) return null;

  return (
    <div className="flex flex-wrap gap-2">
      {canRetry && (
        <Button
          aria-label={`${retryLabel} ${registration.original_filename}`}
          onClick={() => setPending("retry")}
          type="button"
          variant="outline"
        >
          {retryLabel}
        </Button>
      )}
      {canDiscard && (
        <Button
          aria-label={`Discard ${registration.original_filename}`}
          onClick={() => setPending("discard")}
          type="button"
          variant="outline"
        >
          Discard
        </Button>
      )}
      {pending && (
        <Dialog
          description={pending === "discard"
            ? "The uploaded content is permanently deleted and cannot be recovered. The decision stays in the history."
            : quarantined
              ? "The file is scanned with the current signatures. It is published only if no malware is found."
              : "Registration starts again with a fresh set of attempts. The uploaded content is reused."}
          onOpenChange={(open) => { if (!open) close(); }}
          open
          title={`${pending === "discard" ? "Discard" : retryLabel}: ${registration.original_filename}`}
        >
          <form
            className="space-y-4"
            onSubmit={(event) => {
              event.preventDefault();
              action.mutate(pending);
            }}
          >
            <label className="block space-y-2 text-sm font-medium">
              <span>Reason (optional, kept in the history)</span>
              <input
                className="block min-h-10 w-full rounded-md border border-input bg-background px-3 py-2 font-normal"
                maxLength={500}
                onChange={(event) => setReason(event.target.value)}
                value={reason}
              />
            </label>
            {action.isError && <ErrorState error={action.error} />}
            <div className="flex justify-end gap-3">
              <Button onClick={close} type="button" variant="outline">Cancel</Button>
              <Button
                disabled={action.isPending}
                type="submit"
                variant={pending === "discard" ? "destructive" : "default"}
              >
                {action.isPending
                  ? "Submitting…"
                  : pending === "discard" ? "Discard permanently" : `Confirm ${retryLabel.toLowerCase()}`}
              </Button>
            </div>
          </form>
        </Dialog>
      )}
    </div>
  );
}
