import {
  Alert, Badge, Button, Checkbox, Group, Menu, Modal, Paper, Progress, Stack, Tabs, Text, Textarea, TextInput, Title,
} from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { IconArrowLeft, IconChevronLeft, IconChevronRight, IconDeviceFloppy, IconDots, IconDownload, IconMinus, IconPlus } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState } from "react";
import { useBlocker, useSearchParams } from "react-router-dom";
import { ApiError } from "../../api/client";
import { plural } from "../../lib/format";
import { useIsCompact, useIsMobile } from "../../lib/useIsMobile";
import { DocumentDifferences, DocumentFields, Difference, EditsPreview, ItemDifferences, ItemFields, ItemReading, OriginalPdf, RemovedItems, useOriginalPdf } from "./GuidelineFields";
import { GuidelinePointList } from "./GuidelinePointList";
import type { Guideline } from "./board";
import {
  changedItemFields, documentDifferences, documentErrors, documentFieldKeys, downloadWorkingCopy, draftsKey, getEdition, getHistory,
  historyKey, publicationDate, publishEdition, saveDraft, type EditSession, type GuidelineDocument, type GuidelineItem,
} from "./guidelineDocuments";
import styles from "./GuidelineEditor.module.css";
import { checksKey, checkStatus, isChecking, useGuidelineChecks } from "./guidelineChecks";
import { OriginalPages } from "./OriginalPages";
import { PdfWarnings } from "./CheckUpload";
import { reportRange, SplitGuidelinePoint, type SplitSelection } from "./SplitGuidelinePoint";

type Props = {
  seed: EditSession;
  originalPdf?: File | null;
  initialPoint?: string;
  initialPage?: number;
  initialSplit?: SplitSelection;
  close: () => void;
  restart: (editionId: string, point?: string) => void;
  openCheck: (id: string, point?: string) => void;
  openProof: (id: string, version: number) => void;
};

const editorTitles = {
  import: "Вычитка новой редакции",
  edit: "Исправить пункт",
  restore: "Сверка для восстановления",
};

type Tab = "fields" | "compare" | "source" | "document";
type Stage = "workspace" | "save" | "publish" | "leave" | "restart";
type ItemAction = "add" | "remove" | "heading";

export function GuidelineEditor({ seed: initial, originalPdf = null, initialPoint, initialPage, initialSplit, close, restart, openCheck, openProof }: Props) {
  // В фоне обновляем историю, но открытая сверка всегда относится к исходному снимку.
  const [seed] = useState(initial);
  const [doc, setDoc] = useState(seed.document);
  const [reason, setReason] = useState(seed.reason);
  const [reviewed, setReviewed] = useState(() => new Set(seed.reviewed_ids));
  const [draft, setDraft] = useState(seed.draft);
  const checks = useGuidelineChecks(!!draft || !!seed.source_edition);
  const originalId = [draft?.id, seed.source_edition].find(id => id && checks.data?.originals?.includes(id));
  const check = draft && checks.data?.checks.find(row => row.draft_id === draft.id);
  const incomplete = !!check && check.done < check.pages;
  const pdfIssues = !check || incomplete ? seed.pdf_issues ?? [] : [];
  const [confirmedPdfIssues, setConfirmedPdfIssues] = useState(false);
  const [unverified, setUnverified] = useState(false);
  const [copy, setCopy] = useState(false);
  const [savedCopy, setSavedCopy] = useState({ doc, reason, reviewed });
  const editing = seed.kind === "edit";
  const [pointId, setPointId] = useState(() => {
    if (initialPoint && seed.document.items.some(item => item.id === initialPoint)) return initialPoint;
    if (initialPage) {
      const nearest = seed.document.items.find(item => item.page === initialPage)
        ?? [...seed.document.items].reverse().find(item => item.page < initialPage);
      if (nearest) return nearest.id;
    }
    if (seed.draft && editing) {
      const diff = documentDifferences(seed.document, seed.original);
      const firstChange = seed.document.items.find(({ id }) => diff.updated.has(id) || diff.added.has(id));
      if (firstChange) return firstChange.id;
    }
    return seed.document.items[0]?.id ?? "";
  });
  const [sourcePage, setSourcePage] = useState(initialPage);
  const [tab, setTab] = useState<Tab>(seed.kind === "restore" ? "compare" : initialPage ? "source" : "fields");
  const [panel, setPanel] = useState<"points" | "item">(initialPoint || initialPage || editing ? "item" : "points");
  const [stage, setStage] = useState<Stage>("workspace");
  const [action, setAction] = useState<ItemAction | null>(null);
  const [splitRange, setSplitRange] = useState<[number, number] | null>(() => {
    const source = seed.document.items.find(row => row.id === initialPoint);
    return initialSplit && source && seed.kind !== "restore" ? reportRange(source.comment, initialSplit) : null;
  });
  const [outdatedRange, setOutdatedRange] = useState(!!initialSplit && !splitRange);
  const [lastSplit, setLastSplit] = useState<{ source: string; created: string }>();
  const [newId, setNewId] = useState("");
  const [consent, setConsent] = useState(false);
  const [verified, setVerified] = useState(false);
  const [confirmedNotStated, setConfirmedNotStated] = useState(false);
  const withoutLevel = useMemo(() => doc.items.filter(item => item.udd === "not_stated"), [doc.items]);
  const [file, setFile] = useState(originalPdf);
  const activeHeader = useRef<HTMLHeadingElement>(null);
  const pdf = useOriginalPdf(file);
  const mobile = useIsMobile();
  const compact = useIsCompact();
  const client = useQueryClient();
  const [, setParams] = useSearchParams();
  const restoring = seed.kind === "restore";
  const original = seed.original;
  const active = doc.items.find((item) => item.id === pointId) ?? doc.items[0];
  const index = doc.items.indexOf(active);
  const differences = useMemo(() => documentDifferences(doc, original), [doc, original]);
  const errors = useMemo(() => documentErrors(doc), [doc]);
  const errorIds = useMemo(() => new Set(errors.items.keys()), [errors]);
  const history = useQuery({
    queryKey: historyKey(doc.id),
    queryFn: () => getHistory(doc.id),
    refetchOnWindowFocus: "always",
  });
  const previous = useQuery({
    queryKey: ["guideline-publication-basis", seed.previous],
    queryFn: () => getEdition(seed.previous!),
    enabled: seed.kind === "import" && Boolean(seed.previous),
  });
  const priorDocument = seed.kind === "import" ? previous.data?.document : original;
  const lost = useMemo(() => {
    const incoming = new Set(doc.items.map((item) => item.id));
    return priorDocument?.items.filter((item) => !incoming.has(item.id)) ?? [];
  }, [doc.items, priorDocument]);
  const changedCount = differences.updated.size + differences.added.size + differences.removed.length;
  const hasChanges = Boolean(changedCount || differences.fields.length);
  const reviewCount = seed.kind === "edit" ? differences.updated.size + differences.added.size : doc.items.length;
  const reviewedCount = doc.items.filter((item) => reviewed.has(item.id) && (
    seed.kind !== "edit" || differences.updated.has(item.id) || differences.added.has(item.id)
  )).length;
  const live = history.data;
  const publicationChanged = live && (live.revision !== seed.revision || live.previous !== seed.previous);
  const wrongEdition = seed.kind === "edit" && seed.previous !== seed.source_edition
    || restoring && seed.previous === seed.source_edition;
  const stale = Boolean(publicationChanged || wrongEdition);
  const canEdit = !restoring;
  const dirty = copy || Boolean(seed.kind === "import" && !draft) || (
    reason.trim() !== savedCopy.reason.trim() ||
    !restoring && (
      reviewed.size !== savedCopy.reviewed.size || [...reviewed].some(id => !savedCopy.reviewed.has(id)) ||
      doc !== savedCopy.doc && (
        doc.items.length !== savedCopy.doc.items.length ||
        documentFieldKeys.some(field => doc[field] !== savedCopy.doc[field]) ||
        doc.items.some((item, index) => {
          const saved = savedCopy.doc.items[index];
          return item !== saved && (item.id !== saved.id || changedItemFields(item, saved).length > 0);
        })
      )
    )
  );
  const changedSource = canEdit && (doc.source_file !== original.source_file ||
    doc.pages !== original.pages || editing && doc.version !== original.version);

  const saveCurrent = async () => {
    if (seed.kind === "restore") throw new Error("Восстановление можно только опубликовать.");
    return saveDraft({
      id: draft?.id,
      version: draft?.version,
      document: doc,
      original,
      previous: seed.previous,
      revision: seed.revision,
      source_edition: seed.source_edition,
      kind: seed.kind,
      reason: reason.trim(),
      reviewed_ids: Array.from(reviewed),
      pdf_issues: seed.pdf_issues,
    });
  };
  const save = useMutation({
    mutationFn: saveCurrent,
    onSuccess: ({ id, version, updated_at }) => {
      setDraft({ id, version, updated_at });
      setCopy(false);
      setSavedCopy({ doc, reason, reviewed });
      setStage("workspace");
      void client.invalidateQueries({ queryKey: draftsKey });
      void client.invalidateQueries({ queryKey: checksKey });
      notifications.show({ color: "teal", message: "Черновик сохранён" });
    },
    onError: (error) => {
      if (error instanceof ApiError && error.status === 409) void history.refetch();
    },
  });

  const publish = useMutation({
    mutationFn: async () => {
      const current = await getHistory(doc.id);
      client.setQueryData(historyKey(doc.id), current);
      if (current.revision !== seed.revision || current.previous !== seed.previous) {
        throw new ApiError(409, "Действующая публикация изменилась во время сверки.");
      }
      const saved = draft && dirty ? await saveCurrent() : draft;
      if (saved && saved.version !== draft?.version) {
        setDraft(saved);
        setSavedCopy({ doc, reason, reviewed });
        void client.invalidateQueries({ queryKey: draftsKey });
      }
      return publishEdition({
        document: doc,
        previous: seed.previous,
        revision: seed.revision,
        verified: true,
        confirm_incomplete_check: incomplete && unverified,
        confirm_not_stated: withoutLevel.length && confirmedNotStated ? true : undefined,
        pdf_issues: seed.pdf_issues,
        confirm_pdf_issues: pdfIssues.length && confirmedPdfIssues ? true : undefined,
        reason: reason.trim(),
        kind: seed.kind,
        source_edition: seed.source_edition ?? undefined,
        draft_id: saved?.id,
        draft_version: saved?.version,
      });
    },
    onSuccess: (result) => {
      const refreshed = client.invalidateQueries({ queryKey: ["guidelines"] });
      void client.invalidateQueries({ queryKey: checksKey });
      void client.invalidateQueries({ queryKey: ["patient"] });
      void client.invalidateQueries({ queryKey: draftsKey });
      notifications.show({
        color: "teal",
        message: !result.changed ? "Эта редакция уже действует" : restoring ? "Редакция восстановлена" : "Редакция опубликована",
      });
      close();
      // Навигация после закрытия редактора, когда блокировка несохранённых правок уже снята.
      void refreshed.then(() => {
        const library = client.getQueryData<Guideline[]>(["guidelines"]) ?? [];
        const current = library.filter(item => item.guideline_id === doc.id && item.is_current);
        const next = current.find(item => item.item_id === active.id) ?? current[0];
        if (next && window.location.pathname === "/guidelines") setParams({ point: next.id }, { replace: true });
      });
    },
    onError: (error) => {
      if (error instanceof ApiError && error.status === 409) void history.refetch();
    },
  });
  const pending = save.isPending || publish.isPending;
  const blocker = useBlocker(dirty || pending || !!splitRange);
  const navigationBlocked = blocker.state === "blocked";
  const visibleStage = navigationBlocked ? "leave" : stage;
  const cancelSplit = () => {
    setSplitRange(null);
    requestAnimationFrame(() => activeHeader.current?.focus());
  };
  const closeEditor = () => {
    if (pending) return;
    if (splitRange) {
      if (window.confirm("Отменить разделение? Исходный комментарий останется без изменений.")) cancelSplit();
      return;
    }
    if (navigationBlocked) blocker.reset();
    else if (stage !== "workspace") setStage("workspace");
    else if (dirty) setStage("leave");
    else close();
  };
  useEffect(() => {
    if (!dirty && !pending && !splitRange) return;
    const warn = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = ""; };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty, pending, splitRange]);
  useEffect(() => {
    if (splitRange && blocker.state === "blocked") blocker.reset();
  }, [splitRange, blocker]);

  function showPoint(id: string) {
    setSourcePage(undefined);
    setPointId(id);
    if (tab === "document") setTab("fields");
    setPanel("item");
    setAction(null);
    if (compact) requestAnimationFrame(() => activeHeader.current?.focus());
  }

  function showIssue(page: number) {
    const nearest = doc.items.find(item => item.page === page)
      ?? [...doc.items].reverse().find(item => item.page < page) ?? doc.items[0];
    if (!nearest) return;
    showPoint(nearest.id);
    setSourcePage(page);
    setTab("source");
    requestAnimationFrame(() => activeHeader.current?.scrollIntoView({ block: "nearest" }));
  }

  function changeDocument(fields: Partial<GuidelineDocument>, affected: string[] = []) {
    setDoc((current) => ({ ...current, ...fields }));
    setVerified(false);
    setConfirmedNotStated(false);
    setConfirmedPdfIssues(false);
    if (affected.length) {
      setReviewed((current) => {
        const remaining = new Set(current);
        affected.forEach((id) => remaining.delete(id));
        return remaining;
      });
    }
  }

  function newHeading(item: GuidelineItem, section: string): GuidelineItem {
    const before = differences.originalById.get(item.id);
    const { source_section, ...fields } = item;
    if (!before) return { ...fields, section };
    if (before.source_section != null) return { ...fields, section, source_section: before.source_section };
    return section === before.section ? { ...fields, section } : { ...fields, section, source_section: before.section };
  }

  function changeItem(fields: Partial<GuidelineItem>) {
    if (!active) return;
    changeDocument({
      items: doc.items.map((item) => item.id === active.id
        ? { ...(fields.section !== undefined ? newHeading(item, fields.section) : item), ...fields }
        : item),
    }, [active.id]);
  }

  function markReviewed(ids: string[]) {
    setReviewed((current) => new Set([...current, ...ids]));
  }

  function addPoint() {
    const id = newId.trim().toUpperCase();
    if (!/^K[0-9]{1,10}$/.test(id) || doc.items.some((item) => item.id === id)) return;
    const item: GuidelineItem = {
      id,
      section_no: active?.section_no ?? "",
      section: active?.section ?? "",
      page: active?.page ?? 1,
      text: "",
      comment: "",
      uur: "",
      udd: 0,
      continues: null,
    };
    changeDocument({ items: [...doc.items.slice(0, index + 1), item, ...doc.items.slice(index + 1)] });
    showPoint(id);
    setTab("fields");
  }

  function removePoint() {
    const affected = doc.items.filter((item) => item.continues === active.id).map((item) => item.id);
    changeDocument({
      items: doc.items.filter((item) => item.id !== active.id).map((item) =>
        item.continues === active.id ? { ...item, continues: null } : item),
    }, [active.id, ...affected]);
    showPoint((doc.items[index + 1] ?? doc.items[index - 1]).id);
  }

  function splitPoint(comment: string, point: GuidelineItem, after: string) {
    const items = doc.items.map(item => item === active ? { ...item, comment } : item);
    const at = items.findIndex(item => item.id === after);
    if (at < index || items.some(item => item.id === point.id)) return;
    items.splice(at + 1, 0, point);
    changeDocument({ items }, [active.id, point.id]);
    setLastSplit({ source: active.id, created: point.id });
    setSplitRange(null);
    showPoint(point.id);
    setTab("fields");
    notifications.show({ color: "teal", message: `Пункт ${point.id} добавлен после ${after}. Сохраните черновик.` });
    requestAnimationFrame(() => activeHeader.current?.focus());
  }

  const originalItem = active && differences.originalById.get(active.id);
  const earlierHeading = originalItem?.section;
  const sectionFixed = Boolean(canEdit && active && originalItem && originalItem.section_no === active.section_no
    && active.section.trim() && earlierHeading !== active.section);
  const sameOriginalHeading = (item: GuidelineItem) => {
    const before = differences.originalById.get(item.id);
    return before && before.section_no === active.section_no && item.section_no === active.section_no && before.section === earlierHeading;
  };
  const headingTargets = sectionFixed ? doc.items.filter((item) =>
    item.id !== active.id && item.section === earlierHeading && sameOriginalHeading(item)) : [];
  const headingGroup = sectionFixed && seed.kind === "edit" ? doc.items.filter((item) => {
    const before = sameOriginalHeading(item) && differences.originalById.get(item.id);
    return before && item.section === active.section && changedItemFields(item, before).join() === "section";
  }) : [];
  const unreviewedHeadingGroup = headingGroup.filter((item) => !reviewed.has(item.id));
  const linkedItems = active ? doc.items.filter((item) => item.continues === active.id) : [];
  const invalidId = newId !== "" && (!/^K[0-9]{1,10}$/.test(newId.trim().toUpperCase()) ||
    doc.items.some((item) => item.id === newId.trim().toUpperCase()));
  const showReviewAction = active && (!editing || reviewCount > 1 && (
    differences.added.has(active.id) || differences.updated.has(active.id)
  ));
  const reviewingAllowed = !active || !errors.items.has(active.id);
  const detached = !!draft && [save.error, publish.error].some(error => error instanceof ApiError && error.status === 404);
  const draftConflict = detached || (save.error instanceof ApiError && save.error.status === 409);
  const publishConflict = publish.error instanceof ApiError && publish.error.status === 409;
  const canCopy = !!draft && !stale && (draftConflict || publishConflict);
  const blockedByCheck = !!check && (check.pending > 0 || isChecking(check));
  const cannotPublish = blockedByCheck || changedSource || pending || stale || publishConflict || draftConflict || errors.any || history.isError ||
    (seed.kind === "import" && Boolean(seed.previous) && !previous.data) || (seed.kind === "edit" && !hasChanges);
  const currentEdition = live ? live.previous : seed.previous;

  function startCopy() {
    setCopy(true);
    setDraft(undefined);
    setStage("save");
    setConsent(false);
    setVerified(false);
    save.reset();
    publish.reset();
    void client.invalidateQueries({ queryKey: draftsKey });
  }

  function showFirstError() {
    setStage("workspace");
    if (Object.keys(errors.document).length) {
      setTab(editing ? "source" : "document");
      setPanel("item");
      return;
    }
    const first = errors.items.keys().next().value;
    if (first) showPoint(first);
    setTab("fields");
  }

  function beginAdd() {
    setNewId("");
    setAction("add");
    setPanel("item");
  }

  function requestRemoval() {
    setTab("fields");
    setPanel("item");
    setAction("remove");
  }

  function openCurrent() {
    if (!currentEdition) return;
    if (dirty) setStage("restart");
    else restart(currentEdition, active?.id);
  }

  return (
    <Modal
      opened
      size={visibleStage === "workspace" ? "min(1250px, 96vw)" : "xl"}
      fullScreen={mobile}
      title={splitRange ? "Выделить в новый пункт" : visibleStage === "publish" ? (restoring ? "Восстановить редакцию" : "Проверить изменения")
        : visibleStage === "save" ? "Сохранить личный черновик" : editorTitles[seed.kind]}
      onClose={closeEditor}
      closeOnClickOutside={false}
      classNames={{ title: styles.dialogTitle, body: styles.wrap }}
      closeButtonProps={{ "aria-label": splitRange ? "Отменить разделение" : "Закрыть редактор", disabled: pending }}
    >
      {splitRange && active ? (
        <SplitGuidelinePoint doc={doc} original={original} item={active} range={splitRange}
          cancel={cancelSplit} apply={splitPoint} />
      ) : visibleStage === "leave" || visibleStage === "restart" ? (
        <Stack>
          <Alert color="orange" title={visibleStage === "restart" ? "Начать сверку действующей редакции?" : "Закрыть редактор без сохранения?"}>
            {draft ? "Правки после последнего сохранения будут потеряны. Сохранённый черновик останется в списке."
              : "Правки этой сессии будут потеряны. Их можно сохранить в черновике или скачать в JSON."}
          </Alert>
          <Group gap="xs">
            <Button variant="default" disabled={pending} onClick={() => {
              if (navigationBlocked) blocker.reset();
              setStage("workspace");
            }}>Продолжить работу</Button>
            <Button variant="default" leftSection={<IconDownload size={16} />} onClick={() => downloadWorkingCopy(doc)}>Скачать правки JSON</Button>
            <Button color="red" variant="light" disabled={pending} onClick={() => {
              if (navigationBlocked) blocker.proceed();
              else if (visibleStage === "restart" && currentEdition) restart(currentEdition, active?.id);
              else close();
            }}>
              {visibleStage === "restart" ? "Открыть действующую редакцию" : "Выйти без сохранения"}
            </Button>
          </Group>
        </Stack>
      ) : visibleStage === "save" || visibleStage === "publish" ? (
        <Stack gap="sm">
          <Text fw={600}>{doc.title} · {doc.version}</Text>
          {visibleStage === "save" ? (
            <Text size="sm" c="dimmed">{copy
              ? "Правки и отметки сверки сохранятся отдельной копией в разделе «Мои черновики»."
              : "Черновик доступен из раздела «Мои черновики». Он сохраняет правки и отметки сверки."}</Text>
          ) : (
            <>
              <Text size="sm">
                {seed.kind === "edit"
                  ? [
                    changedCount > 0 && `Правки · ${plural(changedCount, "пункт", "пункта", "пунктов")}`,
                    differences.fields.length > 0 && "Обновлены сведения о документе",
                  ].filter(Boolean).join(" · ")
                  : `Будет опубликовано ${plural(doc.items.length, "пункт", "пункта", "пунктов")}.`}
              </Text>
              {editing && <EditsPreview doc={doc} original={original} differences={differences} />}
              {reviewCount > (editing ? 1 : 0) && reviewedCount < reviewCount && (
                <Alert color="orange" title="Остались пункты без отметки о сверке">
                  {plural(reviewCount - reviewedCount, "пункт", "пункта", "пунктов")} без отметки.
                  Вернитесь к редактору для проверки или подтвердите ниже, что сверили весь материал по подлиннику.
                </Alert>
              )}
              {seed.previous && <Text size="sm" c="dimmed">
                Прежняя редакция останется в истории. Гипотезы со ссылками на неё потребуется пересмотреть.
              </Text>}
              {lost.length > 0 && (
                <Alert color="orange" title={`Из действующей редакции уйдут пункты · ${lost.length}`}>
                  <Text size="sm" className={styles.lost}>{lost.map((item) => item.id + " (с. " + item.page + ")").join(", ")}</Text>
                </Alert>
              )}
              {stale && <Alert color="orange">Действующая публикация изменилась. Вернитесь к сверке.</Alert>}
            </>
          )}
          <Textarea
            label={visibleStage === "publish" ? "Причина публикации" : "Заметка о правках"}
            description={visibleStage === "save" ? "Необязательно. Без данных пациентов." : "Кратко опишите правку без данных пациентов. Не менее трёх символов."}
            placeholder={visibleStage === "publish" ? "Например, исправлен разрыв в заголовке по подлиннику" : undefined}
            disabled={pending}
            required={visibleStage === "publish"}
            minRows={2}
            autosize
            maxRows={6}
            maxLength={500}
            value={reason}
            onChange={(event) => {
              setReason(event.currentTarget.value);
              setVerified(false);
            }}
          />
          {visibleStage === "save" ? (
            <Checkbox disabled={pending} checked={consent} onChange={(event) => setConsent(event.currentTarget.checked)}
              label="Подтверждаю, что в документе и заметке нет данных пациентов." />
          ) : (
            <Checkbox disabled={pending} checked={verified} onChange={(event) => setVerified(event.currentTarget.checked)}
              label={seed.kind === "edit"
                ? "Я сверил правки с оригиналом. Клинический смысл сохранён."
                : "Я сверил все пункты с подлинником и подтвердил сохранение клинического смысла."} />
          )}
          {visibleStage === "publish" && pdfIssues.length > 0 && <>
            <PdfWarnings issues={pdfIssues} />
            <Checkbox disabled={pending} checked={confirmedPdfIssues}
              onChange={event => setConfirmedPdfIssues(event.currentTarget.checked)}
              label="Я проверил перечисленные места по оригиналу и внёс необходимые исправления." />
          </>}
          {visibleStage === "publish" && withoutLevel.length > 0 && (
            <Alert color="orange" title="УДД не указан в оригинале">
              <Stack gap="xs">
                <Text size="sm" className={styles.lost}>{withoutLevel.map(item => item.id + " (с. " + item.page + ")").join(", ")}</Text>
                <Checkbox disabled={pending} checked={confirmedNotStated}
                  onChange={event => setConfirmedNotStated(event.currentTarget.checked)}
                  label="Я сверил перечисленные пункты с подлинником и подтверждаю, что УДД в нём отсутствует." />
              </Stack>
            </Alert>
          )}
          {visibleStage === "publish" && incomplete && check && <Alert color="orange">
            <Checkbox disabled={pending} checked={unverified}
              onChange={event => setUnverified(event.currentTarget.checked)}
              label={"Публикую после ручной проверки. Модель не обработала " + (check.pages - check.done) + " стр. Эту сверку нельзя будет продолжить."} />
          </Alert>}
          {(visibleStage === "save" ? save.error : publish.error) && (
            <Alert color="red">{(visibleStage === "save" ? save.error : publish.error)?.message}</Alert>
          )}
          {canCopy && <Group><Button size="sm" variant="light" onClick={startCopy}>Создать копию с моими правками</Button></Group>}
          {(draftConflict || publishConflict || stale) &&
            <Button variant="default" size="xs" onClick={() => downloadWorkingCopy(doc)}>Скачать свои правки JSON</Button>}
          <Group gap="xs">
            <Button variant="default" disabled={pending} onClick={() => { setStage("workspace"); setVerified(false); }}>К редактору</Button>
            {visibleStage === "save" ? (
              <Button loading={save.isPending} disabled={!consent || errors.any || draftConflict} onClick={() => save.mutate()}>
                Сохранить черновик
              </Button>
            ) : (
              <Button loading={publish.isPending} disabled={!verified || incomplete && !unverified ||
                pdfIssues.length > 0 && !confirmedPdfIssues || withoutLevel.length > 0 && !confirmedNotStated ||
                reason.trim().length < 3 || cannotPublish} onClick={() => publish.mutate()}>
                {restoring ? "Восстановить редакцию" : "Опубликовать редакцию"}
              </Button>
            )}
          </Group>
        </Stack>
      ) : (
        <Stack gap="md">
          {editing ? (
            <div className={styles.editHeader}>
              <div className={styles.summaryTitle}>
                <Text fw={650}>{doc.title}</Text>
                <Text c="dimmed" size="sm">{doc.version} · Сверьте текст с оригиналом</Text>
              </div>
              {draft && <Text size="xs" c="dimmed">{dirty ? "Есть несохранённые правки" : "Черновик сохранён"}</Text>}
              <Menu position="bottom-end" withinPortal>
                <Menu.Target>
                  <Button size="xs" variant="default" leftSection={<IconDots size={16} />}>Ещё</Button>
                </Menu.Target>
                <Menu.Dropdown>
                  <Menu.Item leftSection={<IconPlus size={16} />} onClick={beginAdd}>Добавить пункт</Menu.Item>
                  <Menu.Item leftSection={<IconDownload size={16} />} onClick={() => downloadWorkingCopy(doc)}>Скачать рабочий JSON</Menu.Item>
                  {doc.items.length > 1 && <Menu.Item color="red" leftSection={<IconMinus size={16} />}
                    onClick={requestRemoval}>
                    Убрать пункт {active.id}
                  </Menu.Item>}
                </Menu.Dropdown>
              </Menu>
            </div>
          ) : <Paper withBorder p="md" className={styles.summary}>
            <Stack gap="xs">
              <Group justify="space-between" align="start" gap="xs">
                <div className={styles.summaryTitle}>
                  <Text c="dimmed" size="xs">{doc.id} · {doc.version}</Text>
                  <Title order={2} size="h3" mt={4}>{doc.title || "Название рекомендации"}</Title>
                </div>
                {draft && <Badge variant="light" color={dirty ? "orange" : "teal"}>{dirty ? "Есть несохранённые правки" : "Черновик сохранён"}</Badge>}
              </Group>
              <Text size="sm">
                {restoring
                  ? "Проверьте прежнюю редакцию и сравните её с действующей. Восстановление будет записано в историю публикаций."
                  : "Сверьте все пункты с подлинником. Исправляйте только то, что расходится с оригиналом."}
              </Text>
              <Group gap="sm">
                <Text size="xs" c="dimmed">
                  {reviewCount ? `Сверено ${reviewedCount} из ${reviewCount}` : "Пункты без правок"}
                </Text>
                {reviewCount > 0 && <Progress value={100 * reviewedCount / reviewCount} aria-label="Прогресс сверки пунктов" size="xs" w={88} />}
                {draft && <Text size="xs" c="dimmed">Сохранено {publicationDate(draft.updated_at)}</Text>}
              </Group>
            </Stack>
          </Paper>}
          {changedSource && (
            <Alert color="orange" title="В черновике изменены сведения об оригинале">
              <Text size="sm">Чтобы сохранить правки пунктов, верните исходные сведения. Если это другой документ, скачайте рабочую копию и загрузите её как новую редакцию.</Text>
              <Stack my="xs"><DocumentDifferences doc={doc} original={original} restore={false} /></Stack>
              <Button size="xs" variant="default" onClick={() => changeDocument({
                source_file: original.source_file, pages: original.pages, version: editing ? original.version : doc.version,
              })}>Вернуть сведения об оригинале</Button>
            </Alert>
          )}
          {(stale || draftConflict || publishConflict) && (
            <Alert color="orange" title={stale ? "Действующая публикация изменилась" : detached ? "Черновик недоступен" : "Черновик изменился"}>
              <Stack gap="xs">
                <Text size="sm">
                  {stale
                    ? "Сохраните копию своих правок и начните сверку с действующей редакции. Сохранённые публикации доступны в истории."
                    : "В другой вкладке черновик изменили или удалили. Чтобы не потерять свои правки, сохраните их отдельной копией."}
                </Text>
                <Group gap="xs">
                  {canCopy && <Button size="xs" variant="light" onClick={startCopy}>Создать копию с моими правками</Button>}
                  <Button size="xs" variant="default" onClick={() => downloadWorkingCopy(doc)}>Скачать свои правки JSON</Button>
                  {stale && currentEdition && (
                    <Button size="xs" variant="default" onClick={openCurrent}>Начать с действующей редакции</Button>
                  )}
                </Group>
              </Stack>
            </Alert>
          )}
          {(history.isError || previous.isError) && (
            <Alert color="red" title={history.error?.message ?? previous.error?.message}>
              <Button size="xs" variant="default" onClick={() => {
                if (history.isError) void history.refetch();
                if (previous.isError) void previous.refetch();
              }}>Повторить проверку публикации</Button>
            </Alert>
          )}
          {outdatedRange && <Alert color="orange" withCloseButton onClose={() => setOutdatedRange(false)}>
            Комментарий изменился с момента сверки. Выберите границы вручную в актуальном тексте.
          </Alert>}
          {draft && !stale && !draftConflict && <Group gap="xs">
            <Text size="xs" c={blockedByCheck || incomplete ? "orange" : "dimmed"}>{checkStatus(check)}</Text>
            <Button size="compact-xs" variant="subtle" disabled={dirty || pending || !checks.data}
              onClick={() => check ? openCheck(check.id, seed.draft ? initialPoint : undefined) : openProof(draft.id, draft.version)}>
              {check ? initialPoint || initialPage ? "Вернуться к отчёту" : "Открыть отчёт" : "Сверить с PDF"}
            </Button>
            {dirty && <Text size="xs" c="dimmed">Перед переходом сохраните правки.</Text>}
            {blockedByCheck && <Text size="xs">Перед публикацией завершите сверку и разберите замечания.</Text>}
          </Group>}
          <PdfWarnings issues={pdfIssues} openPage={check || originalId ? showIssue : undefined} />
          {withoutLevel.length > 0 && <Alert color="orange" title="Проверьте отсутствие УДД в оригинале">
            <Group gap={6}>
              {withoutLevel.map(item => <Button key={item.id} variant="light" size="compact-xs"
                color="orange" onClick={() => { showPoint(item.id); setTab("fields"); }}>
                {item.id} · с. {item.page}
              </Button>)}
            </Group>
          </Alert>}
          <div className={styles.editorLayout} data-panel={panel}>
            <aside className={styles.sidebar}>
              <GuidelinePointList items={doc.items} activeId={active?.id ?? ""} open={showPoint}
                updated={differences.updated} added={differences.added} reviewed={reviewed} errorIds={errorIds} disabled={pending}
                reviewChangesOnly={seed.kind === "edit"}
                findings={check?.points} add={seed.kind === "import" ? beginAdd : undefined} />
            </aside>
            <section className={styles.itemPanel}>
              <Stack gap="sm">
                <Button className={styles.mobileBack} variant="subtle" size="xs" leftSection={<IconArrowLeft size={16} />}
                  onClick={() => { setPanel("points"); setAction(null); }}>К списку пунктов</Button>
                {action === "add" ? (
                  <Paper withBorder p="sm">
                    <form onSubmit={(event) => { event.preventDefault(); addPoint(); }}>
                      <Stack gap="sm">
                        <Text fw={650}>Добавить пропущенный пункт</Text>
                        <Text size="sm" c="dimmed">{active && "Пункт будет добавлен после " + active.id + "."} Возьмите номер пункта из подлинника.</Text>
                        <TextInput label="Номер нового пункта" placeholder="K42" value={newId} maxLength={11} autoFocus
                          error={invalidId ? "Введите уникальный номер в формате K42." : undefined}
                          onChange={(event) => setNewId(event.currentTarget.value)} />
                        <Group gap="xs">
                          <Button type="submit" size="xs" disabled={!newId.trim() || invalidId}>Добавить пункт</Button>
                          <Button size="xs" variant="default" onClick={() => setAction(null)}>Отмена</Button>
                        </Group>
                      </Stack>
                    </form>
                  </Paper>
                ) : active && (
                  <>
                    <Group justify="space-between" align="start" gap="xs">
                      <div>
                        <Title tabIndex={-1} ref={activeHeader} order={3} size="h4">Пункт {active.id}</Title>
                        <Text c="dimmed" size="xs">{index + 1} из {doc.items.length} · с. {active.page}</Text>
                      </div>
                      <Group gap={4}>
                        <Button variant="subtle" size="xs" aria-label="Предыдущий пункт" px={8} disabled={index === 0}
                          onClick={() => showPoint(doc.items[index - 1].id)}><IconChevronLeft size={19} /></Button>
                        <Button variant="subtle" size="xs" aria-label="Следующий пункт" px={8} disabled={index === doc.items.length - 1}
                          onClick={() => showPoint(doc.items[index + 1].id)}><IconChevronRight size={19} /></Button>
                      </Group>
                    </Group>
                    {lastSplit?.created === active.id && doc.items.some(row => row.id === lastSplit.source) && (
                      <Group gap="xs">
                        <Button size="xs" variant="light" leftSection={<IconArrowLeft size={14} />}
                          onClick={() => { showPoint(lastSplit.source); setTab("fields"); }}>
                          К исходному пункту {lastSplit.source}
                        </Button>
                        {doc.items.some(row => row.id === lastSplit.source && row.comment.trim()) &&
                          <Text size="xs" c="dimmed">Можно отделить ещё одну рекомендацию из комментария.</Text>}
                      </Group>
                    )}
                    {action === "remove" && (
                      <Alert color="orange" title={`Убрать пункт ${active.id} из редакции?`}>
                        <Text size="sm">
                          {linkedItems.length > 0 ? "Связь с этим пунктом будет снята у продолжений: " + linkedItems.map((item) => item.id).join(", ") + "."
                            : "Пункт будет исключён из новой публикации."}
                        </Text>
                        <Group gap="xs" mt="xs">
                          <Button size="xs" color="red" onClick={removePoint}>Убрать пункт</Button>
                          <Button size="xs" variant="default" onClick={() => setAction(null)}>Отмена</Button>
                        </Group>
                      </Alert>
                    )}
                    <Tabs value={tab} onChange={(value) => { setTab((value ?? "fields") as Tab); setAction(null); }} keepMounted={false}>
                      <Tabs.List className={styles.tabs}>
                        <Tabs.Tab value="fields">{restoring ? "Текст" : "Правка"}</Tabs.Tab>
                        <Tabs.Tab value="compare">{restoring ? "Сравнение" : "До и после"}</Tabs.Tab>
                        <Tabs.Tab value="source">Оригинал</Tabs.Tab>
                        {!editing && <Tabs.Tab value="document">Документ</Tabs.Tab>}
                      </Tabs.List>
                      <Tabs.Panel value="fields" pt="sm">
                        {restoring ? <ItemReading item={active} /> : (
                          <ItemFields key={active.id} item={active} document={doc} change={changeItem}
                            splitComment={range => { setAction(null); setOutdatedRange(false); setSplitRange(range); }}
                            errors={errors.items.get(active.id)} disabled={pending}>
                            {headingTargets.length > 0 && (
                              <Paper withBorder p="sm">
                                <Stack gap="xs">
                                  <Text size="sm" fw={650}>Общий заголовок раздела {active.section_no}</Text>
                                  {action === "heading" ? (
                                    <>
                                      <Difference label={`Замена ещё в ${headingTargets.length} пунктах этого раздела`}
                                        before={earlierHeading} after={active.section} />
                                      <details className={styles.reference}>
                                        <summary>Затронутые пункты</summary>
                                        <Text size="sm" className={styles.lost} mt={4}>
                                          {headingTargets.map((item) => item.id + " (с. " + item.page + ")").join(", ")}
                                        </Text>
                                      </details>
                                      <Group gap="xs">
                                        <Button size="xs" onClick={() => {
                                          const ids = new Set(headingTargets.map((item) => item.id));
                                          changeDocument({
                                            items: doc.items.map((item) => ids.has(item.id) ? newHeading(item, active.section) : item),
                                          }, Array.from(ids));
                                          setAction(null);
                                          setTab("compare");
                                        }}>Применить к {headingTargets.length} пунктам</Button>
                                        <Button size="xs" variant="default" onClick={() => setAction(null)}>Отмена</Button>
                                      </Group>
                                    </>
                                  ) : (
                                    <Button size="xs" variant="light" className={styles.start} onClick={() => setAction("heading")}>
                                      Проверить замену ещё в {headingTargets.length} пунктах
                                    </Button>
                                  )}
                                </Stack>
                              </Paper>
                            )}
                          </ItemFields>
                        )}
                      </Tabs.Panel>
                      <Tabs.Panel value="compare" pt="sm">
                        <Stack gap="sm">
                          <ItemDifferences item={active} original={originalItem} restore={restoring} />
                          {unreviewedHeadingGroup.length > 1 && (
                            <Paper withBorder p="sm">
                              <Stack gap="xs">
                                <Text size="sm">
                                  Пункты с одинаковой правкой заголовка в разделе {active.section_no} · {unreviewedHeadingGroup.length}
                                </Text>
                                <Button size="xs" variant="light" className={styles.start}
                                  onClick={() => markReviewed(unreviewedHeadingGroup.map((item) => item.id))}>
                                  Подтвердить сверку заголовка в этих пунктах
                                </Button>
                              </Stack>
                            </Paper>
                          )}
                        </Stack>
                      </Tabs.Panel>
                      <Tabs.Panel value="source" pt="sm">
                        <Stack gap="sm">
                          {editing && <DocumentFields doc={doc} change={changeDocument} errors={errors.document} disabled={pending} importing={false} />}
                          {check || originalId ? <>
                            {sourcePage && sourcePage !== active.page && <Text size="sm">
                              На странице {sourcePage} нет отдельного пункта. Выбран ближайший пункт {active.id}.
                            </Text>}
                            <OriginalPages key={active.id + "-" + (sourcePage ?? active.page)} stored={!check}
                              report={check ?? { id: originalId!, pages: doc.pages }}
                              start={sourcePage ?? active.page} end={Math.min(doc.pages, (sourcePage ?? active.page) + 1)} />
                            <ItemReading item={active} label="Текст для сверки" />
                          </> : <OriginalPdf file={file} setFile={setFile} checked={pdf} doc={doc} item={active} />}
                        </Stack>
                      </Tabs.Panel>
                      <Tabs.Panel value="document" pt="sm">
                        <Stack gap="sm">
                          {canEdit ? <DocumentFields doc={doc} change={changeDocument} errors={errors.document} disabled={pending} importing />
                            : differences.fields.length > 0
                              ? <DocumentDifferences doc={doc} original={original} restore />
                              : <Text size="sm" c="dimmed">Сведения о документе совпадают с действующей редакцией.</Text>}
                          {canEdit && differences.fields.length > 0 && (
                            <details className={styles.reference}>
                              <summary>Сравнить сведения о документе</summary>
                              <Stack gap="sm" mt="xs"><DocumentDifferences doc={doc} original={original} restore={false} /></Stack>
                            </details>
                          )}
                          {differences.removed.length > 0 && <RemovedItems items={differences.removed} />}
                        </Stack>
                      </Tabs.Panel>
                    </Tabs>
                    {tab !== "document" && (
                      <>
                        {(active.continues || linkedItems.length > 0) && (
                          <Group gap="xs">
                            {active.continues && (
                              <Button size="xs" variant="subtle" onClick={() => showPoint(active.continues!)}>
                                К началу · {active.continues}
                              </Button>
                            )}
                            {linkedItems.map((item) => (
                              <Button size="xs" key={item.id} variant="subtle" onClick={() => showPoint(item.id)}>
                                Продолжение · {item.id}
                              </Button>
                            ))}
                          </Group>
                        )}
                        {action !== "remove" && (
                          <Group justify="space-between" gap="xs">
                            {showReviewAction && (reviewed.has(active.id) ? (
                              <Button size="xs" color="teal" variant="light" onClick={() => {
                                setReviewed((current) => { const next = new Set(current); next.delete(active.id); return next; });
                              }}>Сверен · снять отметку</Button>
                            ) : <Button size="xs" variant="light" disabled={!reviewingAllowed} onClick={() => markReviewed([active.id])}>Отметить как сверенный</Button>)}
                            {seed.kind === "import" && doc.items.length > 1 && (
                              <Button size="xs" variant="subtle" color="red" onClick={requestRemoval}>Убрать пункт</Button>
                            )}
                          </Group>
                        )}
                      </>
                    )}
                  </>
                )}
              </Stack>
            </section>
          </div>
          {errors.any && (
            <Alert color="orange" title="Проверьте заполнение полей перед сохранением или публикацией">
              <Button size="xs" variant="default" onClick={showFirstError}>Перейти к первому полю с ошибкой</Button>
            </Alert>
          )}
          <Group className={styles.footer} data-editing={editing || undefined} justify="space-between" gap="xs">
            {editing ? (
              <Text size="sm" c="dimmed" aria-live="polite">
                {changedCount ? "Правки · " + plural(changedCount, "пункт", "пункта", "пунктов")
                  : differences.fields.length ? "Изменены сведения о документе" : "Пока нет изменений"}
              </Text>
            ) : <Button size="sm" variant="subtle" leftSection={<IconDownload size={16} />} onClick={() => downloadWorkingCopy(doc)}>
              Скачать рабочий JSON
            </Button>}
            <Group gap="xs" className={styles.footerActions}>
              {canEdit && (
                <Button size="sm" variant="default" leftSection={<IconDeviceFloppy size={16} />} disabled={errors.any || draftConflict || changedSource || !dirty}
                  onClick={() => { setConsent(false); setStage("save"); }}>Сохранить черновик</Button>
              )}
              <Button size="sm" disabled={cannotPublish} onClick={() => { setVerified(false); setUnverified(false); setConfirmedNotStated(false); setStage("publish"); }}>
                {restoring ? "К восстановлению" : editing ? "Проверить изменения" : "К публикации"}
              </Button>
            </Group>
          </Group>
        </Stack>
      )}
    </Modal>
  );
}
