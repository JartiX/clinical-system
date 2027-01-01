import { Alert, Button, Checkbox, FileInput, Group, Loader, Modal, Stack, Text } from "@mantine/core";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { plural } from "../../lib/format";
import { useIsMobile } from "../../lib/useIsMobile";
import { checksKey, runCheck, scanConsent, useGuidelineChecks } from "./guidelineChecks";
import { draftsKey, getDraft, getEdition, previewFile, type GuidelineDocument, type PdfIssue } from "./guidelineDocuments";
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
      if (request.type === "proof") return getEdition(request.id);
      const draft = await getDraft(request.id);
      if (draft.version !== request.version) throw new Error("Черновик изменился. Откройте его заново из списка черновиков.");
      return draft;
    },
  });
  if (!existing && target.data) {
    return <CheckUpload document={target.data.document} issues={target.data.pdf_issues}
      request={request} original={original} close={close} openCheck={openCheck} />;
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

const reasons = {
  missing: "Возможно, пропущен пункт",
  source: "Не удалось определить раздел",
  boundary: "Нужно уточнить границы пункта или комментария",
  metadata: "Не удалось прочитать УУР или УДД",
  unreadable: "Нет читаемого текстового слоя",
};

export function PdfWarnings({ issues, openPage }: { issues: PdfIssue[]; openPage?: (page: number) => void }) {
  const [shown, setShown] = useState(5);
  if (!issues.length) return null;
  return <Alert color="orange" title={"При разборе PDF осталось " + plural(issues.length, "замечание", "замечания", "замечаний")}>
    <Text size="sm">В черновик могли попасть не все сведения. Сверьте эти места с оригиналом.</Text>
    <Stack gap={6} mt={6}>
      {issues.slice(0, shown).map(({ page, reason, quote }, index) => (
        <div key={index}>
          <Group gap={6}>
            {openPage ? <Button size="compact-xs" color="orange" variant="light" onClick={() => openPage(page)}>
              Страница {page}
            </Button> : <Text size="sm" fw={600}>С. {page}</Text>}
            <Text size="sm">{reasons[reason]}</Text>
          </Group>
          {quote && <details>
            <summary style={{ cursor: "pointer" }}>Фрагмент из PDF</summary>
            <Text size="sm" mt={4}>{quote}</Text>
          </details>}
        </div>
      ))}
      {shown < issues.length && <Button variant="subtle" size="xs" onClick={() => setShown(n => n + 10)}>
        Ещё замечания ({issues.length - shown})
      </Button>}
    </Stack>
  </Alert>;
}

type UploadProps = Actions & { document: GuidelineDocument; issues?: PdfIssue[] } & (
  | { request: Target; form?: never; skip?: never; openDraft?: never }
  | { request?: never; form: FormData; skip: (pdf: File | null) => void; openDraft: (id: string) => void }
);

export function CheckUpload({ document: doc, issues = [], original, form, request, skip, openDraft, openCheck, close }: UploadProps) {
  const mobile = useIsMobile();
  const client = useQueryClient();
  const checks = useGuidelineChecks(true);
  const config = checks.data;
  const [pdf, setPdf] = useState(original ?? null);
  const [preview, setPreview] = useState<number | null>(null);
  const missingLevels = doc.items.filter(item => item.udd === "not_stated");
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
        <PdfWarnings issues={issues} openPage={stored ? setPreview : undefined} />
        {missingLevels.length > 0 && <Alert color="orange" title="В тексте не найден УДД">
          <Text size="sm">{missingLevels.map(item => item.id + " (с. " + item.page + ")").join(", ")}.</Text>
          <Text size="sm">Проверьте подписи в оригинале. Перед публикацией подтвердите отсутствие уровня или укажите его по подлиннику.</Text>
        </Alert>}
        {stored && request ? <>
          <Group gap="xs" justify="space-between">
            <Text size="sm" fw={600}>Оригинал сохранён · {doc.source_file}</Text>
            <Button size="compact-xs" variant="subtle" onClick={() => setPreview(preview ? null : 1)}>
              {preview ? "Скрыть оригинал" : "Посмотреть оригинал"}
            </Button>
          </Group>
          {preview && <OriginalPages key={preview} stored report={{ id: request.id, pages: doc.pages }} start={preview} end={preview} />}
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
