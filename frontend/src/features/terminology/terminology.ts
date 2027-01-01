import { useQuery, type QueryClient } from "@tanstack/react-query";
import { http } from "../../api/client";
import { keys } from "../../api/queries";
import { nameKey } from "../../lib/format";
import { types } from "../facts/facts";

export const terminologyUrl = "/api/terminology";
const terminologyKey = ["terminology"] as const;

export const factTypeOptions = Object.entries(types).map(([value, label]) => ({ value, label }));
export const factTypeLabel = (type: string) => types[type] ?? type;

export const statuses = {
  pending: { label: "На проверке", color: "orange" },
  approved: { label: "Утверждено", color: "teal" },
  rejected: { label: "Отклонено", color: "red" },
  revoked: { label: "Отозвано", color: "gray" },
};

export type ProposalStatus = keyof typeof statuses;
export type DecisionStatus = Exclude<ProposalStatus, "pending">;

export type Concept = {
  base_id: string | null;
  original_label: string | null;
  version: number;
  calculation: string | null;
  extension: boolean;
  fact_type: string;
  code: string | null;
  label: string;
  unit: string | null;
  aliases: string[];
};

export type Proposal = {
  id: string;
  fact_type: string;
  label: string;
  code: string | null;
  unit: string | null;
  alias: string | null;
  status: ProposalStatus;
  created_by: string;
  reviewed_by: string | null;
  created_at: string;
  reviewed_at: string | null;
  version: number;
  updated_at: string | null;
  updated_by: string | null;
  edited_by: string | null;
  line?: number | null;
  import_id?: string | null;
  target_id?: string | null;
};

type Terminology = { terms: Concept[]; proposals: Proposal[] };

export const useTerminology = (enabled = true, refetchOnMount = true) => useQuery({
  queryKey: terminologyKey,
  queryFn: () => http.get<Terminology>(terminologyUrl),
  enabled,
  refetchOnMount,
  refetchOnWindowFocus: true,
});

export function refreshTerminology(client: QueryClient) {
  return Promise.all([
    client.invalidateQueries({ queryKey: terminologyKey }),
    client.invalidateQueries({ queryKey: ["terminology-imports"] }),
    client.invalidateQueries({ queryKey: keys.vocabulary }),
  ]);
}

export function conceptMatches(concept: Concept, search: string) {
  const text = nameKey([
    concept.label, concept.original_label, concept.code, concept.unit, ...(concept.aliases ?? []),
  ].join(" "));
  return search.split(/\s+/).every(word => text.includes(word));
}

export function conceptKey(concept: Concept) {
  return JSON.stringify([concept.fact_type, concept.code, concept.label]);
}

export const icd10Pattern = /^[A-Z]\d{2}(?:\.\d{1,2})?$/;

export const codeFields: Record<string, { label: string; example: string; limit: number; pattern: RegExp }> = {
  diagnosis: { label: "Код МКБ-10", example: "F41.1", limit: 6, pattern: icd10Pattern },
  medication: { label: "Код АТХ", example: "N06AB10", limit: 7, pattern: /^[A-Z]\d{2}[A-Z]{2}\d{2}$/ },
  measurement: { label: "Код LOINC", example: "39156-5", limit: 7, pattern: /^\d{4,5}-\d$/ },
};

// Служебный идентификатор сохраняет связь с понятием при переименовании.
export function generatedCode(code?: string | null) {
  return /^local:[0-9a-f]{12}5[0-9a-f]{3}[89ab][0-9a-f]{15}$/i.test(code?.trim() ?? "");
}

export function normalizeIcd10(code: string) {
  const cyrillic = "АВСЕКМНОРТХУФ";
  const latin = "ABCEKMHOPTXYF";
  return code.trim().toUpperCase().replace(/[АВСЕКМНОРТХУФ]/g, letter => latin[cyrillic.indexOf(letter)]);
}
