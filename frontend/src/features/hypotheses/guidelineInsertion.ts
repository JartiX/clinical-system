import type { GuidelineDocument, GuidelineItem } from "./guidelineDocuments";

const lastNumber = 9_999_999_999;

// Вычисление не расходует номер. Отмена формы не оставляет зарезервированных мест.
export function freePointId(doc: GuidelineDocument, original: GuidelineDocument, opened: GuidelineDocument) {
  if (doc.items.length >= 10_000) return null;
  const taken = new Set<number>();
  let max = 0;
  for (const list of [doc.items, original.items, opened.items]) {
    for (const item of list) {
      const n = Number(item.id.slice(1));
      if (!Number.isSafeInteger(n) || n < 0 || n > lastNumber) continue;
      taken.add(n);
      max = Math.max(max, n);
    }
  }
  let candidate = max < lastNumber ? max + 1 : 1;
  while (taken.has(candidate) && candidate <= lastNumber) candidate++;
  return candidate <= lastNumber ? "K" + String(candidate).padStart(3, "0") : null;
}

export function insertAfter(items: GuidelineItem[], point: GuidelineItem, after: string | null, minimum = -1) {
  const index = after === null ? -1 : items.findIndex(item => item.id === after);
  if (!/^K[0-9]{1,10}$/.test(point.id) || (index < 0 && after !== null) || index < minimum || items.length >= 10_000 ||
      items.some(item => Number(item.id.slice(1)) === Number(point.id.slice(1)))) return null;
  return [...items.slice(0, index + 1), point, ...items.slice(index + 1)];
}

const literal = (text: string) => text.normalize("NFC").replace(/\s+/gu, "");

function position(source: string, value: string) {
  const needle = literal(value).replace(/^[•●▪]+/u, "");
  const first = source.indexOf(needle);
  return needle && first !== -1 && first === source.lastIndexOf(needle) ? first : null;
}

export function splitOrder(doc: GuidelineDocument, original: GuidelineDocument, item: GuidelineItem, text: string) {
  const positions = [item];
  const originals = new Map(original.items.map(row => [row.id, row]));
  for (const row of doc.items.slice(doc.items.indexOf(item) + 1)) {
    if (originals.has(row.id)) break;
    positions.push(row);
  }
  if (positions.length === 1) return { positions, suggested: item.id };
  const source = literal(originals.get(item.id)?.comment ?? "");
  const selected = position(source, text);
  if (selected === null) return { positions, suggested: null };
  let previous = -1;
  let suggested = item.id;
  for (const row of positions.slice(1)) {
    const at = position(source, row.text);
    // Угадать порядок по номерам нельзя. Неизвестная или повторная цитата
    // требует явного выбора, как и изменённый вручную порядок соседей.
    if (at === null || at <= previous || at === selected) return { positions, suggested: null };
    if (at < selected) suggested = row.id;
    previous = at;
  }
  return { positions, suggested };
}

export function splitParent(doc: GuidelineDocument, original: GuidelineDocument, item: GuidelineItem) {
  const originals = new Map(original.items.map(row => [row.id, row]));
  if (originals.has(item.id)) return;
  for (let i = doc.items.indexOf(item) - 1; i >= 0; i--) {
    const row = doc.items[i];
    const before = originals.get(row.id);
    if (!before) continue;
    if (position(literal(before.comment), item.text) !== null && !literal(row.comment).includes(literal(item.text))) return row;
    return;
  }
}
