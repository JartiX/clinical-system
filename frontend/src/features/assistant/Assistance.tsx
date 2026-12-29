import { Anchor, Button, Paper, Stack, Text, Title } from "@mantine/core";
import { IconArrowsDiff } from "@tabler/icons-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { enc } from "../../api/client";
import { usePatients } from "../../api/queries";
import { methods, statuses } from "../facts/facts";
import { factTitle, type AssistantProps } from "./common";
import { Hints } from "./Hints";
import { FactReview } from "./FactReview";
import styles from "./Assistance.module.css";

export function Assistance(props: AssistantProps) {
  const { code, overview, busy } = props;
  const [review, setReview] = useState(false);
  const { data: patients } = usePatients();
  const synthetic = patients?.find(p => p.code === code)?.data_class === "synthetic";
  const available = overview.model_available ? overview.model_route : null;
  const route = available === "local" || (available === "synthetic" && synthetic) ? available : null;
  const eligible = overview.facts.filter(f => (f.status === "confirmed" || f.status === "corrected")
    && !!f.code?.trim() && !f.review_reason && f.sources.length > 0);

  if (review) {
    return <FactReview {...props} route={route} eligible={eligible} close={() => setReview(false)} />;
  }
  return (
    <div className={styles.layout}>
      <Stack gap="sm" miw={0}>
        <Paper withBorder p="md">
          <Hints {...props} />
        </Paper>
        <Paper withBorder p="md">
          <Stack gap="xs" align="flex-start">
            <Title order={4}>Сопоставить факты</Title>
            <Text size="sm">
              Сравните даты, дозы и измерения. Приложение покажет различия и вопросы для сверки с источниками.
            </Text>
            {!route && <Text size="sm" c="dimmed">Доступна проверка без модели.</Text>}
            {!eligible.length ? <Text size="sm" c="dimmed">Сначала подтвердите или исправьте факт с кодом и источником.</Text>
              : <Button variant="light" leftSection={<IconArrowsDiff size={17} />} disabled={busy}
                  onClick={() => setReview(true)}>Выбрать факты</Button>}
          </Stack>
        </Paper>
      </Stack>
      <Guidance {...props} />
    </div>
  );
}

function Guidance({ code, overview, show, busy }: AssistantProps) {
  const base = "/patients/" + enc(code);
  const { facts, documents, pending, failed, comparisons, conflicts } = overview;
  const unchecked = facts.filter(f => f.status === "unconfirmed");
  const next = unchecked.find(f => f.review_reason) ?? unchecked[0];
  const repeats = comparisons?.filter(g => !g.decision || g.decision === "unresolved").length ?? 0;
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
        <Anchor inherit component={Link} to={base + "/facts?view=conflicts"}>Противоречия · {conflicts.length}</Anchor>
        {" "}— сравните записи в первоисточниках.
      </Text>}
      {!!repeats && <Text size="sm">
        <Anchor inherit component={Link} to={base + "/facts?view=comparisons"}>Повторы · {repeats}</Anchor>
        {" "}— уточните, описано одно событие или разные.
      </Text>}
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
  );
}
