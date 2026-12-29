import { Alert, Anchor, Button, Checkbox, Group, Paper, Select, Stack, Text, TextInput, Title } from "@mantine/core";
import { IconSearch } from "@tabler/icons-react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { enc, http } from "../../api/client";
import { keys } from "../../api/queries";
import { nameKey } from "../../lib/format";
import { actions, authors, summary, types, type Fact, type Overview } from "../facts/facts";
import { factTitle, type AssistantProps } from "./common";
import styles from "./Assistance.module.css";

const tasks = {
  changes: "Проследить изменения",
  clarify: "Что уточнить",
  discrepancies: "Найти расхождения",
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
type Props = AssistantProps & { route: Route; eligible: Fact[]; close: () => void };

export function FactReview({ code, eligible, route, busy, show, close }: Props) {
  const client = useQueryClient();
  const url = "/api/patients/" + enc(code) + "/assistant/review";
  const [picked, setPicked] = useState<Fact[]>([]);
  const [task, setTask] = useState<Task>(eligible.length > 1 ? "changes" : "clarify");
  const [approved, setApproved] = useState(false);
  const [raw, setRaw] = useState(false);
  const title = useRef<HTMLHeadingElement>(null);
  const submitted = useRef(false);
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
  const submit = () => {
    if (submitted.current || !preview.data?.plan.token || locked || invalid || (route === "synthetic" && !approved)) return;
    submitted.current = true;
    send.mutate(preview.data);
  };
  const edit = () => {
    submitted.current = false;
    preview.reset();
    send.reset();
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
          <Anchor component="button" size="sm" onClick={close} disabled={send.isPending}>К подсказкам</Anchor>
        </Group>
        {invalid && <Alert color="orange">
          Доступность модели или выбранные записи изменились. Проверьте состав запроса заново.
        </Alert>}
        {!plan ? <>
          <Text size="sm">
            Выберите {task === "clarify" ? "от 1" : "от 2"} до 12 принятых или исправленных фактов с кодом и источником.
            Предпросмотр не вызывает модель.
          </Text>
          <Select label="Задача" value={task} disabled={locked} allowDeselect={false}
            data={Object.entries(tasks).map(([value, label]) => ({ value, label }))}
            onChange={value => { if (value) setTask(value as Task); preview.reset(); }} />
          <Picker eligible={eligible} picked={picked} disabled={locked}
            change={next => { setPicked(next); preview.reset(); }} />
          {preview.error && <Alert color="red">{preview.error.message}</Alert>}
          <Group>
            <Button loading={preview.isPending} disabled={locked || invalid || picked.length < (task === "clarify" ? 1 : 2)}
              onClick={() => preview.mutate()}>Проверить данные</Button>
          </Group>
        </> : <>
          <Text size="sm" fw={600}>{tasks[task]} · {plan.route === "local" ? "Локальная модель" : plan.route ? "Внешняя модель" : "Без модели"}</Text>
          {!stale && !!plan.observations.length && <div className={styles.comparison}>
            <Stack gap="xs" miw={0}>
              <Text size="sm" fw={600}>Основания</Text>
              {picked.map((row, i) => <Anchor key={row.id} component="button" size="sm" ta="left"
                className={styles.basis} disabled={locked} onClick={() => show(row.id, picked.map(f => f.id))}>
                F{i + 1} · {factTitle(row)}
                <Text component="span" display="block" size="xs" c="dimmed">
                  {[row.action && actions[row.action], authors[row.author], row.sources[0].title].filter(Boolean).join(" · ")}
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
          {finished ? <>
            {send.error || send.data?.error ? <Alert color="orange" title="Сопоставление не завершено">
              {send.data?.error || "Сервер не подтвердил результат."} Автоматического повтора нет.
              {plan.route === "synthetic" && " Запрос мог быть оплачен."}
            </Alert> : send.data && !stale && <>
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
            <Text size="sm" c="dimmed">{plan.option_count === 1
              ? "Найден один вопрос для сверки. Дополнительный запрос к модели не требуется."
              : "Для этой карты вызов модели отключён."}</Text>
            <Group><Button variant="default" onClick={edit}>Изменить выбор</Button></Group>
          </> : <>
            <Title order={5}>Что получит модель</Title>
            <Text size="sm">
              F1, F2 и далее — номера в порядке выбора. День 0 — первая точная дата среди выбранных фактов.
              Ниже все передаваемые значения. Цитаты и названия документов остаются в карте.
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
              <Button variant="default" onClick={edit} disabled={locked}>Изменить выбор</Button>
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
  const remove = (fact: Fact) => change(picked.filter(f => f !== fact));
  return <>
    <TextInput label="Найти по названию, коду, дате или цитате" leftSection={<IconSearch size={16} />}
      value={search} onChange={e => { setSearch(e.currentTarget.value); setLimit(20); }} />
    <Stack gap="sm" mah={320} style={{ overflowY: "auto" }} p={4} key={q}>
      {!matches.length && <Text size="sm" c="dimmed">По вашему запросу фактов нет.</Text>}
      {matches.slice(0, limit).map(f => {
        const selected = picked.find(item => item.id === f.id);
        const detail = summary({ ...f, dose: null, amount: null });
        const description = f.code && !detail.startsWith(f.code) ? [f.code, detail].filter(Boolean).join(" · ") : detail;
        return <Checkbox key={f.id} checked={!!selected} disabled={disabled || (!selected && picked.length >= 12)}
          label={<>
            <Text component="span" fw={600} size="sm">{factTitle(f)}</Text>
            <Text component="span" display="block" size="sm">{description}</Text>
            <Text component="span" display="block" size="sm" c="dimmed">
              {f.sources[0].title} · «{f.sources[0].quote}»
            </Text>
          </>}
          onChange={() => selected ? remove(selected) : change([...picked, f])} />;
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
  amount: "Значение", unit: "Единица", derived: "Расчётное", unit_inferred: "Единица определена косвенно",
  reference_status: "Относительно интервала", comparator: "Знак сравнения",
};
const meanings: Record<string, Record<string, string>> = {
  type: types, author: authors, action: actions,
  intent: { prescription: "Назначение", actual: "Фактический приём", mention: "Упоминание" },
  reference_status: { above: "Выше", below: "Ниже", within: "В пределах" },
};
function RecordFields({ row, raw }: { row: Preview["records"][number]; raw: boolean }) {
  return <section className={styles.record}>
    <Text fw={600} size="sm">{row.id}</Text>
    <dl>
      {Object.entries(row.fields).map(([key, value]) => {
        const meaning = typeof value === "boolean" ? (value ? "Да" : "Нет") : meanings[key]?.[String(value)];
        return <div key={key}>
          <dt>{raw ? key : labels[key] ?? key}</dt>
          <dd>{!raw && meaning ? meaning : value === "" ? '""' : String(value)}</dd>
        </div>;
      })}
    </dl>
  </section>;
}
