import { Anchor, Badge, Button, Group, Paper, Select, SimpleGrid, Stack, Text, TextInput, UnstyledButton } from "@mantine/core";
import { IconChevronRight, IconLink, IconSearch } from "@tabler/icons-react";
import { useMemo, useRef, useState } from "react";
import { PageNavigation } from "../../components/PageNavigation";
import { nameKey, plural } from "../../lib/format";
import { colors, factDate, methods, statuses, summary, types, type Fact, type useDrafts } from "./facts";
import { factTerm, termIndex } from "../terminology/proposalTerms";
import { useTerminology } from "../terminology/terminology";
import { Flags } from "./FactEvidence";
import { proposedFact } from "./reviewPatch";
import { ReviewTools } from "./ReviewTools";
import styles from "./FactsPage.module.css";

const initial = { q: "", status: "", type: "", method: "" };
const pageSize = 20;
export function FactQueue({
  code,
  drafts,
  facts,
  show,
  disabled,
  links,
  openLinks,
}: {
  code: string;
  drafts: ReturnType<typeof useDrafts>;
  facts: Fact[];
  show: (id: string, ids: string[]) => void;
  disabled: boolean;
  links: Map<string, number>;
  openLinks: (id: string) => void;
}) {
  const [filters, setFilters] = useState(initial);
  const [page, setPage] = useState(1);
  const list = useRef<HTMLDivElement>(null);
  const change = (patch: Partial<typeof filters>) => {
    setPage(1);
    setFilters({ ...filters, ...patch });
  };
  const q = nameKey(filters.q);
  const glossary = useTerminology();
  const outside = useMemo(() => {
    const ids = new Set<string>();
    if (!glossary.data || glossary.isError) return ids;
    const match = termIndex(glossary.data.terms);
    for (const fact of facts) {
      const draft = factTerm(fact);
      if (!draft || (!fact.term_candidate && fact.status !== "corrected")) continue;
      const { named, coded } = match(draft);
      if (!named && !coded) ids.add(fact.id);
    }
    return ids;
  }, [facts, glossary.data, glossary.isError]);
  const counts = new Map<string, number>();
  const rows = facts.filter((fact) => {
    // Счётчик и фильтр используют одни и те же признаки карточки.
    const tags: string[] = [fact.status];
    if (fact.status !== "rejected") {
      if (fact.reference_status === "above" || fact.reference_status === "below") tags.push("range");
      if (outside.has(fact.id)) tags.push("novel");
    }
    if (drafts.data[fact.id]) tags.push("draft");
    if ((fact.review_reason || fact.review_advice || fact.model_suggestion) && fact.status === "unconfirmed") tags.push("context");
    for (const tag of tags) counts.set(tag, (counts.get(tag) ?? 0) + 1);
    if (filters.status && !tags.includes(filters.status)) return false;
    if (filters.type && filters.type !== fact.fact_type) return false;
    if (filters.method && filters.method !== fact.source_method) return false;
    if (!q) return true;
    const suggested = proposedFact(fact);
    const search = [fact.label, fact.code, summary(fact), fact.reason, fact.reviewer,
      suggested?.label, suggested && summary(suggested), suggested?.reason,
      ...fact.sources.flatMap((source) => [source.title, source.quote])];
    return nameKey(search.join(" ")).includes(q);
  });
  const pages = Math.ceil(rows.length / pageSize);
  const current = Math.max(1, Math.min(page, pages));
  const visible = rows.slice((current - 1) * pageSize, current * pageSize);
  return (
    <Stack gap="sm">
      {(counts.size > 1 || filters.status) && (
        <Group gap={6}>
          <Button size="xs" variant={!filters.status ? "filled" : "default"} onClick={() => change({ status: "" })}>
            Все · {facts.length}
          </Button>
          {Object.entries({ ...statuses, context: "Сверить контекст", novel: "Вне словаря", range: "Вне интервала", draft: "Черновики" })
            .filter(([s]) => counts.has(s) || s === filters.status)
            .map(([status, title]) => (
              <Button
                size="xs"
                key={status}
                variant={filters.status === status ? "filled" : "default"}
                onClick={() => change({ status })}
              >
                {title} · {counts.get(status) ?? 0}
              </Button>
            ))}
        </Group>
      )}
      <SimpleGrid cols={{ base: 2, sm: 3 }} spacing="xs" className={styles.filters}>
        <TextInput
          leftSection={<IconSearch size={16} />}
          placeholder="Поиск факта"
          aria-label="Поиск факта"
          value={filters.q}
          onChange={(e) => change({ q: e.currentTarget.value })}
        />
        <Select
          placeholder="Все типы"
          aria-label="Тип факта"
          clearable
          value={filters.type || null}
          data={Array.from(new Set(facts.map((f) => f.fact_type)), (value) => ({
            value,
            label: types[value] ?? value,
          }))}
          onChange={(value) => change({ type: value ?? "" })}
        />
        <Select
          placeholder="Все методы"
          aria-label="Способ извлечения"
          clearable
          value={filters.method || null}
          data={Object.entries(methods).map(([value, label]) => ({ value, label }))}
          onChange={(value) => change({ method: value ?? "" })}
        />
      </SimpleGrid>
      <ReviewTools
        code={code}
        facts={facts}
        visible={visible}
        drafts={drafts}
        disabled={disabled}
        showDrafts={() => change({ ...initial, status: "draft" })}
      />
      {Object.values(filters).some(Boolean) && (
        <Group justify="space-between">
          <Text size="sm">Найдено: {rows.length}</Text>
          <Anchor component="button" size="sm" onClick={() => change(initial)}>
            Сбросить фильтры
          </Anchor>
        </Group>
      )}
      {!rows.length && (
        <Text c="dimmed" ta="center" py="xl">
          По этим условиям фактов не найдено
        </Text>
      )}
      {!!rows.length && (
        <Paper withBorder ref={list} style={{ scrollMarginTop: 72 }}>
          <div className={styles.labels} aria-hidden>
            <span>Факт</span><span>Цитата из источника</span><span>Статус</span>
          </div>
          {visible.map((f) => {
            const suggestion = proposedFact(f);
            const displayed = suggestion ?? f;
            const details = summary(displayed);
            const linkCount = links.get(f.id) ?? 0;
            return (
              <div key={f.id} className={styles.rowItem}>
                <UnstyledButton
                  className={styles.row}
                  disabled={disabled}
                  onClick={() =>
                    show(
                      f.id,
                      rows.map((item) => item.id),
                    )
                  }
                >
                  <span className={styles.info}>
                    <Text size="xs" c="dimmed" component="span">
                      {factDate(displayed)} · {types[f.fact_type] ?? f.fact_type}
                    </Text>
                    <Text fw={600} component="span">
                      {displayed.label}
                    </Text>
                    {suggestion && <Text component="span" size="xs" fw={600} c="blue">Предложено моделью</Text>}
                    {details && (
                      <Text size="sm" component="span">
                        {details}
                      </Text>
                    )}
                    <Flags fact={displayed} outside={outside.has(f.id)} />
                    {drafts.data[f.id] && (
                      <Text component="span" size="xs" c="blue" fw={600}>
                        Есть черновик
                      </Text>
                    )}
                  </span>
                  <span className={styles.quote}>
                    {f.sources.slice(0, 2).map((src, i) => (
                      <Text component="span" display="block" size="sm" key={i}>
                        «{src.quote}»
                      </Text>
                    ))}
                    {!f.sources.length && "Без цитаты"}
                    {f.sources.length > 2 && (
                      <Text size="xs" c="dimmed" component="span" display="block">
                        Ещё {plural(f.sources.length - 2, "цитата", "цитаты", "цитат")}
                      </Text>
                    )}
                  </span>
                  <Badge className={styles.status} color={colors[f.status]} variant="light" tt="none" size="md">
                    {statuses[f.status]}
                  </Badge>
                  <IconChevronRight size={16} />
                </UnstyledButton>
                {linkCount > 0 && (
                  <div className={styles.rowLinks}>
                    <Button size="xs" variant="light" leftSection={<IconLink size={15} aria-hidden />}
                      aria-label={"Связи факта " + displayed.label + " · " + linkCount} aria-haspopup="dialog"
                      onClick={() => openLinks(f.id)}>
                      Связи · {linkCount}
                    </Button>
                  </div>
                )}
              </div>
            );
          })}
        </Paper>
      )}
      {pages > 1 && (
        <PageNavigation
          total={pages}
          value={current}
          onChange={(next) => {
            setPage(next);
            list.current?.scrollIntoView({ block: "start" });
          }}
        />
      )}
    </Stack>
  );
}
