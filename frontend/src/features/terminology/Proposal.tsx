import {
  Alert, Button, Checkbox, Group, Loader, Modal, Paper, Radio, Select, Stack, Text, Textarea, TextInput,
} from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { IconPlus, IconSearch } from "@tabler/icons-react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { ApiError, http } from "../../api/client";
import { nameKey } from "../../lib/format";
import { useIsMobile } from "../../lib/useIsMobile";
import { useUser } from "../access/session";
import {
  conceptKey, conceptMatches, factTypeOptions, icd10Pattern, normalizeIcd10, refreshTerminology, terminologyUrl,
  useTerminology, type Concept,
} from "./terminology";
import styles from "./Terminology.module.css";

type Draft = {
  factType: string;
  label: string;
  unit?: string | null;
  aliasCandidate?: { phrase: string; label: string; code: string | null };
};
type Submission = { fact_type: string; label: string; code?: string; unit?: string; alias?: string };

const codeFields: Record<string, { label: string; example: string; limit: number; pattern: RegExp }> = {
  diagnosis: { label: "Код МКБ-10", example: "F41.1", limit: 6, pattern: icd10Pattern },
  medication: { label: "Код АТХ", example: "N06AB10", limit: 7, pattern: /^[A-Z]\d{2}[A-Z]{2}\d{2}$/ },
  measurement: { label: "Код LOINC", example: "39156-5", limit: 7, pattern: /^\d{4,5}-\d$/ },
};

const textError = (text: string) =>
  text.length > 120 || text.trim().split(/\s+/).length > 10 ? "Сократите формулировку до 120 символов и 10 слов." : undefined;

export function TermProposal(draft: Draft) {
  const user = useUser();
  const [opened, setOpened] = useState(false);
  const glossary = useTerminology();
  const normalized = nameKey(draft.label);
  const pending = glossary.data?.proposals.some((entry) =>
    entry.status === "pending" && nameKey(entry.alias ?? entry.label) === normalized);
  const known = glossary.data?.terms.some((term) =>
    [term.label, term.original_label, ...term.aliases].some((word) => word && nameKey(word) === normalized));
  if (user.role !== "doctor" && user.role !== "expert") return null;
  if (pending) return <Text size="sm">Предложение уже ожидает проверки эксперта.</Text>;
  if (known) return <Text size="sm">Термин уже утверждён. Повторите извлечение для сверки с обновлённым словарём.</Text>;
  const suggestion = draft.aliasCandidate;
  const suggested = suggestion?.phrase === draft.label && !glossary.isError
    ? glossary.data?.terms.find(term => term.fact_type === draft.factType && term.code === suggestion.code
      && (term.label === suggestion.label || term.original_label === suggestion.label))
    : undefined;
  return (
    <>
      {suggested && <Text size="sm">Возможный синоним понятия «{suggested.label}». Проверьте соответствие.</Text>}
      <Button color="indigo" variant="light" size="xs" leftSection={<IconPlus size={14} />}
        onClick={() => setOpened(true)}>
        Предложить в словарь
      </Button>
      {opened && <ProposalForm draft={draft} concept={suggested} close={() => setOpened(false)} />}
    </>
  );
}

export function ProposalForm({ draft, concept, close, onSubmitted }: {
  draft?: Draft;
  concept?: Concept;
  close: () => void;
  onSubmitted?: () => void;
}) {
  const mobile = useIsMobile();
  const client = useQueryClient();
  const [mode, setMode] = useState(concept ? "alias" : "new");
  const [factType, setFactType] = useState(concept?.fact_type ?? draft?.factType ?? "symptom");
  const [label, setLabel] = useState(draft?.label ?? "");
  const [code, setCode] = useState("");
  const [unit, setUnit] = useState(draft?.unit ?? "");
  const [alias, setAlias] = useState(draft?.label ?? "");
  const [target, setTarget] = useState<Concept | null>(concept ?? null);
  const [confirmed, setConfirmed] = useState(false);
  const isAlias = mode === "alias";
  const glossary = useTerminology(isAlias);
  const codeField = codeFields[factType];
  const canonicalCode = factType === "diagnosis" ? normalizeIcd10(code) : code.trim().toUpperCase();
  const invalidCode = codeField && !!canonicalCode && !codeField.pattern.test(canonicalCode);
  const targetKey = target && conceptKey(target);
  const selected = targetKey ? glossary.data?.terms.find(item => conceptKey(item) === targetKey) : undefined;
  const unavailable = target && glossary.data && !selected;
  const termsError = textError(isAlias ? alias : label);
  const unitError = factType === "measurement" && unit.length > 32 ? "Укажите единицу до 32 символов." : undefined;
  const submit = useMutation({
    mutationFn: (body: Submission) => http.post(terminologyUrl, body),
    onSuccess: () => {
      void refreshTerminology(client);
      notifications.show({ color: "teal", message: "Предложение отправлено эксперту" });
      onSubmitted?.();
      close();
    },
    onError: error => {
      if (error instanceof ApiError && error.status === 409) void refreshTerminology(client);
    },
  });
  const ready = confirmed && !termsError && (isAlias
    ? selected && !glossary.isError && !!alias.trim()
    : !!label.trim() && !invalidCode && !unitError);

  return (
    <Modal opened fullScreen={mobile} size="lg" title="Предложение в клинический словарь"
      onClose={() => !submit.isPending && close()} closeButtonProps={{ "aria-label": "Закрыть" }}>
      <form autoComplete="off" onSubmit={event => {
        event.preventDefault();
        if (!ready || submit.isPending) return;
        if (isAlias && selected) {
          submit.mutate({
            fact_type: selected.fact_type, code: selected.code ?? undefined, label: selected.label, alias: alias.trim(),
          });
        } else if (!isAlias) {
          submit.mutate({
            fact_type: factType, label: label.trim(),
            code: codeField ? canonicalCode || undefined : undefined,
            unit: factType === "measurement" ? unit.trim() || undefined : undefined,
          });
        }
      }}>
        <Stack gap="md">
          <Alert title="Общий словарь" color="blue" variant="light">
            Здесь сохраняется только формулировка термина. Удалите имена, даты, цитаты из документов и другие
            сведения о пациенте. Термин попадёт в словарь после проверки экспертом.
            {draft && <Text size="sm" mt="xs">Подтвердите клинический факт отдельно в карточке пациента.</Text>}
          </Alert>
          <Radio.Group label="Что предложить" value={mode} onChange={value => {
            setMode(value);
            setConfirmed(false);
            submit.reset();
          }}>
            <Group gap="md" mt="xs">
              <Radio value="new" label="Новое понятие" disabled={submit.isPending} />
              <Radio value="alias" label="Синоним существующего понятия" disabled={submit.isPending} />
            </Group>
          </Radio.Group>
          <Select label="Тип понятия" data={factTypeOptions} value={factType} allowDeselect={false}
            disabled={submit.isPending}
            onChange={value => {
              if (!value) return;
              setFactType(value);
              setCode("");
              setTarget(null);
              setConfirmed(false);
            }} />
          {isAlias ? (
            <>
              {glossary.isPending ? (
                <Loader size="sm" aria-label="Загружаем понятия" />
              ) : glossary.isError ? (
                <Alert color="red" title="Не удалось загрузить понятия">
                  {glossary.error.message}
                  <Button size="xs" mt="xs" display="block" loading={glossary.isFetching}
                    onClick={() => void glossary.refetch()}>Повторить</Button>
                </Alert>
              ) : (
                <ConceptPicker key={factType} factType={factType} terms={glossary.data.terms}
                  selected={selected} disabled={submit.isPending} select={value => {
                    setTarget(value);
                    setConfirmed(false);
                  }} />
              )}
              {unavailable && <Alert color="orange">Выбранное понятие больше недоступно. Выберите другое.</Alert>}
              <Textarea label="Формулировка синонима" required autosize minRows={2} maxRows={6} value={alias}
                maxLength={120} error={termsError} disabled={submit.isPending} onChange={event => {
                  setAlias(event.currentTarget.value);
                  setConfirmed(false);
                }} />
            </>
          ) : (
            <>
              <Textarea label="Клиническое название" required autosize minRows={2} maxRows={6} value={label}
                maxLength={120} error={termsError} disabled={submit.isPending} onChange={event => {
                  setLabel(event.currentTarget.value);
                  setConfirmed(false);
                }} />
              {codeField && (
                <TextInput label={codeField.label} placeholder={"Например, " + codeField.example} value={code}
                  description={factType === "diagnosis" ? "Если код неизвестен, его укажет эксперт." : "Необязательно"}
                  error={invalidCode && "Введите код в формате " + codeField.example + "."} maxLength={codeField.limit}
                  disabled={submit.isPending} onChange={event => {
                    setCode(event.currentTarget.value);
                    setConfirmed(false);
                  }} />
              )}
              {factType === "measurement" && (
                <TextInput label="Единица измерения" placeholder="Например, балл" maxLength={32} value={unit}
                  error={unitError} disabled={submit.isPending} onChange={event => {
                    setUnit(event.currentTarget.value);
                    setConfirmed(false);
                  }} />
              )}
            </>
          )}
          <Checkbox label="Я проверил(а), что предложение не содержит персональных данных" checked={confirmed}
            disabled={submit.isPending} onChange={event => setConfirmed(event.currentTarget.checked)} />
          {submit.error && <Alert color="red" title="Не удалось отправить предложение">{submit.error.message}</Alert>}
          <Group justify="flex-end">
            <Button variant="default" disabled={submit.isPending} onClick={close}>Отмена</Button>
            <Button type="submit" disabled={!ready} loading={submit.isPending}>Отправить на проверку</Button>
          </Group>
        </Stack>
      </form>
    </Modal>
  );
}

function ConceptPicker({ factType, terms, selected, disabled, select }: {
  factType: string;
  terms: Concept[];
  selected?: Concept;
  disabled: boolean;
  select: (concept: Concept | null) => void;
}) {
  const [search, setSearch] = useState("");
  const query = nameKey(search);
  const matches = terms.filter(item => item.fact_type === factType && conceptMatches(item, query));
  if (selected) {
    return (
      <Paper withBorder p="sm" className={styles.row}>
        <Stack gap={3}>
          <Text c="dimmed" size="xs">Выбранное понятие</Text>
          <Text fw={600}>{selected.label}</Text>
          {selected.code && <Text size="sm" c="dimmed">{selected.code}</Text>}
        </Stack>
        <Button size="xs" variant="subtle" disabled={disabled} onClick={() => select(null)}>Изменить</Button>
      </Paper>
    );
  }
  return (
    <Stack gap="xs">
      <TextInput label="Найти понятие" placeholder="Название или код"
        leftSection={<IconSearch size={16} />} value={search} disabled={disabled}
        onChange={event => setSearch(event.currentTarget.value)} />
      {matches.length > 0 ? (
        <Stack gap={4}>
          {matches.slice(0, 5).map(item => (
            <Button key={conceptKey(item)} variant="default" className={styles.option} disabled={disabled}
              onClick={() => select(item)}>
              <Text span size="sm">{[item.label, item.code].filter(Boolean).join(" · ")}</Text>
            </Button>
          ))}
          {matches.length > 5 && <Text c="dimmed" size="xs">Показаны первые 5 совпадений. Уточните поиск.</Text>}
        </Stack>
      ) : <Text size="sm" c="dimmed">Подходящих понятий нет.</Text>}
    </Stack>
  );
}
