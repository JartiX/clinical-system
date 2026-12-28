import { Alert, Button, FileButton, Group, Modal, Stack, Text } from "@mantine/core";
import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { http } from "../../api/client";
import { useIsMobile } from "../../lib/useIsMobile";
import { endpoint, statusLabels, values, type Hypothesis, type Decision } from "./board";
import type { Draft } from "./Editor";

type Props = {
  code: string;
  board: Hypothesis[];
  drafts: Record<string, Draft>;
  update: (id: string, value: Draft) => void;
  reload: () => void;
};
type RecordToCheck = Decision & { id: string; version: number };
type Preview = { drafts: RecordToCheck[]; unchanged: number };

export function Transfer({ code, board, drafts, update, reload }: Props) {
  const [opened, setOpened] = useState(false);
  const mobile = useIsMobile();
  const download = useMutation({
    mutationFn: async () => {
      const result = await http.post<{ hypotheses: RecordToCheck[] }>(endpoint(code) + "/export");
      const a = document.createElement("a");
      a.href = URL.createObjectURL(new Blob([JSON.stringify(result, null, 2)], { type: "application/json" }));
      a.download = "hypotheses.json";
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 1000);
      return result.hypotheses.length;
    },
  });
  const upload = useMutation({
    mutationFn: async (file: File) => {
      if (file.size > 32 * 1024 * 1024) throw Error("Размер файла превышает 32 МиБ");
      let obj;
      try {
        obj = JSON.parse(await file.text());
      } catch {
        throw Error("Не удалось прочитать файл JSON");
      }
      if (obj?.format !== "clinical.hypotheses.v1" || !Array.isArray(obj?.hypotheses))
        throw Error("Ожидается файл гипотез этой системы");
      return http.post<Preview>(endpoint(code) + "/import", obj);
    },
    onSettled: reload,
  });
  const rows = upload.data?.drafts ?? [];
  const eligible = rows.filter(
    (h) => !drafts[h.id] && board.some((b) => b.id === h.id && b.version === h.version && !b.needs_review),
  );
  const pending = upload.isPending || download.isPending;
  return (
    <>
      <Button
        size="sm"
        variant="subtle"
        onClick={() => {
          upload.reset();
          download.reset();
          setOpened(true);
        }}
      >
        Перенос JSON
      </Button>
      <Modal
        title="Перенос гипотез"
        opened={opened}
        fullScreen={mobile}
        onClose={() => !pending && setOpened(false)}
        closeButtonProps={{ "aria-label": "Закрыть" }}
      >
        <Stack gap="sm" style={{ overflowWrap: "anywhere" }}>
          <Text fw={600}>Выгрузка актуальных версий</Text>
          <Text size="sm">
            В файл войдут сохранённые гипотезы без устаревших ссылок. Текст и обоснования могут содержать сведения о
            пациенте. Храните файл в защищённом месте.
          </Text>
          <Button
            variant="light"
            onClick={() => download.mutate()}
            loading={download.isPending}
            disabled={pending || !board.some((row) => !row.needs_review)}
          >
            Скачать гипотезы
          </Button>
          {download.data && (
            <Text size="sm" c="teal">
              Выгружено · {download.data}
            </Text>
          )}
          {download.error && <Alert color="red">{download.error.message}</Alert>}
          <Text fw={600}>Загрузка правок</Text>
          <Text size="sm">
            Подходит выгрузка из этой карты с такими же версиями. Подтвердите каждую правку в редакторе. Новые основания
            выбираются только в приложении.
          </Text>
          <FileButton accept=".json,application/json" onChange={(file) => file && upload.mutate(file)}>
            {(props) => (
              <Button variant="default" disabled={pending} loading={upload.isPending} {...props}>
                Выбрать файл
              </Button>
            )}
          </FileButton>
          {upload.error && <Alert color="red">{upload.error.message}</Alert>}
          {upload.data && (
            <>
              <Text size="sm">
                Без изменений · {upload.data.unchanged}. Уже есть черновик или версия изменилась ·{" "}
                {rows.length - eligible.length}.
              </Text>
              {eligible.map((r) => (
                <Text key={r.id} size="sm">
                  {r.title} · {statusLabels[r.status]}
                </Text>
              ))}
              {!!eligible.length && (
                <Button
                  onClick={() => {
                    for (const entry of eligible) {
                      const base = board.find((row) => row.id === entry.id);
                      if (base) update(base.id, { base, value: values(entry) });
                    }
                    setOpened(false);
                  }}
                >
                  В черновики · {eligible.length}
                </Button>
              )}
            </>
          )}
          <Group justify="end">
            <Button variant="default" disabled={pending} onClick={() => setOpened(false)}>
              Закрыть
            </Button>
          </Group>
        </Stack>
      </Modal>
    </>
  );
}
