import type { components } from "@/api/generated/schema";
import { apiGet } from "@/api/client";

export type PdfExtraction = components["schemas"]["PdfExtractionResponse"];
export type DocxExtraction = components["schemas"]["DocxExtractionResponse"];
export type XlsxExtraction = components["schemas"]["XlsxExtractionResponse"];
export type XlsxExtractionCellPage = components["schemas"]["XlsxExtractionCellPageResponse"];
export type CsvExtractionPage = components["schemas"]["CsvExtractionPageResponse"];
export type TxtExtractionPage = components["schemas"]["TxtExtractionPageResponse"];

export interface XlsxCellCursor {
  after_row: number;
  after_column: number;
}

export const extractionApi = {
  pdf(fileAssetId: string): Promise<PdfExtraction> {
    return apiGet(`/files/${encodeURIComponent(fileAssetId)}/pdf-extraction`);
  },
  docx(fileAssetId: string): Promise<DocxExtraction> {
    return apiGet(`/files/${encodeURIComponent(fileAssetId)}/docx-extraction`);
  },
  xlsx(fileAssetId: string): Promise<XlsxExtraction> {
    return apiGet(`/files/${encodeURIComponent(fileAssetId)}/xlsx-extraction`);
  },
  xlsxCells(
    fileAssetId: string,
    worksheetId: string,
    limit = 100,
    cursor: XlsxCellCursor | null = null,
  ): Promise<XlsxExtractionCellPage> {
    const query = new URLSearchParams({ limit: String(limit) });
    if (cursor) {
      query.set("after_row", String(cursor.after_row));
      query.set("after_column", String(cursor.after_column));
    }
    return apiGet(
      `/files/${encodeURIComponent(fileAssetId)}/xlsx-extraction/worksheets/${encodeURIComponent(worksheetId)}/cells?${query.toString()}`,
    );
  },
  csv(fileAssetId: string, limit = 100, afterSequence = 0): Promise<CsvExtractionPage> {
    const query = new URLSearchParams({
      limit: String(limit),
      after_sequence: String(afterSequence),
    });
    return apiGet(`/files/${encodeURIComponent(fileAssetId)}/csv-extraction?${query.toString()}`);
  },
  txt(fileAssetId: string, limit = 100, afterSequence = 0): Promise<TxtExtractionPage> {
    const query = new URLSearchParams({
      limit: String(limit),
      after_sequence: String(afterSequence),
    });
    return apiGet(`/files/${encodeURIComponent(fileAssetId)}/txt-extraction?${query.toString()}`);
  },
};