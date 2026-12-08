import type { components } from "@/api/generated/schema";
import { apiDownload, apiGet, apiPost, type ApiDownload } from "@/api/client";

export type XlsxCsvTransformation = components["schemas"]["XlsxCsvTransformationResponse"];

export const transformationsApi = {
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
};