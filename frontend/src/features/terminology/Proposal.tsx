import {
  Alert, Anchor, Button, Checkbox, Group, Loader, Modal, Paper, Radio, Select, Stack, Text, Textarea, TextInput,
} from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { IconPlus, IconSearch } from "@tabler/icons-react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { ApiError, http } from "../../api/client";
import { nameKey } from "../../lib/format";
import { useScopedNotice } from "../../lib/useScopedNotice";
import { DecisionDialog } from "./DecisionDialog";
import { TermNotice } from "./notice";
import { useIsMobile } from "../../lib/useIsMobile";
import { useSingleAction } from "../../lib/useSingleAction";
import { useUser } from "../access/session";
import {
  codeFields, conceptKey, conceptMatches, factTypeOptions, generatedCode, refreshTerminology,
  useTerminology, type Concept, type Proposal,
} from "./terminology";
import {
  canReviewProposal, canonicalCode, externalCode, pendingProposal, proposalDraft, termAction, termIndex, termTextError, type TermDraft as Draft,
} from "./proposalTerms";
import styles from "./Terminology.module.css";

type Submission = { fact_type: string; label: string; code?: string; unit?: string; alias?: string };

function sameSuggestion(entry: Proposal, draft: Draft, target?: Concept) {
  if (entry.fact_type !== draft.factType || nameKey(entry.alias ?? entry.label) !== nameKey(draft.label)) return false;
  if (!target) return !entry.alias;
  return !!entry.alias && (target.code ? entry.code === target.code : !entry.code && nameKey(entry.label) === nameKey(target.label));
}

export function TermProposal({ onSubmitted, fromFact, ...draft }: Draft & { onSubmitted?: () => void; fromFact?: boolean }) {
  const role = useUser().role;
  const notice = useScopedNotice(JSON.stringify([draft.factType, draft.label, draft.code]));
  const [approval, setApproval] = useState<Proposal>();
  const expert = role === "expert";
  const allowed = role === "doctor" || role === "expert";
  const [opened, setOpened] = useState<{ draft: Draft; concept?: Concept }>();
  // У карточек фактов общий запрос списка. При открытии формы повторно сверяем каталог.
  const glossary = useTerminology(allowed, !fromFact);
  const match = useMemo(() => termIndex(glossary.data?.terms ?? []), [glossary.data]);
  if (!allowed) return null;
  // После открытия редактируем отдельный снимок. Фоновая сверка не закрывает форму.
  if (approval && expert) return (
    <TermNotice.Provider value={notice.notify}>
      <DecisionDialog fromFact decision={{ proposal: approval, status: "approved" }} close={() => setApproval(undefined)} />
    </TermNotice.Provider>
  );
  if (opened) return <ProposalForm {...opened} close={() => setOpened(undefined)} onSubmitted={onSubmitted}
    review={fromFact && expert ? setApproval : undefined} />;
  if (glossary.isError) return <Button variant="subtle" size="xs" loading={glossary.isFetching}
    onClick={() => void glossary.refetch()}>Повторить сверку со словарём</Button>;
  if (!glossary.data) return <Loader size="xs" aria-label="Сверяем со словарём" />;
  const { named, coded, target } = match(draft);
  if (named) {
    if (named.fact_type !== draft.factType || (draft.code && named !== coded)) {
      return <Text size="sm">Название уже есть в словаре. Сверьте тип и код понятия «{named.label}».</Text>;
    }
    return fromFact ? null : <Text size="sm">Термин уже есть в словаре. Сверьте его с записью в карте.</Text>;
  }
  const pending = pendingProposal(glossary.data.proposals, draft);
  if (pending) return (
    <Group gap="xs">
      <Text size="sm">Предложение уже ожидает проверки эксперта.</Text>
      {fromFact && canReviewProposal(pending, draft.factType, role) && (
        <Button size="xs" variant="light" onClick={() => setApproval(pending)}>Рассмотреть заявку</Button>
      )}
      {expert && pending.import_id && <Text size="sm">Для этой записи нужна проверка всей партии CSV.</Text>}
    </Group>
  );
  const prepared = proposalDraft(draft);
  const suggested = target && prepared.label ? target : undefined;
  if (target && !suggested) return <Text size="sm">Код уже есть в словаре у понятия «{target.label}».</Text>;
  const previous = glossary.data.proposals
    .filter(entry => (entry.status === "rejected" || entry.status === "revoked") && sameSuggestion(entry, draft, suggested))
    .sort((a, b) => Date.parse(b.reviewed_at ?? b.created_at) - Date.parse(a.reviewed_at ?? a.created_at))[0];
  return (
    <Stack gap={4}>
      {previous && <Text size="sm" c="dimmed">
        {previous.status === "rejected" ? "Эксперт уже отклонял такую формулировку." : "Предыдущую заявку отозвали."}
        {" "}При необходимости уточните название перед повторной отправкой.
      </Text>}
      {suggested && <Text size="sm">Возможный синоним понятия «{suggested.label}». Проверьте соответствие.</Text>}
      <Group gap="xs">
        <Button color="indigo" variant="light" size="xs" leftSection={<IconPlus size={14} />}
          onClick={() => setOpened({ draft: prepared, concept: suggested })}>
          {expert ? (suggested ? "Добавить синоним" : "Добавить в словарь")
            : previous ? "Уточнить предложение" : suggested ? "Предложить синоним" : "Предложить в словарь"}
        </Button>
        {fromFact && <Anchor component={Link} to="/terminology" size="sm">Открыть словарь</Anchor>}
      </Group>
    </Stack>
  );
}

export function ProposalForm({ draft, concept, close, onSubmitted, review }: {
  draft?: Draft;
  concept?: Concept;
  close: () => void;
  onSubmitted?: () => void;
  review?: (entry: Proposal) => void;
}) {
  const mobile = useIsMobile();
  const client = useQueryClient();
  const [mode, setMode] = useState(concept ? "alias" : "new");
  const [factType, setFactType] = useState(concept?.fact_type ?? draft?.factType ?? "symptom");
  const [label, setLabel] = useState(draft?.label ?? "");
  const [code, setCode] = useState(draft?.code ?? "");
  const [unit, setUnit] = useState(draft?.unit ?? "");
  const [alias, setAlias] = useState(draft?.label ?? "");
  const [target, setTarget] = useState<Concept | null>(concept ?? null);
  const [confirmed, setConfirmed] = useState(false);
  const isAlias = mode === "alias";
  const { role } = useUser();
  const publish = role === "expert";
  const action = termAction(role, isAlias, factType);
  const glossary = useTerminology();
  const match = useMemo(() => termIndex(glossary.data?.terms ?? []), [glossary.data]);
  const codeField = codeFields[factType];
  const normalizedCode = canonicalCode(factType, code);
  const invalidCode = codeField && !!normalizedCode && !externalCode(factType, normalizedCode);
  const targetKey = target && conceptKey(target);
  const selected = targetKey ? glossary.data?.terms.find(item => conceptKey(item) === targetKey) : undefined;
  const unavailable = target && glossary.data && !selected;
  const candidate = { factType, label: isAlias ? alias : label, code: isAlias ? undefined : normalizedCode };
  const { named, coded } = match(candidate);
  const pending = pendingProposal(glossary.data?.proposals ?? [], candidate);
  const termsError = termTextError(candidate.label) ||
    (isAlias && selected?.code && canonicalCode(factType, alias) === canonicalCode(factType, selected.code)
      ? "Введите другое название, а не код понятия." : undefined) ||
    (named ? "Название или синоним уже есть в словаре." : pending ? "Предложение уже ожидает проверки эксперта." : undefined);
  const unitError = factType === "measurement" && unit.length > 32 ? "Укажите единицу до 32 символов." : undefined;
  const submit = useMutation({
    mutationFn: (body: Submission) => {
      if (!action) throw new Error("Недостаточно прав для изменения словаря");
      return http.post<Proposal>(action.url, body);
    },
    onSuccess: async () => {
      await refreshTerminology(client);
      notifications.show({ color: "teal", message: publish
        ? (isAlias ? "Синоним добавлен в словарь" : "Понятие добавлено в словарь")
        : "Предложение отправлено эксперту" });
      onSubmitted?.();
      close();
    },
    onError: error => {
      if (!(error instanceof ApiError) || error.status !== 422) void refreshTerminology(client);
    },
  });
  const send = useSingleAction(submit);
  const invalidateConfirmation = () => {
    setConfirmed(false);
    if (submit.isError) submit.reset();
  };
  const ready = action && (!action.requiresCode || !!normalizedCode) && confirmed && !!glossary.data && !glossary.isError && !glossary.isFetching && !termsError && !coded && (isAlias
    ? !!selected && !!alias.trim()
    : !!label.trim() && !invalidCode && !unitError);

  if (!action) return null;
  return (
    <Modal opened fullScreen={mobile} size="lg" title={publish ? "Добавление в клинический словарь" : "Предложение в клинический словарь"}
      onClose={() => !submit.isPending && close()} closeButtonProps={{ "aria-label": "Закрыть", disabled: submit.isPending }}>
      <form autoComplete="off" onSubmit={event => {
        event.preventDefault();
        event.stopPropagation();
        if (!ready || submit.isPending) return;
        if (isAlias && selected) {
          send({
            fact_type: selected.fact_type, code: selected.code ?? undefined, label: selected.label, alias: alias.trim(),
          });
        } else if (!isAlias) {
          send({
            fact_type: factType, label: label.trim(),
            code: codeField ? normalizedCode || undefined : undefined,
            unit: factType === "measurement" ? unit.trim() || undefined : undefined,
          });
        }
      }}>
        <Stack gap="md">
          <Alert title="Общий словарь" color="blue" variant="light">
            {publish ? "Запись сразу появится в общем словаре и будет использоваться при новом разборе документов."
              : "Термин попадёт в словарь после проверки экспертом."}
            {" "}Удалите имена, даты, цитаты из документов и другие сведения о пациенте.
            {draft && <Text size="sm" mt="xs">Факт и ваши правки в карте сохраняются отдельно.</Text>}
          </Alert>
          {!isAlias && glossary.isError && <Alert color="red" title="Не удалось сверить со словарём">
            <Button size="xs" loading={glossary.isFetching} onClick={() => void glossary.refetch()}>Повторить</Button>
          </Alert>}
          <Radio.Group label={publish ? "Что добавить" : "Что предложить"} value={mode} onChange={value => {
            setMode(value);
            invalidateConfirmation();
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
              invalidateConfirmation();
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
                    invalidateConfirmation();
                  }} />
              )}
              {unavailable && <Alert color="orange">Выбранное понятие больше недоступно. Выберите другое.</Alert>}
              <Textarea label="Формулировка синонима" required autosize minRows={2} maxRows={6} value={alias}
                maxLength={120} error={termsError} disabled={submit.isPending} onChange={event => {
                  setAlias(event.currentTarget.value);
                  invalidateConfirmation();
                }} />
            </>
          ) : (
            <>
              <Textarea label="Клиническое название" required autosize minRows={2} maxRows={6} value={label}
                maxLength={120} error={termsError} disabled={submit.isPending} onChange={event => {
                  setLabel(event.currentTarget.value);
                  invalidateConfirmation();
                }} />
              {codeField && (
                <TextInput label={codeField.label} placeholder={"Например, " + codeField.example} value={code}
                  required={action.requiresCode}
                  description={action.requiresCode ? "Для публикации диагноза укажите код МКБ-10."
                    : factType === "diagnosis" ? "Если код неизвестен, его укажет эксперт." : "Необязательно"}
                  error={invalidCode && (factType === "measurement" ? "Проверьте код LOINC и контрольную цифру." : "Введите код в формате " + codeField.example + ".")} maxLength={codeField.limit}
                  disabled={submit.isPending} onChange={event => {
                    setCode(event.currentTarget.value);
                    invalidateConfirmation();
                  }} />
              )}
              {coded && !named && <Alert color="orange">
                Код уже присвоен понятию «{coded.label}».
                {!termsError && !!label.trim() && normalizedCode !== canonicalCode(factType, label) &&
                  <Button size="xs" variant="light" mt={4} disabled={submit.isPending} onClick={() => {
                    setTarget(coded);
                    setAlias(label);
                    setMode("alias");
                    invalidateConfirmation();
                  }}>{publish ? "Перейти к добавлению синонима" : "Предложить синоним"}</Button>}
              </Alert>}
              {factType === "measurement" && (
                <TextInput label="Единица измерения" placeholder="Например, балл" maxLength={32} value={unit}
                  error={unitError} disabled={submit.isPending} onChange={event => {
                    setUnit(event.currentTarget.value);
                    invalidateConfirmation();
                  }} />
              )}
            </>
          )}
          <Checkbox label={publish ? "Я проверил(а), что запись не содержит персональных данных" : "Я проверил(а), что предложение не содержит персональных данных"} checked={confirmed}
            disabled={submit.isPending} onChange={event => setConfirmed(event.currentTarget.checked)} />
          {submit.error && <Alert color="red" title={publish ? "Не удалось добавить запись" : "Не удалось отправить предложение"}>{submit.error.message}</Alert>}
          <Group justify="flex-end">
            <Button variant="default" disabled={submit.isPending} onClick={close}>Отмена</Button>
            {review && pending && !submit.isPending && canReviewProposal(pending, factType, role) ?
              <Button type="button" onClick={() => { review(pending); close(); }}>Рассмотреть заявку</Button> :
              <Button type="submit" disabled={!ready} loading={submit.isPending}>
                {action.submit}
              </Button>}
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
          {selected.code && !generatedCode(selected.code) && <Text size="sm" c="dimmed">{selected.code}</Text>}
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
              <Text span size="sm">{[item.label, !generatedCode(item.code) && item.code, item.unit].filter(Boolean).join(" · ")}</Text>
            </Button>
          ))}
          {matches.length > 5 && <Text c="dimmed" size="xs">Показаны первые 5 совпадений. Уточните поиск.</Text>}
        </Stack>
      ) : <Text size="sm" c="dimmed">Подходящих понятий нет.</Text>}
    </Stack>
  );
}
