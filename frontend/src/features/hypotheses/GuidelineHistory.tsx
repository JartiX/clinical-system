import { Alert, Badge, Button, Group, Loader, Menu, Modal, Paper, Stack, Text } from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { IconDownload } from "@tabler/icons-react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useIsMobile } from "../../lib/useIsMobile";
import { plural } from "../../lib/format";
import { downloadEdition, getHistory, historyKey, publicationDate, type GuidelinePublication } from "./guidelineDocuments";
import styles from "./GuidelineEditor.module.css";

type ExportProps = { editionId: string; code: string; format: "csv" | "json"; menu?: boolean };

export function ExportEdition({ editionId, code, format, menu = false }: ExportProps) {
  const download = useMutation({
    mutationKey: ["guideline-export", editionId, format],
    mutationFn: () => downloadEdition(editionId, code, format),
    onError: (error) => notifications.show({ color: "red", title: code + " · " + format.toUpperCase(), message: error.message }),
  });
  if (menu) return (
    <Menu.Item leftSection={<IconDownload size={15} />} disabled={download.isPending} onClick={() => download.mutate()}>
      Скачать {format.toUpperCase()}
    </Menu.Item>
  );
  return (
    <Button
      variant="default"
      size="xs"
      leftSection={<IconDownload size={15} />}
      loading={download.isPending}
      onClick={() => download.mutate()}
    >
      Скачать {format.toUpperCase()}
    </Button>
  );
}

const publicationLabels = {
  initial: "Первичная загрузка",
  import: "Новая редакция",
  edit: "Исправление распознавания",
  restore: "Восстановление редакции",
};

type HistoryProps = {
  code: string;
  title: string;
  close: () => void;
  openEdition: (publication: GuidelinePublication) => void;
  restoreEdition?: (publication: GuidelinePublication) => void;
};

export function GuidelineHistoryDialog({ code, title, close, openEdition, restoreEdition }: HistoryProps) {
  const mobile = useIsMobile();
  const history = useQuery({ queryKey: historyKey(code), queryFn: () => getHistory(code) });
  return (
    <Modal
      opened
      size="xl"
      fullScreen={mobile}
      onClose={close}
      title="История публикаций"
      classNames={{ title: styles.dialogTitle }}
      closeButtonProps={{ "aria-label": "Закрыть историю публикаций" }}
    >
      <Stack gap="sm" className={styles.wrap}>
        <div>
          <Text c="dimmed" size="xs">{code}</Text>
          <Text fw={650}>{title}</Text>
        </div>
        {history.isError ? (
          <Alert color="red" title={history.error.message}>
            <Button size="xs" variant="default" mt="xs" onClick={() => void history.refetch()}>Повторить</Button>
          </Alert>
        ) : !history.data ? <Loader size="sm" /> : history.data.publications.length === 0 ? (
          <Text size="sm" c="dimmed">Публикаций пока нет.</Text>
        ) : history.data.publications.map((entry) => (
          <Paper withBorder p="sm" key={entry.id}>
            <Stack gap={6}>
              <Group gap="xs">
                <Text fw={650}>{entry.version}</Text>
                {entry.is_current && <Badge variant="light" color="teal">Действующая</Badge>}
              </Group>
              {entry.title !== title && <Text size="sm">{entry.title}</Text>}
              <Text c="dimmed" size="sm">
                {[
                  publicationLabels[entry.kind],
                  entry.created_at && publicationDate(entry.created_at),
                  entry.author,
                  plural(entry.count, "пункт", "пункта", "пунктов"),
                ].filter(Boolean).join(" · ")}
              </Text>
              {entry.reason && <Text size="sm" className={styles.preserved}>{entry.reason}</Text>}
              <Group gap="xs" mt={4}>
                <Button variant="light" size="xs" onClick={() => openEdition(entry)}>Открыть пункты</Button>
                <ExportEdition editionId={entry.edition_id} code={code} format="csv" />
                {restoreEdition && (
                  <>
                    <ExportEdition editionId={entry.edition_id} code={code} format="json" />
                    {entry.edition_id !== history.data.previous && (
                      <Button variant="subtle" size="xs" onClick={() => restoreEdition(entry)}>Сверить и восстановить</Button>
                    )}
                  </>
                )}
              </Group>
            </Stack>
          </Paper>
        ))}
      </Stack>
    </Modal>
  );
}
