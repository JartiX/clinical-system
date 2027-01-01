import { useSingleAction } from "../../lib/useSingleAction";
import { Alert, Badge, Button, Checkbox, Group, Loader, Modal, Paper, Stack, Text, TextInput } from "@mantine/core";
import { useTermNotice } from "./notice";
import { useIsMutating, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { ApiError, enc, http } from "../../api/client";
import { formatDateTime } from "../../lib/format";
import { useIsMobile } from "../../lib/useIsMobile";
import { useUser } from "../access/session";
import { factTypeLabel, refreshTerminology, terminologyUrl, type Concept } from "./terminology";
import styles from "./Terminology.module.css";

type Version = Pick<Concept, "label" | "version" | "code" | "unit" | "fact_type" | "calculation"> & {
  updated_by: string | null;
  updated_at: string | null;
  reason: string | null;
};
type Preview = {
  current: Version;
  proposed: Version;
  pending_aliases: number;
  approved_aliases: number;
  token: string;
};
type Mode = "edit" | "history" | Version;

export function BaseVersions({ concept, id }: { concept: Concept; id: string }) {
  const { role } = useUser();
  const [mode, setMode] = useState<Mode | null>(null);
  const expert = role === "expert";
  const mobile = useIsMobile();
  const publishing = useIsMutating({ mutationKey: ["publish-base", id] }) > 0;
  return (
    <Group gap="xs">
      <Button size="xs" variant="default" onClick={() => setMode("history")}>Версии названия · {concept.version}</Button>
      {expert && <Button size="xs" variant="light" onClick={() => setMode("edit")}>Исправить название</Button>}
      {mode && <Modal opened size="lg" fullScreen={mobile} closeOnClickOutside={mode === "history"}
        title={mode === "history" ? "Версии названия" : mode === "edit" ? "Исправить название" : "Вернуть название"}
        closeButtonProps={{ "aria-label": "Закрыть", disabled: publishing }} onClose={() => !publishing && setMode(null)}>
        {mode === "history"
          ? <History concept={concept} id={id} restore={expert ? setMode : undefined} />
          : expert && <Editor concept={concept} id={id} restore={mode === "edit" ? null : mode}
            close={() => setMode(null)} />}
      </Modal>}
    </Group>
  );
}

function History({ concept, id, restore }: { concept: Concept; id: string; restore?: (row: Version) => void }) {
  const history = useQuery({
    queryKey: ["terminology", "base", id, concept.version],
    queryFn: () => http.get<Version[]>(terminologyUrl + "/base/" + enc(id) + "/versions"),
  });
  const latest = history.data?.[0];
  return (
    <Stack gap="sm" className={styles.csvFile}>
      {history.isLoading && <Loader size="sm" aria-label="Загружаем версии" />}
      {history.error && <Alert color="red" title="Не удалось загрузить версии">
        {history.error.message}
        <Button size="xs" display="block" mt="xs" loading={history.isFetching} onClick={() => void history.refetch()}>Повторить</Button>
      </Alert>}
      {latest && latest.version !== concept.version && <RefreshWarning />}
      {history.data?.map(item => (
        <Paper key={item.version} withBorder p="sm">
          <Stack gap={5}>
            <Group gap="xs">
              <Text size="sm" fw={600}>Версия {item.version}</Text>
              {item === latest && <Badge variant="light" color="teal">Действует</Badge>}
              {item.version === 1 && <Text size="xs" c="dimmed">Исходная поставка</Text>}
            </Group>
            <Text fw={600}>{item.label}</Text>
            {item.reason && <Text size="sm">{item.reason}</Text>}
            {item.updated_by && <Text size="xs" c="dimmed">{item.updated_by} · {formatDateTime(item.updated_at)}</Text>}
            {restore && latest?.version === concept.version && item.label !== latest.label &&
              <Button size="xs" variant="light" style={{ alignSelf: "start" }} onClick={() => restore(item)}>Вернуть название</Button>}
          </Stack>
        </Paper>
      ))}
    </Stack>
  );
}

function RefreshWarning() {
  const client = useQueryClient();
  return <Alert color="orange">Карточка устарела. Обновите словарь, чтобы увидеть действующее название.
    <Button size="xs" display="block" mt="xs" onClick={() => void refreshTerminology(client)}>Обновить словарь</Button>
  </Alert>;
}

function Editor({ concept, id, restore, close }: {
  concept: Concept; id: string; restore: Version | null; close: () => void;
}) {
  const client = useQueryClient();
  const notify = useTermNotice();
  const url = terminologyUrl + "/base/" + enc(id);
  const [label, setLabel] = useState(restore?.label ?? concept.label);
  const [reason, setReason] = useState("");
  const [checked, setChecked] = useState(false);
  const change = { version: concept.version, ...(restore ? { restore_version: restore.version } : { label: label.trim() }) };
  const refreshOnConflict = (error: Error) => {
    if (error instanceof ApiError && error.status === 409) void refreshTerminology(client);
  };
  const preview = useMutation({
    mutationFn: () => http.post<Preview>(url + "/preview", change),
    onError: refreshOnConflict,
  });
  const plan = preview.data;
  const stale = plan && plan.current.version !== concept.version;
  const publish = useMutation({
    mutationKey: ["publish-base", id],
    mutationFn: () => http.post<Version>(url + "/edit", { ...change, token: plan?.token, reason: reason.trim(), verified: checked }),
    onSuccess: async result => {
      await refreshTerminology(client);
      notify({ color: "teal", message: "Опубликована версия названия № " + result.version });
      close();
    },
    onError: error => {
      setChecked(false);
      preview.reset();
      refreshOnConflict(error);
    },
  });
  const publishOnce = useSingleAction(publish);
  const busy = preview.isPending || publish.isPending;
  const error = preview.error ?? publish.error;
  const changed = label.trim() && label.trim() !== concept.label;
  return (
    <Stack className={styles.csvFile}>
      <Stack gap={3}>
        <Text size="xs" c="dimmed">
          {[factTypeLabel(concept.fact_type), concept.code, concept.unit, "Версия " + concept.version].filter(Boolean).join(" · ")}
        </Text>
        <Text fw={600}>{concept.label}</Text>
      </Stack>
      {restore ? <Text size="sm">Название из версии {restore.version} будет опубликовано как новая версия — <b>{restore.label}</b></Text> :
        <TextInput autoComplete="off" label="Новое название" required maxLength={120} value={label} disabled={busy}
          onChange={event => {
            setLabel(event.currentTarget.value);
            setChecked(false);
            preview.reset();
            publish.reset();
          }} />}
      <TextInput label="Причина изменения" description="От 3 до 500 знаков, без персональных данных" autoComplete="off"
        required minLength={3} maxLength={500} disabled={busy} value={reason}
        onChange={event => { setReason(event.currentTarget.value); setChecked(false); }} />
      {plan && !stale && <Paper withBorder p="sm">
        <Stack gap="xs">
          <Text size="sm" c="dimmed">Предпросмотр · версия {plan.proposed.version}</Text>
          <Text fw={600}>{plan.proposed.label}</Text>
          <Text size="sm">Код, единица и расчёты сохранятся. Исходное название останется доступно для поиска и распознавания.</Text>
          {concept.original_label !== concept.label && <Text size="sm">
            Действующее название останется в истории. Для его распознавания после замены предложите синоним.
          </Text>}
          <Text size="sm">Связанные синонимы сохранятся. Утверждено — {plan.approved_aliases}, на проверке — {plan.pending_aliases}.</Text>
        </Stack>
      </Paper>}
      {stale && <Alert color="orange">Название уже изменили. Сверьте черновик с действующей версией и повторите предпросмотр.</Alert>}
      {error && <Alert color="red" title={preview.error ? "Не удалось проверить название" : "Не удалось опубликовать версию"}>
        {error.message}
        {error instanceof ApiError && error.status === 409 &&
          <Button size="xs" variant="default" display="block" mt="xs" onClick={() => void refreshTerminology(client)}>
            Обновить словарь
          </Button>}
      </Alert>}
      {plan && !stale && <>
        <Alert color="orange">Новая версия станет общей для всех врачей. Если меняется клинический смысл, предложите отдельное понятие.</Alert>
        <Checkbox label="Подтверждаю, что смысл понятия сохранён и персональных данных нет" checked={checked}
          disabled={busy} onChange={event => setChecked(event.currentTarget.checked)} />
      </>}
      <Group justify="flex-end">
        <Button variant="default" disabled={busy} onClick={close}>Отмена</Button>
        {plan && !stale
          ? <Button disabled={!checked || reason.trim().length < 3 || !changed} loading={publish.isPending}
            onClick={() => publishOnce()}>Опубликовать версию</Button>
          : <Button disabled={!changed || publish.isPending} loading={preview.isPending}
            onClick={() => { publish.reset(); setChecked(false); preview.mutate(); }}>Предпросмотр</Button>}
      </Group>
    </Stack>
  );
}
