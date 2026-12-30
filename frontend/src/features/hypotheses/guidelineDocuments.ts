import { downloadBlob } from "../../lib/download";
import { enc, http } from "../../api/client";
import type { CheckSummary } from "./guidelineChecks";
import type { SectionBoundary } from "./board";

export type EvidenceLevel = number | "not_stated";
export const evidenceLabel = (value: EvidenceLevel) =>
  value === "not_stated" ? "УДД не указан в оригинале" : value ? "УДД " + value : "УДД не выбран";
export const evidenceOptions = [
  ...["1", "2", "3", "4", "5"].map(value => ({ value, label: value })),
  { value: "not_stated", label: "Не указан в оригинале" },
];
export const evidenceValue = (value: string): EvidenceLevel => value === "not_stated" ? value : Number(value);

export type GuidelineItem = {
  id: string;
  section_no: string;
  section: string;
  source_section?: string | null;
  text: string;
  comment: string;
  page: number;
  uur: string;
  udd: EvidenceLevel;
  continues?: string | null;
};

export type GuidelineDocument = {
  id: string;
  title: string;
  version: string;
  pages: number;
  source_file: string;
  items: GuidelineItem[];
};

export type EditionBasis = { previous: string | null; revision: string };
export type PdfIssue = {
  page: number;
  reason: "missing" | "source" | "boundary" | "metadata" | "unreadable";
  quote?: string;
};
export type PreviewDocument = EditionBasis & {
  document: GuidelineDocument;
  pdf_issues?: PdfIssue[];
  section_boundaries?: Record<string, SectionBoundary>;
  continuations?: Record<string, number>;
};
export type GuidelineEdition = PreviewDocument & { edition_id: string };
export type GuidelinePublication = {
  id: string;
  edition_id: string;
  version: string;
  title: string;
  source_file: string;
  author: string | null;
  created_at: string | null;
  reason: string | null;
  kind: "initial" | "import" | "edit" | "restore";
  count: number;
  is_current: boolean;
};
export type GuidelineHistory = EditionBasis & { publications: GuidelinePublication[] };
type DraftKind = "edit" | "import";
export type GuidelineDraftSummary = {
  id: string;
  version: number;
  guideline_id: string;
  title: string;
  updated_at: string;
  kind: DraftKind;
};
export type GuidelineDraftContent = PreviewDocument & {
  original: GuidelineDocument;
  source_edition: string | null;
  reason: string;
  reviewed_ids: string[];
};
export type GuidelineDraft = GuidelineDraftContent & {
  id: string;
  version: number;
  updated_at: string;
  kind: DraftKind;
};

export type EditSession = GuidelineDraftContent & {
  kind: DraftKind | "restore";
  draft?: Pick<GuidelineDraft, "id" | "version" | "updated_at">;
};

const root = "/api/guidelines";
export const historyKey = (id: string) => ["guidelines", "history", id];
export const draftsKey = ["guideline-drafts"];
export const getHistory = (id: string) => http.get<GuidelineHistory>(root + "/" + enc(id) + "/history");
const withSources = "?include_sources=true";
export const getEdition = (id: string) => http.get<GuidelineEdition>(root + "/editions/" + enc(id) + withSources);
export const getDraft = (id: string) => http.get<GuidelineDraft>(root + "/drafts/" + enc(id) + withSources);
export const getDrafts = () => http.get<GuidelineDraftSummary[]>(root + "/drafts");
export const saveDraft = (body: GuidelineDraftContent & { kind: DraftKind; id?: string; version?: number }) =>
  http.post<GuidelineDraft>(root + "/drafts" + withSources, body);
export const discardDraft = (draft: Pick<GuidelineDraft, "id" | "version">) =>
  http.post<void>(root + "/drafts/" + enc(draft.id) + "/discard", { version: draft.version });
export const previewFile = (form: FormData) =>
  http.postForm<PreviewDocument & {check?: CheckSummary; draft_id?: string}>(root + "/preview" + withSources, form);
export const publishEdition = (body: PreviewDocument & {
  verified: true;
  confirm_incomplete_check?: boolean;
  confirm_not_stated?: boolean;
  confirm_pdf_issues?: boolean;
  reason: string;
  kind: EditSession["kind"];
  source_edition?: string;
  draft_id?: string;
  draft_version?: number;
}) => http.post<{ changed: boolean; count: number }>(root + "/import", body);

export async function downloadEdition(editionId: string, code: string, format: "csv" | "json") {
  const blob = await http.getBlob(root + "/editions/" + enc(editionId) + "/export." + format);
  downloadBlob(blob, code + "." + format);
}

export async function downloadTemplate() {
  downloadBlob(await http.getBlob(root + "/template.csv"), "Шаблон клинической рекомендации.csv");
}

export function downloadWorkingCopy(doc: GuidelineDocument) {
  const blob = new Blob([JSON.stringify(doc, null, 2)], { type: "application/json" });
  downloadBlob(blob, doc.id + "-черновик.json");
}

const dateFormat = new Intl.DateTimeFormat("ru-RU", { dateStyle: "medium", timeStyle: "short" });
export function publicationDate(value: string) {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : dateFormat.format(date);
}

export const itemFields = {
  section_no: "Номер раздела",
  section: "Заголовок раздела",
  source_section: "Заголовок после распознавания",
  text: "Текст пункта",
  comment: "Комментарий",
  page: "Страница PDF",
  uur: "УУР",
  udd: "УДД",
  continues: "Продолжение пункта",
} as const;
export const documentFields = {
  title: "Название рекомендации",
  version: "Официальная редакция",
  pages: "Страниц в оригинале",
  source_file: "Имя файла оригинала",
} as const;
export const itemFieldKeys = Object.keys(itemFields) as (keyof typeof itemFields)[];
export const documentFieldKeys = Object.keys(documentFields) as (keyof typeof documentFields)[];

export function changedItemFields(item: GuidelineItem, original: GuidelineItem) {
  return itemFieldKeys.filter((key) => {
    // При первой корректировке исходная подпись переносится в source_section.
    // Перенос сам по себе не считается второй правкой заголовка.
    if (key === "source_section") {
      return (item.source_section ?? item.section) !== (original.source_section ?? original.section);
    }
    return (item[key] ?? null) !== (original[key] ?? null);
  });
}

export function documentDifferences(doc: GuidelineDocument, original: GuidelineDocument) {
  const originalById = new Map(original.items.map((item) => [item.id, item]));
  const currentIds = new Set(doc.items.map((item) => item.id));
  const added = new Set<string>();
  const updated = new Set<string>();
  for (const item of doc.items) {
    const previous = originalById.get(item.id);
    if (!previous) added.add(item.id);
    else if (changedItemFields(item, previous).length) updated.add(item.id);
  }
  return {
    originalById,
    added,
    updated,
    removed: original.items.filter((item) => !currentIds.has(item.id)),
    fields: documentFieldKeys.filter((key) => doc[key] !== original[key]),
  };
}

export function documentErrors(doc: GuidelineDocument) {
  const items = new Map<string, Partial<Record<keyof GuidelineItem, string>>>();
  const document: Partial<Record<keyof GuidelineDocument, string>> = {};
  if (!doc.title.trim() || doc.title.length > 512) document.title = "Укажите название длиной до 512 символов.";
  if (!doc.version.trim() || doc.version.length > 128) document.version = "Укажите редакцию длиной до 128 символов.";
  if (!doc.source_file.trim() || doc.source_file.length > 256) document.source_file = "Укажите имя файла длиной до 256 символов.";
  if (!Number.isInteger(doc.pages) || doc.pages < 1) document.pages = "Укажите число страниц от 1.";
  if (doc.items.length < 1 || doc.items.length > 10_000) document.items = "В редакции должно быть от 1 до 10 000 пунктов.";
  const preceding = new Set<string>();
  for (const item of doc.items) {
    const errors: Partial<Record<keyof GuidelineItem, string>> = {};
    if (!item.section_no.trim()) errors.section_no = "Укажите номер раздела.";
    if (!item.section.trim()) errors.section = "Укажите заголовок раздела.";
    if (!item.text.trim()) errors.text = "Введите текст из подлинника.";
    if (!Number.isInteger(item.page) || item.page < 1 || item.page > doc.pages) errors.page = "Укажите страницу от 1 до " + doc.pages + ".";
    if (!/^[ABCАВС]$/.test(item.uur)) errors.uur = "Выберите A, B или C.";
    if (item.udd !== "not_stated" && (!Number.isInteger(item.udd) || item.udd < 1 || item.udd > 5))
      errors.udd = "Выберите уровень от 1 до 5 или отметьте его отсутствие в оригинале.";
    if (item.continues && !preceding.has(item.continues)) errors.continues = "Выберите один из предыдущих пунктов.";
    if (Object.keys(errors).length) items.set(item.id, errors);
    preceding.add(item.id);
  }
  return { document, items, any: Object.keys(document).length > 0 || items.size > 0 };
}

export const joinedHeading = (heading: string) => heading.replace(/^([\p{Lu}])[\t \r\n]+(?=\p{Ll}{2})/u, "$1");
