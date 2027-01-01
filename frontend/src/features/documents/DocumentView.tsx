import { Alert, Anchor, Badge, Box, Button, Checkbox, Group, Loader, Paper, Stack, Text, Title, Tooltip } from "@mantine/core";
import { IconFileOff, IconHistory } from "@tabler/icons-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useDocument } from "../../api/queries";
import type { DocumentDetail } from "../../api/types";
import { ReviewNotes } from "../../components/ReviewNotes";
import { dataClassLabel, formatDateTime } from "../../lib/format";
import { DocumentMetaForm } from "./DocumentMetaForm";
import { FragmentAssistant } from "./FragmentAssistant";
import { readSelection, type Focus } from "./fragmentSelection";
import { useUser } from "../access/session";
import { types, useFacts, type Fact } from "../facts/facts";
import classes from "./DocumentView.module.css";

export function DocumentView({ id, code, filterSuffix }: { id: string; code: string; filterSuffix: string }) {
  const { data: doc, isLoading, error } = useDocument(id, code);
  const base = `/patients/${encodeURIComponent(code)}`;

  if (isLoading) return <Loader />;
  if (error || !doc) return <Text c="red">{error?.message ?? "Документ не найден"}</Text>;

  const retracted = doc.source_file_status === "retracted";

  return (
    <Paper withBorder p={{ base: "sm", sm: "md" }}>
      <Stack gap="sm">
        <Stack gap={4}>
          <Title order={3} fz={{ base: "h4", sm: "h3" }}>
            {doc.title}
          </Title>
          <Text size="sm" c="dimmed">
            Из файла{" "}
            <Anchor component={Link} to={`${base}/files`} size="sm">
              «{doc.file_name}»
            </Anchor>{" "}
            · {dataClassLabel(doc.data_class)}
          </Text>
          <Versions doc={doc} base={base} filterSuffix={filterSuffix} />
        </Stack>

        {retracted && (
          <Alert color="gray" icon={<IconFileOff />} title="Файл отозван">
            Документ не используется: исходный файл отозван. Вернуть его можно во вкладке «Файлы».
          </Alert>
        )}
        {!retracted && !doc.is_current && (
          <Alert color="gray" icon={<IconHistory />}>
            Это прежняя версия документа, править её нельзя.
          </Alert>
        )}

        <ReviewNotes notes={doc.review_notes} />
        <DocumentMetaForm doc={doc} code={code} filterSuffix={filterSuffix} />
        <DocumentText key={doc.id + ":" + doc.version} doc={doc} code={code} />
      </Stack>
    </Paper>
  );
}

function Versions({ doc, base, filterSuffix }: { doc: DocumentDetail; base: string; filterSuffix: string }) {
  if (doc.versions.length < 2) return null;
  return (
    <Group gap={4}>
      <Text size="xs" c="dimmed">
        Версии:
      </Text>
      {doc.versions.map((v) => (
        <Tooltip key={v.id} label={`${formatDateTime(v.created_at)}${v.is_current ? " · текущая" : ""}`}>
          <Badge
            component={Link}
            to={`${base}/documents/${v.id}` + filterSuffix}
            variant={v.id === doc.id ? "filled" : "light"}
            color={v.is_current ? "indigo" : "gray"}
            style={{ cursor: "pointer" }}
          >
            v{v.version}
          </Badge>
        </Tooltip>
      ))}
    </Group>
  );
}

/** Текст документа по фрагментам; при наведении подсвечивается фрагмент и видны его границы. */
function DocumentText({ doc, code }: { doc: DocumentDetail; code: string }) {
  const [hover, setHover] = useState<string | null>(null);
  const [show, setShow] = useState(true);
  const [focus, setFocus] = useState<Focus | null>(null);
  const canAssist = useUser().role !== "admin" && doc.is_current && doc.source_file_status === "active"
    && doc.date_source !== "table" && !doc.fragments.some(fragment => fragment.kind === "table_row");
  const [tools, setTools] = useState(false);
  const [selectedSource, setSelectedSource] = useState<Element | null>(null);
  const { overview } = useFacts(code);
  const matches = useMemo(() => {
    const groups = new Map<string, Fact[]>();
    for (const fact of overview.data?.facts ?? []) {
      if (fact.status === "rejected") continue;
      for (const s of fact.sources) {
        if (s.doc_id !== doc.id) continue;
        const bucket = groups.get(s.fragment_id) ?? [];
        if (!bucket.some(row => row.id === fact.id)) bucket.push(fact);
        groups.set(s.fragment_id,bucket);
      }
    }
    return groups;
  }, [overview.data,doc.id]);
  const [params] = useSearchParams();
  const start = Number(params.get("start"));
  const end = Number(params.get("end"));
  // Координаты в API заданы в символах Python, а не в кодовых единицах UTF-16.
  const chars = useMemo(() => Array.from(doc.text), [doc.text]);
  const highlight = params.has("start") && Number.isInteger(start) && Number.isInteger(end)
    && start >= 0 && end > start && end <= chars.length;
  const container = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!canAssist || tools) return;
    const change = () => {
      const selection = window.getSelection();
      const anchor = selection?.anchorNode;
      const el = anchor instanceof Element ? anchor : anchor?.parentElement;
      const source = el?.closest("[data-source]");
      setSelectedSource(source && container.current?.contains(source) && !selection?.isCollapsed
        && source.contains(selection?.focusNode ?? null) ? source : null);
    };
    document.addEventListener("selectionchange", change);
    return () => document.removeEventListener("selectionchange", change);
  }, [canAssist, tools]);
  useEffect(() => {
    if (highlight) container.current?.querySelector("mark")?.scrollIntoView({ block: "center" });
  }, [start, end, highlight, doc.id]);
  return (
    <Box className={classes.text} ref={container}>
      {(canAssist || !!matches.size) && <Group gap="md" mb="sm">
        {!!matches.size && <Checkbox label="Показать факты у фрагментов" checked={show}
          onChange={e=>setShow(e.currentTarget.checked)} />}
        {canAssist && <Checkbox label="Показать разбор у каждого фрагмента" checked={tools}
          onChange={e=>{ setTools(e.currentTarget.checked); setSelectedSource(null); }} />}
      </Group>}
      {canAssist && tools && <Text size="sm" c="dimmed" mb="xs">
        Выделите цитату или выберите фрагмент целиком. Перед отправкой можно проверить соседние реплики.
      </Text>}
      {doc.fragments.map((f) => {
        const from = Math.max(start, f.start);
        const to = Math.min(end, f.end);
        const showAssistant = canAssist && (tools || selectedSource?.getAttribute("data-source") === f.id);
        return (
        <div
          key={f.id}
          className={classes.fragment}
          data-kind={f.kind}
          data-hover={hover === f.id || undefined}
          onMouseEnter={() => setHover(f.id)}
          onMouseLeave={() => setHover(null)}
          title={`Фрагмент ${f.ordinal + 1} · символы ${f.start + 1}–${f.end}`}
        >
          <span data-source={f.id}>{highlight && from < to ? (
            <>{chars.slice(f.start, from).join("")}<mark>{chars.slice(from, to).join("")}</mark>{chars.slice(to, f.end).join("")}</>
          ) : chars.slice(f.start, f.end).join("")}</span>
          {(showAssistant || (show && matches.has(f.id))) && <Group gap={5} my={6}>
            {showAssistant && <Button size="compact-xs" variant="light" className={classes.assist}
              onMouseDown={event => event.preventDefault()}
              onClick={event => {
                const source = event.currentTarget.closest("[data-kind]")?.querySelector("[data-source]");
                if (source) setFocus(readSelection(source, f, chars.slice(f.start, f.end).join("")));
              }}>Разобрать фрагмент</Button>}
            {show && matches.get(f.id)?.map(row=><Anchor key={row.id} component={Link}
              className={classes.fact} size="xs" data-kind={row.fact_type}
              to={baseForFact(code, row.id)}>
              {types[row.fact_type]} · {row.label}
              {row.negated && " · отрицание"}
              {row.uncertain && " · под вопросом"}
              {row.review_reason && " · сверить контекст"}
            </Anchor>)}
          </Group>}
        </div>
        );
      })}
      {canAssist && focus && <FragmentAssistant doc={doc} code={code} focus={focus} overview={overview.data}
        close={() => setFocus(null)} />}
    </Box>
  );
}

const baseForFact = (code: string, id: string) =>
  "/patients/" + encodeURIComponent(code) + "/facts?fact=" + encodeURIComponent(id);
