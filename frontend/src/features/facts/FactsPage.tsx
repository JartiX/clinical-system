import { Alert, Button, Group, Loader, Modal, Paper, Stack, Tabs, Text, Title } from "@mantine/core";
import { useState } from "react";
import { useParams, useSearchParams } from "react-router-dom";
import { plural } from "../../lib/format";
import { useIsMobile } from "../../lib/useIsMobile";
import { useUpload } from "../upload/UploadContext";
import { needsComparison, useDrafts, useFacts, type CourseMode } from "./facts";
import { FactExtraction } from "./FactExtraction";
import { ContextLinks, ContextLinksButton, contextLinkCounts, useContextLinks } from "./ContextLinks";
import { FactQueue } from "./FactQueue";
import { FactRelations } from "./FactRelations";
import { Review } from "./Review";
import { ConfirmModel, useModelRetry } from "./ModelRetry";
import { Comparisons } from "./Comparisons";
import { useUser } from "../access/session";
import { Assistance } from "../assistant/Assistance";
import styles from "./FactsPage.module.css";

export function FactsPage() {
  const { code = "" } = useParams();
  return <Workspace key={code} code={code} />;
}

function Workspace({ code }: { code: string }) {
  const { overview, extract, review } = useFacts(code);
  const mobile = useIsMobile();
  const upload = useUpload();
  const [params, setParams] = useSearchParams();
  const selected = params.get("fact");
  const setSelected = (id?: string) => {
    const next = new URLSearchParams(params);
    if (id) next.set("fact", id);
    else next.delete("fact");
    setParams(next, { replace: true });
  };
  const drafts = useDrafts(code);
  const active = params.get("comparison");
  const canAssist = useUser().role !== "admin";
  const view = params.get("view");
  const courseMode = params.get("course_mode") === "verified" ? "verified" : "preliminary";
  const setCourseMode = (mode: CourseMode) => {
    const next = new URLSearchParams(params);
    if (mode === "verified") next.set("course_mode", mode);
    else next.delete("course_mode");
    setParams(next, { replace: true });
  };
  const assisting = !active && view === "assistance" && canAssist;
  const setTab = (next: string | null) => setParams(next && next !== "facts" ? { view: next } : {}, { replace: true });
  const [queue, setQueue] = useState<string[]>([]);
  const data = overview.data;
  const [linkFocus, setLinkFocus] = useState<{ factId?: string }>();
  const links = useContextLinks(code, !!data?.documents);
  const openLinks = (factId?: string) => {
    setLinkFocus({ factId });
    if (!links.isFetching) void links.refetch();
  };
  const retry = useModelRetry(code, data);
  if (overview.isLoading) return <Loader />;
  if (overview.error || !data) return <Alert color="red">{overview.error?.message ?? "Нет данных"}</Alert>;
  const { facts, documents, pending, failed, last_run, conflicts, medication_courses, comparisons = [] } = data;
  const tab = assisting ? "assistance" : !facts.length ? "facts" : active ? "comparisons"
    : view && ["courses", "conflicts", "comparisons"].includes(view) ? view : "facts";
  const byId = new Map(facts.map((f) => [f.id, f]));
  const fact = selected ? byId.get(selected) : undefined;
  const busy = extract.isPending || data.queued;
  const linkButton = <ContextLinksButton count={links.isError ? undefined : links.data?.links.length} open={() => openLinks()} />;
  const show = (id: string, ids: string[]) => {
    setQueue(ids);
    setSelected(id);
    review.reset();
  };
  const visibleQueue = queue.filter((id) => byId.has(id));
  const position = fact ? visibleQueue.indexOf(fact.id) : -1;
  return (
    <Stack gap="sm" className={styles.workspace}>
      <Stack gap={2}>
        <Title order={3}>{assisting ? "Помощник по карте" : "Проверка фактов"}</Title>
        <Text size="sm" c="dimmed">
          {plural(documents, "текстовый документ", "текстовых документа", "текстовых документов")}
          {pending > 0 && " · Ждут обработки: " + pending}
          {!busy && failed > 0 && " · Ошибок: " + failed}
          {assisting && " · " + plural(facts.length, "факт из текста", "факта из текста", "фактов из текста")}
        </Text>
      </Stack>
      {selected && !fact && !review.isPending && !overview.isFetching && (
        <Alert color="orange" withCloseButton onClose={() => setSelected()}>
          Эта версия факта больше не доступна. Выберите актуальную запись в списке.
        </Alert>
      )}
      {busy && (
        <Group role="status" gap="xs">
          <Loader size="sm" />
          <Text size="sm">{data.comparing_documents ? "Идёт сверка связей между документами." : data.model_progress
            ? "Идёт разбор моделью. Обработано частей — " + data.model_progress.processed + " из " + data.model_progress.total + "."
            : "Идёт обработка документов."} Можно закрыть страницу, работа продолжится в фоне.</Text>
        </Group>
      )}
      <Tabs value={tab} onChange={setTab}>
        <Tabs.List className={styles.views} mb="sm">
          {[
            ["facts", "Факты", facts.length],
            ...(facts.length ? [
              ["courses", "Курсы", medication_courses?.[courseMode].length ?? 0],
              ["conflicts", "Расхождения", conflicts.length],
              ["comparisons", "Повторы", comparisons.filter(needsComparison).length],
            ] : []),
            ...(canAssist ? [["assistance", "Помощник", data.assistant_pending]] : []),
          ].map(([value, label, count]) => (
            <Tabs.Tab key={value} value={String(value)} px={{ base: 6, sm: "md" }} fz={{ base: "xs", sm: "sm" }}>
              {label}
              {(!!count || value === "comparisons") && " · " + count}
            </Tabs.Tab>
          ))}
        </Tabs.List>
        <Tabs.Panel value="facts">
          {documents > 0 && <FactExtraction data={data} busy={busy} extract={extract} retry={retry} links={linkButton} />}
          {!facts.length ? (
            busy ? null : (
              <Paper withBorder p="xl">
                <Stack align="center" gap="xs" ta="center">
                  <Title order={4}>
                    {!documents ? "Нет текстовых документов" : failed ? "Извлечение не завершено" : last_run ? "Факты не найдены" : "Факты ещё не извлечены"}
                  </Title>
                  <Text size="sm" c="dimmed" maw={480}>
                    {!documents
                      ? "Загрузите текст осмотра, выписки или беседы."
                      : "После извлечения здесь можно сверить каждый факт с цитатой из документа и сохранить решение врача."}
                  </Text>
                  {!documents && <Button onClick={() => upload.open(code)}>Загрузить файлы</Button>}
                </Stack>
              </Paper>
            )
          ) : (
            <FactQueue code={code} drafts={drafts} facts={facts} show={show} disabled={busy}
              links={contextLinkCounts(links.isError ? undefined : links.data)} openLinks={openLinks} />
          )}
        </Tabs.Panel>
        <Tabs.Panel value="assistance">
          {assisting && canAssist && <Assistance code={code} overview={data} busy={busy} show={show} links={linkButton} />}
        </Tabs.Panel>
        <Tabs.Panel value="comparisons">
          {active && !comparisons.some((g) => g.id === active) && !overview.isFetching && (
            <Alert mb="sm" color="orange" withCloseButton onClose={() => setTab("comparisons")}>
              Состав записей изменился. Проверьте актуальные группы.
            </Alert>
          )}
          {tab === "comparisons" && (
            <Comparisons
              code={code}
              groups={comparisons}
              byId={byId}
              show={show}
              model={data.model_available}
              busy={busy}
              active={active}
              select={(id) => setParams(id ? { comparison: id } : { view: "comparisons" }, { replace: true })}
            />
          )}
        </Tabs.Panel>
        <FactRelations
          courses={medication_courses}
          courseMode={courseMode}
          setCourseMode={setCourseMode}
          conflicts={conflicts}
          byId={byId}
          busy={busy}
          show={show}
        />
      </Tabs>
      {retry.choice && <ConfirmModel choice={retry.choice} close={retry.close} submit={async documents => {
        if (busy || !await retry.confirm(documents, async () => {
          const current = await overview.refetch();
          return current.isSuccess ? current.data : undefined;
        })) return false;
        extract.mutate({ use_model: true, retry_only: retry.choice?.retry, document_ids: documents.map(doc => doc.id) });
        retry.close();
        return true;
      }} />}
      <ContextLinks code={code} plan={data.model_plan} facts={facts} modelAvailable={data.model_available}
        busy={busy} focus={linkFocus} reviewing={!!selected} close={() => setLinkFocus(undefined)} show={show} result={links} />
      <Modal
        opened={!!fact}
        transitionProps={{ duration: 0 }}
        onClose={() => !review.isPending && setSelected(undefined)}
        fullScreen={mobile}
        size="lg"
        title={fact?.status === "unconfirmed" ? "Проверка факта" : "Карточка факта"}
        closeButtonProps={{ "aria-label": "Закрыть" }}
      >
        {fact && (
          <Stack gap="sm">
            {visibleQueue.length > 1 && (
              <Group justify="space-between" gap={4}>
                <Button
                  size="xs"
                  variant="default"
                  disabled={review.isPending || position < 1}
                  onClick={() => show(visibleQueue[position - 1], visibleQueue)}
                >
                  Назад
                </Button>
                <Text size="sm">
                  {position + 1} из {visibleQueue.length}
                </Text>
                <Button
                  size="xs"
                  variant="default"
                  disabled={review.isPending || position + 1 >= visibleQueue.length}
                  onClick={() => show(visibleQueue[position + 1], visibleQueue)}
                >
                  Далее
                </Button>
              </Group>
            )}
            <Review
              key={fact.id + ":" + fact.version}
              fact={fact}
              code={code}
              review={review}
              draft={drafts.data[fact.id]}
              saveDraft={(item) => {
                drafts.update(item ? [item] : [], [fact.id]);
                if (item) setSelected();
              }}
              saved={(id) => {
                drafts.update([], [fact.id]);
                setQueue(queue.map((item) => (item === fact.id ? id : item)));
                if (linkFocus?.factId === fact.id) setLinkFocus({ factId: id });
                setSelected(id);
              }}
            />
          </Stack>
        )}
      </Modal>
    </Stack>
  );
}
