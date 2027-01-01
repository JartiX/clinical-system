import { notifications } from "@mantine/notifications";
import { useEffect, useRef, useState } from "react";
import { useBlocker } from "react-router-dom";
import { useIsCompact, useIsMobile } from "../../lib/useIsMobile";
import { useOriginalPdf } from "./GuidelineFields";
import { documentDifferences, type EditSession, type GuidelineDocument, type GuidelineItem } from "./guidelineDocuments";
import { reportRange, type SplitSelection } from "./SplitGuidelinePoint";
import { useGuidelinePublication } from "./useGuidelinePublication";
import { freePointId, insertAfter } from "./guidelineInsertion";

export type GuidelineEditorProps = {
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

export type Tab = "fields" | "compare" | "source" | "document";
type Stage = "workspace" | "save" | "publish" | "leave" | "restart";
type ItemAction = "add" | "remove" | "heading";

export function useGuidelineEditor({ seed: initial, originalPdf = null, initialPoint, initialPage, initialSplit, close, restart, openCheck, openProof }: GuidelineEditorProps) {
  // В фоне обновляем историю, но открытая сверка всегда относится к исходному снимку.
  const [seed] = useState(initial);
  const [doc, setDoc] = useState(seed.document);
  const [reviewed, setReviewed] = useState(() => new Set(seed.reviewed_ids));
  const [pointId, setPointId] = useState(() => {
    if (initialPoint && seed.document.items.some(item => item.id === initialPoint)) return initialPoint;
    if (initialPage) {
      const nearest = seed.document.items.find(item => item.page === initialPage)
        ?? [...seed.document.items].reverse().find(item => item.page < initialPage);
      if (nearest) return nearest.id;
    }
    if (seed.draft && seed.kind === "edit") {
      const diff = documentDifferences(seed.document, seed.original);
      const firstChange = seed.document.items.find(({ id }) => diff.updated.has(id) || diff.added.has(id));
      if (firstChange) return firstChange.id;
    }
    return seed.document.items[0]?.id ?? "";
  });
  const [sourcePage, setSourcePage] = useState(initialPage);
  const [tab, setTab] = useState<Tab>(seed.kind === "restore" ? "compare" : initialPage ? "source" : "fields");
  const [panel, setPanel] = useState<"points" | "item">(initialPoint || initialPage || seed.kind === "edit" ? "item" : "points");
  const [stage, setStage] = useState<Stage>("workspace");
  const [action, setAction] = useState<ItemAction | null>(null);
  const [splitRange, setSplitRange] = useState<[number, number] | null>(() => {
    const source = seed.document.items.find(row => row.id === initialPoint);
    return initialSplit && source && seed.kind !== "restore" ? reportRange(source.comment, initialSplit) : null;
  });
  const [outdatedRange, setOutdatedRange] = useState(!!initialSplit && !splitRange);
  const [lastSplit, setLastSplit] = useState<{ source: GuidelineItem; created: GuidelineItem; remaining: string }>();
  const newId = freePointId(doc, seed.original, seed.document);
  const [file, setFile] = useState(originalPdf);
  const activeHeader = useRef<HTMLHeadingElement>(null);
  const pdf = useOriginalPdf(file);
  const mobile = useIsMobile();
  const compact = useIsCompact();
  const active = doc.items.find((item) => item.id === pointId) ?? doc.items[0];
  const index = doc.items.indexOf(active);
  const publication = useGuidelinePublication({ seed, doc, reviewed, active, setStage, close });
  const { dirty, pending, editing, errors, currentEdition, invalidateValidation, setConfirmedNotStated, setConfirmedPdfIssues } = publication;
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
    if (lastSplit && fields.items && (!fields.items.includes(lastSplit.created) ||
      !fields.items.some(row => row.id === lastSplit.source.id && row.comment === lastSplit.remaining))) {
      setLastSplit(undefined);
    }
    setDoc((current) => ({ ...current, ...fields }));
    invalidateValidation();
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

  function markReviewed(ids: string[]) {
    setReviewed((current) => new Set([...current, ...ids]));
  }

  function splitPoint(comment: string, point: GuidelineItem, after: string) {
    const updated = doc.items.map(item => item === active ? { ...item, comment } : item);
    const items = insertAfter(updated, point, after, index);
    if (!items || point.id !== newId) {
      notifications.show({ color: "orange", message: "Место вставки изменилось. Проверьте порядок пунктов." });
      return;
    }
    changeDocument({ items }, [active.id, point.id]);
    setLastSplit({ source: active, created: point, remaining: comment });
    setSplitRange(null);
    showPoint(point.id);
    setTab("fields");
    notifications.show({ color: "teal", message: `Пункт ${point.id} добавлен после ${after}. Сохраните черновик.` });
    requestAnimationFrame(() => activeHeader.current?.focus());
  }

  // Откат безопасен, пока созданный пункт и остаток комментария не редактировали.
  const canUndoSplit = !!lastSplit && active === lastSplit.created && !doc.items.some(row => row.continues === active.id);
  function undoSplit() {
    if (!lastSplit || !canUndoSplit || pending) return;
    const { source } = lastSplit;
    if (!window.confirm(`Вернуть фрагмент в комментарий ${source.id} и убрать пункт ${active.id}?`)) return;
    const items = doc.items.filter(row => row !== active).map(row =>
      row.id === source.id ? { ...row, comment: source.comment } : row);
    changeDocument({ items }, [source.id, active.id]);
    showPoint(source.id);
    setTab("fields");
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
    setAction("add");
    setPanel("item");
  }

  function repeatSplit(source: GuidelineItem) {
    showPoint(source.id);
    setTab("fields");
    setOutdatedRange(false);
    setSplitRange([0, 0]);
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

  return {
    ...publication,
    seed, doc, active, index, activeHeader, initialPage, initialPoint, close, restart, openProof, openCheck,
    blocker, visibleStage, closeEditor, showPoint, showIssue, showFirstError, openCurrent, changeDocument,
    reviewed, setReviewed, markReviewed, beginAdd, requestRemoval, newId, repeatSplit, action, setAction,
    splitRange, setSplitRange, cancelSplit, splitPoint, outdatedRange, setOutdatedRange, lastSplit, canUndoSplit, undoSplit,
    file, setFile, pdf, mobile, sourcePage, tab, setTab, panel, setPanel, setStage,
  };
}

export type GuidelineEditorState = ReturnType<typeof useGuidelineEditor>;
