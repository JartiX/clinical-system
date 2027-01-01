import {
  Alert,
  Anchor,
  Button,
  Divider,
  Group,
  Modal,
  Select,
  Stack,
  Text,
  Textarea,
  TextInput,
  Title,
} from "@mantine/core";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { ApiError, enc, http } from "../../api/client";
import { useIsMobile } from "../../lib/useIsMobile";
import { Arguments, EvidencePicker, type Observation } from "./Evidence";
import { Attached, Library } from "./Guidelines";
import { endpoint, hasChanges, statusLabels, values, type Decision, type Hypothesis, type Guideline, type Status } from "./board";
import styles from "./Workspace.module.css";

export type Draft = { base?: Hypothesis; value: Decision; requestId?: string; excludedContextFacts?: number };
type Props = {
  code: string;
  evidence: Observation[];
  items: Guideline[];
  draft: Draft;
  current?: Hypothesis;
  close: () => void;
  update: (next: Draft | null) => void;
  saved: (item: Hypothesis, submitted: Draft) => void;
};

export function Editor({ code, evidence, items, draft: initial, current, close, update, saved }: Props) {
  const mobile = useIsMobile();
  const client = useQueryClient();
  // Поля формы должны меняться синхронно с вводом. Уведомления кэша приходят позже.
  const [draft, setDraft] = useState(initial);
  const { base, value } = draft;
  const changed = hasChanges(value, base);
  const [discard, setDiscard] = useState(false);
  const [replace, setReplace] = useState(false);
  const [showFacts, setShowFacts] = useState(false);
  const [showLibrary, setShowLibrary] = useState(false);
  const save = useMutation({
    mutationFn: () =>
      base
        ? http.put<Hypothesis>(endpoint(code) + "/" + enc(base.id), { ...values(value), version: base.version })
        : http.post<Hypothesis>(
            endpoint(code) + (draft.requestId ? "?request_id=" + enc(draft.requestId) : ""),
            values(value),
          ),
    onSuccess: item => saved(item, draft),
    onSettled: async () => {
      await Promise.all([
        client.invalidateQueries({ queryKey: ["patient", code] }),
        client.invalidateQueries({ queryKey: ["guidelines"] }),
      ]);
    },
  });
  const patch = (change: Partial<Decision>) => {
    if (save.isPending) return;
    save.reset();
    setDiscard(false);
    setReplace(false);
    const next = { ...draft, value: { ...value, ...change } };
    setDraft(next);
    update(next);
  };
  const duplicate = !!base && base.version !== current?.version;
  const stale =
    [...value.pro, ...value.contra].some(
      (id) => !evidence.some((e) => e.id === id) || current?.stale_fact_ids.includes(id),
    ) || value.guideline_ids.some((id) => !items.some((g) => g.id === id && g.is_current));
  const accept = value.status === "accepted";
  const onlyScales = value.pro.length > 0 && value.pro.every((id) => evidence.find((e) => e.id === id)?.measurement);
  const missing =
    !value.title.trim() ||
    (value.status !== "proposed" && !value.rationale.trim()) ||
    (accept && (!value.pro.length || !value.guideline_ids.length));
  const closeEditor = () => {
    if (!save.isPending) close();
  };
  const loadCurrent = () => {
    if (!current) return;
    const next = { base: current, value: values(current) };
    setDraft(next);
    update(next);
    save.reset();
    setReplace(false);
  };
  return (
    <Modal
      opened
      onClose={closeEditor}
      fullScreen={mobile}
      size="xl"
      closeButtonProps={{ "aria-label": "Закрыть" }}
      title={base ? "Пересмотр гипотезы · версия " + base.version : "Новая гипотеза"}
    >
      <fieldset disabled={save.isPending} inert={save.isPending} style={{ padding: 0, minWidth: 0, border: 0 }}>
        <Stack className={styles.page} gap="sm">
          {value.origin === "model" && (
            <Alert color="blue">Предложение модели. Сверьте цитаты и доводы до принятия решения.</Alert>
          )}
          {draft.excludedContextFacts != null && (
            <Alert color={draft.excludedContextFacts ? "orange" : "blue"}>
              Проверенные факты из связи добавлены в доводы за. Вы можете изменить выбор.
              {!!draft.excludedContextFacts && " Часть фактов требует повторной проверки и пропущена."}
            </Alert>
          )}
          <TextInput
            label="Название гипотезы"
            value={value.title}
            required
            maxLength={250}
            onChange={(e) => patch({ title: e.currentTarget.value })}
          />
          <Textarea
            label="Что нужно проверить"
            value={value.description}
            autosize
            minRows={2}
            maxLength={4000}
            onChange={(e) => patch({ description: e.currentTarget.value })}
          />
          <Divider />
          <Group justify="space-between" gap="xs">
            <Title order={4} size="h5">
              Основания
            </Title>
            {!!evidence.length && (
              <Button size="xs" variant="light" onClick={() => setShowFacts(!showFacts)}>
                {showFacts ? "Скрыть выбор" : "Выбрать факты"}
              </Button>
            )}
          </Group>
          {showFacts && <EvidencePicker evidence={evidence} decision={value} onChange={patch} />}
          {!evidence.length && (
            <Text size="sm">
              Пока нет проверенных фактов. Сохраните черновик и перейдите к{" "}
              <Anchor size="sm" component={Link} to={"/patients/" + enc(code) + "/facts"}>
                проверке фактов
              </Anchor>
              .
            </Text>
          )}
          <Arguments
            code={code}
            record={value}
            evidence={evidence}
            current={current}
            remove={(id) =>
              patch({ pro: value.pro.filter((k) => k !== id), contra: value.contra.filter((k) => k !== id) })
            }
          />
          {onlyScales && (
            <Alert color="orange">
              Сейчас доводы за основаны только на опросниках. Это скрининг. Сверьте результат с беседой и документами.
              По баллам диагноз не устанавливается.
            </Alert>
          )}
          <Divider />
          <Group justify="space-between" gap="xs">
            <Title order={4} size="h5">
              Клинические рекомендации · {value.guideline_ids.length}
            </Title>
            <Button size="xs" variant="light" onClick={() => setShowLibrary(!showLibrary)}>
              {showLibrary ? "Скрыть пункты" : "Выбрать пункты"}
            </Button>
          </Group>
          {showLibrary && (
            <Library items={items} selected={value.guideline_ids} onSelect={(ids) => patch({ guideline_ids: ids })} />
          )}
          <Attached
            items={items}
            ids={value.guideline_ids}
            remove={(id) => patch({ guideline_ids: value.guideline_ids.filter((k) => k !== id) })}
          />
          <Divider />
          <div className={styles.columns}>
            <Textarea
              label="Чего не хватает"
              value={value.missing}
              maxLength={4000}
              autosize
              minRows={2}
              onChange={(e) => patch({ missing: e.currentTarget.value })}
            />
            <Textarea
              label="Следующий шаг"
              value={value.next_step}
              maxLength={4000}
              autosize
              minRows={2}
              onChange={(e) => patch({ next_step: e.currentTarget.value })}
            />
          </div>
          <Select
            label="Решение врача"
            allowDeselect={false}
            value={value.status}
            data={Object.entries(statusLabels).map(([v, label]) => ({ value: v, label }))}
            onChange={(v) => v && patch({ status: v as Status })}
          />
          <Textarea
            label="Обоснование решения"
            value={value.rationale}
            maxLength={4000}
            autosize
            minRows={2}
            required={value.status !== "proposed"}
            onChange={(e) => patch({ rationale: e.currentTarget.value })}
          />
          {accept && (!value.pro.length || !value.guideline_ids.length) && (
            <Alert color="orange">Для принятия выберите хотя бы один довод за и пункт действующей рекомендации.</Alert>
          )}
          {stale && (
            <Alert color="orange">Основания изменились. Снимите устаревшие ссылки и выберите актуальные.</Alert>
          )}
          {duplicate && (
            <Alert color="orange">
              Появилась новая версия гипотезы. {changed && "Ваша правка осталась в черновике."}
              <Button
                size="xs"
                variant="default"
                mt="xs"
                display="block"
                h="auto"
                styles={{ label: { whiteSpace: "normal", paddingBlock: 6 } }}
                disabled={!current || replace}
                onClick={() => changed ? setReplace(true) : loadCurrent()}
              >
                Открыть новую версию без моих правок
              </Button>
              {replace && <Stack mt="xs" gap="xs">
                <Text size="sm">При открытии новой версии ваш черновик будет удалён. Продолжить?</Text>
                <Group gap="xs">
                  <Button size="xs" variant="default" onClick={() => setReplace(false)}>Оставить черновик</Button>
                  <Button size="xs" color="red" variant="light" onClick={loadCurrent}>Удалить и открыть новую версию</Button>
                </Group>
              </Stack>}
            </Alert>
          )}
          {save.error && (
            <Alert color="red">
              {save.error.message}
              {save.error instanceof ApiError && save.error.status === 409 && " Сверьте актуальные данные."}
            </Alert>
          )}
          <Group gap="xs">
            <Button
              disabled={!changed || !!missing || stale || duplicate || save.isPending}
              loading={save.isPending}
              onClick={() => save.mutate()}
            >
              Сохранить гипотезу
            </Button>
            <Button variant="default" disabled={save.isPending} onClick={closeEditor}>
              {changed ? "В черновики" : "Закрыть"}
            </Button>
            <Button variant="subtle" color="red" disabled={!changed || save.isPending} onClick={() => setDiscard(true)}>
              Отменить правки
            </Button>
          </Group>
          {discard && changed && (
            <Alert color="orange">
              Удалить несохранённые изменения?
              <Group gap="xs" mt="sm">
                <Button
                  size="xs"
                  color="red"
                  onClick={() => {
                    update(null);
                    close();
                  }}
                >
                  Удалить черновик
                </Button>
                <Button size="xs" variant="default" onClick={() => setDiscard(false)}>
                  Продолжить работу
                </Button>
              </Group>
            </Alert>
          )}
          <Text c="dimmed" size="xs">
            {changed
              ? "Черновик доступен в этой вкладке до перезагрузки или выхода. В карту попадёт только сохранённая версия."
              : "Изменений нет. При закрытии черновик не появится."}
          </Text>
        </Stack>
      </fieldset>
    </Modal>
  );
}
