import { Alert, Button, Checkbox, FileInput, Group, Modal, Pagination, Stack, Text, TextInput } from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { http } from "../../api/client";
import { useIsMobile } from "../../lib/useIsMobile";
import { useUser } from "../access/session";
import { type Guideline } from "./board";
import { Passage } from "./Guidelines";

type Document = {
  id: string;
  version: string;
  title: string;
  source_file: string;
  items: (Guideline & { id: string })[];
};
type Preview = { document: Document; previous: string | null };

export function ImportGuidelines() {
  const [opened, setOpened] = useState(false);
  const user = useUser();
  if (user.role !== "expert") return null;
  return (
    <>
      <Button onClick={() => setOpened(true)}>Загрузить редакцию</Button>
      {opened && <Upload close={() => setOpened(false)} />}
    </>
  );
}

function Upload({ close }: { close: () => void }) {
  const [file, setFile] = useState<File | null>(null);
  const [verified, setVerified] = useState(false);
  const [page, setPage] = useState(1);
  const mobile = useIsMobile();
  const client = useQueryClient();
  const pdf = file?.name.toLowerCase().endsWith(".pdf");
  const check = useMutation({
    mutationFn: (form: FormData) => http.postForm<Preview>("/api/guidelines/preview", form),
  });
  const publish = useMutation({
    mutationFn: (body: Preview) =>
      http.post<{ changed: boolean; count: number }>("/api/guidelines/import", { ...body, verified }),
    onSuccess: (result) => {
      void client.invalidateQueries({ queryKey: ["guidelines"] });
      void client.invalidateQueries({ queryKey: ["patient"] });
      notifications.show({
        color: "teal",
        message: result.changed ? "Редакция загружена. Пунктов " + result.count : "Эта редакция уже загружена",
      });
      close();
    },
  });
  const preview = check.data;
  const doc = preview?.document;
  const current = doc?.items[page - 1];
  const pending = check.isPending || publish.isPending;
  return (
    <Modal
      opened
      size="xl"
      fullScreen={mobile}
      title="Новая редакция рекомендации"
      onClose={() => !pending && close()}
      closeButtonProps={{ "aria-label": "Закрыть" }}
    >
      {preview && doc && current ? (
        <Stack>
          <Alert color={preview.previous ? "orange" : "blue"}>
            {preview.previous
              ? "При смене редакции прежние ссылки сохранятся. Связанные гипотезы потребуют пересмотра."
              : "Проверьте текст, страницы, уровни и комментарии до публикации."}
          </Alert>
          <Text fw={600}>
            Пункт {page} из {doc.items.length}
          </Text>
          <Pagination size="sm" total={doc.items.length} value={page} siblings={0} onChange={setPage} />
          <Passage
            item={{
              ...current,
              title: doc.title,
              source_file: doc.source_file,
              version: doc.version,
              item_id: current.id,
              is_current: true,
            }}
          />
          <Button
            variant="default"
            onClick={() => {
              const a = document.createElement("a");
              a.href = URL.createObjectURL(new Blob([JSON.stringify(doc, null, 2)], { type: "application/json" }));
              a.download = doc.id + ".json";
              a.click();
              setTimeout(() => URL.revokeObjectURL(a.href), 1000);
            }}
          >
            Скачать JSON для вычитки
          </Button>
          <Checkbox
            label="Сверил все пункты с оригиналом и подтверждаю редакцию"
            checked={verified}
            onChange={(e) => setVerified(e.currentTarget.checked)}
          />
          {publish.error && <Alert color="red">{publish.error.message}</Alert>}
          <Group>
            <Button disabled={!verified} loading={publish.isPending} onClick={() => publish.mutate(preview)}>
              Опубликовать редакцию
            </Button>
            <Button
              disabled={pending}
              variant="default"
              onClick={() => {
                check.reset();
                publish.reset();
                setVerified(false);
                setPage(1);
                setFile(null);
              }}
            >
              Другой файл
            </Button>
          </Group>
        </Stack>
      ) : (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (!file) return;
            const form = new FormData(e.currentTarget);
            form.set("file", file);
            check.mutate(form);
          }}
        >
          <Stack>
            <Text size="sm">
              Выберите текстовый PDF или файл пунктов JSON. При разборе PDF может потребоваться ручная правка.
              Загружайте только рекомендации без данных пациентов.
            </Text>
            <FileInput label="Документ" accept=".json,.pdf" value={file} onChange={setFile} disabled={pending} />
            {pdf && (
              <>
                <TextInput
                  name="guideline_code"
                  label="Код документа"
                  placeholder="KR301"
                  required
                  pattern="KR[0-9]{1,12}"
                />
                <TextInput name="title" label="Название рекомендации" required maxLength={512} />
                <TextInput name="version" label="Редакция" placeholder="рубрикатор 301_3" required maxLength={128} />
              </>
            )}
            {check.error && <Alert color="red">{check.error.message}</Alert>}
            <Group>
              <Button type="submit" disabled={!file} loading={check.isPending}>
                Проверить документ
              </Button>
              <Button variant="default" disabled={pending} onClick={close}>
                Отмена
              </Button>
            </Group>
          </Stack>
        </form>
      )}
    </Modal>
  );
}
