import { Anchor, Button, Checkbox, Group, Paper, SegmentedControl, Stack, Text, TextInput } from "@mantine/core";
import { IconSearch } from "@tabler/icons-react";
import { useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { enc } from "../../api/client";
import type { Measurement } from "../../api/types";
import { PageNavigation } from "../../components/PageNavigation";
import { formatDate } from "../../lib/format";
import { comparisonLabels, factDate, summary, type Fact } from "../facts/facts";
import { term, type Decision, type Hypothesis } from "./board";
import styles from "./Workspace.module.css";
import picker from "./EvidencePicker.module.css";

export interface Observation {
  id: string;
  label: string;
  detail: string;
  fact?: Fact;
  measurement?: Measurement;
}
export function observations(facts: Fact[], measurements: Measurement[]): Observation[] {
  return [
    ...facts
      .filter((f) => (f.status === "confirmed" || f.status === "corrected") && !f.review_reason && f.sources.length > 0
        && (!f.subject || f.subject === "patient"))
      .map((f) => ({
        id: f.id,
        fact: f,
        label: [f.label, f.negated && "отрицание", f.uncertain && "под вопросом"].filter(Boolean).join(" · "),
        detail: [factDate(f), summary(f), f.comparisons?.length &&
          (f.comparisons[0].decision ? comparisonLabels[f.comparisons[0].decision] : "Сверить похожие записи")]
          .filter(Boolean).join(" · "),
      })),
    ...measurements
      .filter((m) => m.confirmation_status === "confirmed" && m.can_confirm)
      .map((m) => ({
        id: m.id,
        label: m.value.instrument_name,
        detail: [formatDate(m.date), "сумма " + m.value.total, m.value.instrument,
          "версия " + (m.instrument_version ?? m.value.instrument_version ?? 1)].join(" · "),
        measurement: m,
      })),
  ];
}

export function Sources({ item, code }: { item: Observation; code: string }) {
  const base = "/patients/" + enc(code);
  const target = item.fact ? "/facts?fact=" : "/measurements?measurement=";
  return (
    <details className={styles.detail}>
      <summary>
        {item.label} · {item.detail}
      </summary>
      {item.fact?.sources.map((s, i) => (
        <Stack key={i} gap={2} mt="sm">
          <Text size="sm" className={styles.document}>
            «{s.quote}»
          </Text>
          <Anchor
            size="sm"
            component={Link}
            to={base + "/documents/" + enc(s.doc_id) + "?start=" + s.start + "&end=" + s.end}
          >
            {s.title}
            {s.doc_date && " · " + formatDate(s.doc_date)}
          </Anchor>
        </Stack>
      ))}
      <Anchor size="sm" component={Link} to={base + target + enc(item.id)}>
        {item.fact ? "Карточка факта" : "Ответы и расчёт суммы"}
      </Anchor>
    </details>
  );
}

export function Arguments({
  code,
  record,
  evidence,
  current,
  remove,
}: {
  code: string;
  record: Decision;
  evidence: Observation[];
  current?: Hypothesis;
  remove?: (id: string) => void;
}) {
  return (
    <div className={styles.columns}>
      {(["pro", "contra"] as const).map((key) => (
        <div key={key}>
          <Text fw={600} size="sm" c={key === "pro" ? "teal" : "orange"}>
            {key === "pro" ? "Доводы за" : "Доводы против"} · {record[key].length}
          </Text>
          {!record[key].length && (
            <Text size="sm" c="dimmed" mt="xs">
              Нет доводов
            </Text>
          )}
          {record[key].map((id) => {
            const item = evidence.find((i) => i.id === id);
            const old = current?.stale_facts.find((i) => i.id === id);
            return (
              <div key={id}>
                {item && !current?.stale_fact_ids.includes(id) ? (
                  <Sources code={code} item={item} />
                ) : (
                  <Text c="orange" size="sm" mt="xs">
                    Основание устарело или недоступно
                    {old && " · " + old.label + (old.date ? " · " + formatDate(old.date) : "")}
                  </Text>
                )}
                {remove && (
                  <Button size="xs" color="red" variant="subtle" mt={4} onClick={() => remove(id)}>
                    Убрать довод
                  </Button>
                )}
              </div>
            );
          })}
        </div>
      ))}
    </div>
  );
}

export function eligibleForSuggestion(row: Observation) {
  return row.measurement ? !!row.measurement.model_eligible : !!row.fact?.code && !row.fact.model_limit_reason;
}

export function EvidencePicker({
  evidence,
  decision,
  onChange,
  suggest = false,
}: {
  evidence: Observation[];
  decision: Decision;
  onChange: (d: Decision) => void;
  suggest?: boolean;
}) {
  const [query, setQuery] = useState("");
  const [offset, setOffset] = useState(1);
  const [selectedOnly, setSelectedOnly] = useState(false);
  const list = useRef<HTMLDivElement>(null);
  const { code = "" } = useParams();
  const q = term(query);
  const results = evidence.filter((row) =>
    (!selectedOnly || decision.pro.includes(row.id)) &&
    term([row.label, row.detail, row.fact?.sources.map((s) => s.quote).join(" ")].join(" ")).includes(q),
  );
  const size = 5;
  const pages = Math.ceil(results.length / size);
  const page = Math.max(1, Math.min(offset, pages));
  const set = (id: string, value: string) => {
    const next = {
      ...decision,
      pro: decision.pro.filter((i) => i !== id),
      contra: decision.contra.filter((i) => i !== id),
    };
    if (value === "pro" || value === "contra") next[value].push(id);
    onChange(next);
  };
  return (
    <Stack gap="xs">
      <TextInput
        aria-label="Поиск основания"
        placeholder="Поиск по проверенным фактам и анкетам"
        leftSection={<IconSearch size={16} />}
        value={query}
        onChange={(e) => {
          setQuery(e.currentTarget.value);
          setOffset(1);
        }}
      />
      <Group justify="space-between" gap="xs">
        <Text size="sm" c="dimmed" aria-live="polite">
          Найдено · {results.length}{suggest && " · Выбрано " + decision.pro.length + " из 20"}
        </Text>
        {suggest && (
          <Checkbox label="Только выбранные" checked={selectedOnly} onChange={(e) => {
            setSelectedOnly(e.currentTarget.checked);
            setOffset(1);
          }} />
        )}
      </Group>
      <Stack gap="xs" className={picker.list} ref={list} tabIndex={-1}>
        {results.slice((page - 1) * size, page * size).map((row) => {
          const value = decision.pro.includes(row.id) ? "pro" : decision.contra.includes(row.id) ? "contra" : "";
          const unavailable = suggest && !eligibleForSuggestion(row);
          const disabled = !value && (unavailable || decision.pro.length >= 20);
          return (
            <Paper
              p="sm" key={row.id} withBorder className={styles.page + " " + picker.card}
              data-selectable={suggest && !disabled || undefined}
              data-selected={suggest && value === "pro" || undefined}
              onClick={suggest && !disabled ? (event) => {
                if ((event.target as Element).closest("a, input, button, label") ||
                  event.currentTarget.closest("fieldset:disabled") || window.getSelection()?.isCollapsed === false) return;
                set(row.id, value ? "" : "pro");
              } : undefined}
            >
              <Group justify="space-between" gap="xs" wrap={suggest ? "nowrap" : "wrap"} align="flex-start">
                <div style={{ flex: "1 1 190px", minWidth: 0 }}>
                  <Text size="sm" fw={600}>
                    {row.label}
                  </Text>
                  <Text size="sm" c="dimmed">
                    {row.detail}
                  </Text>
                  {row.measurement && (
                    <Anchor size="sm" component={Link} to={"/patients/" + enc(code) + "/measurements?measurement=" + enc(row.id)}
                      target="_blank" rel="noopener noreferrer">Ответы и расчёт суммы</Anchor>
                  )}
                  {unavailable && <Text size="sm" c="dimmed">
                    {row.measurement ? "Для модели нужна стандартная шкала с проверенной суммой."
                      : row.fact?.model_limit_reason ? row.fact.model_limit_reason + "." : "Для модели нужен код из словаря."}
                    {" "}Можно использовать при ручном обосновании.
                  </Text>}
                </div>
                {suggest ? (
                  <Checkbox
                    size="lg"
                    aria-label={row.label + " · " + row.detail}
                    checked={value === "pro"}
                    disabled={disabled}
                    onClick={(event) => event.stopPropagation()}
                    onKeyDown={(event) => {
                      if (event.key === "Enter") {
                        event.preventDefault();
                        event.currentTarget.click();
                      }
                    }}
                    onChange={(e) => set(row.id, e.currentTarget.checked ? "pro" : "")}
                  />
                ) : (
                  <SegmentedControl
                    aria-label={row.label}
                    value={value}
                    onChange={(v) => set(row.id, v)}
                    size="xs"
                    data={[
                      { value: "", label: "Нет" },
                      { value: "pro", label: "За" },
                      { value: "contra", label: "Против" },
                    ]}
                  />
                )}
              </Group>
              {row.fact?.sources.map((s, i) => (
                <div key={i} className={picker.source}>
                  <Text size="sm">«{s.quote}»</Text>
                  <Anchor size="xs" component={Link} target="_blank" rel="noopener noreferrer"
                    to={"/patients/" + enc(code) + "/documents/" + enc(s.doc_id) + "?start=" + s.start + "&end=" + s.end}>
                    {s.title}{s.doc_date && " · " + formatDate(s.doc_date)}
                  </Anchor>
                </div>
              ))}
            </Paper>
          );
        })}
        {!results.length && (
          <Text c="dimmed" size="sm">
            {selectedOnly ? "Нет выбранных фактов по этим условиям" : "Подходящих проверенных сведений нет"}
          </Text>
        )}
      </Stack>
      <PageNavigation value={page} total={pages} label="Страницы оснований" onChange={(next) => {
        setOffset(next);
        requestAnimationFrame(() => {
          list.current?.focus({ preventScroll: true });
          list.current?.scrollIntoView({ block: "start" });
        });
      }} />
    </Stack>
  );
}
