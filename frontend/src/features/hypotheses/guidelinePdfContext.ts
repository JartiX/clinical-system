import type { SectionBoundary } from "./board";
import type { GuidelineItem, PreviewDocument } from "./guidelineDocuments";

export type PointSource = {
  boundary?: SectionBoundary;
  endPage?: number;
};

// Смещение сервера задано в символах Unicode. При правке начала комментария
// смещаем границу только тогда, когда сохранился весь исходный хвост.
export function pointSource(seed: PreviewDocument, current: GuidelineItem): PointSource {
  const saved = seed.document.items.find(item => item.id === current.id);
  if (!saved || saved.page !== current.page) return {};
  const end = seed.continuations?.[current.id];
  const endPage = end && Number.isInteger(end) && end > current.page && end <= seed.document.pages ? end : undefined;
  const boundary = seed.section_boundaries?.[current.id];
  if (!boundary || !Number.isInteger(boundary.start) || boundary.start < 0) return { endPage };
  const tail = Array.from(saved.comment).slice(boundary.start).join("");
  if (!tail.trim() || !current.comment.endsWith(tail)) return { endPage };
  const start = Array.from(current.comment.slice(0, current.comment.length - tail.length)).length;
  return { endPage, boundary: { ...boundary, start } };
}

export const sourcePages = (page: number, end?: number) => end && end > page ? page + "–" + end : String(page);
