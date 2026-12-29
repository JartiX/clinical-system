// Хуки TanStack Query: загрузка данных с кэшем и сброс кэша после изменений

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { enc, http } from "./client";
import { readPrivatePackage } from "../features/upload/privatePackage";
import type {
  Activity,
  DocumentDetail,
  DocumentPatch,
  DocumentSummary,
  Measurement,
  NameConflict,
  Patient,
  ShaclResult,
  SourceFileRow,
  TableNames,
  UploadResult,
  VocabularyEntry,
} from "./types";

export const keys = {
  patients: ["patients"] as const,
  patient: (code: string) => ["patient", code] as const,
  documents: (code: string) => ["patient", code, "documents"] as const,
  document: (id: string) => ["document", id] as const,
  measurements: (code: string) => ["patient", code, "measurements"] as const,
  history: (code: string) => ["patient", code, "history"] as const,
  files: (code: string) => ["patient", code, "files"] as const,
  vocabulary: ["vocabulary"] as const,
};

export const usePatients = () => useQuery({ queryKey: keys.patients, queryFn: () => http.get<Patient[]>("/api/patients") });

export const useDocuments = (code: string) =>
  useQuery({
    queryKey: keys.documents(code),
    queryFn: () => http.get<DocumentSummary[]>(`/api/patients/${enc(code)}/documents`),
  });

export const useDocument = (id: string | undefined, code: string) =>
  useQuery({
    queryKey: [...keys.document(id ?? ""), code],
    queryFn: () => http.get<DocumentDetail>(`/api/documents/${id}?patient_code=${enc(code)}`),
    enabled: !!id,
  });

export const useMeasurements = (code: string) =>
  useQuery({
    queryKey: keys.measurements(code),
    queryFn: () => http.get<Measurement[]>(`/api/patients/${enc(code)}/measurements`),
  });

export const useHistory = (code: string) =>
  useQuery({
    queryKey: keys.history(code),
    queryFn: () => http.get<Activity[]>(`/api/patients/${enc(code)}/runs`),
  });

export const useVocabulary = () =>
  useQuery({
    queryKey: keys.vocabulary,
    queryFn: () => http.get<VocabularyEntry[]>("/api/vocabulary"),
    staleTime: 30_000,
    refetchOnWindowFocus: "always",
  });

/** Подписи справочника нужного вида для выпадающих списков. */
export function useVocabularyOptions(kind: string) {
  const { data = [] } = useVocabulary();
  return data.filter((v) => v.kind === kind).map((v) => ({ value: v.code, label: v.label }));
}

export function useUpdateDocument() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, patch }: { id: string; patch: DocumentPatch }) =>
      http.patch<DocumentDetail>(`/api/documents/${id}`, patch),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["document"] });
      qc.invalidateQueries({ queryKey: ["patient"] });
      qc.invalidateQueries({ queryKey: keys.patients });
    },
  });
}

/** Имена из колонки имени в таблицах опросников — до загрузки, чтобы выбрать пациента. */
export const previewTableNames = (files: File[], dataClass: string) => {
  if (dataClass !== "synthetic") throw new Error("Предпросмотр доступен только для синтетических данных.");
  const form = new FormData();
  form.append("data_class", dataClass);
  files.forEach((f) => form.append("files", f));
  return http.postForm<{ tables: TableNames[] }>("/api/tables/names", form);
};

export const checkFiles = (code: string, files: { name: string; sha256: string }[], existing: boolean) =>
  http.post<{ conflicts: NameConflict[]; revision: string }>(
    `/api/patients/${enc(code)}/files/check`, { files, expected_existing: existing },
  );

type UploadRequest = {
  code: string;
  files: File[];
  dataClass: string;
  aliases: string[];
  separate: string[];
  existing: boolean;
  revision?: string;
  aliasesRevision?: string;
};

export function useUploadFiles() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (args: UploadRequest) => {
      const form = new FormData();
      form.append("expected_existing", String(args.existing));
      if (args.dataClass === "deidentified") {
        const packet = await readPrivatePackage(args.code, args.files);
        packet.files.forEach((f) => form.append("files", f));
        form.append("privacy_approval", packet.approval);
      } else if (args.dataClass === "synthetic") {
        if (args.aliasesRevision) form.append("expected_aliases", args.aliasesRevision);
        if (!args.revision) throw new Error("Повторите проверку файлов перед загрузкой.");
        form.append("checked_revision", args.revision);
        args.files.forEach((f) => form.append("files", f));
        args.separate.forEach((name) => form.append("separate", name));
        args.aliases.forEach((name) => form.append("aliases", name));
      } else {
        throw new Error("Персональные данные обрабатываются только локально.");
      }
      form.append("data_class", args.dataClass);
      return http.postForm<UploadResult>(`/api/patients/${enc(args.code)}/files`, form);
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: keys.patients });
      qc.invalidateQueries({ queryKey: ["patient"] });
      qc.invalidateQueries({ queryKey: ["document"] });
    },
  });
}

export const validatePatient = (code: string) => http.get<ShaclResult>(`/api/patients/${enc(code)}/validate`);

export const useFiles = (code: string) =>
  useQuery({
    queryKey: keys.files(code),
    queryFn: () => http.get<SourceFileRow[]>(`/api/patients/${enc(code)}/files`),
  });

/** Отзыв, возврат и удаление файла меняют почти всё у пациента — сбрасываем его кэш целиком. */
function useFileAction<A>(fn: (args: A) => Promise<unknown>) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["patient"] });
      qc.invalidateQueries({ queryKey: ["document"] });
      qc.removeQueries({ queryKey: ["factVersions"] });
      qc.invalidateQueries({ queryKey: keys.patients });
    },
  });
}

export const useRetractFile = () =>
  useFileAction(({ id, reason }: { id: string; reason: string }) => http.post(`/api/files/${id}/retract`, { reason }));

export const useRestoreFile = () => useFileAction((id: string) => http.post(`/api/files/${id}/restore`, {}));

export const useDeleteFile = () =>
  useFileAction(({ id, reason, confirmName }: { id: string; reason: string; confirmName: string }) =>
    http.post(`/api/files/${id}/delete`, { reason, confirm_name: confirmName }),
  );
