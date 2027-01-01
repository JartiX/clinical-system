import { Anchor, Text } from "@mantine/core";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useLayoutEffect, useRef } from "react";
import { useLocation, useSearchParams } from "react-router-dom";
import { enc, http } from "../../api/client";
import { keys } from "../../api/queries";
import { useScopedNotice } from "../../lib/useScopedNotice";
import type { Fact } from "../facts/facts";
import type { AssistantProps } from "./common";

type Decision = "add" | "patient" | "other" | "dismiss" | "manual" | "restore";
export type Hint = {
  id: string;
  doc_id: string;
  fragment_id: string;
  title: string;
  quote: string;
  before: string;
  after: string;
  start: number;
  end: number;
  kind: "context" | "revision" | "term" | "proposal";
  not_repeated?: boolean;
  review_advice?: Fact["review_advice"];
  proposal: Partial<Fact> & { fact_type: string; label: string };
  related_ids: string[];
  action: "add" | "manual" | "patient" | null;
  revision: string;
  original_label: string;
  catalog_state: "renamed" | "recognized" | "alias" | "removed" | "conflict" | "unit" | null;
};

type Queue = { pending: number; hints: Hint[] };
type Request = { id: string; decision: Decision; revision?: string; confirmed_advice?: boolean };

export function useHintQueue({ code, busy, show, inactive }: Pick<AssistantProps, "code" | "busy" | "show"> & { inactive: boolean }) {
  const client = useQueryClient();
  const [params, setParams] = useSearchParams();
  const location = useLocation();
  const selected = params.get("hint");
  const url = "/api/patients/" + enc(code) + "/assistant/hints";
  const key = [...keys.patient(code), "assistant", "hints"];
  const query = useQuery({ queryKey: key, queryFn: () => http.get<Queue>(url), enabled: !busy });
  const hints = query.data?.hints ?? [];
  const index = selected ? hints.findIndex(item => item.id === selected) : 0;
  const current = hints[index];
  const refresh = () => client.invalidateQueries({ queryKey: keys.patient(code) });
  const decide = useMutation({
    retry: false,
    mutationFn: ({ id, ...body }: Request) => http.post<{ fact_id: string | null }>(url + "/" + enc(id), body),
    onSettled: refresh,
  });
  const locked = busy || decide.isPending || query.isFetching || !!query.error;
  const hidden = inactive || params.has("fact") || busy;
  const { notify, dismiss } = useScopedNotice(JSON.stringify([code, hidden]));
  const screen = useRef({ location, show, hidden, locked });
  const sending = useRef(false);
  useLayoutEffect(() => {
    screen.current = { location, show, hidden, locked };
    return () => { screen.current.hidden = true; };
  });
  const active = () => !screen.current.hidden && screen.current.location === location;
  const select = (hint?: Hint) => {
    setParams({ view: "assistance", ...(hint && { hint: hint.id }) }, { replace: true });
  };
  const advance = (acted: Hint) => {
    const updated = client.getQueryData<Queue>(key)?.hints;
    if (!active() || !updated || updated.some(h => h.id === acted.id)) return;
    const next = hints[index + 1];
    select(updated.find(h => h.id === next?.id) ?? updated[Math.min(index, updated.length - 1)]);
  };
  const afterProposal = async () => {
    await refresh();
    advance(current);
  };

  const execute = (request: Request, hint: Hint) => {
    if (sending.current || screen.current.locked || screen.current.hidden) return;
    sending.current = true;
    dismiss();
    const label = hint.proposal.label;
    decide.mutate(request, {
      onSuccess: ({ fact_id: added }) => {
        if (screen.current.hidden) return;
        if (request.decision === "restore") {
          const restored = client.getQueryData<Queue>(key)?.hints.find(h => h.id === hint.id);
          if (restored) select(restored);
          else notify({ color: "blue", message: "Подсказка больше не требует проверки." });
          return;
        }
        advance(hint);
        const title = added ? "Добавлено на проверку" : request.decision === "other"
          ? "Сведения о другом человеке не добавлены" : "Подсказка снята";
        notify({
          title, color: "teal", autoClose: 10000,
          message: <>
            <Text size="sm" lineClamp={2} style={{ overflowWrap: "anywhere" }}>{label}</Text>
            {added ? <Anchor component="button" size="sm" onClick={() => {
              if (screen.current.hidden) return;
              dismiss();
              screen.current.show(added, [added]);
            }}>Открыть факт</Anchor> :
              <Anchor component="button" size="sm" onClick={() => execute({ id: hint.id, decision: "restore" }, hint)}>
                Вернуть
              </Anchor>}
          </>,
        });
      },
      onError: error => notify({
        color: "red", title: request.decision === "restore" ? "Не удалось вернуть подсказку" : "Решение не подтверждено",
        message: <Text size="sm" style={{ overflowWrap: "anywhere" }}>«{label}». {error.message}</Text>,
      }),
      onSettled: () => { sending.current = false; },
    });
  };
  const submit = (decision: Decision) => {
    const advice = current?.proposal.review_advice ?? current?.review_advice;
    if (!current || decision === "restore") return;
    execute({
      id: current.id, decision, revision: current.revision,
      confirmed_advice: (advice || current.not_repeated) && decision === current.action ? true : undefined,
    }, current);
  };
  const navigate = (step: number) => {
    dismiss();
    select(hints[(index + step + hints.length) % hints.length]);
  };
  return { query, hints, index, current, locked, navigate, select, submit, afterProposal, saving: decide.isPending };
}
