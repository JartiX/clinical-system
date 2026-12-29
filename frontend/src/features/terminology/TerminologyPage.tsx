import {
  Alert, Badge, Button, Group, Loader, Modal, Paper, Select, Stack, Tabs, Text, TextInput, Title,
} from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { IconChevronRight, IconPlus, IconSearch, IconVocabulary } from "@tabler/icons-react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { PageNavigation } from "../../components/PageNavigation";
import { ApiError, enc, http } from "../../api/client";
import { formatDateTime, nameKey, plural } from "../../lib/format";
import { useIsMobile } from "../../lib/useIsMobile";
import { useUser } from "../access/session";
import { EditTerm } from "./EditTerm";
import { ProposalForm } from "./Proposal";
import { CsvWorkspace } from "./CsvWorkspace";
import { BaseVersions } from "./BaseVersions";
import { DictionaryVersions } from "./DictionaryVersions";
import {
  conceptKey, conceptMatches, factTypeLabel, factTypeOptions, icd10Pattern, normalizeIcd10, refreshTerminology,
  statuses, terminologyUrl, useTerminology, type Concept, type DecisionStatus, type Proposal,
} from "./terminology";
import styles from "./Terminology.module.css";

type Decision = { proposal: Proposal; status: DecisionStatus };

const decisionActions: Record<DecisionStatus, { label: string; color: string; success: string }> = {
  approved: { label: "Утвердить", color: "teal", success: "Предложение утверждено" },
  rejected: { label: "Отклонить", color: "red", success: "Предложение отклонено" },
  revoked: { label: "Отозвать", color: "red", success: "Запись отозвана из словаря" },
};

const pageSize = 12;

export function TerminologyPage() {
  const { role } = useUser();
  const glossary = useTerminology();
  const [tab, setTab] = useState<string | null>("concepts");
  const [proposalStatus, setProposalStatus] = useState<string | null>(role === "expert" ? "pending" : null);
  const [proposalPage, setProposalPage] = useState(1);
  const [form, setForm] = useState<{ concept?: Concept } | null>(null);
  const [decision, setDecision] = useState<Decision | null>(null);
  const pending = glossary.data?.proposals.filter(item => item.status === "pending").length ?? 0;
  const [batchId, setBatchId] = useState<string | null>(null);

  return (
    <Stack className={styles.page} gap="md">
      <Group justify="space-between">
        <Group gap="xs" wrap="nowrap" className={styles.heading}>
          <IconVocabulary size={24} aria-hidden />
          <Title order={1} size="h2">Клинический словарь</Title>
        </Group>
        {(role === "doctor" || role === "expert") && (
          <Button leftSection={<IconPlus size={16} />} onClick={() => setForm({})}>Предложить термин</Button>
        )}
      </Group>
      <Text size="sm" c="dimmed">
        По этим понятиям и синонимам система распознаёт факты в документах. Дополнения проверяет психиатр-эксперт.
      </Text>

      <Tabs value={tab} onChange={setTab}>
        <Tabs.List className={styles.tabs}>
          <Tabs.Tab value="concepts">Понятия</Tabs.Tab>
          <Tabs.Tab value="proposals">Предложения{pending > 0 && " · " + pending}</Tabs.Tab>
          {role !== "admin" && <Tabs.Tab value="csv" aria-label="Импорт и экспорт CSV">
            <span className={styles.desktopLabel}>Импорт и экспорт </span>CSV
          </Tabs.Tab>}
          {role !== "admin" && <Tabs.Tab value="versions">Версии<span className={styles.desktopLabel}> словаря</span></Tabs.Tab>}
        </Tabs.List>
        {(tab === "concepts" || tab === "proposals") && glossary.isError && (
          <Alert color="red" title="Не удалось загрузить словарь" mt="md">
            {glossary.error.message}
            <Button size="xs" mt="xs" display="block" loading={glossary.isFetching}
              onClick={() => void glossary.refetch()}>Повторить</Button>
          </Alert>
        )}
        {!glossary.data && !glossary.isError && (tab === "concepts" || tab === "proposals") && (
          <Loader aria-label="Загружаем словарь" mt="md" size="sm" />
        )}
        {glossary.data && (
          <>
            <Tabs.Panel value="concepts" pt="md">
              <ConceptList concepts={glossary.data.terms} entries={glossary.data.proposals}
                revoke={role === "expert" ? item => setDecision({ proposal: item, status: "revoked" }) : undefined}
                proposeAlias={role === "admin" ? undefined : concept => setForm({ concept })} />
            </Tabs.Panel>
            <Tabs.Panel value="proposals" pt="md">
              <ProposalList proposals={glossary.data.proposals} status={proposalStatus} setStatus={setProposalStatus}
                page={proposalPage} setPage={setProposalPage}
                openBatch={id => { setBatchId(id); setTab("csv"); }}
                decide={role === "expert" ? setDecision : undefined} />
            </Tabs.Panel>
          </>
        )}
        {role !== "admin" && tab === "versions" && (
          <Tabs.Panel value="versions" pt="md"><DictionaryVersions /></Tabs.Panel>
        )}
        {role !== "admin" && (
          <Tabs.Panel value="csv" pt="md">
            <CsvWorkspace active={tab === "csv"} expert={role === "expert"} batchId={batchId} setBatchId={setBatchId} />
          </Tabs.Panel>
        )}
      </Tabs>
      {form && (
        <ProposalForm concept={form.concept} close={() => setForm(null)} onSubmitted={() => {
          setProposalStatus("pending");
          setProposalPage(1);
          setTab("proposals");
        }} />
      )}
      {decision && <DecisionDialog decision={decision} close={() => setDecision(null)} />}
    </Stack>
  );
}

function ConceptList({ concepts, entries, proposeAlias, revoke }: {
  concepts: Concept[]; entries: Proposal[]; proposeAlias?: (concept: Concept) => void; revoke?: (entry: Proposal) => void;
}) {
  const [detail, setDetail] = useState<Concept | null>(null);
  const mobile = useIsMobile();
  const current = detail && concepts.find(c => detail.base_id ? c.base_id === detail.base_id :
    c.extension === detail.extension && c.code === detail.code && c.fact_type === detail.fact_type);
  const related = current ? entries.filter(e => e.status === "approved" && e.code === current.code &&
    e.fact_type === current.fact_type && e.label === current.label).sort((a,b) => Number(!!a.alias) - Number(!!b.alias)) : [];
  const [query, setQuery] = useState("");
  const [type, setType] = useState<string | null>(null);
  const [page, setPage] = useState(1);
  const listTop = useRef<HTMLDivElement>(null);
  const normalized = nameKey(query);
  const matching = concepts.filter(item => (!type || item.fact_type === type) && conceptMatches(item, normalized));
  const totalPages = Math.ceil(matching.length / pageSize);
  const currentPage = Math.min(page, Math.max(1, totalPages));

  return (
    <Stack>
      <div className={styles.filters}>
        <TextInput label="Поиск по словарю" placeholder="Название, синоним или код" value={query}
          leftSection={<IconSearch size={16} />} onChange={event => {
            setQuery(event.currentTarget.value);
            setPage(1);
          }} />
        <Select label="Тип понятия" placeholder="Все типы" data={factTypeOptions} value={type} clearable
          onChange={value => {
            setType(value);
            setPage(1);
          }} />
      </div>
      <Group justify="space-between" gap="xs">
        <Text c="dimmed" size="sm" role="status">
          {matching.length ? plural(matching.length, "понятие", "понятия", "понятий") : "Подходящих понятий нет."}
        </Text>
        <Text size="xs" c="dimmed">Откройте строку, чтобы увидеть источник, версии и синонимы</Text>
      </Group>
      {matching.length > 0 && (
        <Paper ref={listTop} tabIndex={-1} withBorder className={styles.list}>
          <div className={styles.columns} aria-hidden><span>Понятие и синонимы</span><span>Тип</span><span>Код и единица</span></div>
          {matching.slice((currentPage - 1) * pageSize, currentPage * pageSize).map(item => (
            <div key={conceptKey(item)} className={styles.concept}>
              <button type="button" className={styles.open} onClick={() => setDetail(item)}>
                <span className={styles.name}>
                  <span>{item.label}</span>
                  {item.original_label && item.original_label !== item.label &&
                    <Text component="span" size="sm" c="dimmed">Исходное название — {item.original_label}</Text>}
                  {item.extension && <Badge variant="light" color="teal" size="xs">Дополнение</Badge>}
                  {!!item.aliases?.length && <Text component="span" size="sm" c="dimmed">
                    Синонимы — {item.aliases.join(", ")}
                  </Text>}
                </span>
                <span className={styles.kind}>{factTypeLabel(item.fact_type)}</span>
                <span className={styles.code}>{[item.code, item.unit].filter(Boolean).join(" · ") || "—"}</span>
                <IconChevronRight size={17} aria-hidden />
              </button>
            </div>
          ))}
        </Paper>
      )}
      {totalPages > 1 && <PageNavigation returnTo={listTop} total={totalPages} value={currentPage} onChange={setPage} />}
      {detail && <Modal opened size="lg" fullScreen={mobile} title="Карточка понятия" onClose={() => setDetail(null)}
        closeButtonProps={{ "aria-label": "Закрыть" }}>
        {current ? <Stack style={{ overflowWrap: "anywhere" }}>
          <Stack gap={4}>
            <Title order={4}>{current.label}</Title>
            <Text size="sm">{[factTypeLabel(current.fact_type), current.code, current.unit].filter(Boolean).join(" · ")}</Text>
            <Text size="sm" c="dimmed">{current.extension
              ? "Дополнение к базовому словарю. Эксперт может изменить формулировку или отозвать запись."
              : "Базовое понятие. Код, единица измерения и расчёты защищены."}</Text>
            {current.original_label && current.original_label !== current.label &&
              <Text size="sm">Исходное название — {current.original_label}</Text>}
          </Stack>
          {current.base_id && !current.extension && <BaseVersions concept={current} id={current.base_id} />}
          {related.map(row => (
            <Paper key={row.id} withBorder p="sm">
              <Stack gap="xs">
                <Group gap="xs">
                  <Badge variant="light">{row.alias ? "Синоним" : "Понятие"}</Badge>
                  <Text c="dimmed" size="xs">{row.import_id ? "CSV · строка " + row.line : "Ручной ввод"}</Text>
                </Group>
                {row.alias && <Text fw={600}>{row.alias}</Text>}
                <Text size="xs" c="dimmed">Эксперт — {row.reviewed_by} · {formatDateTime(row.reviewed_at)}</Text>
                <Group gap="xs">
                  <EditTerm entry={row} />
                  {revoke && <Button variant="subtle" color="red" size="xs" onClick={() => revoke(row)}>Отозвать</Button>}
                </Group>
              </Stack>
            </Paper>
          ))}
          {!current.aliases.length && <Text size="sm" c="dimmed">Дополнительных синонимов пока нет.</Text>}
          {proposeAlias && <Button variant="light" onClick={() => { setDetail(null); proposeAlias(current); }}>Предложить синоним</Button>}
        </Stack> : <Alert color="orange">Эта запись больше не действует. История сохранена в предложениях.</Alert>}
      </Modal>}
    </Stack>
  );
}

function ProposalList({ proposals, status, setStatus, page, setPage, decide, openBatch }: {
  proposals: Proposal[];
  status: string | null;
  setStatus: (value: string | null) => void;
  page: number;
  setPage: (value: number) => void;
  decide?: (decision: Decision) => void;
  openBatch: (id: string) => void;
}) {
  const [search, setSearch] = useState("");
  const listTop = useRef<HTMLDivElement>(null);
  const matching = proposals.filter(item => (!status || item.status === status) &&
    nameKey([item.label, item.alias, item.code, item.created_by, item.reviewed_by, item.updated_by].join(" ")).includes(nameKey(search)));
  const totalPages = Math.ceil(matching.length / pageSize);
  const currentPage = Math.min(page, Math.max(1, totalPages));
  return (
    <Stack>
      <div className={styles.filters}>
      <TextInput label="Поиск по предложениям" placeholder="Название, код или автор" value={search}
        leftSection={<IconSearch size={16} />} onChange={e => { setSearch(e.currentTarget.value); setPage(1); }} />
      <Select label="Статус" placeholder="Все статусы"
        data={Object.entries(statuses).map(([value, { label }]) => ({ value, label }))}
        value={status} clearable onChange={value => {
          setStatus(value);
          setPage(1);
        }} />
      </div>
      <Text size="sm" c="dimmed" role="status">
        {matching.length
          ? plural(matching.length, "предложение", "предложения", "предложений")
          : status === "pending" ? "Предложений на проверке нет."
          : status ? "Предложений с выбранным статусом нет." : "Предложений пока нет."}
      </Text>
      {matching.length > 0 && (
        <Paper ref={listTop} tabIndex={-1} withBorder className={styles.list}>
          {matching.slice((currentPage - 1) * pageSize, currentPage * pageSize).map(item => (
            <div className={styles.row} key={item.id}>
              <Stack gap={4}>
                <Group gap="xs">
                  <Badge color={statuses[item.status].color} variant="light">{statuses[item.status].label}</Badge>
                  <Text c="dimmed" size="xs">{item.alias ? "Синоним" : "Новое понятие"}</Text>
                </Group>
                <Text fw={600}>{item.alias ?? item.label}</Text>
                {item.alias && <Text size="sm">Понятие — {item.label}</Text>}
                <Text size="sm" c="dimmed">
                  {[factTypeLabel(item.fact_type), item.code, item.unit].filter(Boolean).join(" · ")}
                </Text>
                <Text size="xs" c="dimmed">Автор — {item.created_by} · {formatDateTime(item.created_at)}</Text>
                <EditTerm entry={item} />
                {item.reviewed_by && (
                  <Text size="xs" c="dimmed">Решение — {item.reviewed_by} · {formatDateTime(item.reviewed_at)}</Text>
                )}
              </Stack>
              {item.import_id ? (
                <Button size="xs" variant="subtle" onClick={() => openBatch(item.import_id!)}>Партия № {item.import_id.slice(0, 8)} · строка {item.line}</Button>
              ) : decide && (
                <Group gap="xs">
                  {item.status === "pending" && (
                    <>
                      <Button size="xs" variant="light" color="teal"
                        onClick={() => decide({ proposal: item, status: "approved" })}>Утвердить</Button>
                      <Button size="xs" variant="subtle" color="red"
                        onClick={() => decide({ proposal: item, status: "rejected" })}>Отклонить</Button>
                    </>
                  )}
                  {item.status === "approved" && (
                    <Button size="xs" variant="subtle" color="red"
                      onClick={() => decide({ proposal: item, status: "revoked" })}>Отозвать</Button>
                  )}
                </Group>
              )}
            </div>
          ))}
        </Paper>
      )}
      {totalPages > 1 && <PageNavigation returnTo={listTop} total={totalPages} value={currentPage} onChange={setPage} />}
    </Stack>
  );
}

function DecisionDialog({ decision: { proposal, status }, close }: { decision: Decision; close: () => void }) {
  const mobile = useIsMobile();
  const client = useQueryClient();
  const action = decisionActions[status];
  const requiresCode = status === "approved" && proposal.fact_type === "diagnosis" && !proposal.alias;
  const [code, setCode] = useState(proposal.code ?? "");
  const diagnosisCode = normalizeIcd10(code);
  const invalidCode = requiresCode && !icd10Pattern.test(diagnosisCode);
  const decide = useMutation({
    mutationFn: () => http.post(terminologyUrl + "/" + enc(proposal.id) + "/decision", {
      status,
      version: proposal.version,
      code: requiresCode ? diagnosisCode : undefined,
    }),
    onSuccess: () => {
      void refreshTerminology(client);
      notifications.show({ color: "teal", message: action.success });
      close();
    },
    onError: error => {
      if (error instanceof ApiError && error.status === 409) void refreshTerminology(client);
    },
  });
  return (
    <Modal opened fullScreen={mobile} title={action.label + " предложение"}
      onClose={() => !decide.isPending && close()} closeButtonProps={{ "aria-label": "Закрыть" }}>
      <form onSubmit={event => {
        event.preventDefault();
        if (!invalidCode && !decide.isPending) decide.mutate();
      }}>
        <Stack>
          <Text fw={600}>{proposal.alias ?? proposal.label}</Text>
          {proposal.alias && <Text size="sm">Синоним понятия «{proposal.label}»</Text>}
          {status === "approved" && <Text size="sm">После утверждения запись будет использоваться при извлечении фактов.</Text>}
          {status === "revoked" && (
            <Alert color="orange">
              {proposal.alias
                ? "Синоним перестанет использоваться при новых запусках извлечения."
                : "Понятие и его синонимы перестанут использоваться при новых запусках извлечения. Ожидающие синонимы этого источника будут отклонены."}
            </Alert>
          )}
          {requiresCode && (
            <TextInput label="Код МКБ-10" required placeholder="Например, F41.1" maxLength={6} value={code}
              error={!!diagnosisCode && invalidCode && "Введите код в формате F41 или F41.1."}
              disabled={decide.isPending} onChange={event => setCode(event.currentTarget.value)} />
          )}
          {decide.error && <Alert color="red" title="Не удалось сохранить решение">{decide.error.message}</Alert>}
          <Group justify="flex-end">
            <Button variant="default" disabled={decide.isPending} onClick={close}>Отмена</Button>
            <Button type="submit" color={action.color} loading={decide.isPending} disabled={invalidCode}>{action.label}</Button>
          </Group>
        </Stack>
      </form>
    </Modal>
  );
}
