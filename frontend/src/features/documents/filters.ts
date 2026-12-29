import type { DocumentSummary } from "../../api/types";

export type Filter = "all" | "review" | "nodate";

export function documentFilter(params: URLSearchParams): Filter {
  const value = params.get("filter");
  return value === "review" || value === "nodate" ? value : "all";
}

export function filterDocuments(docs: DocumentSummary[], filter: Filter) {
  if (filter === "review") return docs.filter(d => d.needs_review);
  if (filter === "nodate") return docs.filter(d => !d.doc_date);
  return docs;
}

export function documentSuffix(filter: Filter) {
  return filter === "all" ? "" : "?filter=" + filter;
}
