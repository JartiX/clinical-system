import { Anchor, Badge, Box, Button, Group, Paper, Stack, Text, Title } from "@mantine/core";
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { enc } from "../../api/client";
import type { Measurement } from "../../api/types";
import { formatDate, plural } from "../../lib/format";
import { colors, statuses } from "../facts/facts";
import { RelatedHypotheses } from "../hypotheses/RelatedHypotheses";
import { MeasurementReview } from "./MeasurementReview";
import classes from "./MeasurementCard.module.css";

// длинные опросники показываются свёрнутыми, чтобы страница не растягивалась на десяток экранов
const COLLAPSED_ITEMS = 10;

export function MeasurementCard({ m, code, focused, onTimeline }: {
  m: Measurement; code: string; focused?: boolean; onTimeline?: boolean;
}) {
  const v = m.value;
  const base = "/patients/" + enc(code);
  const status = m.confirmation_status as keyof typeof statuses;
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (focused) ref.current?.scrollIntoView({ block: "start" });
  }, [focused]);
  const source = m.sources[0];
  const long = v.items.length > COLLAPSED_ITEMS + 5;
  const [expanded, setExpanded] = useState(false);
  const items = long && !expanded ? v.items.slice(0, COLLAPSED_ITEMS) : v.items;
  return (
    <Paper withBorder p={{ base: "sm", sm: "md" }} ref={ref} className={classes.card} data-focused={focused}>
      <Stack gap="xs">
        <Group justify="space-between" align="flex-start" wrap="nowrap" gap="sm">
          <Stack gap={0} style={{ minWidth: 0 }}>
            <Title order={4}>{v.instrument_name}</Title>
            <Text size="sm" c="dimmed">
              {m.date ? formatDate(m.date) : "Без даты"} · {plural(v.items.length, "пункт", "пункта", "пунктов")}
            </Text>
          </Stack>
          <Stack gap={3} align="flex-end" style={{ flexShrink: 0 }}>
            <Text size="xs" c="dimmed">
              {v.demo_total != null ? "Учебная сумма" : m.can_confirm ? "Сумма баллов" : v.total == null ? "Без суммы" : "Без сверки"}
            </Text>
            <Text fz={26} fw={650} lh={1}>
              {v.demo_total ?? v.total ?? "—"}
            </Text>
          </Stack>
        </Group>

        <Group gap="xs">
          <Badge color={colors[status]} variant="light">{statuses[status]}</Badge>
          <Text size="xs" c="dimmed" miw={0}>Версия записи {m.version}{v.reviewer && " · " + v.reviewer}</Text>
          <Anchor component={Link} size="xs" to={"/instruments?code=" + enc(v.instrument) + "&version=" + (v.instrument_version ?? 1)}>
            Опросник · версия {v.instrument_version ?? 1}
          </Anchor>
        </Group>
        {v.review_note && <Text size="sm" style={{ whiteSpace: "pre-wrap" }}>{v.review_note}</Text>}
        {!m.can_confirm && <Text size="sm" c="orange">
          {m.confirmation_issue ?? "Проверьте полноту ответов и ключ подсчёта."}
          {v.total != null && " Сумма не используется для сопоставления и гипотез."}
        </Text>}
        {v.issues.map((issue, i) => <Text key={i} size="sm" c="orange">{issue}</Text>)}

        {v.demo_domains && Object.keys(v.demo_domains).length > 0 && (
          <details>
            <summary style={{ cursor: "pointer" }}>Демонстрационный расчёт по областям</summary>
            <Text size="sm" c="dimmed" my="xs">
              Демонстрационные баллы. Ключ для клинической оценки ещё не утверждён.
            </Text>
            {Object.entries(v.demo_domains).map(([domain, score]) => (
              <Group key={domain} justify="space-between" gap="xs">
                <Text size="sm">{domain}</Text><Text size="sm" fw={600}>{score}</Text>
              </Group>
            ))}
          </details>
        )}
        {/* пункты: на узком экране ответ уходит под формулировку, ничего не сжимается */}
        <Box className={classes.items}>
          {items.map((it) => (
            <div key={it.no} className={classes.row}>
              <Text size="sm" c="dimmed" className={classes.no}>
                {it.no}
              </Text>
              <Text size="sm" className={classes.question}>
                {it.text}
              </Text>
              <Text size="sm" className={classes.answer} c={it.answer ? undefined : "red"}>
                {it.answer ?? "нет ответа"}
              </Text>
              <Text size="sm" fw={600} className={classes.score}>
                {it.score ?? ""}
              </Text>
            </div>
          ))}
        </Box>
        {long && (
          <Button variant="subtle" size="xs" w="fit-content" onClick={() => setExpanded(!expanded)}>
            {expanded ? "Свернуть" : `Показать все ${v.items.length} пунктов`}
          </Button>
        )}

        <Group gap="sm">
          {source && <Anchor component={Link} size="sm"
            to={base + "/documents/" + enc(source.document_id) + "?start=" + source.quote_start + "&end=" + source.quote_end}>
            Открыть строку таблицы
          </Anchor>}
          {onTimeline ?
            <Anchor component={Link} to={base + "/measurements?measurement=" + enc(m.id)} size="sm">
              Открыть в опросниках
            </Anchor> : status !== "rejected" &&
            <Anchor component={Link} to={base + "/timeline?fact=" + enc(m.id)} size="sm">На ленте</Anchor>}
        </Group>
        <RelatedHypotheses code={code} factId={m.id} verified={status==="confirmed" && m.can_confirm} />
        {!onTimeline && <MeasurementReview m={m} code={code} />}
      </Stack>
    </Paper>
  );
}
