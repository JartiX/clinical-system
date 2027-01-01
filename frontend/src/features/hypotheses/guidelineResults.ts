import { term, type Guideline } from "./board";
import type { CheckSummary } from "./guidelineChecks";

type LibraryQuery = {
  items: Guideline[];
  byEdition: Map<string, CheckSummary>;
  edition: string | null;
  exactEdition: string | null;
  archived: boolean;
  reviewing: boolean;
  search: string;
  focus?: Guideline;
  offset: number;
  size: number;
};

export function guidelineResults({
  items, byEdition, edition, exactEdition, archived, reviewing, search, focus, offset, size,
}: LibraryQuery) {
  const pending = (g: Guideline) => byEdition.get(g.edition_id)?.points[g.item_id] ?? 0;
  const words = term(search).split(/\s+/).filter(Boolean);
  const scope = items.filter(g => exactEdition
    ? g.edition_id === exactEdition
    : (archived || g.is_current) && (!edition || g.guideline_id === edition));
  const matching = !words.length ? scope : scope.filter(g => {
    const content = term([
      g.title, g.version, g.guideline_id, g.section, g.source_section, g.section_no, g.item_id, g.text, g.comment,
    ].join(" "));
    return words.every(word => content.includes(word));
  });
  const rows = reviewing ? matching.filter(g => pending(g) > 0) : matching;
  const pages = Math.ceil(rows.length / size);
  const focusedIndex = focus ? rows.indexOf(focus) : -1;
  const page = focusedIndex >= 0 ? Math.floor(focusedIndex / size) + 1 : Math.max(1, Math.min(offset, pages));
  const visible = rows.slice((page - 1) * size, page * size);
  const active = focusedIndex >= 0 ? focus : visible[0];
  const activeDocument = active ?? (edition || exactEdition ? scope.find(g => g.is_current) ?? scope[0] : undefined);

  // Замечания к странице или новому пункту не имеют номера пункта в публикации.
  // Их отчёт остаётся доступен в пределах выбранного документа и поискового запроса.
  const queues = new Map<string, Guideline>();
  if (reviewing) {
    const listed = new Set(rows.map(g => g.edition_id));
    for (const g of matching) {
      if (g.edition_id !== activeDocument?.edition_id && !listed.has(g.edition_id) &&
          (byEdition.get(g.edition_id)?.pending ?? 0) > 0) {
        queues.set(g.edition_id, g);
      }
    }
  }
  return {
    pending, count: rows.length, page, pages, focusedIndex, visible, active, activeDocument,
    emptyQueues: [...queues.values()], editionRow: exactEdition ? scope[0] : undefined,
  };
}
