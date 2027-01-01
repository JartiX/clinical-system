import { Anchor, Badge, Button, Group, Paper, Stack, Text, TextInput, Title } from "@mantine/core";
import { IconChevronDown, IconSearch } from "@tabler/icons-react";
import { useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { enc } from "../../api/client";
import { PageNavigation } from "../../components/PageNavigation";
import { nameKey, plural } from "../../lib/format";
import {
  actionLabel, actions, authors, colors, factDate, needsComparison, statuses, types, type Fact, type RelatedGroup,
} from "../facts/facts";
import type { AssistantProps } from "./common";
import type { ReviewSelection } from "./FactReview";
import styles from "./Assistance.module.css";

const categories = {
  all: "Все",
  conflicts: "Расхождения",
  changes: "Изменения",
  gaps: "Уточнить",
} as const;
type Category = keyof typeof categories;
type Props = AssistantProps & {
  eligible: Fact[];
  start: (selection: ReviewSelection) => void;
};

function statement(item: Fact) {
  if (item.missing) return "Значение отсутствует";
  const flags = [item.uncertain && "Под вопросом", item.negated && item.action !== "not_taking" && "Отрицание"];
  if (item.fact_type === "medication") {
    const action = actionLabel(item) ?? actions.mention;
    const basis = item.intent === "prescription" && item.action !== "prescribed" ? "Назначение"
      : item.intent === "actual" && !["taking", "not_taking"].includes(item.action ?? "") ? "Фактический приём" : "";
    return [...flags, basis, action, item.dose, item.frequency].filter(Boolean).join(" · ");
  }
  if (item.amount != null) {
    const amount = [item.comparator, String(item.amount).replace(".", ","), item.unit].filter(Boolean).join(" ");
    return [...flags, amount, item.derived && "Расчётное значение"].filter(Boolean).join(" · ");
  }
  return flags.filter(Boolean).join(" · ") || "Упоминание в документе";
}

function transition(change: RelatedGroup["changes"][number], byId: Map<string, Fact>) {
  const [before, after] = change.fact_ids.map(key => byId.get(key)!);
  const label = change.kind === "frequency" ? "Частота" : change.kind === "dose" ? "Доза" : "";
  const basis = before.intent === "prescription" ? "по назначению" : "по сообщению о приёме";
  const value = (item: Fact) => {
    if (change.kind === "dose" || change.kind === "frequency") {
      return [actionLabel(item), item[change.kind] || "Не указано"].filter(Boolean).join(" · ");
    }
    return statement(item);
  };
  return (label ? label + " " + basis + " · " : "") +
    value(before) + " (" + factDate(before) + ") → " + value(after) + " (" + factDate(after) + ")";
}

function groupTitle(group: RelatedGroup, byId: Map<string, Fact>, filter: Category) {
  const change = group.changes[group.changes.length - 1];
  if (filter === "changes" && change) return transition(change, byId);
  if (filter === "gaps") return group.gaps.map(gap => gap.message).join(" · ");
  if (group.conflicts.length) {
    const issue = group.conflicts[0];
    const label = byId.get(issue.fact_ids[0])?.label;
    const message = label && issue.message.startsWith(label + " — ") ? issue.message.slice(label.length + 3) : issue.message;
    return message.charAt(0).toUpperCase() + message.slice(1);
  }
  if (change) return transition(change, byId);
  if (group.repetitions.some(needsComparison)) return "Проверьте, относятся ли похожие записи к одному событию";
  if (group.plan_and_actual) return "Можно сверить назначение и фактический приём";
  if (group.gaps.length) return group.gaps.map(gap => gap.message).join(" · ");
  if (group.repetitions.length) return "Сверено как одно событие";
  return "Записи по одному коду. Сопоставимых изменений не найдено";
}

function categoryMatches(group: RelatedGroup, category: Category) {
  return category === "all" || group[category].length > 0;
}

const perPage = 6;
export function RelatedFacts({ overview, code, busy, eligible, start, show }: Props) {
  const base = "/patients/" + enc(code);
  const [offset, setOffset] = useState(1);
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState<Category>("all");
  const [expanded, setExpanded] = useState<string>();
  const top = useRef<HTMLDivElement>(null);
  const byId = useMemo(() => new Map(overview.facts.map(f => [f.id, f])), [overview.facts]);
  const input = nameKey(query);
  const groups = (overview.related_groups ?? []).filter(group => group.fact_ids.every(id => byId.has(id)));
  const found = groups.filter(group => !input || group.fact_ids.some(id => {
    const fact = byId.get(id)!;
    return nameKey([fact.label, fact.code, types[fact.fact_type], statement(fact)].join(" ")).includes(input);
  }));
  const filtered = found.filter(g => categoryMatches(g, category));
  const pages = Math.ceil(filtered.length / perPage);
  const page = Math.max(1, Math.min(offset, pages));
  const eligibleIds = new Set(eligible.map(f => f.id));
  const keyOf = (group: RelatedGroup) => {
    const first = byId.get(group.fact_ids[0])!;
    return first.fact_type + "/" + first.code;
  };
  return <Stack gap="sm" ref={top} tabIndex={-1} className={styles.groupList}>
    <Group justify="space-between" gap="xs">
      <Title order={4}>Связанные записи</Title>
      {!!eligible.length && <Button variant="default" size="xs" disabled={busy}
        onClick={() => start({ ids: [] })}>Выбрать вручную</Button>}
    </Group>
    <Text size="sm" c="dimmed">
      Выберите группу, чтобы сверить даты и цитаты. Группировка работает без вызова модели.
    </Text>
    {(groups.length > perPage || !!query) && <TextInput value={query} leftSection={<IconSearch size={16} />}
      placeholder="Название, код или значение" aria-label="Поиск по связанным записям"
      onChange={event => { setQuery(event.currentTarget.value); setOffset(1); }} />}
    {!!groups.length && <Group gap={5} role="group" aria-label="Показать группы" className={styles.groupFilters}>
      {(Object.keys(categories) as Category[]).map(key => {
        const count = found.filter(g => categoryMatches(g, key)).length;
        return <Button key={key} size="xs" variant={category === key ? "light" : "subtle"}
          aria-pressed={category === key} disabled={!count && key !== "all" && category !== key}
          onClick={() => { setCategory(key); setOffset(1); }}>{categories[key]} · {count}</Button>;
      })}
    </Group>}
    {!filtered.length && <Paper withBorder p="md"><Stack gap={5}>
      <Text fw={550} size="sm">{!groups.length ? "Пока нет связанных записей или уточнений" : "Нет групп по этим условиям"}</Text>
      <Text size="sm" c="dimmed">{!groups.length
        ? "Группы появятся при повторном упоминании, расхождении или неполных сведениях. Неясная принадлежность требует отдельной проверки."
        : "Измените поиск или откройте все группы."}</Text>
      {!!groups.length && <Anchor component="button" ta="left" size="sm" onClick={() => {
        setQuery(""); setCategory("all"); setOffset(1);
      }}>Показать все группы</Anchor>}
    </Stack></Paper>}
    {filtered.slice((page - 1) * perPage, page * perPage).map(group => {
      const key = keyOf(group);
      const open = expanded === key;
      const rows = group.fact_ids.map(id => byId.get(id)!);
      const first = rows[0];
      const unverified = rows.filter(f => f.status === "unconfirmed");
      const selection = group.selection?.ids.every(id => eligibleIds.has(id)) ? group.selection : null;
      const showsIssue = (category === "all" || category === "conflicts") && !!group.conflicts.length;
      const changes = showsIssue || category === "gaps" ? group.changes : group.changes.slice(0, -1);
      return <Paper key={key} withBorder className={styles.related}>
        <button type="button" className={styles.header} aria-expanded={open} onClick={() => setExpanded(open ? undefined : key)}>
          <span>
            <Group gap={7} component="span">
              <Text component="span" fw={630}>{first.label}</Text>
              {!!group.conflicts.length && <Badge tt="none" color="orange" variant="light">Расхождение</Badge>}
              {!!group.changes.length && <Badge tt="none" color="blue" variant="light">Изменение</Badge>}
              {!!group.gaps.length && <Badge tt="none" color="gray" variant="light">Уточнить</Badge>}
            </Group>
            <Text size="sm" component="span" display="block" mt={4}>{groupTitle(group, byId, category)}</Text>
            <Text size="xs" component="span" display="block" mt={5} c="dimmed">
              {types[first.fact_type]} · {plural(rows.length, "запись", "записи", "записей")}
              {!!unverified.length && " · На проверке " + unverified.length}
            </Text>
          </span>
          <IconChevronDown size={18} aria-hidden />
        </button>
        {open && <Stack gap="sm" p="sm" className={styles.relatedBody}>
          {group.conflicts.slice(showsIssue ? 1 : 0).map((finding, i) => <Text key={i} size="sm">{finding.message}</Text>)}
          {!!changes.length && <Text size="sm" fw={550}>{transition(changes[changes.length - 1], byId)}</Text>}
          {changes.length > 1 && <details className={styles.observation}>
            <summary>Предыдущие изменения · {changes.length - 1}</summary>
            {changes.slice(0, -1).map((change, i) => <Text key={i} size="sm" mt={4}>{transition(change, byId)}</Text>)}
          </details>}
          {group.plan_and_actual && <Text size="sm" c="dimmed">
            Назначение и фактический приём сверяйте отдельно. Даты в записях могут относиться к разным периодам.
          </Text>}
          {group.repetitions.map(ref => <Anchor key={ref.id} component={Link} size="sm"
            to={base + "/facts?comparison=" + enc(ref.id)}>
            {needsComparison(ref) ? "Сверить похожие записи" : "Открыть решение «Одно событие»"}
          </Anchor>)}
          {(unverified.length > 0 || selection) && <Group gap="xs">
            {!!unverified.length && <Button size="xs" variant="light" disabled={busy}
              onClick={() => show(unverified[0].id, unverified.map(f => f.id))}>Проверить по порядку · {unverified.length}</Button>}
            {selection && <Button size="xs" variant="default" disabled={busy}
              onClick={() => start(selection)}>Вопросы для сверки</Button>}
            {selection && <Text size="xs" c="dimmed">
              Выбрано {selection.ids.length} из {rows.length} · только проверенные основания
            </Text>}
          </Group>}
          {rows.map(f => <div key={f.id} className={styles.entry}>
            <Group gap="xs" justify="space-between">
              <Text size="sm" fw={600}>{factDate(f)} · {statement(f)}</Text>
              <Badge color={colors[f.status]} variant="light" tt="none">{statuses[f.status]}</Badge>
            </Group>
            <Text size="xs" c="dimmed">{authors[f.author]}{f.date_origin === "document" && " · Дата по документу"}</Text>
            {f.model_limit_reason && <Text size="xs" c="dimmed">{f.model_limit_reason}</Text>}
            {group.gaps.filter(gap => gap.fact_ids.includes(f.id)).map(gap => <Text size="sm" key={gap.message}>{gap.message}</Text>)}
            {f.sources.map((src, index) => <div key={index}>
              <Text size="sm" mt={4}>«{src.quote}»</Text>
              <Anchor component={Link} size="xs" to={base + "/documents/" + enc(src.doc_id) + "?start=" + src.start + "&end=" + src.end}>
                {src.title}
              </Anchor>
            </div>)}
            <Anchor component="button" ta="left" mt={4} size="sm" disabled={busy}
              onClick={() => show(f.id, group.fact_ids)}>
              {f.status === "unconfirmed" ? "Проверить факт" : "Открыть факт"}
            </Anchor>
          </div>)}

        </Stack>}
      </Paper>;
    })}
    <PageNavigation total={pages} value={page} label="Страницы групп" returnTo={top} onChange={setOffset} />
  </Stack>;
}
