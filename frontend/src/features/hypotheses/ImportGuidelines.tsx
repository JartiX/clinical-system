import { Alert, Button, FileInput, Group, Loader, Modal, Paper, Stack, Text, TextInput } from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { IconFilePlus, IconNotebook } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useIsMobile } from "../../lib/useIsMobile";
import { CheckUpload, ExistingProof } from "./CheckUpload";
import { GuidelineCheckDialog } from "./GuidelineCheckDialog";
import { checksKey, checkStatus, useGuidelineChecks } from "./guidelineChecks";
import { useGuidelines } from "./board";
import { GuidelineEditor } from "./GuidelineEditor";
import { FileName } from "./GuidelineFields";
import {
  discardDraft,
  downloadTemplate,
  draftsKey,
  getDraft,
  getDrafts,
  getEdition,
  previewFile,
  publicationDate,
  type EditSession,
  type GuidelineDraftSummary,
} from "./guidelineDocuments";
import styles from "./GuidelineEditor.module.css";

export type GuidelineWorkspaceRequest =
  | { type: "upload" }
  | { type: "drafts" }
  | { type: "draft"; id: string; point?: string; page?: number; split?: { start: number; end: number; text: string } }
  | { type: "proof"; id: string; point?: string }
  | { type: "draftProof"; id: string; version: number; point?: string }
  | { type: "check"; id: string; point?: string }
  | { type: "edit"; id: string; point?: string }
  | { type: "restore"; id: string };

type Props = {
  request: GuidelineWorkspaceRequest | null;
  open: (request: GuidelineWorkspaceRequest | null) => void;
};

export function ImportGuidelines({ request, open }: Props) {
  const [opening, setOpening] = useState(0);
  const mobile = useIsMobile();
  const close = () => open(null);
  const restart = (id: string, point?: string) => {
    setOpening((value) => value + 1);
    open({ type: "edit", id, point });
  };
  const editor = {
    close, restart,
    openDraft: (id: string) => open({ type: "draft", id }),
    openCheck: (id: string, point?: string) => open({ type: "check", id, point }),
    openProof: (id: string, version: number) => open({ type: "draftProof", id, version }),
  };
  return (
    <>
      <Group gap="xs">
        <Button size={mobile ? "xs" : "sm"} variant="default" leftSection={<IconNotebook size={17} />} onClick={() => open({ type: "drafts" })}>
          {mobile ? "Черновики" : "Мои черновики"}
        </Button>
        <Button size={mobile ? "xs" : "sm"} leftSection={<IconFilePlus size={17} />} onClick={() => open({ type: "upload" })}>
          {mobile ? "Новая редакция" : "Загрузить редакцию"}
        </Button>
      </Group>
      {request?.type === "upload" && <Upload {...editor} />}
      {request?.type === "drafts" && <Drafts close={close} open={open} />}
      {request?.type === "check" && <GuidelineCheckDialog key={request.id} id={request.id} point={request.point} open={open} onClose={close} />}
      {(request?.type === "proof" || request?.type === "draftProof") && (
        <ExistingProof key={request.id} request={request} close={close} openCheck={editor.openCheck} />
      )}
      {(request?.type === "edit" || request?.type === "draft" || request?.type === "restore") && (
        <OpenEditor key={request.type + request.id + ":" + opening} request={request} {...editor} />
      )}
    </>
  );
}

type EditorRequest = Extract<GuidelineWorkspaceRequest, { type: "draft" | "edit" | "restore" }>;
type EditorActions = {
  openDraft: (id: string) => void;
  close: () => void;
  restart: (editionId: string, point?: string) => void;
  openCheck: (id: string, point?: string) => void;
  openProof: (id: string, version: number) => void;
};

function Upload(editor: EditorActions) {
  const { close, openCheck } = editor;
  const library = useGuidelines();
  const [file, setFile] = useState<File | null>(null);
  const [manualPdf, setManualPdf] = useState<File | null>();
  const [edition, setEdition] = useState<string>();
  const mobile = useIsMobile();
  const pdf = file?.name.toLowerCase().endsWith(".pdf");
  const preview = useMutation({ mutationFn: previewFile });
  const current = preview.error && pdf && library.data?.find(row =>
    row.is_current && row.guideline_id === preview.variables?.get("guideline_code"));
  const template = useMutation({
    mutationFn: downloadTemplate,
    onError: (error) => notifications.show({ color: "red", message: error.message }),
  });
  if (edition && file) {
    return <ExistingProof request={{ type: "proof", id: edition }} original={file} close={close} openCheck={openCheck} />;
  }
  if (preview.data && file) {
    if (manualPdf === undefined && preview.variables) {
      return <CheckUpload document={preview.data.document} issues={preview.data.pdf_issues} original={pdf ? file : null}
        form={preview.variables} skip={setManualPdf} openDraft={editor.openDraft} close={close} openCheck={openCheck} />;
    }
    const seed: EditSession = {
      ...preview.data,
      original: preview.data.document,
      source_edition: null,
      kind: "import",
      reason: "",
      reviewed_ids: [],
    };
    return <GuidelineEditor seed={seed} originalPdf={manualPdf} {...editor} />;
  }
  return (
    <Modal
      opened
      size="lg"
      fullScreen={mobile}
      title="Загрузить редакцию"
      onClose={() => !preview.isPending && close()}
      classNames={{ title: styles.dialogTitle }}
      closeButtonProps={{ "aria-label": "Закрыть загрузку" }}
    >
      <form onChange={() => { if (preview.error) preview.reset(); }} onSubmit={(event) => {
        event.preventDefault();
        if (!file) return;
        const form = new FormData(event.currentTarget);
        form.set("file", file);
        preview.mutate(form);
      }}>
        <Stack gap="sm" className={styles.wrap}>
          <Text size="sm">
            Выберите текстовый PDF, JSON или CSV с пунктами публичной рекомендации без данных пациентов.
            На следующем шаге можно запустить сверку с PDF или сразу перейти в редактор.
          </Text>
          <FileInput
            label="Файл клинической рекомендации"
            accept=".pdf,.json,.csv"
            placeholder="Выберите файл"
            clearable
            clearButtonProps={{ "aria-label": "Убрать выбранный файл" }}
            classNames={{ input: styles.fileInput }}
            valueComponent={FileName}
            value={file}
            onChange={(value) => { setFile(value); preview.reset(); }}
            disabled={preview.isPending}
          />
          {pdf && (
            <>
              <TextInput disabled={preview.isPending} name="guideline_code" label="Код документа" placeholder="KR301" required pattern="KR[0-9]{1,12}" />
              <TextInput disabled={preview.isPending} name="title" label="Название рекомендации" required maxLength={512} />
              <TextInput disabled={preview.isPending} name="version" label="Официальная редакция" placeholder="рубрикатор 301_3" required maxLength={128} />
            </>
          )}
          {preview.error && <Alert color="red">{preview.error.message}</Alert>}
          {current && (
            <Stack gap="xs" align="start">
              <Text size="sm">Этот PDF можно приложить к действующей редакции {current.guideline_id} · {current.version} без импорта пунктов.</Text>
              <Button variant="light" onClick={() => setEdition(current.edition_id)}>Сверить с редакцией</Button>
            </Stack>
          )}
          <Group gap="xs">
            <Button type="submit" disabled={!file} loading={preview.isPending}>Продолжить</Button>
            <Button variant="default" loading={template.isPending} onClick={() => template.mutate()}>Скачать шаблон CSV</Button>
          </Group>
        </Stack>
      </form>
    </Modal>
  );
}

function Drafts({ close, open }: { close: () => void; open: Props["open"] }) {
  const mobile = useIsMobile();
  const client = useQueryClient();
  const [removing, setRemoving] = useState<GuidelineDraftSummary | null>(null);
  const drafts = useQuery({ queryKey: draftsKey, queryFn: getDrafts });
  const checks = useGuidelineChecks(true);
  const discard = useMutation({
    mutationFn: discardDraft,
    onSuccess: () => {
      setRemoving(null);
      void client.invalidateQueries({ queryKey: draftsKey });
      void client.invalidateQueries({ queryKey: checksKey });
    },
    onError: () => { void drafts.refetch(); },
  });
  return (
    <Modal
      opened
      size="lg"
      fullScreen={mobile}
      title="Мои черновики"
      onClose={() => !discard.isPending && close()}
      classNames={{ title: styles.dialogTitle }}
      closeButtonProps={{ "aria-label": "Закрыть список черновиков" }}
    >
      <Stack gap="sm" className={styles.wrap}>
        {drafts.isError ? (
          <Alert color="red" title={drafts.error.message}>
            <Button size="xs" variant="default" onClick={() => void drafts.refetch()}>Повторить</Button>
          </Alert>
        ) : !drafts.data ? <Loader size="sm" /> : drafts.data.length === 0 ? (
          <Text size="sm" c="dimmed">Черновиков пока нет. Черновик можно сохранить в редакторе и открыть здесь после входа.</Text>
        ) : drafts.data.map((draft) => {
          const check = checks.data?.checks.find(row => row.draft_id === draft.id);
          return (
            <Paper withBorder p="sm" key={draft.id}>
              <Stack gap={6}>
                <Text size="sm" fw={650}>{draft.title}</Text>
                <Text size="xs" c="dimmed">
                  {draft.guideline_id} · {draft.kind === "edit" ? "Исправление" : "Загрузка"} · {publicationDate(draft.updated_at)}
                </Text>
                {check && <Text size="xs" c="dimmed">{checkStatus(check)}</Text>}
                {removing?.id === draft.id && removing.version === draft.version ? (
                  <>
                    <Text size="sm">Удалить этот черновик и сохранённые в нём правки?</Text>
                    {check && !check.edition_id && <Text size="sm">Оригинал PDF и отчёт сверки тоже будут удалены.</Text>}
                    {discard.error && <Alert color="red">{discard.error.message}</Alert>}
                    <Group gap="xs">
                      <Button size="xs" color="red" loading={discard.isPending} onClick={() => discard.mutate(removing)}>Удалить черновик</Button>
                      <Button size="xs" variant="default" disabled={discard.isPending} onClick={() => setRemoving(null)}>Отмена</Button>
                    </Group>
                  </>
                ) : (
                  <Group gap="xs">
                    {removing?.id === draft.id && <Text size="sm" c="orange">Черновик обновлён. Проверьте новую версию.</Text>}
                    <Button size="xs" variant="light" disabled={discard.isPending} onClick={() => open({ type: "draft", id: draft.id })}>Продолжить</Button>
                    <Button size="xs" variant="default" disabled={discard.isPending} onClick={() => open(check
                      ? { type: "check", id: check.id }
                      : { type: "draftProof", id: draft.id, version: draft.version })}>
                      {check ? "Открыть сверку" : "Сверить с PDF"}
                    </Button>
                    <Button size="xs" variant="subtle" color="red" disabled={discard.isPending} onClick={() => {
                      discard.reset();
                      setRemoving(draft);
                    }}>Удалить</Button>
                  </Group>
                )}
              </Stack>
            </Paper>
          );
        })}
      </Stack>
    </Modal>
  );
}

async function loadSession(request: EditorRequest): Promise<EditSession> {
  if (request.type === "draft") {
    const { id, version, updated_at, ...data } = await getDraft(request.id);
    return { ...data, reviewed_ids: data.reviewed_ids ?? [], draft: { id, version, updated_at } };
  }
  const { edition_id, ...preview } = await getEdition(request.id);
  const current = request.type === "restore" && preview.previous && preview.previous !== edition_id
    ? await getEdition(preview.previous)
    : undefined;
  return {
    ...preview,
    original: current?.document ?? preview.document,
    source_edition: edition_id,
    kind: request.type,
    reason: "",
    reviewed_ids: [],
  };
}

function OpenEditor({ request, ...editor }: EditorActions & { request: EditorRequest }) {
  const mobile = useIsMobile();
  const session = useQuery({
    queryKey: ["guideline-editor", request.type, request.id],
    queryFn: () => loadSession(request),
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    gcTime: 0,
  });
  if (session.data) {
    return <GuidelineEditor seed={session.data} initialPoint={request.type === "restore" ? undefined : request.point}
      initialPage={request.type === "draft" ? request.page : undefined}
      initialSplit={request.type === "draft" ? request.split : undefined} {...editor} />;
  }
  return (
    <Modal opened size="lg" fullScreen={mobile} title="Редактор рекомендаций" onClose={editor.close}
      classNames={{ title: styles.dialogTitle }} closeButtonProps={{ "aria-label": "Закрыть редактор" }}>
      {session.error ? (
        <Alert color="red" title={session.error.message}>
          <Button size="xs" variant="default" onClick={() => void session.refetch()}>Повторить</Button>
        </Alert>
      ) : <Loader size="sm" />}
    </Modal>
  );
}
