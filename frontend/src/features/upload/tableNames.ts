import type { TableNames } from "../../api/types";
import { nameKey } from "../../lib/format";

interface FoundName {
  name: string;
  rows: number;
  files: string[];
}

/** Имена из всех таблиц, совпадающие по ключу сравнения, — одно имя. */
export function mergeNames(tables: TableNames[]): FoundName[] {
  const byKey = new Map<string, FoundName>();
  for (const t of tables) {
    for (const n of t.names) {
      const item = byKey.get(nameKey(n.name)) ?? { name: n.name, rows: 0, files: [] };
      item.rows += n.rows;
      item.files.push(t.file);
      byKey.set(nameKey(n.name), item);
    }
  }
  return [...byKey.values()];
}

/** При повторной проверке оставляем только имена из текущего набора таблиц. */
export function selectedNames(tables: TableNames[], previous: string[], existing: boolean) {
  const found = mergeNames(tables);
  const available = new Set(found.map(item => nameKey(item.name)));
  const kept = previous.filter(name => available.has(nameKey(name)));
  return !existing && !kept.length && found.length === 1 ? [found[0].name] : kept;
}
