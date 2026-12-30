import { useQuery } from "@tanstack/react-query";
import { enc, http } from "../../api/client";
import type { EvidenceLevel, GuidelineItem } from "./guidelineDocuments";

export type CheckConfig = {
  route: "openrouter" | "local" | null;
  revision: string | null;
};
export type CheckSummary = {
  id: string;
  edition_id: string | null;
  published_id: string | null;
  draft_id: string | null;
  owned: boolean;
  changed: boolean;
  structure_incomplete?: boolean;
  status: "queued" | "running" | "paused" | "completed" | "partial";
  done: number;
  pages: number;
  pending: number;
  points: Record<string, number>;
  problem?: string | null;
  failures: Record<string, string>;
  inflight?: number | null;
  updated_at: string;
};
export type Finding = {
  observation?: {
    reason: "included" | "source" | "covered" | "outside" | "heading";
    related?: string[];
    point?: string;
  };
  key: string;
  page: number;
  end_page?: number;
  section_page?: number;
  source_page?: number;
  structure?: boolean;
  kind: "edit" | "unmatched" | "page" | "addition" | "split";
  split?: { remaining: string; items: Omit<GuidelineItem, "id">[] };
  modified?: boolean;
  candidate?: {
    text: string; comment: string; incomplete_comment?: boolean; unusual_grade?: boolean;
    section: string | null; section_no: string | null; section_page?: number;
    uur: string | null; udd: EvidenceLevel | null;
  };
  review_suggestions?: { id?: string; field: string; before: string; after: string }[];
  reason?: "boundary" | "unreadable" | "missing" | "source" | "metadata" | "mismatch";
  quote?: string;
  visual?: boolean;
  id?: string;
  field?: "text" | "comment" | "section" | "section_no" | "uur" | "udd" | "page" | "continues";
  before?: string;
  after?: string;
  discarded?: number;
  decision?: { action: "apply" | "reject" | "reviewed"; actor: string; item?: {id: string}; ids?: string[] } | null;
};
export type Report = CheckSummary & {
  section_boundaries?: Record<string, { start: number; section_no: string; title: string; page: number | null }>;
  draft_passages?: GuidelineItem[] | null;
  embedded?: Record<string, SplitRange[]>;
  passages?: (GuidelineItem & { end_page?: number })[];
  visual_pages?: number[];
  findings: Finding[];
  title: string;
  version: string;
  draft_version: number | null;
  readonly: boolean;
  sections: { section_no: string; section: string }[];
};
export type SplitRange = { start: number; end: number; text: string; uur: string; udd: EvidenceLevel };
export const checksKey = ["guideline-checks"];
export const scanConsent = "Модель получит и сканы без текстового слоя. На них нельзя автоматически проверить текст перед отправкой и подтвердить точность цитат.";
export const checksUrl = "/api/guidelines/checks";
export function isChecking(check: CheckSummary) {
  return ["queued", "running"].includes(check.status) || !!check.inflight;
}
export function useGuidelineChecks(enabled: boolean) {
  return useQuery({
    queryKey: checksKey,
    queryFn: () => http.get<CheckConfig & { checks: CheckSummary[]; originals: string[] }>(checksUrl),
    enabled,
    refetchInterval: query => enabled && query.state.data?.checks.some(isChecking) ? 2500 : false,
  });
}
export function runCheck(target: { edition_id?: string; draft_id?: string; draft_version?: number }, pdf: File | null, config: CheckConfig) {
  const form = new FormData();
  if (pdf) form.set("source", pdf);
  form.set("request", JSON.stringify({ ...target, route_revision: config.revision, confirmed: true }));
  return http.postForm<CheckSummary>(checksUrl, form);
}
export const checkUrl = (id: string) => checksUrl + "/" + enc(id);

export function checkStatus(check?: CheckSummary): string {
  if (!check) return "Модель ещё не проверяла";
  const stage = {
    queued: "Сверка в очереди",
    running: "Модель проверяет",
    paused: "Сверка на паузе",
    completed: "Модель проверила",
    partial: "Проверено частично",
  }[check.status];
  const progress = " · " + check.done + " из " + check.pages + " стр.";
  if (check.structure_incomplete) return stage + progress + " · Не удалось проверить границы пунктов";
  if (check.changed) return stage + progress + " · После сверки были ручные правки";
  return stage + progress + (check.pending > 0 ? " · На рассмотрении " + check.pending :
    check.status === "completed" ? " · Нет открытых замечаний" : "");
}
