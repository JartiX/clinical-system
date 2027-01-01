import { Alert, Anchor, Button, Checkbox, Group, Paper, Stack, Text, TextInput, Title } from "@mantine/core";
import { IconSearch } from "@tabler/icons-react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { enc, http } from "../../api/client";
import { keys } from "../../api/queries";
import { nameKey } from "../../lib/format";
import { actions, authors, intakePeriods, summary, types, type Fact, type Overview } from "../facts/facts";
import { factTitle, type AssistantProps } from "./common";
import styles from "./Assistance.module.css";

const tasks = {
  changes: {
    title: "Проследить изменения",
    help: "Сравните разные дни. Например, на первом визите симптом отрицали, на следующем отметили.",
    requirement: "Выберите от 2 до 12 связанных записей с разными точными датами.",
  },
  discrepancies: {
    title: "Найти расхождения",
    help: "Сверьте сведения об одном понятии. Например, назначено 50 мг, а пациент сообщает о приёме 25 мг.",
    requirement: "Выберите от 2 до 12 записей об одном препарате, симптоме или показателе.",
  },
  clarify: {
    title: "Что уточнить",
    help: "Проверьте, где не хватает точной даты, есть оговорка или единица измерения взята из справочника.",
    requirement: "Выберите от 1 до 12 записей. Достаточно одного факта с неполными сведениями.",
  },
};
type Task = keyof typeof tasks;
type Route = Overview["model_route"];
type Preview = {
  route: Route;
  token: string | null;
  option_count: number;
  observations: { title: string; question: string; records: string[] }[];
  records: { id: string; fields: Record<string, string | number | boolean | null> }[];
};
type Result = {
  findings: { title: string; question: string; fact_ids: string[] }[];
  discarded: number;
  error?: string;
};
export type ReviewSelection = { ids: string[]; task?: Task };
type Props = AssistantProps & { route: Route; eligible: Fact[]; initial: ReviewSelection; close: () => void };

export function FactReview({ code, eligible, route, initial, busy, show, close }: Props) {
  const client = useQueryClient();
  const url = "/api/patients/" + enc(code) + "/assistant/review";
  const [picked, setPicked] = useState<Fact[]>(() => eligible.filter(f => initial.ids.includes(f.id)));
  const [task, setTask] = useState<Task>(initial.task ?? (eligible.length > 1 ? "changes" : "clarify"));
  const [approved, setApproved] = useState(false);
  const [raw, setRaw] = useState(false);
  const title = useRef<HTMLHeadingElement>(null);
  const submitted = useRef(false);
  const [direct, setDirect] = useState(initial.ids.length > 0);
  const started = useRef(false);
  const stale = picked.some(f => !eligible.some(item => item.id === f.id && item.version === f.version));
  const preview = useMutation({
    retry: false,
    gcTime: 0,
    mutationFn: async () => {
      const body = { task, fact_ids: picked.map(f => f.id) };
      const plan = await http.post<Preview>(url, body);
      if (!!plan.token !== !!plan.route || (plan.route && plan.route !== route) || plan.records.length !== picked.length ||
          plan.records.some((row, i) => row.id !== "F" + (i + 1) || !Object.keys(row.fields).length)) {
        throw new Error("Состав данных или способ обработки изменился. Проверьте выбор заново.");
      }
      return { plan, body };
    },
  });
  const send = useMutation({
    retry: false,
    gcTime: 0,
    mutationFn: ({ plan, body }: NonNullable<typeof preview.data>) =>
      http.post<Result>(url, { ...body, token: plan.token, confirmed: true }),
    onSettled: () => void client.invalidateQueries({ queryKey: keys.history(code) }),
  });
  const plan = preview.data?.plan;
  const locked = busy || preview.isPending || send.isPending;
  const invalid = stale || (!!plan?.route && plan.route !== route);
  const finished = send.isSuccess || send.isError;
  useEffect(() => {
    if (!direct || started.current || busy || invalid || !picked.length) return;
    started.current = true;
    // Собираем только локальную сверку. Внешний запрос требует отдельного действия.
    preview.mutate();
  }, [direct, busy, invalid, picked.length, preview.mutate]);
  const submit = () => {
    if (submitted.current || !preview.data?.plan.token || locked || invalid || (route === "synthetic" && !approved)) return;
    submitted.current = true;
    send.mutate(preview.data);
  };
  const edit = () => {
    setDirect(false);
    submitted.current = false;
    preview.reset();
    send.reset();
    setRaw(false);
    setApproved(false);
    setPicked(picked.filter(f => eligible.some(row => row.id === f.id && row.version === f.version)));
  };
  useEffect(() => {
    title.current?.focus();
  }, [plan, finished]);

  return (
    <Paper withBorder p={{ base: "sm", sm: "lg" }}>
      <Stack gap="sm">
        <Group justify="space-between" gap="xs">
          <Title ref={title} tabIndex={-1} order={4}>
            {finished ? "Результат сопоставления" : plan ? "Сверка записей" : "Сопоставить факты"}
          </Title>
          <Anchor component="button" size="sm" onClick={close} disabled={send.isPending}>К связанным записям</Anchor>
        </Group>
        {invalid && <Alert color="orange">
          Доступность модели или выбранные записи изменились. Проверьте состав запроса заново.
        </Alert>}
        {!plan && direct ? <>
          {preview.error ? <Alert color="orange">{preview.error.message}</Alert>
            : !invalid && <Text size="sm" role="status">Сверяем выбранные записи в приложении…</Text>}
          {(preview.error || invalid) && <Group><Button variant="default" onClick={edit}>Изменить выбор</Button></Group>}
        </> : !plan ? <>
          <div className={styles.tasks} role="group" aria-label="Задача сопоставления">
            {(Object.keys(tasks) as Task[]).map(key => (
              <button key={key} type="button" aria-pressed={key === task} disabled={locked}
                onClick={() => { setTask(key); preview.reset(); }}>
                <span>{tasks[key].title}</span>
                <span>{tasks[key].help}</span>
              </button>
            ))}
          </div>
          <Stack gap={3}>
            <Text size="sm" fw={550} aria-live="polite">{tasks[task].requirement}</Text>
            <Text size="sm" c="dimmed">
              Здесь доступны принятые и исправленные факты с кодом и источником. Первая сверка проходит без вызова модели.
            </Text>
          </Stack>
          <Picker eligible={eligible} picked={picked} disabled={locked}
            change={next => { setPicked(next); preview.reset(); }} />
          {preview.error && <Alert color="red">{preview.error.message}</Alert>}
          {stale && <Group><Button variant="default" onClick={edit}>Убрать устаревшие</Button></Group>}
          <Group>
            <Button loading={preview.isPending} disabled={locked || invalid || picked.length < (task === "clarify" ? 1 : 2)}
              onClick={() => preview.mutate()}>Проверить данные</Button>
          </Group>
        </> : <>
          <Group justify="space-between" gap="xs">
            <Text size="sm" fw={600}>{tasks[task].title} · {finished
              ? plan.route === "local" ? "Локальная модель" : "Внешняя модель"
              : "Сверка в приложении"}</Text>
            {!finished && plan.route && <Button variant="default" size="xs" onClick={edit} disabled={locked}>Изменить выбор</Button>}
          </Group>
          {!invalid && !!plan.observations.length && <div className={styles.comparison}>
            <Stack gap="xs" miw={0}>
              <Text size="sm" fw={600}>Основания</Text>
              {picked.map((row, i) => <Anchor key={row.id} component="button" size="sm" ta="left"
                className={styles.basis} disabled={locked} onClick={() => show(row.id, picked.map(f => f.id))}>
                F{i + 1} · {factTitle(row)}
                <Text component="span" display="block" size="xs" c="dimmed">
                  {[authors[row.author], row.sources[0].title].filter(Boolean).join(" · ")}
                </Text>
              </Anchor>)}
            </Stack>
            <Stack gap="xs" miw={0}>
              <Text size="sm" fw={600}>Что видно по записям</Text>
              {plan.observations.map(item => <details key={item.title}
                open={plan.observations.length === 1} className={styles.observation}>
                <summary>{item.title}<Text component="span" size="xs" c="dimmed" ml="xs">
                  {item.records.join(", ")}
                </Text></summary>
                <Text size="sm" mt={4}>{item.question}</Text>
              </details>)}
              {!finished && plan.route && plan.option_count > 1 && <Text size="xs" c="dimmed">
                Сверка выполнена в приложении. Модель может помочь выбрать, что уточнить в первую очередь.
              </Text>}
            </Stack>
          </div>}
          {invalid ? <>
            {finished && <Button variant="default" disabled={locked} onClick={edit}>К выбору фактов</Button>}
          </> : finished ? <>
            {send.error || send.data?.error ? <Alert color="orange" title="Сопоставление не завершено">
              {send.data?.error || "Сервер не подтвердил результат."} Автоматического повтора нет.
              {plan.route === "synthetic" && " Запрос мог быть оплачен."}
            </Alert> : send.data && <>
              <Text size="sm" fw={600} role="status">{send.data.findings.length
                ? "С чего начать сверку по предложению модели"
                : "Модель не выделила приоритетных вопросов. Проверьте записи по ссылкам выше."}</Text>
              {send.data.findings.map((item, index) => (
                <Stack key={index} gap={4} className={styles.quote}>
                  <Text fw={600}>{index + 1}. {item.title}</Text>
                  <Text size="sm">{item.question}</Text>
                  {item.fact_ids.map(id => {
                    const position = picked.findIndex(f => f.id === id);
                    return position >= 0 && <Anchor key={id} component="button" size="sm" ta="left"
                      disabled={busy} onClick={() => show(id, item.fact_ids)}>
                      F{position + 1} · {factTitle(picked[position])} · {picked[position].sources[0].title}
                    </Anchor>;
                  })}
                </Stack>
              ))}
            </>}
            {!!send.data?.discarded && <Text size="sm" c="dimmed">Отброшено при проверке — {send.data.discarded}</Text>}
            <Group><Button variant="default" onClick={edit}>К выбору фактов</Button></Group>
          </> : !plan.route || plan.option_count < 2 ? <>
            <Text size="sm" c="dimmed">{!plan.option_count
              ? "В выбранных полях нет оснований для вопросов по этой задаче. Можно сверить цитаты или изменить выбор. Запрос к модели не отправлен."
              : plan.option_count === 1
              ? "Найден один вопрос для сверки. Дополнительный запрос к модели не требуется."
              : "Для этой карты вызов модели отключён."}</Text>
            <Group><Button variant="default" onClick={edit}>Изменить выбор</Button></Group>
          </> : <>
            <Title order={5}>Что получит модель</Title>
            <Text size="sm">
              {plan.route === "synthetic" ? "Внешняя модель" : "Локальная модель"} пока не вызывалась.
              День 0 — первая точная дата среди выбранных фактов. Цитаты и названия документов остаются в карте.
            </Text>
            <Checkbox size="sm" label="Показать исходные значения полей" checked={raw}
              onChange={event => setRaw(event.currentTarget.checked)} />
            <div className={styles.records}>
              {plan.records.map(row => <RecordFields key={row.id} row={row} raw={raw} />)}
            </div>
            {plan.route === "synthetic" && <Checkbox checked={approved} disabled={locked || invalid}
              onChange={e => setApproved(e.currentTarget.checked)}
              label="Я проверил(а), что все данные синтетические, и разрешаю платный внешний запрос" />}
            <Group gap="xs">
              <Button loading={send.isPending} disabled={locked || invalid || (plan.route === "synthetic" && !approved)}
                onClick={submit}>Выбрать приоритетные вопросы</Button>
            </Group>
          </>}
        </>}
      </Stack>
    </Paper>
  );
}

function Picker({ eligible, picked, disabled, change }: {
  eligible: Fact[]; picked: Fact[]; disabled: boolean; change: (facts: Fact[]) => void;
}) {
  const [search, setSearch] = useState("");
  const [limit, setLimit] = useState(20);
  const q = nameKey(search);
  const matches = eligible.filter(f => !q || nameKey([
    factTitle(f), f.code, f.date, summary(f), ...f.sources.flatMap(s => [s.title, s.quote]),
  ].join(" ")).includes(q));
  const remove = (fact: Fact) => change(picked.filter(f => f.id !== fact.id));
  return <>
    <TextInput label="Найти по названию, коду, дате или цитате" leftSection={<IconSearch size={16} />}
      value={search} onChange={e => { setSearch(e.currentTarget.value); setLimit(20); }} />
    <Stack gap="xs" p={4} key={q}>
      {!matches.length && <Text size="sm" c="dimmed">По вашему запросу фактов нет.</Text>}
      {matches.slice(0, limit).map(f => {
        const selected = picked.find(item => item.id === f.id);
        const detail = summary({ ...f, dose: null, amount: null });
        const description = f.code && !detail.startsWith(f.code) ? [f.code, detail].filter(Boolean).join(" · ") : detail;
        return <label key={f.id} className={styles.choice}>
          <input type="checkbox" checked={!!selected} disabled={disabled || (!selected && picked.length >= 12)}
            onChange={() => selected ? remove(selected) : change([...picked, f])} />
          <span>
            <Text component="span" fw={600} size="sm">{factTitle(f, false)}</Text>
            <Text component="span" display="block" size="sm">{description}</Text>
            <Text component="span" display="block" size="sm" c="dimmed">
              {f.sources[0].title} · «{f.sources[0].quote}»
            </Text>
          </span>
        </label>;
      })}
      {matches.length > limit && <Anchor component="button" size="sm" onClick={() => setLimit(limit + 20)}>
        Показать ещё · осталось {matches.length - limit}
      </Anchor>}
    </Stack>
    <Group justify="space-between" gap={4}>
      <Text size="sm" fw={600}>Выбрано {picked.length} из 12</Text>
      {!!picked.length && <Anchor component="button" size="sm" disabled={disabled} onClick={() => change([])}>Снять выбор</Anchor>}
    </Group>
    {!!picked.length && <Stack gap={4}>
      {picked.map((f, index) => <Group key={f.id} gap="xs" wrap="nowrap" justify="space-between">
        <Text size="sm" miw={0}>F{index + 1} · {factTitle(f)}</Text>
        <Anchor component="button" size="sm" style={{ flexShrink: 0 }} disabled={disabled} onClick={() => remove(f)}>Убрать</Anchor>
      </Group>)}
    </Stack>}
  </>;
}

const labels: Record<string, string> = {
  type: "Тип", code: "Код", term: "Термин", day: "День", negated: "Отрицание", uncertain: "Под вопросом",
  missing: "Значение отсутствует", author: "Автор", intent: "Характер записи", action: "Действие", dose: "Доза",
  intake_period: "Период приёма", has_dose: "Доза указана", times_per_day: "Приёмов в сутки",
  amount: "Значение", unit: "Единица", derived: "Расчётное", unit_inferred: "Единица определена косвенно",
  reference_status: "Относительно интервала", comparator: "Знак сравнения",
};
const meanings: Record<string, Record<string, string>> = {
  type: types, author: authors, action: actions, intake_period: intakePeriods,
  intent: { prescription: "Назначение", actual: "Фактический приём", mention: "Упоминание" },
  reference_status: { above: "Выше", below: "Ниже", within: "В пределах" },
};
function RecordFields({ row, raw }: { row: Preview["records"][number]; raw: boolean }) {
  const { action, intent, intake_period } = row.fields;
  const unspecified = !raw && intent === "actual" && (action === "taking" || action === "not_taking") && !intake_period;
  const fields = unspecified ? { ...row.fields, intake_period: "unknown" } : row.fields;
  return <section className={styles.record}>
    <Text fw={600} size="sm">{row.id}</Text>
    <dl>
      {Object.entries(fields).map(([key, value]) => {
        const meaning = typeof value === "boolean" ? (value ? "Да" : "Нет") : meanings[key]?.[String(value)];
        return <div key={key}>
          <dt>{raw ? key : labels[key] ?? key}</dt>
          <dd>{!raw && meaning ? meaning : value === "" ? '""' : String(value)}</dd>
        </div>;
      })}
    </dl>
  </section>;
}
