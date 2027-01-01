import { Anchor, Group, Paper, Stack, Text, Title } from "@mantine/core";
import { useRef, useState } from "react";
import { Link } from "react-router-dom";
import { enc } from "../../api/client";
import { useMeasurements, usePatients } from "../../api/queries";
import { ContextLinks } from "../facts/ContextLinks";
import { methods, needsComparison, statuses } from "../facts/facts";
import { factTitle, type AssistantProps } from "./common";
import { Hints } from "./Hints";
import { FactReview, type ReviewSelection } from "./FactReview";
import { QuestionnaireHistory } from "./QuestionnaireHistory";
import { RelatedFacts } from "./RelatedFacts";
import styles from "./Assistance.module.css";

export function Assistance(props: AssistantProps) {
  const { code, overview } = props;
  const [review, setReview] = useState<ReviewSelection>();
  const origin = useRef<{ button: HTMLElement | null; top: number } | null>(null);
  const start = (value: ReviewSelection) => {
    origin.current = {
      button: document.activeElement instanceof HTMLElement ? document.activeElement : null,
      top: window.scrollY,
    };
    setReview(value);
  };
  const close = () => {
    setReview(undefined);
    requestAnimationFrame(() => {
      if (!origin.current) return;
      const { top, button } = origin.current;
      window.scrollTo({ top, behavior: "instant" });
      if (button?.isConnected) button.focus({ preventScroll: true });
      origin.current = null;
    });
  };
  const { data: measurements, isError: measurementsError } = useMeasurements(code);
  const onlyScales = !overview.facts.length && !!measurements?.length;
  const { data: patients } = usePatients();
  const synthetic = patients?.find(p => p.code === code)?.data_class === "synthetic";
  const available = overview.model_available ? overview.model_route : null;
  const route = available === "local" || (available === "synthetic" && synthetic) ? available : null;
  const eligible = overview.facts.filter(f => (f.status === "confirmed" || f.status === "corrected")
    && !!f.code?.trim() && !f.review_reason && !f.model_limit_reason && f.sources.length > 0
    && (!f.subject || f.subject === "patient"));

  return (
    <>
      {review && <FactReview {...props} route={route} eligible={eligible} initial={review} close={close} />}
      <div className={styles.layout} hidden={!!review}>
        <Stack gap="md" miw={0}>
          {!!overview.documents && (
            <Group gap="xs">
              <ContextLinks code={code} plan={overview.model_plan} modelAvailable={overview.model_available} busy={props.busy} />
            </Group>
          )}
          {!!overview.documents && <Paper withBorder p="md"><Hints {...props} inactive={!!review} /></Paper>}
          {onlyScales ? <QuestionnaireHistory code={code} data={measurements} primary /> :
            <RelatedFacts {...props} eligible={eligible} start={start} />}
        </Stack>
        <Stack gap="sm" miw={0}>
          {measurementsError && <Text size="sm" c="orange">Не удалось обновить результаты опросников.</Text>}
          {!onlyScales && <QuestionnaireHistory code={code} data={measurements} />}
          <Guidance {...props} />
        </Stack>
      </div>
    </>
  );
}

function Guidance({ code, overview, show, busy }: AssistantProps) {
  const base = "/patients/" + enc(code);
  const { facts, documents, pending, failed, comparisons, conflicts } = overview;
  const unchecked = facts.filter(f => f.status === "unconfirmed");
  const next = unchecked.find(f => f.review_reason) ?? unchecked[0];
  const repeats = comparisons?.filter(needsComparison).length ?? 0;
  return (
    <Stack gap="sm" miw={0} px={{ base: 2, md: "xs" }} py="xs">
      <Title order={4}>Что проверить</Title>
      {!!(pending || failed || !documents) && (
        <Text size="sm">
          {!documents ? "В карте пока нет текстовых документов. Загрузите выписку или беседу. Проверьте раздел "
            : "Ожидают обработки — " + pending + ", с ошибкой — " + failed + ". Проверьте извлечение в разделе "}
          <Anchor inherit component={Link} to={base + (documents ? "/facts" : "/files")}>
            {documents ? "«Факты»" : "«Файлы»"}
          </Anchor>.
        </Text>
      )}
      {next && <Stack gap={4}>
        <Text size="sm" fw={600}>На проверке · {unchecked.length}</Text>
        <Anchor size="sm" component="button" ta="left" disabled={busy}
          onClick={() => show(next.id, [next.id, ...unchecked.filter(f => f !== next).map(f => f.id)])}>
          {factTitle(next)}
        </Anchor>
        <Text size="sm" c="dimmed">
          {methods[next.source_method]}{next.sources[0] && " · " + next.sources[0].title}.{" "}
          {next.review_reason === "subject" ? "Уточните по цитате, о ком идёт речь."
            : next.review_reason ? "Сверьте смысл с соседними фразами."
            : "Сверьте с цитатой и сохраните решение."}
        </Text>
      </Stack>}
      {!!conflicts.length && <Text size="sm">
        <Anchor inherit component={Link} to={base + "/facts?view=conflicts"}>Расхождения · {conflicts.length}</Anchor>
        {" "}— сравните записи в первоисточниках.
      </Text>}
      {!!repeats && <Text size="sm">
        <Anchor inherit component={Link} to={base + "/facts?view=comparisons"}>Повторы · {repeats}</Anchor>
        {" "}— уточните, описано одно событие или разные.
      </Text>}
      <details className={styles.observation}>
        <summary>Как проверить основания и добавить термин</summary>
        <Stack gap="xs" mt="xs">
          <Text size="sm">
            В разделе <Anchor inherit component={Link} to={base + "/facts"}>«Факты»</Anchor> откройте запись, чтобы увидеть
            цитату, способ извлечения и историю решений. Статусы «{statuses.confirmed}» и «{statuses.corrected}» означают,
            что запись проверена врачом.
          </Text>
          <Text size="sm">
            Для <Anchor inherit component={Link} to={base + "/hypotheses"}>гипотез</Anchor> выбирайте проверенные основания.
            Сверьте ссылки, если источник изменился.
          </Text>
          <Text size="sm">
            Если термин пропущен, выделите его в <Anchor inherit component={Link} to={base + "/documents"}>документе</Anchor> и
            нажмите «Разобрать фрагмент». Для целого абзаца включите «Показать разбор у каждого фрагмента».
            В <Anchor inherit component={Link} to="/terminology">словарь</Anchor> предложите
            только термин или синоним без цитаты и данных пациента.
          </Text>
        </Stack>
      </details>
    </Stack>
  );
}
