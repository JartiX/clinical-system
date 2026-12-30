import { useQuery } from "@tanstack/react-query";
import { enc, http } from "../../api/client";
import type { EvidenceLevel } from "./guidelineDocuments";

export const statusLabels = {
  proposed: "На рассмотрении",
  needs_data: "Нужны данные",
  accepted: "Принята",
  rejected: "Отклонена",
};
export type Status = keyof typeof statusLabels;
export type Decision = {
  title: string;
  description: string;
  status: Status;
  origin: "clinician" | "model";
  pro: string[];
  contra: string[];
  guideline_ids: string[];
  missing: string;
  next_step: string;
  rationale: string;
};
export type Revision = Decision & { version: number; author: string; updated_at: string };
export type Hypothesis = Revision & {
  id: string;
  needs_review: boolean;
  stale_fact_ids: string[];
  stale_guideline_ids: string[];
  stale_facts: { id: string; label: string; date: string | null }[];
  history: Revision[];
};
export type Guideline = {
  id: string;
  guideline_id: string;
  edition_id: string;
  publication_id?: string;
  item_id: string;
  title: string;
  version: string;
  source_file: string;
  section_no: string;
  section: string;
  source_section?: string;
  page: number;
  pages: number;
  uur: string;
  udd: EvidenceLevel;
  text: string;
  comment: string;
  is_current: boolean;
  continues?: string | null;
};
export const initialDecision = (): Decision => ({
  title: "",
  description: "",
  status: "proposed",
  origin: "clinician",
  pro: [],
  contra: [],
  guideline_ids: [],
  missing: "",
  next_step: "",
  rationale: "",
});
export function values(record: Decision): Decision {
  return Object.fromEntries(Object.keys(initialDecision()).map((k) => [k, record[k as keyof Decision]])) as Decision;
}
export function hasChanges(value: Decision, base: Decision = initialDecision()): boolean {
  return (Object.keys(initialDecision()) as (keyof Decision)[]).some((key) => {
    const next = value[key];
    const prev = base[key];
    if (Array.isArray(next) && Array.isArray(prev)) {
      return next.length !== prev.length || next.some((id) => !prev.includes(id));
    }
    return typeof next === "string" && typeof prev === "string" && next.trim() !== prev.trim();
  });
}
export const endpoint = (code: string) => "/api/patients/" + enc(code) + "/hypotheses";
export const useBoard = (code: string) =>
  useQuery({
    queryKey: ["patient", code, "hypotheses"],
    queryFn: () => http.get<Hypothesis[]>(endpoint(code)),
    refetchOnWindowFocus: true,
  });
export const useGuidelines = () =>
  useQuery({
    queryKey: ["guidelines"],
    queryFn: () => http.get<Guideline[]>("/api/guidelines?include_archived=true"),
  });

export type SectionBoundary = {
  start: number;
  section_no: string;
  title: string;
  page: number | null;
  kind?: "context";
  anchor?: string;
};

export function useSectionBoundary(item: Guideline) {
  const { data } = useQuery({
    queryKey: ["guidelines", "section-boundaries", item.edition_id],
    queryFn: () => http.get<Record<string, SectionBoundary>>(
      "/api/guidelines/editions/" + enc(item.edition_id) + "/section-boundaries",
    ),
    enabled: Boolean(item.comment.trim()),
    staleTime: 30 * 60_000,
    retry: false,
  });
  return data?.[item.item_id];
}

export function splitSectionContext(comment: string, boundary?: SectionBoundary) {
  if (!boundary || !Number.isInteger(boundary.start) || boundary.start < 0) return { comment };
  // В Python смещения считаются в символах Unicode, а не в единицах UTF-16.
  const characters = Array.from(comment);
  const context = characters.slice(boundary.start).join("");
  const anchor = boundary.kind === "context" ? boundary.anchor : boundary.section_no;
  if (!anchor || !context.trimStart().startsWith(anchor)) return { comment };
  return { comment: characters.slice(0, boundary.start).join(""), context, boundary };
}

export const term = (s: string) => s.toLowerCase().replace(/ё/g, "е").trim();
