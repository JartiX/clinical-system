import { Alert, Button, Checkbox, FileInput, Group, Loader, Modal, Stack, Text } from "@mantine/core";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { plural } from "../../lib/format";
import { useIsMobile } from "../../lib/useIsMobile";
import { checksKey, runCheck, useGuidelineChecks } from "./guidelineChecks";
import { draftsKey, getDraft, getEdition, previewFile, type GuidelineDocument } from "./guidelineDocuments";
import { FileName } from "./GuidelineFields";
import type { GuidelineWorkspaceRequest } from "./ImportGuidelines";
import styles from "./GuidelineEditor.module.css";

type Target = Extract<GuidelineWorkspaceRequest, { type: "proof" | "draftProof" }>;
type Actions = {
  original?: File | null;
  close: () => void;
  openCheck: (id: string, point?: string) => void;
};

export function ExistingProof({ request, openCheck, close, original }: Actions & { request: Target }) {
  const mobile = useIsMobile();
  const checks = useGuidelineChecks(true);
  const existing = checks.data?.checks.find(row =>
    (request.type === "proof" ? row.edition_id : row.draft_id) === request.id);
  useEffect(() => {
    if (existing) openCheck(existing.id, request.point);
  }, [existing, openCheck, request.point]);
  const target = useQuery({
    queryKey: ["guideline-proof", request],
    enabled: !!checks.data && !existing,
    gcTime: 0,
    retry: false,
    queryFn: async () => {
      if (request.type === "proof") return (await getEdition(request.id)).document;
      const draft = await getDraft(request.id);
      if (draft.version !== request.version) throw new Error("Черновик изменился. Откройте его заново из списка черновиков.");
      return draft.document;
    },
  });
  if (!existing && target.data) {
    return <CheckUpload document={target.data} request={request} original={original} close={close} openCheck={openCheck} />;
  }
  const error = target.error ?? checks.error;
  return (
    <Modal opened fullScreen={mobile} title="Сверка с PDF" onClose={close} closeButtonProps={{ "aria-label": "Закрыть" }}>
      {error ? <Alert color="red" title={error.message}>
        <Button size="xs" variant="default" onClick={() => void (target.error ? target : checks).refetch()}>Повторить</Button>
      </Alert> : <Loader size="sm" />}
    </Modal>
  );
}

type UploadProps = Actions & { document: GuidelineDocument } & (
  | { request: Target; form?: never; skip?: never }
  | { request?: never; form: FormData; skip: (pdf: File | null) => void }
);

export function CheckUpload({ document: doc, original, form, request, skip, openCheck, close }: UploadProps) {
  const mobile = useIsMobile();
  const client = useQueryClient();
  const checks = useGuidelineChecks(true);
  const config = checks.data;
  const [pdf, setPdf] = useState(original ?? null);
  const [confirmed, setConfirmed] = useState<string | null>(null);
  const ready = !!config?.route && !!config.revision && !checks.isError;
  const consent = ready && confirmed === config.revision;
  const start = useMutation({
    mutationFn: async () => {
      if (!pdf || !consent || !confirmed) throw new Error("Подтвердите сверку с оригиналом.");
      if (request) {
        return runCheck(request.type === "proof"
          ? { edition_id: request.id }
          : { draft_id: request.id, draft_version: request.version }, pdf, config);
      }
      const body = new FormData();
      form.forEach((value, key) => body.set(key, value));
      body.set("public_pdf", "true");
      body.set("check_revision", confirmed);
      if (!original) body.set("original_pdf", pdf);
      const { check } = await previewFile(body);
      if (!check) throw new Error("Сервер не вернул сведения о сверке. Проверьте список черновиков.");
      return check;
    },
    onSuccess: check => {
      void client.invalidateQueries({ queryKey: checksKey });
      void client.invalidateQueries({ queryKey: draftsKey });
      openCheck(check.id, request?.point);
    },
    onError: () => {
      setConfirmed(null);
      void checks.refetch();
    },
  });
  return (
    <Modal opened size="lg" fullScreen={mobile} title="Сверка с PDF" onClose={() => !start.isPending && close()}
      classNames={{ title: styles.dialogTitle }} closeButtonProps={{ "aria-label": "Закрыть сверку" }}>
      <Stack gap="sm" className={styles.wrap}>
        <div>
          <Text fw={650}>{doc.title}</Text>
          <Text size="sm" c="dimmed">{doc.id} · {doc.version} · {plural(doc.pages, "страница", "страницы", "страниц")} · {plural(doc.items.length, "пункт", "пункта", "пунктов")}</Text>
        </div>
        {form && original ? <Text size="sm">Оригинал · {original.name}</Text> : (
          <FileInput label="Оригинал рекомендации в PDF" placeholder="Выберите PDF" accept=".pdf" clearable
            clearButtonProps={{ "aria-label": "Убрать оригинал" }} classNames={{ input: styles.fileInput }}
            valueComponent={FileName} value={pdf} disabled={start.isPending}
            onChange={value => { setPdf(value); setConfirmed(null); start.reset(); }} />
        )}
        {ready ? (
          <>
            <Text size="sm">
              Модель сверит пункты со всеми страницами PDF в фоне. Предложения появятся в отчёте. Решение по каждой правке принимаете вы.
            </Text>
            <Alert color={config.route === "openrouter" ? "orange" : "blue"}>
              {config.route === "openrouter"
                ? "Изображения страниц и текст пунктов будут отправлены через OpenRouter. Запросы оплачиваются по тарифу модели."
                : "Изображения страниц и текст пунктов получит локальная модель."}
              {" "}Оригинал PDF сохранится на сервере вместе с отчётом.{form && " Редакция сохранится в черновиках."}
            </Alert>
            <Checkbox disabled={!pdf || start.isPending} checked={consent}
              onChange={event => setConfirmed(event.currentTarget.checked ? config.revision : null)}
              label="Подтверждаю, что это публичная рекомендация без данных пациентов, и разрешаю сверку всего документа." />
          </>
        ) : checks.isLoading ? <Loader size="sm" /> : (
          <Alert color="orange" title={checks.error?.message ?? "Модель для сверки не настроена"}>
            <Button size="xs" variant="default" loading={checks.isFetching} onClick={() => void checks.refetch()}>Обновить</Button>
          </Alert>
        )}
        {start.error && <Alert color="red">{start.error.message}</Alert>}
        <Group gap="xs">
          <Button disabled={!pdf || !consent} loading={start.isPending} onClick={() => start.mutate()}>Запустить сверку</Button>
          {skip && <Button variant="default" disabled={start.isPending} onClick={() => skip(pdf)}>Открыть без сверки</Button>}
        </Group>
        {skip && <Text size="xs" c="dimmed">Сверку можно запустить позже из сохранённого черновика или библиотеки.</Text>}
      </Stack>
    </Modal>
  );
}
