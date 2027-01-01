import { Alert, Button, Checkbox, FileButton, Group, Modal, Paper, Stack, Text } from "@mantine/core";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useLocation } from "react-router-dom";
import { useScopedNotice } from "../../lib/useScopedNotice";
import { enc, http } from "../../api/client";
import { useIsMobile } from "../../lib/useIsMobile";
import { factDate, statuses, summary, types, type Draft, type Fact, type useDrafts } from "./facts";

interface Props {
  code: string;
  facts: Fact[];
  visible: Fact[];
  drafts: ReturnType<typeof useDrafts>;
  disabled: boolean;
  showDrafts: () => void;
}

type Preview = { drafts: Draft[]; unchanged: number };

export function ReviewTools({ code, facts, visible, drafts, disabled, showDrafts }: Props) {
  const base = "/api/patients/" + enc(code) + "/facts";
  const mobile = useIsMobile();
  const client = useQueryClient();
  const [dialog, setDialog] = useState<"accept" | "transfer">();
  const [selected, setSelected] = useState<string[]>([]);
  const { notify, dismiss } = useScopedNotice(useLocation().key);
  const [includeSaved, setIncludeSaved] = useState(true);
  const candidates = visible.filter((f) => f.batch_eligible && !drafts.data[f.id]);
  const chosen = candidates.filter((f) => selected.includes(f.id));
  const pending = facts.flatMap((f) => (drafts.data[f.id] ? [drafts.data[f.id]] : []));
  const obsolete = Object.keys(drafts.data).length - pending.length;
  const hasSaved = facts.some((f) => f.status !== "unconfirmed");
  const refresh = () => client.invalidateQueries({ queryKey: ["patient", code] });
  const accept = useMutation({
    mutationFn: () =>
      http.post<{ accepted: number }>(base + "/accept", {
        facts: chosen.map(({ id, version }) => ({ id, version })),
      }),
    onSuccess: ({ accepted }) => {
      notify({ color: "green", message: "Принято фактов: " + accepted });
      setDialog(undefined);
    },
    onSettled: refresh,
  });
  const download = useMutation({
    mutationFn: async () => {
      const file = await http.post<{ decisions: Draft[] }>(base + "/export", {
        drafts: pending.map(({ id, version, status, changes }) => ({ id, version, status, changes })),
        include_saved: includeSaved,
      });
      const link = document.createElement("a");
      link.href = URL.createObjectURL(new Blob([JSON.stringify(file, null, 2)], { type: "application/json" }));
      link.download = "fact-decisions.json";
      link.click();
      window.setTimeout(() => URL.revokeObjectURL(link.href), 1000);
      return file.decisions.length;
    },
  });
  const upload = useMutation({
    mutationFn: async (file: File) => {
      if (file.size > 16 * 1024 * 1024) throw Error("Размер файла превышает 16 МБ");
      let data: unknown;
      try {
        data = JSON.parse(await file.text());
      } catch {
        throw Error("Не удалось прочитать файл JSON");
      }
      if (
        !data ||
        typeof data !== "object" ||
        !("format" in data) ||
        data.format !== "clinical.fact-decisions.v1" ||
        !("decisions" in data) ||
        !Array.isArray(data.decisions) ||
        !("patient_id" in data) ||
        Object.keys(data).length !== 3
      ) {
        throw Error("Ожидается файл решений этой системы");
      }
      return http.post<Preview>(base + "/import", data);
    },
    onSuccess: refresh,
  });
  const preview = upload.data;
  const incoming = preview?.drafts.filter((d) => !drafts.data[d.id]) ?? [];
  const byId = new Map(facts.map((f) => [f.id, f]));
  const stale = incoming.some((d) => byId.get(d.id)?.version !== d.version);
  const loading = accept.isPending || upload.isPending || download.isPending;
  return (
    <>
      <Group justify="space-between" gap="xs">
        <Button
          size="xs"
          variant="light"
          disabled={disabled || loading || !candidates.length}
          onClick={() => {
            dismiss();
            accept.reset();
            setSelected(candidates.map((f) => f.id));
            setDialog("accept");
          }}
        >
          Принять группой · {candidates.length}
        </Button>
        <Button
          size="xs"
          variant="default"
          disabled={disabled || loading}
          onClick={() => {
            dismiss();
            upload.reset();
            download.reset();
            setIncludeSaved(hasSaved);
            setDialog("transfer");
          }}
        >
          Обмен решениями
        </Button>
      </Group>
      {!!obsolete && (
        <Alert color="orange">
          Черновики к прежним версиям недоступны для применения и экспорта ({obsolete}).
          <Button
            variant="subtle"
            color="orange"
            size="xs"
            onClick={() =>
              drafts.update(
                [],
                Object.keys(drafts.data).filter((id) => !byId.has(id)),
              )
            }
          >
            Удалить устаревшие
          </Button>
        </Alert>
      )}
      <Modal
        opened={dialog === "accept"}
        fullScreen={mobile}
        size="lg"
        title="Принять факты группой"
        onClose={() => !loading && setDialog(undefined)}
        closeButtonProps={{ "aria-label": "Закрыть" }}
      >
        <Stack gap="sm">
          <Text size="sm">
            На этой странице подходят {candidates.length} из {visible.length}. Только факты из правил без
            предупреждений, противоречий, черновиков и решений. Сверьте цитаты и снимите лишние отметки.
          </Text>
          {candidates.map((f) => (
            <Paper withBorder p="sm" key={f.id} style={{ overflowWrap: "anywhere" }}>
              <Checkbox
                checked={selected.includes(f.id)}
                disabled={loading}
                label={f.label}
                onChange={() => {
                  accept.reset();
                  setSelected(ids => ids.includes(f.id) ? ids.filter(id => id !== f.id) : [...ids, f.id]);
                }}
              />
              <Text size="sm" mt={4}>
                {types[f.fact_type]} · {factDate(f)}
                {summary(f) && " · " + summary(f)}
              </Text>
              {f.sources.map((s, i) => (
                <div key={i}>
                  <Text c="dimmed" size="xs" mt={6}>
                    {s.title}
                  </Text>
                  <Text size="sm">«{s.quote}»</Text>
                </div>
              ))}
            </Paper>
          ))}
          {accept.error && <Alert color="red">{accept.error.message}</Alert>}
          <Group>
            <Button
              loading={accept.isPending}
              disabled={disabled || !chosen.length || chosen.length !== selected.length}
              onClick={() => accept.mutate()}
            >
              Принять выбранные · {chosen.length}
            </Button>
            <Button variant="default" disabled={loading} onClick={() => setDialog(undefined)}>
              Отмена
            </Button>
          </Group>
        </Stack>
      </Modal>
      <Modal
        opened={dialog === "transfer"}
        fullScreen={mobile}
        title="Импорт и экспорт решений"
        onClose={() => !loading && setDialog(undefined)}
        closeButtonProps={{ "aria-label": "Закрыть" }}
      >
        <Stack gap="sm">
          <Text fw={600}>Экспорт по всей карте</Text>
          <Text size="sm">
            Черновиков: {pending.length}. Файл содержит идентификаторы, версии, решения и исправленные поля. Цитаты,
            авторы решений и комментарии не включены. Храните файл в защищённом месте.
          </Text>
          {hasSaved && (
            <Checkbox
              label="Добавить решения врача по текущим версиям"
              checked={includeSaved}
              disabled={loading}
              onChange={e => {
                download.reset();
                setIncludeSaved(e.currentTarget.checked);
              }}
            />
          )}
          <Button
            variant="light"
            loading={download.isPending}
            disabled={loading || (!pending.length && !includeSaved)}
            onClick={() => download.mutate()}
          >
            Скачать JSON
          </Button>
          {download.error && <Alert color="red">{download.error.message}</Alert>}
          {download.data && (
            <Text size="sm" c="teal">
              Выгружено решений: {download.data}
            </Text>
          )}
          <Text fw={600}>Импорт в черновики</Text>
          <Text size="sm">
            Только файл этой системы с теми же идентификаторами карты и версий. Существующие черновики сохранятся.
            Каждое решение нужно подтвердить отдельно.
          </Text>
          <FileButton accept=".json,application/json" onChange={(file) => file && upload.mutate(file)}>
            {(props) => (
              <Button {...props} variant="default" disabled={loading} loading={upload.isPending}>
                Выбрать файл
              </Button>
            )}
          </FileButton>
          {upload.error && <Alert color="red">{upload.error.message}</Alert>}
          {preview && !upload.isPending && (
            <>
              <Text size="sm">
                Уже применено: {preview.unchanged}. Пропущено из-за черновика: {preview.drafts.length - incoming.length}
                .
              </Text>
              {stale ? (
                <Alert color="orange">Версии изменились. Проверьте карту и выберите файл заново.</Alert>
              ) : (
                <>
                  {!!incoming.length && (
                    <Button
                      disabled={disabled || loading}
                      onClick={() => {
                        drafts.update(incoming);
                        showDrafts();
                        notify({ color: "green", message: "Добавлено черновиков: " + incoming.length });
                        setDialog(undefined);
                      }}
                    >
                      Добавить черновики · {incoming.length}
                    </Button>
                  )}
                  {incoming.map((d) => (
                    <Text key={d.id} size="sm" style={{ overflowWrap: "anywhere" }}>
                      {byId.get(d.id)?.label} · {statuses[d.status]}
                    </Text>
                  ))}
                </>
              )}
            </>
          )}
        </Stack>
      </Modal>
    </>
  );
}
