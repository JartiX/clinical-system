import { Group, Text, Tooltip } from "@mantine/core";
import { useElementSize } from "@mantine/hooks";
import { formatDate, plural } from "../../lib/format";
import { caption, lanes, toIso, type Entry, type Lane, type Range } from "./entries";
import styles from "./Timeline.module.css";

type Chart = {
  entries: Entry[];
  range: Range;
  focus: Set<string>;
  open: (items: Entry[]) => void;
};

type Marker = { items: Entry[]; left: number; right: number; top: number };

function markers(items: Entry[], width: number, x: (day: number) => number, max: number) {
  const result: Marker[] = [];
  const levels: number[] = [];
  for (const e of items) {
    const left = x(e.range!.start);
    const right = x(e.range!.end);
    // В одной точке может быть несколько источников. Открываем их списком, не усредняя баллы.
    const top = max ? 18 + (1 - e.score! / max) * 90 : 18;
    let previous: Marker | undefined;
    for (let i = result.length - 1; i >= 0 && left === right; i--) {
      const m = result[i];
      if ((left - m.left) * width >= (max ? 58 : 40)) break;
      if (m.left === m.right && (!max || Math.abs(top - m.top) < 34)) {
        previous = m;
        break;
      }
    }
    if (previous) {
      previous.items.push(e);
      continue;
    }
    let level = levels.findIndex((end) => (left - end) * width >= 36);
    if (level < 0) level = levels.length;
    levels[level] = right;
    result.push({ items: [e], left, right, top: max ? top : top + level * 36 });
  }
  return { result, height: max ? 126 : levels.length * 36 };
}

function Track({
  entries,
  open,
  focus,
  x,
  width,
}: Omit<Chart, "range"> & {
  x: (day: number) => number;
  width: number;
}) {
  const first = entries[0];
  const max = first.scoreMax ?? 0;
  const threshold = first.threshold;
  const guides = threshold == null ? [0, max] : [...new Set([0, threshold, max])];
  const { result, height } = markers(entries, width, x, max);
  return (
    <div className={styles.row}>
      <div className={styles.label}>
        <Text size="sm" pl={first.period ? "md" : 0} fw={first.period ? 400 : 500}>
          {first.row}
        </Text>
        {!!max && (
          <Text size="xs" c="dimmed">
            0–{max} баллов
          </Text>
        )}
      </div>
      <div className={styles.plot} style={{ height }}>
        {!!max && (
          <svg width="100%" height={height} aria-hidden="true" className={styles.trend}>
            {guides.map((score) => (
              <line
                key={score}
                x1={0}
                x2="100%"
                y1={108 - (90 * score) / max}
                y2={108 - (90 * score) / max}
                stroke="currentColor"
                strokeDasharray={score === threshold ? "4 4" : undefined}
                opacity={score === threshold ? 0.6 : 0.18}
              />
            ))}
            {result
              .slice(1)
              .map(
                (m, i) =>
                  m.items.length === 1 &&
                  result[i].items.length === 1 &&
                  m.left !== result[i].left && (
                    <line
                      key={m.items[0].id}
                      x1={100 * result[i].left + "%"}
                      x2={100 * m.left + "%"}
                      y1={result[i].top}
                      y2={m.top}
                      stroke="currentColor"
                      strokeWidth={1.6}
                    />
                  ),
              )}
          </svg>
        )}
        {result.map(({ items, left, right, top }) => {
          const e = items[0];
          const many = items.length > 1;
          const scores = max && many ? items.map((item) => item.score!) : [];
          const interval =
            scores.length && Math.max(...scores) !== Math.min(...scores)
              ? Math.min(...scores) + "–" + Math.max(...scores)
              : "";
          const name = many
            ? plural(items.length, "запись", "записи", "записей") +
              " · " +
              e.row +
              (interval ? " · " + interval + " баллов" : "") +
              " · " +
              e.date +
              (items[items.length - 1].date === e.date ? "" : " — " + items[items.length - 1].date)
            : caption(e);
          const tooltip = threshold == null ? name : name + " · Порог рекомендации консультации — " +
            plural(threshold, "балл", "балла", "баллов");
          const pending = items.some((item) => item.verified === false);
          return (
            <Tooltip key={e.id} label={tooltip} multiline maw={300} withArrow openDelay={200}>
              <button
                type="button"
                className={styles.marker}
                aria-label={tooltip}
                onClick={() => open(items)}
                data-focus={items.some((item) => focus.has(item.id))}
                data-band={left !== right}
                data-document={!!e.document}
                data-estimated={!!e.approximate}
                data-pending={pending}
                data-label={many || !!max || !!e.fact?.negated || !!e.fact?.uncertain}
                style={{ left: left * 100 + "%", width: (right - left) * 100 + "%", top }}
              >
                <span>
                  {many
                    ? interval || "×" + items.length
                    : (e.score ?? (e.fact?.negated ? "−" : e.fact?.uncertain ? "?" : ""))}
                </span>
              </button>
            </Tooltip>
          );
        })}
      </div>
    </div>
  );
}

function rowsOf(entries: Entry[]) {
  const rows = new Map<string, Entry[]>();
  for (const e of entries) {
    const key = e.course ? e.id : JSON.stringify([e.row, e.scaleCode, e.measurement?.value.instrument && !e.scaleCode ? e.measurement.value.instrument : null]);
    const row = rows.get(key) ?? [];
    row.push(e);
    rows.set(key, row);
  }
  return [...rows.values()].map((row) => row.sort((a, b) => a.range!.start - b.range!.start));
}

export function Tracks({ entries, range, focus, open }: Chart) {
  const { ref, width } = useElementSize();
  const thresholds = new Map(entries.filter(e => e.threshold != null)
    .map(e => [e.scaleCode!, { label: e.row, value: e.threshold! }]));
  const days = range.end - range.start;
  const x = (day: number) => (days ? Math.max(0, Math.min(1, (day - range.start) / days)) : 0.5);
  const steps = Math.min(days, Math.max(1, Math.floor(width / 105)));
  const ticks = Array.from({ length: steps + 1 }, (_, i) => range.start + Math.round((i * days) / (steps || 1)));
  return (
    <div className={styles.chart}>
      <div className={styles.axis}>
        <Text size="xs" c="dimmed" className={styles.label}>
          Дата
        </Text>
        <div ref={ref} className={styles.plot}>
          {ticks.map((day) => (
            <span key={day} style={{ left: x(day) * 100 + "%" }}>
              {formatDate(toIso(day))}
            </span>
          ))}
        </div>
      </div>
      <div className={styles.grid} aria-hidden="true">
        {ticks.map((day) => (
          <i key={day} style={{ left: x(day) * 100 + "%" }} />
        ))}
      </div>
      {(Object.keys(lanes) as Lane[]).map((lane) => {
        const items = entries.filter((e) => e.lane === lane);
        if (!items.length) return null;
        return (
          <details key={lane} open className={styles.lane}>
            <summary>
              {lanes[lane]} · {items.length}
            </summary>
            {rowsOf(items).map((row) => (
              <Track key={row[0].id} entries={row} open={open} focus={focus} x={x} width={width} />
            ))}
          </details>
        );
      })}
      <Group gap="md" p="sm" className={styles.legend}>
        <Text size="xs">● Проверено</Text>
        <Text size="xs">○ На проверке</Text>
        <Text size="xs">■ Документ</Text>
        <Text size="xs">− Отрицание</Text>
        <Text size="xs">? Под вопросом</Text>
        <Text size="xs">×2 Несколько записей</Text>
        {entries.some((e) => e.score != null) && (
          <Text size="xs">Диапазон баллов — несколько близких измерений. Нажмите для подробностей.</Text>
        )}
        <Text size="xs">Штриховка — неточная или расчётная дата</Text>
      </Group>
      {entries.some((e) => e.score != null) && (
        <Text size="xs" c="dimmed" px="sm" pb="sm">
          {thresholds.size > 0 && <>Пунктир показывает порог рекомендации консультации для {Array.from(thresholds.values())
            .map(({ label, value }) => label + " — " + plural(value, "балл", "балла", "баллов")).join(", ")}. </>}
          Баллы не определяют диагноз.
        </Text>
      )}
    </div>
  );
}
