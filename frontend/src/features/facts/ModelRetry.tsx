import { Alert, Button, Checkbox, Group, Modal, Stack, Text } from "@mantine/core";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { enc, http } from "../../api/client";
import { keys } from "../../api/queries";
import type { Activity } from "../../api/types";
import { plural } from "../../lib/format";
import { useIsMobile } from "../../lib/useIsMobile";
import type { FailedDocument, Overview } from "./facts";

type Plan = Overview["model_plan"];
type Choice = { documents: Plan; retry: boolean; route: Overview["model_route"]; review: boolean };
const retryable = new Set(["limit", "unavailable", "invalid_response", "refused"]);

function reasons(data: Overview | undefined, history: Activity[] = []) {
  const found = new Map<string, string>();
  const documents = new Map(data?.model_plan?.map(doc => [doc.id, doc]));
  const remember = (errors: FailedDocument[], latest = false) => {
    for (const error of errors) {
      if (!error?.id || found.has(error.id)) continue;
      const doc = documents.get(error.id);
      if (!doc || !doc.failed && !(latest && error.reason === "invalid_document")) continue;
      const current = (error.processed == null || doc.processed === error.processed) &&
        (error.total == null || doc.total === error.total);
      // Несовпавшую позицию не заменяем причиной из ещё более старого запуска.
      found.set(error.id, current ? error.reason : "changed");
    }
  };
  remember(data?.last_run?.report.failed_documents ?? [], true);
  // После автоматического повтора во временно недоступном шлюзе последний
  // отчёт может относиться только к части незавершённых документов.
  for (const run of history) {
    if (run.kind === "extraction" && Array.isArray(run.report?.failed_documents)) {
      remember(run.report.failed_documents);
    }
  }
  return found;
}

function classify(data: Overview | undefined, history?: Activity[]) {
  const plan = data?.model_plan ?? [];
  const errors = reasons(data, history);
  const allowed: Plan = [], resume: Plan = [], restart: Plan = [], blocked: Plan = [], unknown: Plan = [];
  for (const doc of plan) {
    const reason = errors.get(doc.id) ?? "";
    if (doc.failed) {
      if (retryable.has(reason) && doc.total > doc.processed) resume.push(doc);
      else if (reason === "catalog_changed") restart.push(doc);
      else {
        (["privacy", "blocked"].includes(reason) ? blocked : unknown).push(doc);
        continue;
      }
    }
    if (reason !== "invalid_document") allowed.push(doc);
  }
  return { allowed, resume, restart, blocked, unknown, errors };
}

export function useModelRetry(code: string, data?: Overview) {
  const [choice, setChoice] = useState<Choice>();
  const needsHistory = (current?: Overview) => {
    const known = reasons(current);
    return !!current?.model_available && !current.queued && !!current.model_plan?.some(item => item.failed && !known.has(item.id));
  };
  const history = useQuery({
    queryKey: keys.history(code),
    queryFn: () => http.get<Activity[]>("/api/patients/" + enc(code) + "/runs"),
    enabled: needsHistory(data),
  });
  const groups = classify(data, !needsHistory(data) || history.isError || history.isFetching ? undefined : history.data);
  const open = (documents: Plan, retry: boolean) => {
    if (data?.model_available && data.model_route && documents.length) {
      setChoice({ documents, retry, route: data.model_route, review: !!data.model_review });
    }
  };
  const confirm = async (documents: Plan, reload: () => Promise<Overview | undefined>) => {
    const fresh = await reload();
    if (!fresh?.model_available || !choice || fresh.queued || fresh.model_route !== choice.route
      || !!fresh.model_review !== choice.review) return false;
    const missing = needsHistory(fresh) ? await history.refetch() : null;
    const current = classify(fresh, missing?.isError ? undefined : missing?.data);
    const available = choice.retry ? current.resume : current.allowed;
    return documents.every(item => available.some(doc => doc.id === item.id && doc.failed === item.failed &&
      doc.processed === item.processed && doc.total === item.total && doc.parts === item.parts &&
      current.errors.get(doc.id) === groups.errors.get(item.id)));
  };
  return { ...groups, history, choice, open, confirm, close: () => setChoice(undefined) };
}

function name(doc: Plan[number]) {
  return doc.title + (doc.date ? " · " + doc.date : "");
}

export function RetryOptions({ plan }: { plan: ReturnType<typeof useModelRetry> }) {
  return <Stack gap="xs">
    {plan.blocked.length > 0 && <Alert color="orange" title="Передача этих документов заблокирована">
      {plan.blocked.map(doc => <Text size="sm" key={doc.id}>{name(doc)}</Text>)}
      <Text size="sm" mt={4}>Проверьте обезличивание, имена и контакты в соседних фразах, а также соответствие источников карте. Загрузите исправленные документы.</Text>
    </Alert>}
    {plan.unknown.length > 0 && <Text size="sm">
      {plan.history.isFetching ? "Уточняем причины ошибок…" : <>
        Причину сбоя нужно проверить. Исключены из отправки — {plan.unknown.map(name).join(", ")}.{" "}
        <Button size="compact-xs" variant="subtle" onClick={() => void plan.history.refetch()}>Обновить историю</Button>
      </>}
    </Text>}
    {plan.resume.length > 0 && <Group gap="xs">
      <Button size="xs" variant="light" onClick={() => plan.open(plan.resume, true)}>Продолжить разбор моделью</Button>
      <Text size="sm">С сохранённой позиции · {plural(plan.resume.length, "документ", "документа", "документов")}</Text>
    </Group>}
    {plan.restart.length > 0 && <Group gap="xs">
      <Button size="xs" variant="default" onClick={() => plan.open(plan.restart, false)}>Разобрать заново</Button>
      <Text size="sm">Изменился словарь. Нужен полный разбор · {plural(plan.restart.length, "документ", "документа", "документов")}</Text>
    </Group>}
  </Stack>;
}

export function ConfirmModel({ choice, close, submit }: {
  choice: Choice; close: () => void; submit: (documents: Plan) => Promise<boolean>;
}) {
  const mobile = useIsMobile();
  const [selected, setSelected] = useState(choice.documents);
  const [checking, setChecking] = useState(false);
  const [changed, setChanged] = useState(false);
  const count = selected.reduce((sum, doc) => sum + doc.total - (choice.retry ? doc.processed : 0), 0);
  const parts = selected.reduce((sum, doc) => sum + doc.parts, 0);
  const resume = choice.retry && selected.some(doc => doc.processed > 0);
  const disabled = changed || checking;
  return <Modal opened size="lg" fullScreen={mobile} title={choice.retry ? "Продолжить разбор моделью" : "Разобрать документы с начала"}
    onClose={() => !checking && close()} closeButtonProps={{ "aria-label": "Закрыть" }}>
    <Stack gap="sm" style={{ overflowWrap: "anywhere" }}>
      <Text size="sm">Выберите документы для отправки. {choice.retry
        ? "Разбор продолжится с сохранённых позиций."
        : "Модель получит весь текст, включая ранее обработанные части."}</Text>
      <Stack gap="xs" mah={270} style={{ overflowY: "auto" }}>
        {choice.documents.map(doc => <Checkbox key={doc.id} checked={selected.includes(doc)} disabled={disabled}
          label={name(doc)} description={choice.retry
            ? "Обработано " + doc.processed + " из " + doc.total + " символов"
            : "Частей текста — " + doc.parts}
          onChange={event => setSelected(event.currentTarget.checked ? [...selected, doc] : selected.filter(item => item !== doc))} />)}
      </Stack>
      <Text size="sm" fw={600} aria-live="polite">
        Выбрано документов — {selected.length}. {resume ? "Осталось символов" : "Символов"} — {count.toLocaleString("ru-RU")}.
        {resume ? " Для контекста повторяется часть предыдущего текста." : " Частей текста — " + parts + "."}
      </Text>
      <Alert color={choice.route === "synthetic" ? "orange" : "blue"}>
        {choice.route === "synthetic" ? "Текст получит OpenRouter. Запросы оплачиваются по тарифу модели." : "Текст получит локальная модель."}
        {choice.review && " Для сверки смысла возможен дополнительный запрос на каждую часть."}
        {" Поиск связей охватывает все доступные фрагменты выбранных документов. Система сопоставляет фрагменты с возможной связью. Число дополнительных запросов зависит от объёма текста. При повторном разборе система использует ответы на неизменившиеся запросы."}
      </Alert>
      {changed && <Alert color="orange">Не удалось подтвердить актуальный состав документов и маршрут. Закройте окно и проверьте выбор заново.</Alert>}
      <Group gap="xs">
        <Button variant="default" disabled={checking} onClick={close}>Отмена</Button>
        <Button loading={checking} disabled={disabled || !count} onClick={async () => {
          setChecking(true);
          if (!await submit(selected)) {
            setChecking(false);
            setChanged(true);
          }
        }}>Подтвердить отправку</Button>
      </Group>
    </Stack>
  </Modal>;
}
