import { Alert, Button, Checkbox, Group, Modal, Paper, Stack, Text, Textarea } from "@mantine/core";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { enc, http } from "../../api/client";
import type { DocumentDetail } from "../../api/types";
import { dataClassLabel } from "../../lib/format";
import { useIsMobile } from "../../lib/useIsMobile";
import { useUser } from "../access/session";
import type { Overview } from "../facts/facts";
import { ProposalForm } from "../terminology/Proposal";
import { selectedQuote, type Focus, type Quote } from "./fragmentSelection";
import classes from "./DocumentView.module.css";

type Route = "local" | "synthetic";
type Preview = { context: string; context_start: number; context_end: number; route: Route; token: string };
type Result = { count: number; discarded: number; ids: string[]; error?: string };

export function FragmentAssistant({ doc, code, focus, overview, close }: {
  doc: DocumentDetail;
  code: string;
  focus: Focus;
  overview?: Overview;
  close: () => void;
}) {
  const mobile = useIsMobile();
  const expert = useUser().role === "expert";
  const client = useQueryClient();
  const [selected, setSelected] = useState(focus.selected);
  const [approved, setApproved] = useState(false);
  const [omissions, setOmissions] = useState(false);
  const [proposal, setProposal] = useState(false);
  const { fragment, text } = focus;
  const available = overview?.model_available ? overview.model_route : null;
  const route = available === "local" || (available === "synthetic" && doc.data_class === "synthetic")
    ? available : null;
  const url = "/api/patients/" + enc(code) + "/documents/" + enc(doc.id) + "/assist";
  const preview = useMutation({
    gcTime: 0,
    mutationFn: async (quote: Quote) => {
      const body = { version: doc.version, ...quote, omissions };
      const plan = await http.post<Preview>(url, body);
      const { context_start: start, context_end: end } = plan;
      if (!plan.token || plan.route !== route || !Number.isInteger(start) || !Number.isInteger(end)
        || start < 0 || start > quote.start || end < quote.end || end - start > 5000
        || Array.from(doc.text).slice(start, end).join("") !== plan.context
        || Array.from(plan.context).length !== end - start) {
        throw new Error("Не удалось сверить контекст или способ обработки. Обновите документ.");
      }
      return { plan, body };
    },
  });
  const send = useMutation({
    gcTime: 0,
    mutationFn: ({ plan, body }: NonNullable<typeof preview.data>) =>
      http.post<Result>(url, { ...body, token: plan.token, confirmed: true }),
    retry: false,
    onSettled: () => void client.invalidateQueries({ queryKey: ["patient", code] }),
  });
  const busy = preview.isPending || send.isPending;
  const result = send.data;
  const plan = preview.data?.plan;
  const tooLong = selected && selected.end - selected.start > 5000;
  const whole = selected?.start === fragment.start && selected.end === fragment.end;
  const review = "/patients/" + enc(code) + "/facts?view=assistance";

  if (proposal) return <ProposalForm close={() => setProposal(false)} onSubmitted={close} />;
  return (
    <Modal opened size="lg" fullScreen={mobile} title="Разобрать фрагмент"
      onClose={() => !busy && close()} closeButtonProps={{ "aria-label": "Закрыть", disabled: busy }}>
      <Stack gap="md">
        <Text size="sm" c="dimmed">
          Фрагмент {fragment.ordinal + 1} · {dataClassLabel(doc.data_class)} данные · версия {doc.version}
        </Text>
        {result ? (
          <>
            <Alert color={result.error ? "orange" : "blue"} title={result.error ? "Разбор не завершён"
              : result.count ? "Подсказок для проверки: " + result.count : "Новых подсказок нет"}>
              {result.error && <Text size="sm">{result.error}</Text>}
              {result.discarded > 0 && <Text size="sm">Отклонено при проверке: {result.discarded}.</Text>}
              {result.count > 0 ? "Сверьте подсказки с документом. Решение по каждому факту принимает врач."
                : "Факты в карте не изменились."}
              {!result.error && !result.count && <Text size="sm" mt="xs">
                Можно разобрать фрагмент целиком, если отдельной цитаты недостаточно, или внести термин вручную.
              </Text>}
            </Alert>
            {!!result.ids.length && <Button component={Link} to={review + "&hint=" + enc(result.ids[0])}>
              Перейти к проверке
            </Button>}
          </>
        ) : plan && selected ? (
          <>
            <Stack gap={4}>
              <Text fw={600} size="sm">{omissions ? "Поиск пропусков" : "Разбор фрагмента"} · цитата выделена</Text>
              <Paper withBorder p="sm" className={classes.quote}>
                {Array.from(plan.context).slice(0, selected.start - plan.context_start).join("")}
                <mark>{selected.quote}</mark>
                {Array.from(plan.context).slice(selected.end - plan.context_start).join("")}
              </Paper>
            </Stack>
            <Text size="sm">
              {plan.route === "local" ? "Обработка локальной моделью." : "Возможен платный запрос к внешней модели."}
              {" "}Результат появится в подсказках. Факты подтверждает врач.
            </Text>
            {plan.route === "synthetic" && <Checkbox checked={approved} disabled={busy}
              label="Я проверил(а), что данные синтетические, и разрешаю платный внешний запрос"
              onChange={event => setApproved(event.currentTarget.checked)} />}
            {plan.route !== route && <Alert color="orange">Способ обработки изменился. Проверьте контекст заново.</Alert>}
            {send.error && <Alert color="red" title="Ответ не получен">
              {send.error.message} Перед повтором проверьте, появились ли подсказки.
              <Button component={Link} to={review} variant="subtle" size="xs">Открыть подсказки</Button>
            </Alert>}
            <Group justify="flex-end">
              <Button variant="default" disabled={busy} onClick={() => {
                preview.reset();
                send.reset();
                setApproved(false);
              }}>Назад</Button>
              <Button loading={send.isPending}
                disabled={send.isError || plan.route !== route || (plan.route === "synthetic" && !approved)}
                onClick={() => preview.data && send.mutate(preview.data)}>Отправить на разбор</Button>
            </Group>
          </>
        ) : (
          <>
            <Textarea label="Исходный текст" readOnly autosize minRows={2} maxRows={8} value={text}
              description="Выделите нужные слова в поле или оставьте весь фрагмент."
              onSelect={event => {
                const { selectionStart, selectionEnd } = event.currentTarget;
                if (selectionStart === selectionEnd || busy) return;
                preview.reset();
                setSelected(selectedQuote(text, fragment.start, selectionStart, selectionEnd, true));
              }} />
            <Stack gap={5}>
              <Group justify="space-between" gap={4}>
                <Text fw={600} size="sm">{whole ? "Выбран весь фрагмент" : "Выбранная цитата"}</Text>
                {!whole && <Button variant="subtle" size="xs" disabled={busy} onClick={() => {
                  preview.reset();
                  setSelected(selectedQuote(text, fragment.start, 0, text.length));
                }}>Выбрать весь фрагмент</Button>}
              </Group>
              {!selected && <Alert color="orange">Выделите текст внутри одного фрагмента без подписей фактов.</Alert>}
              {selected && !whole && <Paper withBorder p="sm" className={classes.quote}>{selected.quote}</Paper>}
              {tooLong && <Text size="sm" c="red">Выделите цитату до 5 000 символов.</Text>}
            </Stack>
            {route ? (
              <>
                <Checkbox label="Найти пропущенные сведения" checked={omissions} disabled={busy}
                  description="Для результатов осмотра, отрицаний и нескольких событий в одной фразе. Один запрос по выделению."
                  onChange={event => setOmissions(event.currentTarget.checked)} />
                <Text size="sm">Проверьте цитату и соседние реплики до отправки модели. Вместе с контекстом — до 5 000 символов.</Text>
                {preview.error && <Alert color="red">{preview.error.message}</Alert>}
                <Button loading={preview.isPending} disabled={!selected || !!tooLong}
                  onClick={() => selected && preview.mutate(selected)}>Проверить контекст</Button>
              </>
            ) : <Alert color="gray">Для этих данных модель недоступна. Можно указать пропущенный термин вручную.</Alert>}
          </>
        )}
        {(!plan || result) && <Stack gap={5}>
          <Text c="dimmed" size="sm">В общий словарь внесите только название термина. Цитата не копируется.</Text>
          <Button variant="default" disabled={busy} onClick={() => setProposal(true)}>{expert ? "Добавить в словарь" : "Предложить в словарь"}</Button>
        </Stack>}
      </Stack>
    </Modal>
  );
}
