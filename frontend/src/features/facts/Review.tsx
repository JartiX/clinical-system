import { Alert, Anchor, Button, Checkbox, Divider, Group, Stack, Text, Textarea } from "@mantine/core";
import { IconCheck, IconPencil, IconX } from "@tabler/icons-react";
import { useRef, useState } from "react";
import { useBeforeUnload, useBlocker } from "react-router-dom";
import { ApiError } from "../../api/client";
import { useSingleAction } from "../../lib/useSingleAction";
import { useUser } from "../access/session";
import { reviewPatch } from "./reviewPatch";
import { Correction } from "./FactCorrection";
import { Evidence, Versions } from "./FactEvidence";
import type { Decision, Draft, Fact, Fields, useFacts } from "./facts";
import styles from "./FactsPage.module.css";

interface Props {
  code: string;
  fact: Fact;
  review: ReturnType<typeof useFacts>["review"];
  saved: (id: string) => void;
  draft?: Draft;
  saveDraft: (draft?: Draft) => void;
}

export function Review({ code, fact, review, saved, draft, saveDraft }: Props) {
  const user = useUser();
  const saveOnce = useSingleAction(review, fact.id);
  const [versions, setVersions] = useState(false);
  const canCorrect = fact.calculation !== "bazett";
  const { rows, valid, patch } = reviewPatch(fact);
  const proposed = canCorrect && fact.status === "unconfirmed" && valid && rows.length > 0;
  const [original, setOriginal] = useState(false);
  const [accepting, setAccepting] = useState(false);
  const useProposal = proposed && !original;
  const blockedDraft = draft?.status === "corrected" && !canCorrect;
  const [decision, setDecision] = useState<Decision | undefined>(blockedDraft ? undefined : draft?.status);
  const [note, setNote] = useState(draft?.note ?? "");
  const [verified, setVerified] = useState(false);
  const reviewed = fact.status !== "unconfirmed";
  const [revising, setRevising] = useState(!!draft);
  const needsContext = !!(fact.review_reason || fact.review_advice || fact.model_suggestion) && decision !== "rejected";
  const [changes, setChanges] = useState<Partial<Fields>>(draft?.changes ?? {});
  const active = decision === "corrected" ? changes : !decision && useProposal ? patch : undefined;
  const preview = active ? { ...fact, ...active } : fact;
  const normalize = (value: unknown) => typeof value === "string" ? value.trim() || null : value ?? null;
  const changed = Object.entries(changes).some(([k, v]) => normalize(v) !== normalize(fact[k as keyof Fields])
    || (k === "duration_text" && !!fact.duration_days && !fact.duration_text && v === null));
  const emptyCorrection = decision === "corrected" && (!changed || !(changes.label ?? fact.label).trim()
    || !Number.isFinite(changes.amount ?? 0));
  const sending = useRef(false);
  const editor = useRef<HTMLDivElement>(null);
  const baseline = draft?.changes ?? (useProposal && decision === "corrected" ? patch : {});
  const dirty = !sending.current && !!decision && (note !== (draft?.note ?? "")
    || [...new Set([...Object.keys(changes), ...Object.keys(baseline)])].some(key => {
      const field = key as keyof Fields;
      const before = field in baseline ? baseline[field] : fact[field];
      return normalize(field in changes ? changes[field] : fact[field]) !== normalize(before);
    }));
  const leave = () => !dirty || window.confirm("Закрыть без сохранения введённых изменений? Чтобы вернуться к ним позже, сохраните черновик.");
  useBlocker(() => !sending.current && (review.isPending || !leave()));
  useBeforeUnload(event => {
    if (dirty || review.isPending) event.preventDefault();
  });
  const choose = (value?: Decision, accept = false) => {
    review.reset();
    setAccepting(accept);
    setChanges(value === "corrected" && useProposal ? patch : {});
    setVerified(false);
    setNote("");
    setDecision(value);
  };
  const acceptLabel = useProposal ? "Принять предложение"
    : proposed || fact.review_advice ? "Принять исходную запись" : "Принять";
  const switchVariant = () => {
    setOriginal(previous => !previous);
    setVerified(false);
    review.reset();
  };
  return (
    <Stack gap="sm">
      <Evidence code={code} fact={fact} termDraft={active ? preview : undefined}
        variant={proposed ? {
          selected: decision === "corrected" ? (accepting ? "proposal" : "editing")
            : decision || original ? "original" : "proposal",
          toggle: !decision ? switchVariant : undefined,
        } : undefined} />
      {fact.version > 1 && (
        <Anchor component="button" size="sm" ta="left" onClick={() => setVersions(!versions)}>
          {versions ? "Скрыть прежние версии" : "Сравнить с прежними версиями"}
        </Anchor>
      )}
      {versions && <Versions fact={fact} code={code} />}
      <Divider />
      {blockedDraft && <Alert color="orange">Сохранённый черновик правки к этой записи не применяется. Выберите решение по исходной цитате.</Alert>}
      {reviewed && !revising && !decision ? (
        <Group justify="space-between" gap="xs">
          <Text size="sm" c="dimmed">
            {fact.status === "rejected" ? "Факт отклонён." : "Проверка завершена."}
          </Text>
          <Button variant="default" onClick={() => setRevising(true)}>Пересмотреть решение</Button>
        </Group>
      ) : !decision ? (
        <Group gap="xs" className={styles.decisions}>
          {(!reviewed || fact.status === "rejected") && (
            <Button variant={fact.review_advice ? "default" : "filled"}
              leftSection={<IconCheck size={16} />} onClick={() => choose(useProposal ? "corrected" : "confirmed", useProposal)}>
              {reviewed ? "Вернуть и принять" : acceptLabel}
            </Button>
          )}
          {canCorrect && (
            <Button variant="default" leftSection={<IconPencil size={16} />} onClick={() => choose("corrected")}>
              Исправить
            </Button>
          )}
          {fact.status !== "rejected" && <Button variant={fact.review_advice ? "filled" : "light"} color="red" leftSection={<IconX size={16} />} onClick={() => choose("rejected")}>
            Отклонить
          </Button>}
          {reviewed && <Button variant="subtle" onClick={() => setRevising(false)}>Отмена</Button>}
        </Group>
      ) : (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (sending.current || review.isPending || emptyCorrection || (needsContext && !verified)) return;
            saveOnce(
              {
                id: fact.id,
                status: decision,
                note: note.trim() || undefined,
                verified_context: needsContext && verified,
                changes: decision === "corrected" ? changes : undefined,
              },
              { onSuccess: ({ id }) => { sending.current = true; saved(id); } },
            );
          }}
        >
          <fieldset disabled={review.isPending} inert={review.isPending} style={{ padding: 0, minWidth: 0, border: 0 }}>
            <Stack gap="sm">
              {draft && !blockedDraft && <Alert color="blue">Черновик. Решение ещё не применено.</Alert>}
              {decision === "confirmed" && <Text size="sm">Вы подтверждаете исходную запись без изменения её полей. Отрицание в источнике, если оно есть, сохраняется.</Text>}
              {decision === "rejected" && <Text size="sm">Запись будет отклонена. Документ и история проверки сохранятся.</Text>}
              {accepting && <Group gap="sm" justify="space-between">
                <Text size="sm">Будет сохранён показанный вариант с правкой модели.</Text>
                <Button variant="default" size="xs" onClick={() => {
                  setAccepting(false);
                  setVerified(false);
                  requestAnimationFrame(() => editor.current?.focus());
                }}>Исправить</Button>
              </Group>}
              {decision === "corrected" && !accepting && (
                <Stack gap="xs">
                  <div ref={editor} tabIndex={-1}>
                    <Text fw={600}>Проверка правки</Text>
                    <Text size="sm" c="dimmed">Можно изменить поля перед сохранением. Исходная версия останется в истории.</Text>
                  </div>
                  <Correction
                    fact={{ ...fact, ...changes }}
                    original={fact}
                    update={(patch) => {
                      if (review.error instanceof ApiError && review.error.status === 422) review.reset();
                      setVerified(false);
                      setChanges((prev) => ({ ...prev, ...patch }));
                    }}
                  />
                </Stack>
              )}
              {decision === "corrected" && !changed && <Text c="dimmed" size="sm">
                Измените хотя бы одно поле факта, чтобы сохранить правку.
              </Text>}
              <Text size="sm">Проверяет: {user.login}</Text>
              {needsContext && (
                <Checkbox
                  required
                  label="Сверил цитату. Сведения относятся к пациенту и переданы верно"
                  checked={verified}
                  onChange={(event) => setVerified(event.currentTarget.checked)}
                />
              )}
              <Textarea
                label="Комментарий к решению"
                maxLength={2000}
                autosize
                minRows={2}
                value={note}
                onChange={(e) => setNote(e.currentTarget.value)}
              />
              {review.variables?.id === fact.id && review.error && <Alert color="red">{review.error.message}</Alert>}
              <Group gap="xs" className={styles.decisions}>
                <Button
                  type="submit"
                  color={decision === "rejected" ? "red" : "indigo"}
                  loading={review.isPending}
                  disabled={
                    (needsContext && !verified) ||
                    emptyCorrection
                  }
                >
                  {accepting ? "Сохранить предложение" :
                    { confirmed: "Подтвердить исходную запись", corrected: "Сохранить правку", rejected: "Отклонить факт" }[decision]}
                </Button>
                <Button
                  variant="light"
                  disabled={review.isPending || emptyCorrection}
                  onClick={() => {
                    sending.current = true;
                    saveDraft({ id: fact.id, version: fact.version, status: decision, changes, note });
                  }}
                >
                  Сохранить черновик
                </Button>
                <Button
                  variant="default"
                  disabled={review.isPending}
                  onClick={() => {
                    if (draft && !window.confirm("Удалить сохранённый черновик этого решения?")) return;
                    if (!draft && !leave()) return;
                    if (draft) saveDraft();
                    choose();
                    setRevising(false);
                  }}
                >
                  {draft ? "Удалить черновик" : "Отмена"}
                </Button>
              </Group>
              <Text size="xs" c="dimmed">
                Черновик доступен в этой вкладке до перезагрузки или выхода из системы.
              </Text>
            </Stack>
          </fieldset>
        </form>
      )}
    </Stack>
  );
}
