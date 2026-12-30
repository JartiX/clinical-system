import type { NameConflict, Patient, TableNames } from "../../api/types";
import { isPrivatePackage } from "./privatePackage";

export type Destination = {
  code: string;
  kind: string | null;
  existing: boolean;
  aliasesRevision?: string;
};

/** Поиск по части кода не разрешает создание новой карты без явного выбора. */
export function resolvePatient(
  code: string, patients: Patient[] | undefined, isError: boolean, expert: boolean,
  dataClass: string | null, newCode?: string,
) {
  const query = code.trim().toLowerCase();
  const suggestions = patients?.filter(p => p.code.toLowerCase().includes(query)) ?? [];
  if (query) {
    const rank = (value: string) => value === query ? 0 : value.startsWith(query) ? 1 : 2;
    suggestions.sort((a, b) => rank(a.code.toLowerCase()) - rank(b.code.toLowerCase()));
  }
  const matches = suggestions.filter((p) => p.code.toLowerCase() === query);
  const existing = matches.length === 1 ? matches[0] : matches.find((p) => p.code === code.trim());
  const ambiguous = matches.length > 1 && !existing;
  const patientCode = existing?.code ?? code.trim();
  const invalidCode = [".", ".."].includes(patientCode) || [...patientCode].length > 128 ||
    [...patientCode].some(char => char === "/" || char === "\\" || char.charCodeAt(0) < 32);
  const partial = !!query && !!suggestions.length && !existing && !ambiguous && !invalidCode &&
    !isError && newCode !== patientCode;
  const effectiveClass = !patients || isError || ambiguous || invalidCode || partial ? null :
    existing?.data_class ?? (expert ? "synthetic" : dataClass);
  const ready = !!patientCode && !!patients && !isError && !ambiguous && !invalidCode && !partial;
  const destination: Destination = {
    code: patientCode, kind: effectiveClass, existing: !!existing, aliasesRevision: existing?.aliases_revision,
  };
  return { suggestions, existing, ambiguous, invalidCode, partial, ready, destination };
}

export type Preview = { files: File[]; destination: Destination; tables: TableNames[] | null };
export type Choice = "version" | "separate";

type Selection = {
  files: File[];
  destination: Destination;
  bound: Destination | null;
  expert: boolean;
  busy: boolean;
  previewAllowed: boolean;
  preview: Preview | null;
  knownAliases: string[];
  aliases: string[];
  conflicts?: NameConflict[];
  choices: ReadonlyMap<string, Choice>;
};

// Окончательно формат определяет сервер. Здесь решаем, когда запрашивать имена.
export const looksLikeTable = (file: File) => /\.(xlsx|xls|csv)$/i.test(file.name);

export function uploadSelection({
  files, destination, bound, expert, busy, previewAllowed, preview, knownAliases, aliases, conflicts, choices,
}: Selection) {
  const { code, kind, existing, aliasesRevision } = destination;
  const synthetic = kind === "synthetic";
  const prepared = kind === "deidentified" && !expert;
  const hasTables = files.some(looksLikeTable);
  const aliasesChanged = !!bound && bound.existing && bound.code === code && synthetic &&
    bound.aliasesRevision !== aliasesRevision && hasTables;
  const createdElsewhere = !!bound && !bound.existing && bound.code === code && existing;
  const changed = !!bound && (
    (!!bound.code && (bound.code !== code || bound.existing !== existing)) ||
    (!!bound.kind && bound.kind !== kind) || aliasesChanged
  );

  const hasPackage = files.some(isPrivatePackage);
  const packageMismatch = prepared && files.length > 0 && (files.length !== 1 || !hasPackage);
  const incompatible = (synthetic && hasPackage) || packageMismatch;
  const canAdd = !busy && !changed && (!kind || prepared || synthetic);
  const canTransfer = !busy && !!code && (synthetic || prepared) && !incompatible && (!bound?.kind || bound.kind === kind);

  // Предыдущий ответ может оставаться в состоянии до запуска эффекта для новых файлов.
  const checkTables = synthetic && !incompatible && !changed && hasTables;
  const needsPreview = checkTables && !previewAllowed;
  const previewEnabled = checkTables && previewAllowed && !!code;
  const current = previewEnabled && preview?.files === files && preview.destination.code === code &&
    preview.destination.existing === existing && preview.destination.aliasesRevision === aliasesRevision;
  const tables = current ? preview.tables : null;
  const previewError = current && !tables;
  const readingNames = previewEnabled && !current;
  const needsName = !knownAliases.length && !aliases.length && tables?.some(t => t.names.length);
  const unresolved = conflicts?.some(c => !choices.has(c.file));
  const canSubmit = canTransfer && !changed && files.length > 0 && !unresolved &&
    (!hasTables || (!!tables && !needsName));

  return {
    synthetic, prepared, hasTables, aliasesChanged, createdElsewhere, changed, packageMismatch, incompatible,
    canAdd, canTransfer, needsPreview, previewEnabled, tables, previewError, readingNames, canSubmit,
  };
}
