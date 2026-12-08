export const OPERATION_POLL_INTERVAL_MS = 1_500;

const ACTIVE_OPERATION_STATUSES = new Set(["pending", "processing", "retry_wait"]);

export function getOperationPollInterval(status: string | null | undefined): number | false {
  return status && ACTIVE_OPERATION_STATUSES.has(status) ? OPERATION_POLL_INTERVAL_MS : false;
}