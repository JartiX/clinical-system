import { Alert, Button, Code, Group, Modal, Stack, Text, TextInput, Textarea } from "@mantine/core";
import { IconAlertTriangle } from "@tabler/icons-react";
import { useState, type ReactNode } from "react";
import { useDeleteFile, useRestoreFile, useRetractFile } from "../../api/queries";
import type { SourceFileRow } from "../../api/types";
import { useSingleAction } from "../../lib/useSingleAction";
import { useIsMobile } from "../../lib/useIsMobile";

interface Props {
  file: SourceFileRow;
  onClose: () => void;
  saved: (message: string) => void;
}

function ActionModal(props: { title: string; onClose: () => void; pending: boolean; error: Error | null; children: ReactNode }) {
  const mobile = useIsMobile();
  return (
    <Modal opened onClose={() => !props.pending && props.onClose()} title={props.title} fullScreen={mobile} size="lg"
      closeButtonProps={{ disabled: props.pending }}>
      {props.error && <Alert mb="sm" color="red" title="Не получилось">{props.error.message}</Alert>}
      <fieldset disabled={props.pending} inert={props.pending} style={{ border: 0, padding: 0, margin: 0, minWidth: 0 }}>
        {props.children}
      </fieldset>
    </Modal>
  );
}

export function RetractFileModal({ file, onClose, saved }: Props) {
  const retract = useRetractFile();
  const [reason, setReason] = useState("");
  const run = useSingleAction(retract, file.id);
  const submit = () => run({ id: file.id, reason }, {
    onSuccess: () => saved(`Файл «${file.file_name}» отозван`),
  });
  return (
    <ActionModal title="Отозвать файл" onClose={onClose} pending={retract.isPending} error={retract.error}>
      <Stack>
        <Text>
          Из системы уберётся всё, что получено из файла <b>«{file.file_name}»</b>: документов —{" "}
          {file.documents_current}
          {file.facts_current ? `, измерений — ${file.facts_current}` : ""}. Файл останется в истории, его можно будет
          вернуть.
        </Text>
        <Textarea
          label="Причина"
          placeholder="Например: файл другого пациента"
          value={reason}
          onChange={(e) => setReason(e.currentTarget.value)}
          autosize
          minRows={2}
          required
          data-autofocus
        />
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Отмена
          </Button>
          <Button onClick={submit} loading={retract.isPending} disabled={!reason.trim()}>
            Отозвать
          </Button>
        </Group>
      </Stack>
    </ActionModal>
  );
}

export function RestoreFileModal({ file, onClose, saved }: Props) {
  const restore = useRestoreFile();
  const run = useSingleAction(restore, file.id);
  const submit = () => run(file.id, {
    onSuccess: () => saved(`Файл «${file.file_name}» снова используется`),
  });
  return (
    <ActionModal title="Вернуть файл" onClose={onClose} pending={restore.isPending} error={restore.error}>
      <Stack>
        <Text>
          Документы и измерения из файла <b>«{file.file_name}»</b> снова станут текущими. Если за это время появилась
          более новая версия того же документа, она останется на месте.
        </Text>
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Отмена
          </Button>
          <Button onClick={submit} loading={restore.isPending}>
            Вернуть
          </Button>
        </Group>
      </Stack>
    </ActionModal>
  );
}

export function DeleteFileModal({ file, onClose, saved }: Props) {
  const remove = useDeleteFile();
  const [reason, setReason] = useState("");
  const [confirm, setConfirm] = useState("");
  const run = useSingleAction(remove, file.id);
  const submit = () => run({ id: file.id, reason, confirmName: confirm }, {
    onSuccess: () => saved(`Файл «${file.file_name}» удалён`),
  });
  return (
    <ActionModal title="Удалить файл безвозвратно" onClose={onClose} pending={remove.isPending} error={remove.error}>
      <Stack>
        <Alert color="red" variant="light" icon={<IconAlertTriangle />}>
          Файл и всё, что из него получено, будут стёрты без возможности восстановления. В истории останется только
          запись «файл удалён» с причиной. Используйте для данных, которые не должны храниться в этой карте, например
          для файла другого человека. Если файл просто лишний, лучше отозвать его.
        </Alert>
        <Textarea
          label="Причина"
          placeholder="Например: файл другого пациента"
          value={reason}
          onChange={(e) => setReason(e.currentTarget.value)}
          autosize
          minRows={2}
          required
        />
        <TextInput
          label={
            <>
              Для подтверждения введите имя файла: <Code>{file.file_name}</Code>
            </>
          }
          value={confirm}
          onChange={(e) => setConfirm(e.currentTarget.value)}
          autoComplete="off"
        />
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Отмена
          </Button>
          <Button
            color="red"
            onClick={submit}
            loading={remove.isPending}
            disabled={!reason.trim() || confirm !== file.file_name}
          >
            Удалить безвозвратно
          </Button>
        </Group>
      </Stack>
    </ActionModal>
  );
}
