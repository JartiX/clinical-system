import { Alert, Button, Checkbox, FileInput, Group, Loader, Modal, Stack, Text } from "@mantine/core";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { plural } from "../../lib/format";
import { useIsMobile } from "../../lib/useIsMobile";
import { checksKey, runCheck, scanConsent, useGuidelineChecks } from "./guidelineChecks";
import { draftsKey, getDraft, getEdition, previewFile, type GuidelineDocument } from "./guidelineDocuments";
import { FileName } from "./GuidelineFields";
import { OriginalPages } from "./OriginalPages";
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
  | { request: Target; form?: never; skip?: never; openDraft?: never }
  | { request?: never; form: FormData; skip: (pdf: File | null) => void; openDraft: (id: string) => void }
);

export function CheckUpload({ document: doc, original, form, request, skip, openDraft, openCheck, close }: UploadProps) {
  const mobile = useIsMobile();
  const client = useQueryClient();
  const checks = useGuidelineChecks(true);
  const config = checks.data;
  const [pdf, setPdf] = useState(original ?? null);
  const [preview, setPreview] = useState(false);
  const stored = !!request && !!config?.originals?.includes(request.id);
  const available = stored || !!pdf;
  const [confirmed, setConfirmed] = useState<string | null>(null);
  const ready = !!config?.route && !!config.revision && !checks.isError;
  const consent = ready && confirmed === config.revision;
  const start = useMutation({
    mutationFn: async (mode: "check" | "save") => {
      if (!available || (mode === "check" && !consent)) throw new Error("Подтвердите сверку с оригиналом.");
      if (request) {
        return runCheck(request.type === "proof"
          ? { edition_id: request.id }
          : { draft_id: request.id, draft_version: request.version }, stored ? null : pdf, config!);
      }
      const body = new FormData();
      form.forEach((value, key) => body.set(key, value));
      body.set("public_pdf", "true");
      if (mode === "save") body.set("keep_original", "true");
      else body.set("check_revision", confirmed!);
      if (!original && pdf) body.set("original_pdf", pdf);
      const { check, draft_id } = await previewFile(body);
      if (mode === "save" && draft_id) return draft_id;
      if (!check) throw new Error("Сервер не вернул сведения о сверке. Проверьте список черновиков.");
      return check;
    },
    onSuccess: check => {
      void client.invalidateQueries({ queryKey: checksKey });
      void client.invalidateQueries({ queryKey: draftsKey });
      if (typeof check === "string") openDraft?.(check);
      else openCheck(check.id, request?.point);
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
        {stored && request ? <>
          <Group gap="xs" justify="space-between">
            <Text size="sm" fw={600}>Оригинал сохранён · {doc.source_file}</Text>
            <Button size="compact-xs" variant="subtle" onClick={() => setPreview(!preview)}>
              {preview ? "Скрыть оригинал" : "Посмотреть оригинал"}
            </Button>
          </Group>
          {preview && <OriginalPages stored report={{ id: request.id, pages: doc.pages }} start={1} end={1} />}
        </>
          : form && original ? <Text size="sm">Оригинал · {original.name}</Text> : (<>
          {request && <Text size="sm">Сохранена только разметка. Для сравнения с печатным текстом один раз приложите PDF этой редакции.</Text>}
          <FileInput label="Оригинал рекомендации в PDF" placeholder="Выберите PDF" accept=".pdf" clearable
            clearButtonProps={{ "aria-label": "Убрать оригинал" }} classNames={{ input: styles.fileInput }}
            valueComponent={FileName} value={pdf} disabled={start.isPending}
            onChange={value => { setPdf(value); setConfirmed(null); start.reset(); }} />
        </>)}
        {ready ? (
          <>
            <Text size="sm">
              Модель сверит пункты со всеми страницами PDF в фоне. Предложения появятся в отчёте. Решение по каждой правке принимаете вы.
            </Text>
            <Alert color={config.route === "openrouter" ? "orange" : "blue"}>
              {config.route === "openrouter"
                ? "Изображения страниц и текст пунктов будут отправлены через OpenRouter. Запросы оплачиваются по тарифу модели."
                : "Изображения страниц и текст пунктов получит локальная модель."}
              {!stored && " Оригинал PDF сохранится на сервере."}{form && " Редакция сохранится в черновиках."}
              {" "}{scanConsent}
            </Alert>
            <Checkbox disabled={!available || start.isPending} checked={consent}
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
          <Button disabled={!available || !consent || start.isPending} loading={start.isPending && start.variables === "check"} onClick={() => start.mutate("check")}>Запустить сверку</Button>
          {skip && <Button variant="default" disabled={start.isPending} loading={start.isPending && start.variables === "save"}
            onClick={() => pdf ? start.mutate("save") : skip(null)}>Открыть без сверки</Button>}
        </Group>
        {skip && <Text size="xs" c="dimmed">{pdf ? "Без сверки публичный PDF сохранится в личном черновике. Модель не вызывается." : "PDF можно приложить позже из сохранённого черновика или библиотеки."}</Text>}
      </Stack>
    </Modal>
  );
}
