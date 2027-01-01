import { notifications } from "@mantine/notifications";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { ApiError } from "../../api/client";
import type { Guideline } from "./board";
import { checksKey, isChecking, useGuidelineChecks } from "./guidelineChecks";
import {
  changedItemFields, documentDifferences, documentErrors, documentFieldKeys, draftsKey,
  getEdition, getHistory, historyKey, publishEdition, saveDraft,
  type EditSession, type GuidelineDocument, type GuidelineItem, type PreviewDocument,
} from "./guidelineDocuments";

type PublicationOptions = {
  seed: EditSession;
  doc: GuidelineDocument;
  reviewed: Set<string>;
  active?: GuidelineItem;
  setStage: (stage: "workspace" | "save") => void;
  close: () => void;
};

// Черновик и публикация сверяются с той редакцией, которую открыл эксперт.
export function useGuidelinePublication({ seed, doc, reviewed, active, setStage, close }: PublicationOptions) {
  const [sourceInfo, setSourceInfo] = useState<PreviewDocument>(seed);
  const [reason, updateReason] = useState(seed.reason);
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
  const [consent, setConsent] = useState(false);
  const [verified, setVerified] = useState(false);
  const [confirmedNotStated, setConfirmedNotStated] = useState(false);
  const withoutLevel = useMemo(() => doc.items.filter(item => item.udd === "not_stated"), [doc.items]);
  const client = useQueryClient();
  const [, setParams] = useSearchParams();
  const restoring = seed.kind === "restore";
  const original = seed.original;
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
    onSuccess: (saved) => {
      const { id, version, updated_at } = saved;
      if (saved.section_boundaries || saved.continuations) setSourceInfo(saved);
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
      const { href } = window.location;
      const entry = window.history.state?.key;
      close();
      // Навигация после закрытия редактора, когда блокировка несохранённых правок уже снята.
      void refreshed.then(() => {
        if (window.location.href !== href || window.history.state?.key !== entry) return;
        const library = client.getQueryData<Guideline[]>(["guidelines"]) ?? [];
        const current = library.filter(item => item.guideline_id === doc.id && item.is_current);
        const next = current.find(item => item.item_id === active?.id) ?? current[0];
        if (next && window.location.pathname === "/guidelines") setParams({ point: next.id }, { replace: true });
      });
    },
    onError: (error) => {
      if (error instanceof ApiError && error.status === 409) void history.refetch();
    },
  });
  const pending = save.isPending || publish.isPending;
  const detached = !!draft && [save.error, publish.error].some(error => error instanceof ApiError && error.status === 404);
  const draftConflict = detached || (save.error instanceof ApiError && save.error.status === 409);
  const publishConflict = publish.error instanceof ApiError && publish.error.status === 409;
  const canCopy = !!draft && !stale && (draftConflict || publishConflict);
  const blockedByCheck = !!check && (check.pending > 0 || isChecking(check));
  const cannotPublish = blockedByCheck || changedSource || pending || stale || publishConflict || draftConflict || errors.any || history.isError ||
    (seed.kind === "import" && Boolean(seed.previous) && !previous.data) || (seed.kind === "edit" && !hasChanges);
  const currentEdition = live ? live.previous : seed.previous;

  function invalidateValidation() {
    for (const action of [save, publish]) {
      if (action.error instanceof ApiError && action.error.status === 422) action.reset();
    }
    setConsent(false);
    setVerified(false);
  }

  function setReason(value: string) {
    updateReason(value);
    invalidateValidation();
  }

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

  return {
    draft, sourceInfo, reason, setReason, invalidateValidation, checks, originalId, check, incomplete, pdfIssues, withoutLevel,
    editing, restoring, canEdit, original, differences, errors, errorIds, history, previous, lost,
    changedCount, reviewCount, reviewedCount, stale, dirty, changedSource, save, publish, pending,
    detached, draftConflict, publishConflict, canCopy, blockedByCheck, cannotPublish, currentEdition,
    startCopy, confirmedPdfIssues, setConfirmedPdfIssues, unverified, setUnverified, copy, consent,
    setConsent, verified, setVerified, confirmedNotStated, setConfirmedNotStated,
  };
}
