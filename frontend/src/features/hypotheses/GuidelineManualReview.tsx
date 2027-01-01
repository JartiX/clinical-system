import { Button, Stack, Text } from "@mantine/core";
import { useLayoutEffect, useRef } from "react";
import type { Finding, OpenDraft, Report } from "./guidelineChecks";
import { evidenceLabel, itemFields } from "./guidelineDocuments";
import { splitSectionContext } from "./board";
import { Difference } from "./GuidelineFields";
import styles from "./GuidelineCheckDialog.module.css";

const observations = {
  manual_split: "Рекомендации уже выделены в черновике. Повторное разделение не требуется.",
  included: "Фрагмент учтён в предложенной правке. Решение принимается в карточке этой правки.",
  covered: "Фрагмент уже присутствует в разметке. При повторной сверке пропуск не обнаружен.",
  outside: "Справочный текст без самостоятельной рекомендации и собственных уровней доказательности.",
  source: "Особенность печатного оригинала. Сохраняем исходную запись, пока нет уточнения издателя.",
  heading: "После комментария начинается другой раздел. Его текст сохранён отдельно при отображении.",
};
const instructions = {
  boundary: "Сверьте конец предыдущего пункта и начало следующего. Проверьте, где заканчивается комментарий и нет ли пропуска на стыке страниц.",
  unreadable: "Увеличьте скан и сравните плохо читаемый фрагмент с текстом и комментарием пункта.",
  missing: "Найдите все начала пунктов в PDF и сравните со списком ниже. Проверьте, не пропущен ли пункт или его продолжение.",
  source: "Сверьте выделенное место с PDF. Отличите ошибку распознавания от ошибки в самом оригинале.",
  metadata: "Сравните номер и заголовок раздела, УУР и УДД каждого пункта с подписями в PDF.",
  mismatch: "Сравните формулировку в PDF с текстом и комментарием пункта. Проверьте числа, ссылки и знаки препинания.",
};

function highlighted(text: string, quote: string) {
  const start = quote ? text.indexOf(quote) : -1;
  return start < 0 ? text : <>{text.slice(0, start)}<mark>{quote}</mark>{text.slice(start + quote.length)}</>;
}

export function ManualReview({ row, report, busy, edit }: {
  row: Finding; report: Report; busy: boolean; edit?: OpenDraft;
}) {
  const passages = report.draft_passages?.map(p => ({
    ...p, end_page: report.draft_continuations?.[p.id],
  })) ?? report.passages ?? [];
  const boundaries = report.draft_passages ? report.draft_section_boundaries : report.section_boundaries;
  const end = row.end_page ?? row.page;
  const previous = passages.filter(item => item.page < row.page).pop();
  const onPage = passages.filter(item =>
    item.page <= end && (item.end_page ?? item.page) >= row.page);
  const ids = new Set(onPage.map(item => item.id));
  if (row.observation?.point) ids.add(row.observation.point);
  if (row.id) ids.add(row.id);
  const suggestions = row.review_suggestions ?? [];
  for (const suggestion of suggestions) if (suggestion.id) ids.add(suggestion.id);
  if (previous && previous.page === row.page - 1 && !previous.end_page) ids.add(previous.id);
  const parents = new Set(onPage.map(item => item.continues));
  const context = passages.filter(item => ids.has(item.id) || parents.has(item.id)
    || (item.continues && ids.has(item.continues)));
  const quote = row.quote?.trim() ?? "";
  const matches = quote ? context.filter(item => item.text.includes(quote) || item.comment.includes(quote)
    || item.section.includes(quote)) : [];
  const target = matches.find(item => item.id === row.id) ?? matches.find(item => onPage.includes(item))
    ?? matches[0] ?? context.find(item => item.id === (row.id ?? row.observation?.point))
    ?? context.find(item => suggestions.some(suggestion => suggestion.id === item.id))
    ?? (row.reason === "source" ? onPage.find(item => item.page === row.page) ?? onPage[0] : undefined);
  const list = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const box = list.current;
    const active = box?.querySelector("details[open]");
    if (!box || !active) return;
    const mark = active.querySelector("mark");
    const top = (mark ?? active).getBoundingClientRect().top - box.getBoundingClientRect().top;
    box.scrollTop += top - (mark ? box.clientHeight / 2 : 0);
  }, [target?.id, quote]);
  const hint = row.observation ? observations[row.observation.reason] : row.reason ? instructions[row.reason] : row.kind === "unmatched"
    ? "Найдите выделенный пункт в PDF. Сверьте страницу, текст и комментарий, включая продолжение на соседней странице."
    : row.discarded ? instructions.boundary : "Сравните пункты в PDF с разметкой ниже. Проверьте начало и конец каждого пункта, комментарии и переходы между страницами.";
  return <>
    {!row.visual_grade && <Text size="sm">{hint}</Text>}
    {row.reason === "source" && !row.observation && !row.visual_grade && <Text size="sm" c="dimmed">
      Если ошибка напечатана в оригинале, сохраните исходный текст. Не восстанавливайте пропущенные значения по догадке.
    </Text>}
    {target && edit && <Button variant="light" disabled={busy} onClick={() => edit(target.id)}>
      Исправить {target.id} в черновике
    </Button>}
    {quote && <div className={styles.quote}>
      <Text size="xs" fw={600}>{row.visual_grade ? "Конец пункта в разметке" : "Ориентир в оригинале"}
        {matches.length > 0 && " · " + matches.map(item => item.id + (item.comment.includes(quote) ? " · комментарий" : "")).join(", ")}
      </Text>
      <Text size="sm">{quote}</Text>
    </div>}
    {suggestions.length > 0 && <details open={!row.observation} className={styles.suggestions}>
      <summary className={styles.summary}>Варианты модели · {suggestions.length}</summary>
      <Stack gap="xs" mt="xs">
        <Text size="sm">{row.visual_grade
          ? "Показан вариант первого чтения. Если значение видно на странице, укажите его в редакторе."
          : "Не удалось однозначно определить место правки. Сравните варианты с PDF и при необходимости исправьте текст вручную."}</Text>
        {suggestions.map((suggestion, index) => <Difference key={index}
          label={(suggestion.id ? suggestion.id + " · " : "") + (itemFields[suggestion.field as keyof typeof itemFields] ?? suggestion.field)}
          before={suggestion.field === "udd" && suggestion.before === "not_stated" ? "Не указан" : suggestion.before}
          after={suggestion.after} previousLabel="Исходный вариант" nextLabel="Вариант модели" />)}
      </Stack>
    </details>}
    <div>
      <Text size="sm" fw={600}>{report.draft_passages ? "Текущий черновик" : "Разметка на момент сверки"} · с. {row.page}{end > row.page && "–" + end}</Text>
      {!onPage.length && !row.observation && <Text size="sm" c="dimmed">{report.passages
        ? "На этой странице нет отдельных пунктов. Проверьте, продолжается ли предыдущий."
        : "В этом отчёте нет исходного текста разметки."}</Text>}
    </div>
    {!!context.length && <div className={styles.passages} ref={list}>
      {context.map(item => {
        const earlier = item.page < row.page;
        const parts = splitSectionContext(item.comment, boundaries?.[item.id]);
        const location = onPage.includes(item)
          ? earlier ? "Продолжение со стр. " + item.page
            : item.end_page && item.end_page > item.page ? "Стр. " + item.page + "–" + item.end_page : "Стр. " + item.page
          : earlier && item === previous && !item.end_page
            ? "Возможное продолжение со стр. " + item.page : "Связанный пункт · с. " + item.page;
        const words = (earlier && item.comment ? item.comment : item.text).trim().split(/\s+/);
        const anchor = (earlier ? words.slice(-9) : words.slice(0, 9)).join(" ");
        return <details key={item.id} open={item === target} className={styles.passage}>
          <summary>
            <strong>{item.id}</strong> · {location}
            {item.continues && " · Продолжает " + item.continues}
            <span className={styles.anchor}>{earlier ? "Конец" : "Начало"} · {anchor}</span>
          </summary>
          <Stack gap="xs" p="xs" pt={0}>
            <Text size="xs" c="dimmed">{item.section_no} · {highlighted(item.section, quote)} · УУР {item.uur} · {evidenceLabel(item.udd)}</Text>
            {edit && item.id !== target?.id && <Button variant="light" size="xs" disabled={busy} onClick={() => edit(item.id)}>
              Исправить {item.id} в черновике
            </Button>}
            <Text size="sm" style={{ whiteSpace: "pre-wrap" }}>{highlighted(item.text, quote)}</Text>
            {item.comment && <div>
              {parts.comment.trim() && <>
                <Text fw={600} size="xs">Комментарий</Text>
                <Text size="sm" style={{ whiteSpace: "pre-wrap" }}>{highlighted(parts.comment, quote)}</Text>
              </>}
              {parts.context && <>
                <Text fw={600} size="xs" mt="sm">{parts.boundary?.kind === "context"
                  ? "Контекст раздела" : "Следующий раздел · " + parts.boundary?.section_no}</Text>
                <Text size="sm" style={{ whiteSpace: "pre-wrap" }}>{highlighted(parts.context, quote)}</Text>
              </>}
            </div>}
          </Stack>
        </details>;
      })}
    </div>}
    {edit && <>
      <Text size="xs" c="dimmed">Закройте замечание только после сверки. Текст при этом не изменится.</Text>
      {!target && <Button variant="default" disabled={busy} onClick={() => edit(row.id ?? context[0]?.id)}>Исправить в редакторе</Button>}
    </>}
  </>;
}
