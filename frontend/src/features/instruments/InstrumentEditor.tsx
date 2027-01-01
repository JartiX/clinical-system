import {
  ActionIcon, Alert, Badge, Button, Checkbox, Group, Modal, NumberInput, Radio, Stack, Tabs, Text, Textarea, TextInput,
} from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { IconPlus, IconTrash } from "@tabler/icons-react";
import { useMutation } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { useBeforeUnload, useBlocker } from "react-router-dom";
import { http } from "../../api/client";
import { useIsMobile } from "../../lib/useIsMobile";
import { ItemList, ReviewList } from "./InstrumentLists";
import { saveWorkingCopy } from "./workingCopy";
import { differences, itemCount, scoringLabel, url, type Detail, type Draft, type Instrument } from "./instruments";
import styles from "./Instruments.module.css";

function Answers({ form, update }: { form: Instrument; update: (patch: Partial<Instrument>) => void }) {
  const { scoring, answers } = form;
  return <Stack gap="sm">
    <Radio.Group label="Способ подсчёта" value={scoring ?? "none"} onChange={value => {
      if (value === "none" && answers.some(a => a.score !== null) &&
          !window.confirm("Убрать баллы у всех вариантов ответа в этой редакции?")) return;
      update({
        scoring: value === "sum" ? "sum" : null,
        answers: value === "sum" ? answers : answers.map(a => ({ ...a, score: null })),
      });
    }}>
      <Group mt="xs"><Radio value="none" label="Без подсчёта" /><Radio value="sum" label="Сумма баллов" /></Group>
    </Radio.Group>
    <Text size="sm" c="dimmed">
      {scoring
        ? "Укажите хотя бы два варианта и целый балл от 0 до 1000 для каждого. Одна шкала применяется ко всем пунктам."
        : "Ответы сохраняются без баллов. Если ключ не утверждён, оставьте этот способ."}
    </Text>
    {!answers.length && <Text size="sm">Вариантов ответа пока нет.</Text>}
    {answers.map((answer, i) => <div key={i} className={styles.answer}>
      <Textarea label={"Ответ " + (i + 1)} autosize minRows={1} maxLength={200} value={answer.label}
        onChange={e => update({ answers: answers.map((a, n) => n === i ? { ...a, label: e.currentTarget.value } : a) })} />
      {scoring && <NumberInput label="Балл" aria-label={"Балл ответа " + (i + 1)} w={82} min={0} max={1000}
        allowNegative={false} allowDecimal={false} clampBehavior="none" value={answer.score ?? ""}
        error={answer.score !== null && answer.score > 1000}
        onChange={value => update({ answers: answers.map((a, n) =>
          n === i ? { ...a, score: typeof value === "number" ? value : null } : a) })} />}
      <ActionIcon size="lg" variant="subtle" color="red" aria-label={"Удалить ответ " + (i + 1)}
        onClick={() => update({ answers: answers.filter((_, n) => n !== i) })}><IconTrash size={16} /></ActionIcon>
    </div>)}
    {answers.length < 100 && <Button variant="light" leftSection={<IconPlus size={16} />}
      onClick={() => update({ answers: [...answers, { label: "", score: null }] })}>Добавить ответ</Button>}
  </Stack>;
}

function validate(form: Instrument) {
  if (!/^[A-Z][A-Z0-9_]{0,63}$/.test(form.code)) return "Проверьте код опросника на вкладке «Описание».";
  if (!form.name.trim()) return "Укажите название на вкладке «Описание».";
  const empty = form.items.findIndex(item => !item.trim());
  if (empty !== -1) return "Заполните пункт " + (empty + 1) + ".";
  const missing = form.answers.findIndex(a => !a.label.trim());
  if (missing !== -1) return "Заполните ответ " + (missing + 1) + " на вкладке «Шкала».";
  if (form.scoring && form.answers.length < 2) return "Добавьте хотя бы два ответа на вкладке «Шкала».";
  const invalid = form.answers.findIndex(a => form.scoring && (a.score === null || a.score > 1000));
  if (invalid !== -1) return "На вкладке «Шкала» укажите балл от 0 до 1000 для ответа " + (invalid + 1) + ".";
}

export function InstrumentEditor({ draft, close, published }: {
  draft: Draft; close: () => void; published: (detail: Detail) => void;
}) {
  const mobile = useIsMobile();
  const { base, restore } = draft;
  const [form, setForm] = useState(draft.payload);
  const initialReason = draft.workingCopy?.reason ?? (restore ? "Восстановление версии " + restore : "");
  const [reason, setReason] = useState(initialReason);
  const [checked, setChecked] = useState(false);
  const [tab, setTab] = useState<string | null>("description");
  const base_version = base?.version ?? 0;
  const preview = useMutation({
    mutationFn: async () => {
      const problem = validate(form);
      if (problem) throw new Error(problem);
      return http.post<Detail & { preview_token: string }>(url + "/preview", { payload: form, base_version, reason: "" });
    },
  });
  const review = preview.data;
  const saved = useRef(false);
  const publish = useMutation({
    mutationFn: (payload: Instrument) => http.post<Detail>(url + "/publish", {
      payload, base_version, reason: reason.trim(), verified: checked, preview_token: review?.preview_token,
    }),
    onSuccess: detail => {
      saved.current = true;
      notifications.show({ color: "teal", message: "Опубликована версия " + detail.version + " · " + detail.payload.name });
      published(detail);
    },
  });
  const dirty = reason !== initialReason || (form !== draft.payload && JSON.stringify(form) !== JSON.stringify(draft.payload));
  const busy = preview.isPending || publish.isPending;
  const discard = () => !dirty || window.confirm("Закрыть редактор? Неопубликованные изменения будут потеряны.");
  useBlocker(() => !saved.current && (busy || !discard()));
  useBeforeUnload(e => { if (dirty && !publish.isSuccess) e.preventDefault(); });
  const cancel = () => { if (!busy && discard()) close(); };
  const update = (patch: Partial<Instrument>) => {
    if (preview.error) preview.reset();
    setForm({ ...form, ...patch });
  };
  const fixed = base?.fixed_count ?? false;
  const rows = review ? differences(base?.payload, review.payload) : [];
  const save = <Button variant="subtle" disabled={busy}
    onClick={() => saveWorkingCopy(form, draft.workingCopy?.version ?? base_version, reason)}>
    Скачать черновик
  </Button>;
  return <Modal key={review ? "review" : "edit"} opened size="xl" fullScreen={mobile} onClose={cancel} closeOnClickOutside={false}
    closeButtonProps={{ "aria-label": "Закрыть редактор", disabled: busy }}
    title={review ? "Проверка перед публикацией" : base ? "Новая версия опросника" : "Новый опросник"}>
    {review ? <Stack gap="sm">
      <Group gap="xs">
        <Badge>{base ? "Версия " + base_version + " → " + review.version : "Первая версия"}</Badge>
        <Text size="sm" miw={0}>{review.payload.code} · {review.payload.name}</Text>
      </Group>
      <Text size="sm" c="dimmed">{itemCount(review.payload.items.length)} · {scoringLabel(review.payload.scoring)}.
        {" "}После публикации версия будет применяться к новым анкетам. Сохранённые результаты не изменятся.</Text>
      {review.standard_code && !review.standard &&
        <Alert color="orange">Пункты или ключ отличаются от исходной шкалы. Новые суммы не получат стандартный код LOINC и не попадут на график исходной шкалы.</Alert>}
      <ReviewList rows={rows} afterLabel={"Версия " + review.version} />
      {!!rows.length && <>
        <Textarea label="Основание публикации" required maxLength={500} autosize minRows={2}
          placeholder="Что изменилось и с каким источником сверили" disabled={publish.isPending}
          value={reason} onChange={e => setReason(e.currentTarget.value)} />
        <Checkbox checked={checked} disabled={publish.isPending} onChange={e => setChecked(e.currentTarget.checked)}
          label="Я сверил все изменения, порядок пунктов и шкалу с источником и подтверждаю публикацию." />
      </>}
      {publish.error && <Alert color="red" title="Публикация не выполнена">{publish.error.message}</Alert>}
      <Group justify="space-between" gap="xs">
        <Button variant="default" disabled={publish.isPending} onClick={() => {
          setChecked(false);
          preview.reset();
          publish.reset();
        }}>К правке</Button>
        {save}
        {!!rows.length && <Button disabled={!checked || !reason.trim()} loading={publish.isPending}
          onClick={() => publish.mutate(review.payload)}>Опубликовать версию {review.version}</Button>}
      </Group>
    </Stack> : <Stack gap="sm">
      {base && <Text size="sm" fw={600}>{base.payload.name} · {base.payload.code} · версия {base.version}</Text>}
      {draft.workingCopy && <Alert color={draft.workingCopy.version === base_version ? "blue" : "orange"}>
        {draft.workingCopy.version === base_version
          ? "Черновик загружен из файла. Перед публикацией снова сверьте изменения."
          : "С момента сохранения версия изменилась. Сравните черновик с действующей версией перед публикацией."}
      </Alert>}
      {(restore || draft.imported) && <Alert color="blue">
        {restore ? "Восстанавливаем версию " + restore + "." : "Содержимое загружено из CSV."}
        {base ? " Перед публикацией сравните с действующей версией." : " Будет создан новый опросник."}
      </Alert>}
      <fieldset disabled={busy} className={styles.fields}>
        <Tabs value={tab} onChange={setTab} keepMounted={false}>
          <Tabs.List>
            <Tabs.Tab value="description">Описание</Tabs.Tab>
            <Tabs.Tab value="items">Пункты · {form.items.length}</Tabs.Tab>
            <Tabs.Tab value="answers">Шкала</Tabs.Tab>
          </Tabs.List>
          <Tabs.Panel value="description" pt="sm">
            <Stack gap="sm">
              <Textarea label="Название опросника" required autosize minRows={1} maxLength={200}
                value={form.name} onChange={e => update({ name: e.currentTarget.value })} />
              {!base && <TextInput label="Код опросника" required maxLength={64} value={form.code}
                description="Начните с латинской буквы. Допустимы A–Z, цифры и подчёркивание. После публикации код постоянный."
                onChange={e => update({ code: e.currentTarget.value.toUpperCase() })} />}
              <Text size="sm" c="dimmed">{itemCount(form.items.length)} · {scoringLabel(form.scoring)}.
                {" "}Проверьте формулировки и варианты ответов на соседних вкладках.</Text>
            </Stack>
          </Tabs.Panel>
          <Tabs.Panel value="items" pt="sm">
            <Text size="sm" c="dimmed" mb="xs">
              Текст пункта должен совпадать с заголовком столбца в анкете. Старый заголовок после замены может перестать распознаваться.
              {fixed && " Число пунктов этого опросника фиксировано."}
            </Text>
            <ItemList items={form.items} fixed={fixed} change={items => update({ items })} />
          </Tabs.Panel>
          <Tabs.Panel value="answers" pt="sm"><Answers form={form} update={update} /></Tabs.Panel>
        </Tabs>
      </fieldset>
      <Stack className={styles.actions} gap="xs">
        {preview.error && <Alert color="red" title="Проверьте опросник">{preview.error.message}</Alert>}
        <Group justify="space-between" gap="xs">
          <Button variant="default" onClick={cancel} disabled={busy}>Отмена</Button>
          {save}
          <Button loading={preview.isPending} onClick={() => preview.mutate()}>К проверке</Button>
        </Group>
      </Stack>
    </Stack>}
  </Modal>;
}
