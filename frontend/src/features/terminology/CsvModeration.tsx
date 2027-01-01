import { useSingleAction } from "../../lib/useSingleAction";
import { Alert, Button, Checkbox, Group, Modal, Paper, Stack, Text, TextInput } from "@mantine/core";
import { useTermNotice } from "./notice";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { PageNavigation } from "../../components/PageNavigation";
import { ApiError, http } from "../../api/client";
import { plural } from "../../lib/format";
import { useIsMobile } from "../../lib/useIsMobile";
import {
  batchKey, batchUrl, importsKey, updateBatch, type BatchDetail, type BatchRow,
} from "./csv";
import { CsvTerm } from "./CsvTerm";
import { icd10Pattern, normalizeIcd10, refreshTerminology } from "./terminology";
import styles from "./Terminology.module.css";

type Props = {
  batch: BatchDetail;
  close: () => void;
  onSaved: (result: BatchDetail) => void;
};

function isConflict(error: Error | null) {
  return error instanceof ApiError && error.status === 409;
}

export function BatchDecisionDialog({ batch, rows, status, hiddenCount, close, onSaved }: Props & {
  rows: BatchRow[];
  status: "approved" | "rejected";
  hiddenCount: number;
}) {
  const mobile = useIsMobile();
  const client = useQueryClient();
  const notify = useTermNotice();
  const [snapshot] = useState({ id: batch.id, revision: batch.revision, rows, hiddenCount });
  const approving = status === "approved";
  const title = approving ? "Утвердить выбранные строки" : "Отклонить выбранные строки";
  const diagnoses = approving ? snapshot.rows.filter(row => row.fact_type === "diagnosis" && !row.alias) : [];
  const [codes, setCodes] = useState<Record<string, string>>(() =>
    Object.fromEntries(diagnoses.map(row => [row.id, row.code ?? ""])));
  const [verified, setVerified] = useState<Record<string, boolean>>({});
  const [confirmed, setConfirmed] = useState(false);
  const [page, setPage] = useState(1);
  const listTop = useRef<HTMLDivElement>(null);
  const [reviewPage, setReviewPage] = useState(1);
  const reviewTop = useRef<HTMLDivElement>(null);
  const pageSize = 5;
  const reviewTotal = Math.ceil(snapshot.rows.length / pageSize);
  const total = Math.ceil(diagnoses.length / pageSize);
  const unchecked = diagnoses.filter(row => !verified[row.id] || !icd10Pattern.test(normalizeIcd10(codes[row.id])));
  const decision = useMutation({
    mutationFn: () => http.post<BatchDetail>(batchUrl(snapshot.id) + "/decision", {
      revision: snapshot.revision,
      status,
      ids: snapshot.rows.map(row => row.id),
      codes: Object.fromEntries(diagnoses.map(row => [row.id, normalizeIcd10(codes[row.id])])),
    }),
    onSuccess: data => {
      updateBatch(client, data);
      notify({ color: "teal", message: approving ? "Выбранные строки утверждены" : "Выбранные строки отклонены" });
      onSaved(data);
    },
    onError: error => {
      if (isConflict(error)) {
        void client.invalidateQueries({ queryKey: batchKey(snapshot.id) });
        void refreshTerminology(client);
      }
    },
  });
  const decisionOnce = useSingleAction(decision);
  const stale = snapshot.revision !== batch.revision || isConflict(decision.error);
  const acrossPages = snapshot.hiddenCount > 0 || reviewTotal > 1;
  const ready = snapshot.rows.length > 0 && !unchecked.length && (!acrossPages || confirmed) && !stale && !decision.isPending;

  return (
    <Modal opened fullScreen={mobile} size="lg" title={title} onClose={() => !decision.isPending && close()}
      closeButtonProps={{ "aria-label": "Закрыть" }}>
      <form onSubmit={event => {
        event.preventDefault();
        if (ready) decisionOnce();
      }}>
        <Stack>
          <Text size="sm">
            {approving ? "Будет добавлено в словарь" : "Будет отклонено"} · {
              plural(snapshot.rows.length, "строка", "строки", "строк")
            }
          </Text>
          {snapshot.hiddenCount > 0 && <Alert color="orange" title="Выбор выходит за пределы страницы">
            Строки вне текущей страницы тоже входят в решение. Их количество — {snapshot.hiddenCount}.
          </Alert>}
          <details open={snapshot.rows.length <= pageSize || snapshot.hiddenCount > 0}>
            <summary style={{ cursor: "pointer" }}>Состав решения · {snapshot.rows.length}</summary>
            <Paper ref={reviewTop} tabIndex={-1} withBorder mt="xs">
              {snapshot.rows.slice((reviewPage - 1) * pageSize, reviewPage * pageSize).map(row => (
                <div key={row.id} className={styles.csvLine}>
                  <Text size="xs" c="dimmed">Строка {row.line}</Text>
                  <CsvTerm row={row} />
                </div>
              ))}
            </Paper>
            {reviewTotal > 1 && <PageNavigation returnTo={reviewTop} total={reviewTotal} value={reviewPage}
              onChange={setReviewPage} />}
          </details>
          {diagnoses.length > 0 && <>
            <Stack gap={4}>
              <Text fw={600} size="sm">Сверьте код МКБ-10 для каждого нового диагноза</Text>
              <Text size="sm" c="dimmed">Проверено {diagnoses.length - unchecked.length} из {diagnoses.length}</Text>
            </Stack>
            <Paper ref={listTop} tabIndex={-1} withBorder className={styles.csvList}>
              {diagnoses.slice((page - 1) * pageSize, page * pageSize).map(row => {
                const code = normalizeIcd10(codes[row.id]);
                const valid = icd10Pattern.test(code);
                return (
                  <div className={styles.csvLine} key={row.id}>
                    <Text fw={600} size="sm">{row.label}</Text>
                    <Text size="xs" c="dimmed">Строка {row.line}</Text>
                    <TextInput label="Код МКБ-10" placeholder="Например, F41.1" maxLength={6}
                      disabled={decision.isPending || stale} value={codes[row.id]}
                      error={!!code && !valid && "Введите код в формате F41 или F41.1."}
                      onChange={event => {
                        const value = event.currentTarget.value;
                        setCodes(previous => ({ ...previous, [row.id]: value }));
                        setVerified(previous => ({ ...previous, [row.id]: false }));
                        setConfirmed(false);
                      }} />
                    <Checkbox label="Код диагноза сверен" checked={!!verified[row.id]}
                      disabled={!valid || decision.isPending || stale}
                      onChange={event => {
                        const checked = event.currentTarget.checked;
                        setVerified(previous => ({ ...previous, [row.id]: checked }));
                      }} />
                  </div>
                );
              })}
            </Paper>
            {total > 1 && <PageNavigation returnTo={listTop} total={total} value={page} onChange={setPage} />}
          </>}
          {acrossPages && <Checkbox label="Проверены все выбранные строки, включая строки на других страницах"
            checked={confirmed} disabled={decision.isPending || stale || !!unchecked.length}
            onChange={event => setConfirmed(event.currentTarget.checked)} />}
          {decision.error && <Alert color={stale ? "orange" : "red"} title="Не удалось сохранить решение">
            {decision.error.message}
          </Alert>}
          {stale && <Text size="sm">Закройте окно и проверьте актуальные строки перед повторным решением.</Text>}
          <Group justify="flex-end">
            <Button variant="default" disabled={decision.isPending} onClick={close}>Отмена</Button>
            <Button type="submit" color={approving ? "teal" : "red"} disabled={!ready} loading={decision.isPending}>
              {approving ? "Утвердить" : "Отклонить"} {plural(snapshot.rows.length, "строку", "строки", "строк")}
            </Button>
          </Group>
        </Stack>
      </form>
    </Modal>
  );
}

export function RollbackDialog({ batch, close, onSaved }: Props) {
  const mobile = useIsMobile();
  const client = useQueryClient();
  const notify = useTermNotice();
  const [snapshot] = useState(batch);
  const [confirmed, setConfirmed] = useState(false);
  const rollback = useMutation({
    mutationFn: () => http.post<BatchDetail>(batchUrl(snapshot.id) + "/rollback", { revision: snapshot.revision }),
    onSuccess: detail => {
      updateBatch(client, detail);
      notify({ color: "teal", message: "Откат партии выполнен" });
      onSaved(detail);
    },
    onError: error => {
      if (isConflict(error)) {
        void client.invalidateQueries({ queryKey: importsKey });
        void refreshTerminology(client);
      }
    },
  });
  const rollbackOnce = useSingleAction(rollback);
  const stale = snapshot.revision !== batch.revision || isConflict(rollback.error);

  return (
    <Modal opened fullScreen={mobile} title="Откатить партию CSV" onClose={() => !rollback.isPending && close()}
      closeButtonProps={{ "aria-label": "Закрыть" }}>
      <Stack>
        <Alert color="orange" title="Откат применяется ко всей партии">
          Утверждённые записи этой партии перестанут использоваться при новых запусках извлечения.
          Ожидающие предложения будут закрыты. В откат входят и последующие правки этих записей.
          История версий и ранее проверенные факты сохранятся.
        </Alert>
        <Text size="sm">Действующие записи: {snapshot.counts.approved} · На проверке: {snapshot.counts.pending}</Text>
        <Text size="sm">Откат блокируют действующие и ожидающие проверки синонимы из других предложений,
          если они ссылаются на понятия этой партии.</Text>
        <Checkbox label="Подтверждаю откат всей партии" checked={confirmed} disabled={rollback.isPending || stale}
          onChange={event => setConfirmed(event.currentTarget.checked)} />
        {rollback.error && <Alert color={stale ? "orange" : "red"} title="Не удалось откатить партию">
          {rollback.error.message}
        </Alert>}
        {stale && <Text size="sm">Закройте окно и проверьте актуальное состояние партии.</Text>}
        <Group justify="flex-end">
          <Button variant="default" disabled={rollback.isPending} onClick={close}>Отмена</Button>
          <Button color="red" loading={rollback.isPending} disabled={!confirmed || stale || batch.blockers > 0}
            onClick={() => rollbackOnce()}>Откатить всю партию</Button>
        </Group>
      </Stack>
    </Modal>
  );
}
