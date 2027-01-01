import { useSingleAction } from "../../lib/useSingleAction";
import { Alert, Button, Group, Modal, Stack, Text, TextInput } from "@mantine/core";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { ApiError, enc, http } from "../../api/client";
import { useIsMobile } from "../../lib/useIsMobile";
import { useTermNotice } from "./notice";
import {
  factTypeLabel, generatedCode, icd10Pattern, normalizeIcd10, refreshTerminology,
  terminologyUrl, useTerminology, type DecisionStatus, type Proposal,
} from "./terminology";

export type Decision = { proposal: Proposal; status: DecisionStatus };

const decisionActions: Record<DecisionStatus, { label: string; color: string; success: string }> = {
  approved: { label: "Утвердить", color: "teal", success: "Предложение утверждено" },
  rejected: { label: "Отклонить", color: "red", success: "Предложение отклонено" },
  revoked: { label: "Отозвать", color: "red", success: "Запись отозвана из словаря" },
};

export function DecisionDialog({ decision: { proposal, status }, close, fromFact = false }: {
  decision: Decision; close: () => void; fromFact?: boolean;
}) {
  const mobile = useIsMobile();
  const client = useQueryClient();
  const notify = useTermNotice();
  const action = decisionActions[status];
  const glossary = useTerminology();
  const current = glossary.data?.proposals.find(row => row.id === proposal.id);
  const stale = current?.status !== proposal.status || current?.version !== proposal.version;
  const requiresCode = status === "approved" && proposal.fact_type === "diagnosis" && !proposal.alias;
  const [code, setCode] = useState(proposal.code ?? "");
  const diagnosisCode = normalizeIcd10(code);
  const invalidCode = requiresCode && !icd10Pattern.test(diagnosisCode);
  const blocked = invalidCode || stale || glossary.isError || glossary.isFetching;
  const decide = useMutation({
    mutationFn: () => http.post(terminologyUrl + "/" + enc(proposal.id) + "/decision", {
      status,
      version: proposal.version,
      code: requiresCode ? diagnosisCode : undefined,
    }),
    onSuccess: async () => {
      await refreshTerminology(client);
      notify({ color: "teal", message: action.success + " · " + (proposal.alias ?? proposal.label) });
      close();
    },
    onError: error => {
      if (!(error instanceof ApiError) || error.status !== 422) void refreshTerminology(client);
    },
  });
  const decideOnce = useSingleAction(decide);
  return (
    <Modal opened fullScreen={mobile} title={fromFact ? "Проверка заявки в словарь" : action.label + " предложение"}
      onClose={() => !decide.isPending && close()} closeButtonProps={{ "aria-label": "Закрыть", disabled: decide.isPending }}>
      <form onSubmit={event => {
        event.preventDefault();
        event.stopPropagation();
        if (!blocked && !decide.isPending) decideOnce();
      }}>
        <Stack>
          <Text fw={600}>{proposal.alias ?? proposal.label}</Text>
          {proposal.alias && <Text size="sm">Синоним понятия «{proposal.label}»</Text>}
          <Text size="sm" c="dimmed">
            {[factTypeLabel(proposal.fact_type), !generatedCode(proposal.code) && proposal.code, proposal.unit].filter(Boolean).join(" · ")}
          </Text>
          {fromFact && <Text size="sm">Заявка на проверке. Утверждение публикует запись в общем словаре. Правки в карте сохраняются отдельно.</Text>}
          {!fromFact && status === "approved" && <Text size="sm">После утверждения запись будет использоваться при извлечении фактов.</Text>}
          {status === "revoked" && (
            <Alert color="orange">
              {proposal.alias
                ? "Синоним перестанет использоваться при новых запусках извлечения."
                : "Понятие и его синонимы перестанут использоваться при новых запусках извлечения. Ожидающие синонимы этого источника будут отклонены."}
            </Alert>
          )}
          {requiresCode && (
            <TextInput label="Код МКБ-10" required placeholder="Например, F41.1" maxLength={6} value={code}
              error={!!diagnosisCode && invalidCode && "Введите код в формате F41 или F41.1."}
              disabled={decide.isPending} onChange={event => {
                if (decide.error instanceof ApiError && decide.error.status === 422) decide.reset();
                setCode(event.currentTarget.value);
              }} />
          )}
          {!decide.isPending && glossary.isError && <Alert color="red" title="Не удалось сверить состояние заявки">
            <Button size="xs" loading={glossary.isFetching} onClick={() => void glossary.refetch()}>Повторить сверку</Button>
          </Alert>}
          {!decide.isPending && !glossary.isFetching && !glossary.isError && stale && <Alert color="orange">
            Заявка изменилась. Закройте окно и проверьте актуальные сведения.
          </Alert>}
          {decide.error && <Alert color="red" title="Не удалось сохранить решение">{decide.error.message}</Alert>}
          <Group justify="flex-end">
            <Button variant="default" disabled={decide.isPending} onClick={close}>
              {fromFact ? (stale ? "Закрыть" : "Оставить на проверке") : "Отмена"}
            </Button>
            <Button type="submit" color={action.color} loading={decide.isPending} disabled={blocked}>{action.label}</Button>
          </Group>
        </Stack>
      </form>
    </Modal>
  );
}
