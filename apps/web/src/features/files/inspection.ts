import type { Registration } from "@/api/registrations";

type Inspection = Pick<
  Registration,
  "detected_format" | "file_category" | "extension_mismatch" | "scan_status" | "scan_signature"
>;

export function label(value: string): string {
  return value.replaceAll("_", " ");
}

export function describeFormat(item: Partial<Inspection>): string {
  if (!item.detected_format) return "Not identified yet";
  const category = item.file_category && item.file_category !== "unknown"
    ? ` (${label(item.file_category)})`
    : "";
  return `${item.detected_format === "unknown" ? "Unrecognized" : item.detected_format.toUpperCase()}${category}`;
}

export function describeScan(item: Partial<Inspection>): string {
  if (item.scan_status === "clean") return "No malware found";
  if (item.scan_status === "infected") {
    return `Malware found${item.scan_signature ? `: ${item.scan_signature}` : ""}`;
  }
  return "Not scanned";
}

const GUIDANCE: Record<string, string> = {
  malware_detected: "The scanner found malware. The file is locked in quarantine and cannot be downloaded or processed.",
  malware_scanner_unavailable: "The malware scanner is not reachable. The file waits and is scanned as soon as the scanner is back.",
  malware_scan_incomplete: "The scanner could not examine the whole file, for example because an archive expands beyond its limits. It was not published.",
  PARENT_PROJECT_DELETION_REQUESTED: "The project was deleted before this file was registered.",
};

export function registrationGuidance(errorCode: string | null | undefined): string | null {
  return errorCode ? GUIDANCE[errorCode] ?? null : null;
}
