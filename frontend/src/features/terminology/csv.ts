import { downloadBlob } from "../../lib/download";
import { type QueryClient } from "@tanstack/react-query";
import { enc, http } from "../../api/client";
import { refreshTerminology, terminologyUrl, type Proposal, type ProposalStatus } from "./terminology";

export type PreviewStatus = "new" | "duplicate" | "conflict" | "invalid" | "excluded";
export type CsvValues = Pick<Proposal, "fact_type" | "label" | "code" | "unit" | "alias">;
export type CsvEdits = Record<number, CsvValues | null>;
export type PreviewRow = CsvValues & {
  line: number;
  status: PreviewStatus;
  message: string;
};
export type Preview = { token: string; rows: PreviewRow[] };

export type Batch = {
  id: string;
  created_at: string;
  created_by: string;
  rolled_back_at: string | null;
  rolled_back_by: string | null;
  counts: Record<ProposalStatus | "duplicate" | "excluded", number>;
  total: number;
  revision: string;
};
export type BatchRow = Proposal & { line: number; target_id: string | null };
export type BatchDetail = Batch & {
  rows: BatchRow[];
  duplicates: number[];
  excluded: number[];
  blockers: number;
  dependencies?: { alias: string; label: string; status: "approved" | "pending" }[];
};

export const importsUrl = terminologyUrl + "/imports";
export const importsKey = ["terminology-imports"] as const;
export const batchKey = (id: string) => [...importsKey, id] as const;
export const batchUrl = (id: string) => importsUrl + "/" + enc(id);
export const csvMaxSize = 2 * 1024 * 1024;
export const csvRowsPerPage = 12;

export const previewStatus: Record<PreviewStatus, { label: string; color: string }> = {
  new: { label: "Новая запись", color: "blue" },
  duplicate: { label: "Дубль", color: "gray" },
  conflict: { label: "Конфликт", color: "orange" },
  invalid: { label: "Ошибка", color: "red" },
  excluded: { label: "Исключено", color: "gray" },
};

export function csvForm(file: File, edits: CsvEdits) {
  const form = new FormData();
  form.append("file", file, "terminology.csv");
  if (Object.keys(edits).length) form.append("edits", JSON.stringify(edits));
  return form;
}

export async function downloadCsv(kind: "export" | "template" | "parts", admin = false) {
  const base = admin ? "/api/admin/terminology" : terminologyUrl;
  const path = kind === "parts" ? "export.zip" : kind + ".csv";
  return downloadFile(base + "/" + path, kind === "parts" ? "terminology.zip" : kind === "template" ? "terminology-template.csv" : "terminology.csv");
}

export async function downloadFile(path: string, filename: string) {
  const blob = await http.getBlob(path);
  downloadBlob(blob, filename);
}

export function updateBatch(client: QueryClient, batch: BatchDetail) {
  // Запущенное до решения чтение не должно вернуть старый состав очереди.
  void client.cancelQueries({ queryKey: batchKey(batch.id), exact: true });
  client.setQueryData(batchKey(batch.id), batch);
  void client.invalidateQueries({ queryKey: importsKey, exact: true });
  void refreshTerminology(client);
}
