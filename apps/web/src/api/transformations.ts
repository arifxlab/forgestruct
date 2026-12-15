import type { components } from "@/api/generated/schema";
import { apiDownload, apiGet, apiPost, type ApiDownload } from "@/api/client";

export type XlsxCsvTransformation = components["schemas"]["XlsxCsvTransformationResponse"];
export type RegisteredTransformation = components["schemas"]["TransformationResponse"];
export type TransformationRequest = components["schemas"]["TransformationRequest"];
export type TransformationFormat = "pdf" | "docx" | "xlsx" | "csv" | "json" | "html";

export interface TransformationCapability {
  identifier: string;
  source_format: TransformationFormat;
  target_format: TransformationFormat;
  output_extension: string;
  output_media_type: string;
}

export interface TransformationCapabilitiesResponse {
  items: TransformationCapability[];
  source_formats: TransformationFormat[];
  target_formats: TransformationFormat[];
}

export interface CsvJsonTransformationOptions {
  encoding: "utf-8" | "utf-8-sig";
  delimiter: string;
  has_header: boolean;
}

export interface JsonCsvTransformationOptions {
  encoding: "utf-8" | "utf-8-sig";
  delimiter: string;
  include_header: boolean;
}

export interface CsvJsonTransformation {
  id: string;
  source_file_asset_id: string;
  transformation_identifier: string;
  processing_operation_id: string;
  processing_operation_status: string;
  processing_operation_attempt_count: number;
  processing_operation_last_error_code: string | null;
  output_file_asset_id: string | null;
  output_file_asset: {
    id: string;
    project_id: string;
    original_filename: string;
    original_extension: string | null;
    declared_media_type: string | null;
    size_bytes: number;
    sha256: string;
    status: string;
    created_at: string;
  } | null;
  created_at: string;
  updated_at: string;
}

export type JsonCsvTransformation = CsvJsonTransformation;

export const XLSX_TO_CSV_TRANSFORMATION_ID = "xlsx-to-csv";
export const CSV_TO_JSON_TRANSFORMATION_ID = "csv-to-json";
export const JSON_TO_CSV_TRANSFORMATION_ID = "json-to-csv";
export const CSV_TO_XLSX_TRANSFORMATION_ID = "csv-to-xlsx";
export const JSON_TO_XLSX_TRANSFORMATION_ID = "json-to-xlsx";
export const XLSX_TO_JSON_TRANSFORMATION_ID = "xlsx-to-json";
export const JSON_TO_HTML_TRANSFORMATION_ID = "json-to-html";
export const CSV_TO_HTML_TRANSFORMATION_ID = "csv-to-html";

export const transformationsApi = {
  capabilities(
    projectId: string,
    sourceFormat?: TransformationFormat,
    targetFormat?: TransformationFormat,
  ): Promise<TransformationCapabilitiesResponse> {
    const query = new URLSearchParams();
    if (sourceFormat) {
      query.set("source_format", sourceFormat);
    }
    if (targetFormat) {
      query.set("target_format", targetFormat);
    }
    const suffix = query.size > 0 ? `?${query.toString()}` : "";
    return apiGet(
      `/projects/${encodeURIComponent(projectId)}/transformation-capabilities${suffix}`,
    );
  },
  createRegistered(
    fileAssetId: string,
    request: TransformationRequest,
    idempotencyKey: string,
  ): Promise<RegisteredTransformation> {
    return apiPost(
      `/files/${encodeURIComponent(fileAssetId)}/transformations`,
      request,
      { headers: { "Idempotency-Key": idempotencyKey } },
    );
  },
  registeredStatus(fileAssetId: string, transformationId: string): Promise<RegisteredTransformation> {
    return apiGet(
      `/files/${encodeURIComponent(fileAssetId)}/transformations/${encodeURIComponent(transformationId)}`,
    );
  },
  downloadRegistered(
    fileAssetId: string,
    transformationId: string,
    mediaType?: string,
  ): Promise<ApiDownload> {
    return apiDownload(
      `/files/${encodeURIComponent(fileAssetId)}/transformations/${encodeURIComponent(transformationId)}/content`,
      mediaType,
    );
  },
  create(
    fileAssetId: string,
    worksheetId: string,
    idempotencyKey: string,
  ): Promise<XlsxCsvTransformation> {
    return apiPost(
      `/files/${encodeURIComponent(fileAssetId)}/xlsx-csv-transformations`,
      { worksheet_id: worksheetId },
      { headers: { "Idempotency-Key": idempotencyKey } },
    );
  },
  status(fileAssetId: string, transformationId: string): Promise<XlsxCsvTransformation> {
    return apiGet(
      `/files/${encodeURIComponent(fileAssetId)}/xlsx-csv-transformations/${encodeURIComponent(transformationId)}`,
    );
  },
  download(fileAssetId: string, transformationId: string): Promise<ApiDownload> {
    return apiDownload(
      `/files/${encodeURIComponent(fileAssetId)}/xlsx-csv-transformations/${encodeURIComponent(transformationId)}/content`,
    );
  },
  createCsvJson(
    fileAssetId: string,
    options: CsvJsonTransformationOptions,
    idempotencyKey: string,
  ): Promise<CsvJsonTransformation> {
    return apiPost(
      `/files/${encodeURIComponent(fileAssetId)}/csv-json-transformations`,
      options,
      { headers: { "Idempotency-Key": idempotencyKey } },
    );
  },
  csvJsonStatus(fileAssetId: string, transformationId: string): Promise<CsvJsonTransformation> {
    return apiGet(
      `/files/${encodeURIComponent(fileAssetId)}/csv-json-transformations/${encodeURIComponent(transformationId)}`,
    );
  },
  downloadCsvJson(fileAssetId: string, transformationId: string): Promise<ApiDownload> {
    return apiDownload(
      `/files/${encodeURIComponent(fileAssetId)}/csv-json-transformations/${encodeURIComponent(transformationId)}/content`,
      "application/json",
    );
  },
  createJsonCsv(
    fileAssetId: string,
    options: JsonCsvTransformationOptions,
    idempotencyKey: string,
  ): Promise<JsonCsvTransformation> {
    return apiPost(
      `/files/${encodeURIComponent(fileAssetId)}/json-csv-transformations`,
      options,
      { headers: { "Idempotency-Key": idempotencyKey } },
    );
  },
  jsonCsvStatus(fileAssetId: string, transformationId: string): Promise<JsonCsvTransformation> {
    return apiGet(
      `/files/${encodeURIComponent(fileAssetId)}/json-csv-transformations/${encodeURIComponent(transformationId)}`,
    );
  },
  downloadJsonCsv(fileAssetId: string, transformationId: string): Promise<ApiDownload> {
    return apiDownload(
      `/files/${encodeURIComponent(fileAssetId)}/json-csv-transformations/${encodeURIComponent(transformationId)}/content`,
      "text/csv",
    );
  },
};