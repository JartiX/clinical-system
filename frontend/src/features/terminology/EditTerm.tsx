import { useSingleAction } from "../../lib/useSingleAction";
import { Alert, Badge, Button, Checkbox, Group, Loader, Modal, Paper, Stack, Text, TextInput } from "@mantine/core";
import { useTermNotice } from "./notice";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { ApiError, enc, http } from "../../api/client";
import { formatDateTime } from "../../lib/format";
import { useIsMobile } from "../../lib/useIsMobile";
import { useUser } from "../access/session";
import { importsKey } from "./csv";
import {
  type Proposal, codeFields, factTypeLabel, generatedCode, refreshTerminology, statuses, terminologyUrl,
} from "./terminology";

export function EditTerm({ entry, onSaved }: { entry: Proposal; onSaved?: () => void }) {
  const [dialog, open] = useState<"history" | "edit" | null>(null);
  const user = useUser();
  const editable = (entry.status === "pending" && entry.created_by === user.login && (!entry.edited_by || entry.edited_by === user.login)) ||
    (user.role === "expert" && (entry.status === "pending" || entry.status === "approved"));
  return (
    <Group gap={4}>
      <Button variant="subtle" color="gray" size="xs" onClick={() => open("history")}>
        Версии · {entry.version}
      </Button>
      {editable && <Button variant="light" size="xs" onClick={() => open("edit")}>Изменить</Button>}
      {dialog && <Editor entry={entry} history={dialog === "history"} close={() => open(null)} onSaved={onSaved} />}
    </Group>
  );
}

function Editor({ entry, history, close, onSaved }: {
  entry: Proposal; history: boolean; close: () => void; onSaved?: () => void;
}) {
  const mobile = useIsMobile();
  const client = useQueryClient();
  const notify = useTermNotice();
  const [snapshot] = useState(entry);
  const url = terminologyUrl + "/" + enc(snapshot.id);
  const versions = useQuery({
    queryKey: ["termVersions", snapshot.id, snapshot.version],
    queryFn: () => http.get<Proposal[]>(url + "/versions"),
    enabled: history,
  });
  const [label, setLabel] = useState(snapshot.alias ?? snapshot.label);
  const [code, setCode] = useState(snapshot.code ?? "");
  const [unit, setUnit] = useState(snapshot.unit ?? "");
  const [checked, setChecked] = useState(false);
  const draft = snapshot.status === "pending";
  const attributes = draft && !snapshot.alias;
  const internal = generatedCode(snapshot.code);
  const codeField = codeFields[snapshot.fact_type];
  const editCode = attributes && !internal && (!!codeField || !!snapshot.code);
  const editUnit = attributes && snapshot.fact_type === "measurement";
  const changed = label.trim() !== (snapshot.alias ?? snapshot.label) ||
    code.trim() !== (snapshot.code ?? "") || unit.trim() !== (snapshot.unit ?? "");
  const refresh = () => {
    void refreshTerminology(client);
    void client.invalidateQueries({ queryKey: importsKey });
  };
  const mutation = useMutation({
    mutationFn: () => http.post(url + "/edit", {
      version: snapshot.version,
      label: label.trim(),
      ...(editCode && code.trim() !== (snapshot.code ?? "") ? { code: code.trim() || null } : {}),
      ...(editUnit && unit.trim() !== (snapshot.unit ?? "") ? { unit: unit.trim() || null } : {}),
    }),
    onSuccess: () => {
      refresh();
      notify({ color: "teal", message: draft ? "Предложение обновлено" : "Новая версия опубликована" });
      close();
      onSaved?.();
    },
    onError: (error) => { if (error instanceof ApiError && error.status === 409) refresh(); },
  });
  const mutationOnce = useSingleAction(mutation);
  const stale = snapshot.version !== entry.version;
  const changedInput = () => {
    setChecked(false);
    if (mutation.error instanceof ApiError && mutation.error.status === 422) mutation.reset();
  };
  const canSubmit = checked && changed && !!label.trim() && !stale && !mutation.isPending;
  return (
    <Modal opened fullScreen={mobile} size="lg" closeButtonProps={{ "aria-label": "Закрыть" }}
      title={history ? "История записи" : draft ? "Изменить предложение" : "Изменить опубликованную запись"}
      onClose={() => !mutation.isPending && close()}>
      {history ? (
        <Stack gap="xs" style={{ overflowWrap: "anywhere" }}>
          {versions.isLoading && <Loader size="sm" />}
          {versions.error && <Alert color="red">{versions.error.message}</Alert>}
          {versions.data?.map(item => (
            <Paper key={item.version} withBorder p="sm">
              <Stack gap={5}>
                <Group gap="xs">
                  <Text size="sm" fw={600}>Версия {item.version}</Text>
                  <Badge color={statuses[item.status].color} variant="light">{statuses[item.status].label}</Badge>
                  {item.line && <Text size="xs" c="dimmed">CSV · строка {item.line}</Text>}
                </Group>
                <Text fw={600}>{item.alias ?? item.label}</Text>
                {item.alias && <Text size="sm">Синоним понятия «{item.label}»</Text>}
                <Text size="sm">{[factTypeLabel(item.fact_type), !generatedCode(item.code) && item.code, item.unit].filter(Boolean).join(" · ")}</Text>
                <Text c="dimmed" size="xs">
                  {item.updated_by || item.reviewed_by || item.created_by} · {formatDateTime(item.updated_at || item.reviewed_at || item.created_at)}
                </Text>
              </Stack>
            </Paper>
          ))}
        </Stack>
      ) : (
        <form autoComplete="off" onSubmit={(event) => { event.preventDefault(); if (canSubmit) mutationOnce(); }}>
          <Stack style={{ overflowWrap: "anywhere" }}>
            <Text size="sm" c="dimmed">
              {[factTypeLabel(snapshot.fact_type), !attributes && !internal && snapshot.code, !attributes && snapshot.unit]
                .filter(Boolean).join(" · ")}
            </Text>
            <Text fw={600}>{snapshot.alias ?? snapshot.label}</Text>
            {snapshot.alias && <Text size="sm">Синоним понятия «{snapshot.label}»</Text>}
            {!draft && <Alert color="orange" title="Изменение общего словаря">
              После публикации прежняя формулировка останется в истории. Если нужно распознавать оба варианта, добавьте синоним.
              {!snapshot.alias && " Связанные синонимы сохранятся. Код и единица закреплены за понятием."}
              {" "}Проверенные записи в картах сохранятся.
            </Alert>}
            <TextInput label={snapshot.alias ? "Формулировка синонима" : "Название понятия"} value={label}
              required maxLength={120} disabled={mutation.isPending}
              onChange={(e) => { setLabel(e.currentTarget.value); changedInput(); }} />
            {editCode && <TextInput label={snapshot.code?.startsWith("local:") ? "Локальный код" : codeField?.label ?? "Код"}
              value={code} maxLength={128} placeholder="Необязательно"
              disabled={mutation.isPending} onChange={(e) => { setCode(e.currentTarget.value); changedInput(); }} />}
            {editUnit && <TextInput label="Единица измерения" value={unit} maxLength={32}
              disabled={mutation.isPending} onChange={(e) => { setUnit(e.currentTarget.value); changedInput(); }} />}
            {attributes && <Text size="xs" c="dimmed">Изменения относятся и к ожидающим проверки синонимам этого понятия.</Text>}
            <Checkbox label={code.trim() && !internal ? "Проверил смысл, код и отсутствие персональных данных" : "Проверил смысл и отсутствие персональных данных"}
              disabled={mutation.isPending} checked={checked} onChange={(e) => setChecked(e.currentTarget.checked)} />
            {stale && <Alert color="orange">Запись уже изменилась. Откройте актуальную версию.</Alert>}
            {mutation.error && <Alert color="red">{mutation.error.message}</Alert>}
            <Group justify="flex-end">
              <Button variant="default" disabled={mutation.isPending} onClick={close}>Отмена</Button>
              <Button type="submit" disabled={!canSubmit} loading={mutation.isPending}>
                {draft ? "Сохранить правку" : "Опубликовать версию"}
              </Button>
            </Group>
          </Stack>
        </form>
      )}
    </Modal>
  );
}
