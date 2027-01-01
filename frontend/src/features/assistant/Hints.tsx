import { Alert, Anchor, Badge, Button, Checkbox, Group, Loader, Mark, Stack, Text, Title } from "@mantine/core";
import { useState } from "react";
import { Link } from "react-router-dom";
import { enc } from "../../api/client";
import { useDocument } from "../../api/queries";
import { FragmentAssistant } from "../documents/FragmentAssistant";
import { actionLabel, allowsIntakePeriod, authors, dateLabel, eventIntents, isLiteralObservation, medicationIntents, statuses, types } from "../facts/facts";
import { ReviewGuidance } from "../facts/ReviewGuidance";
import { TermProposal } from "../terminology/Proposal";
import { factTitle, type AssistantProps } from "./common";
import { useHintQueue, type Hint } from "./useHintQueue";
import styles from "./Assistance.module.css";

const kinds = {
  term: "Термин для словаря",
  context: "Уточнить, о ком речь",
  proposal: "Возможный факт",
  revision: "Сравнить с записью в карте",
};
const catalogNotes = {
  renamed: "В словаре изменилось название. Показана действующая формулировка.",
  recognized: "Выражение теперь есть в словаре. Проверьте соответствие по цитате.",
  alias: "У понятия новое название. Проверьте предложенный синоним.",
  removed: "Прежнего кода больше нет в словаре. Можно проверить запись без кода.",
  conflict: "Для фразы изменилось соответствие в словаре. Уточните понятие в карточке факта.",
  unit: "Единица из цитаты отличается от словарной. Сверьте значение и единицу вручную.",
};
function describe(p: Hint["proposal"]) {
  const literal = isLiteralObservation(p);
  return [
    literal ? "Качественное наблюдение" : types[p.fact_type] ?? p.fact_type,
    p.code, !literal && p.negated && p.action !== "not_taking" && "отрицание", p.uncertain && "под вопросом",
    p.date && dateLabel(p.date, p.precision ?? "day"),
    p.fact_type === "event" && p.intent && eventIntents[p.intent],
    p.fact_type === "medication" && p.intent && !allowsIntakePeriod(p) && medicationIntents[p.intent],
    actionLabel(p), p.dose, p.strength && `Дозировка препарата — ${p.strength}`,
    p.frequency, p.duration_text, !literal && p.missing && "нет значения",
    p.amount != null && [p.comparator, p.amount, p.unit].filter(v => v != null).join(" "),
    p.reason,
  ].filter(Boolean).join(" · ");
}

function Recheck({ hint, code, overview, close }: {
  hint: Hint; close: () => void;
} & Pick<AssistantProps, "code" | "overview">) {
  const { data: doc, error } = useDocument(hint.doc_id, code);
  if (!doc && !error) return <Loader size="sm" />;
  const part = doc?.fragments.find(f => f.id === hint.fragment_id && f.start <= hint.start && hint.end <= f.end);
  const chars = Array.from(doc?.text ?? "");
  if (!doc || !part || error || !doc.is_current || chars.slice(hint.start, hint.end).join("") !== hint.quote) {
    return <Alert color="orange" withCloseButton onClose={close}>
      Откройте источник и выберите фразу в пределах одного актуального фрагмента.
    </Alert>;
  }
  return <FragmentAssistant doc={doc} code={code} overview={overview} close={close} focus={{
    fragment: part, text: chars.slice(part.start, part.end).join(""),
    selected: { start: hint.start, end: hint.end, quote: hint.quote },
  }} />;
}

export function Hints({ code, overview, busy, show, inactive }: AssistantProps & { inactive: boolean }) {
  const { query, hints, index, current, locked, navigate, select, submit: decide, afterProposal, saving } =
    useHintQueue({ code, busy, show, inactive });
  const [confirmed, setConfirmed] = useState<string>();
  const submit = (decision: Parameters<typeof decide>[0]) => {
    setConfirmed(undefined);
    decide(decision);
  };
  const [recheck, setRecheck] = useState<Hint>();
  const base = "/patients/" + enc(code);
  const p = current?.proposal;
  const advice = p?.review_advice ?? current?.review_advice;
  const linked = current ? overview.facts.filter(f => current.related_ids.includes(f.id)) : [];
  const unsure = current?.kind === "context";
  const termOnly = current?.kind === "term";
  const verifySource = current?.action === "patient" || (!!current?.not_repeated && !!current.action);
  return (
    <Stack gap="sm" className={styles.hint}>
      <Group justify="space-between" gap="xs">
        <Title order={4}>Подсказки из документов</Title>
        {current && <Group gap={5}>
          {hints.length > 1 && <Button variant="default" size="compact-sm" disabled={locked}
            onClick={() => { setConfirmed(undefined); navigate(-1); }}>Назад</Button>}
          <Text size="sm" c="dimmed" aria-live="polite">{index + 1} из {hints.length}</Text>
          {hints.length > 1 && <Button variant="default" size="compact-sm" disabled={locked}
            onClick={() => { setConfirmed(undefined); navigate(1); }}>Далее</Button>}
        </Group>}
      </Group>
      {query.error && <Alert color="red">{query.error.message}{" "}
        <Anchor component="button" size="sm" onClick={() => query.refetch()}>Обновить</Anchor>
      </Alert>}
      {busy || query.isLoading ? <Loader size="sm" /> : query.error ? null : <>
        {index < 0 ? !saving && <Text size="sm" c="dimmed">
          Подсказка по ссылке уже рассмотрена или источник изменился.{" "}
          {!!hints.length && <Anchor component="button" size="sm" onClick={() => select()}>
            Осталось подсказок · {hints.length}
          </Anchor>}
        </Text> : !current ? <Text size="sm" c="dimmed">
          Новых подсказок нет. Чтобы проверить пропущенную фразу, выделите её в{" "}
          <Anchor inherit component={Link} to={base + "/documents"}>документе</Anchor> и нажмите «Разобрать фрагмент».
        </Text> : <>
          <Stack gap={5}>
            <Badge color={unsure ? "orange" : "teal"} variant="light" tt="none">{kinds[current.kind]}</Badge>
            {current.not_repeated && <Alert color="orange" title="Подсказка из предыдущего разбора">
              При новой обработке эта формулировка не повторилась. Сверьте её с источником или снимите подсказку.
            </Alert>}
            <Text fw={650} size="lg">{p.label}</Text>
            <Text size="sm">{describe(p)}</Text>
            {!termOnly && <Text size="sm" c="dimmed">Кто сообщил — {authors[p.author ?? "unknown"]?.toLowerCase() ?? "не указано"}</Text>}
            {!termOnly && <Text size="sm">О ком речь — {p.subject === "other" ? "о другом человеке" :
              unsure ? "нужно уточнить" : "о пациенте"}</Text>}
            {termOnly && <Text size="sm">
              Название найдено в источнике. Остальные сведения требуют уточнения.
              Изменения словаря не меняют сведения в карте.
            </Text>}
            {!advice && !current.not_repeated && !isLiteralObservation(p) && p.term_candidate && !p.code &&
              <TermProposal key={current.id} factType={p.fact_type} label={p.term_candidate}
                unit={p.unit} aliasCandidate={p.alias_candidate} onSubmitted={afterProposal} />}
          </Stack>
          {!termOnly && !current.not_repeated && <ReviewGuidance fact={{ ...p, review_advice: advice }} hint />}
          <Stack gap={6}>
            <Anchor size="sm" component={Link}
              to={base + "/documents/" + enc(current.doc_id) + "?start=" + current.start + "&end=" + current.end}>
              {current.title}
            </Anchor>
            <Text size="sm" className={styles.quote}>
              {current.before}<Mark>{current.quote}</Mark>{current.after}
            </Text>
          </Stack>
          {current.catalog_state && <Alert color="blue">
            {catalogNotes[current.catalog_state]}{current.original_label !== p.label && <> Раньше — «{current.original_label}».</>}
          </Alert>}
          {!!linked.length && <Stack gap={5}>
            <Text size="sm">В карте уже есть запись по этой цитате. Изменения вносите в её карточке.</Text>
            {linked.map(f => <Anchor key={f.id} component="button" size="sm" ta="left" disabled={locked}
              onClick={() => show(f.id, linked.map(x => x.id))}>
              {factTitle(f)} · {statuses[f.status]}
            </Anchor>)}
          </Stack>}
          {verifySource ? <Checkbox checked={confirmed === current.revision}
            disabled={locked} label={current.not_repeated
              ? "Проверил источник. Фраза относится к пациенту и её стоит добавить на проверку"
              : advice
              ? "Проверил источник. Вопреки рекомендации вижу самостоятельный факт о пациенте"
              : p.subject === "other"
              ? "Проверил источник. Вопреки подсказке речь идёт о пациенте"
              : "Сверил цитату. Речь идёт о пациенте"}
            onChange={event => setConfirmed(event.currentTarget.checked ? current.revision : undefined)} /> :
            current.action ? <Text size="sm" c="dimmed">
              {advice ? "Если не согласны с рекомендацией, добавьте запись на проверку. Она останется неподтверждённой."
                : "Добавьте предложение в очередь, чтобы проверить или исправить его. Подтверждение факта выполняется отдельно."}
            </Text> : unsure && !linked.length && <Text size="sm" c="dimmed">
              Если речь о другом человеке, отметьте это. Сведения не попадут в карту пациента.
            </Text>}
          <Group gap="xs">
            {advice && <Button disabled={locked} onClick={() => submit("dismiss")}>Снять подсказку</Button>}
            {current.action && <Button variant={advice ? "default" : "filled"}
              disabled={locked || (verifySource && confirmed !== current.revision)}
              onClick={() => submit(current.action!)}>
              {advice ? "Всё же добавить на проверку" : current.action === "manual" ? "На ручную проверку" : "Добавить на проверку"}
            </Button>}
            {unsure && <Button variant="default" disabled={locked || confirmed === current.revision}
              onClick={() => submit("other")}>О другом человеке</Button>}
            {!advice && !unsure && <Button variant="default" disabled={locked} onClick={() => submit("dismiss")}>
              {linked.length ? "Завершить сверку" : "Снять подсказку"}
            </Button>}
          </Group>
          <Group gap="xs">
            {overview.model_available && <Anchor component="button" size="sm" disabled={locked}
              onClick={() => setRecheck(current)}>Разобрать фразу заново</Anchor>}
            {!advice && unsure && <Anchor component="button" size="sm" c="dimmed" disabled={locked}
              onClick={() => submit("dismiss")}>Снять подсказку</Anchor>}
          </Group>
        </>}
      </>}
      {recheck && recheck.id === current?.id && recheck.revision === current.revision && <Recheck key={recheck.id} code={code} overview={overview} hint={recheck} close={() => setRecheck(undefined)} />}
    </Stack>
  );
}
