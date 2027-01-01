import {
  Alert, Button, Checkbox, Group, NumberInput, Paper, Select, SimpleGrid, Stack, Text, Textarea, TextInput, Title,
} from "@mantine/core";
import { useEffect, useMemo, useRef, useState } from "react";
import { evidenceOptions, evidenceValue, type GuidelineItem } from "./guidelineDocuments";
import { PointNumber, InsertionPosition } from "./GuidelineInsertionFields";
import { splitOrder } from "./guidelineInsertion";
import { GuidelineOriginal } from "./GuidelineOriginal";
import { pointSource } from "./guidelinePdfContext";
import type { GuidelineEditorState } from "./useGuidelineEditor";
import styles from "./GuidelineEditor.module.css";

export type SplitSelection = { start: number; end: number; text: string };

export function reportRange(comment: string, selection: SplitSelection): [number, number] | null {
  // Отчёт считает символы Unicode, поле ввода — единицы UTF-16 после нормализации переносов.
  const chars = Array.from(comment);
  const { start, end, text } = selection;
  if (!Number.isInteger(start) || !Number.isInteger(end) || start < 0 || end <= start ||
      end > chars.length || chars.slice(start, end).join("") !== text) return null;
  const offset = (index: number) => chars.slice(0, index).join("").replace(/\r\n?/g, "\n").length;
  return [offset(start), offset(end)];
}

type Props = {
  editor: GuidelineEditorState;
  range: [number, number];
};

// Сверяем подписи по тем же признакам, что и при подготовке диапазонов в отчёте.
const grade = /(?:УУР|Уровень\s+убедительности\s+рекомендаци[ий])\s*[:–—−-]?\s*([ABCАВС])\s*(\()?\s*[,;]?\s*(?:УДД|уровень\s+достоверности\s+(?:доказательств|рекомендации))\s*[:–—−-]?\s*(?:([1-5])\b(?![.,]\d)|(?=\)|[.;](?!\d)|$))(\s*\))?[.;]?/gi;
const commentLabel = /^комментар(?:ий|ии)(?=\s|[:–—-])\s*(?::|[–—-](?=\s))?\s*/i;

function parts(value: string) {
  const grades = Array.from(value.matchAll(grade)).filter(match => !!match[2] === !!match[4]);
  const first = grades[0];
  if (!first) return { text: value.trim(), comment: "", uur: "", udd: 0 };
  const tail = value.slice(first.index! + first[0].length).trim();
  return {
    text: value.slice(0, first.index).trim(),
    comment: tail.replace(commentLabel, ""),
    uur: first[1].toUpperCase().replace("А", "A").replace("В", "B").replace("С", "C"),
    // Пустая подпись требует сверки. Отсутствие уровня отмечает только эксперт.
    udd: first[3] ? Number(first[3]) : 0,
    levels: first[0],
    multiple: grades.length > 1,
  };
}

const comparable = (text: string) => text.normalize("NFKC").toLowerCase().replace(/ё/g, "е")
  .replace(/^[\s•●▪–—−-]+|[\s.;]+$/g, "").replace(/\s+/g, " ");
const compact = (value: string) => value.replace(/\s+/g, "");

export function SplitGuidelinePoint({ editor, range }: Props) {
  const { active: item, doc, original, newId, cancelSplit: cancel, splitPoint: apply, sourcePage } = editor;
  const context = pointSource(editor.sourceInfo, item);
  const initialPage = sourcePage && sourcePage >= 1 && sourcePage <= doc.pages ? sourcePage : item.page;
  const [pdfPage, setPdfPage] = useState<number>();
  const [showPdf, setShowPdf] = useState(false);
  // Координаты выделения в textarea отсчитываются после замены CRLF на LF.
  const source = item.comment.replace(/\r\n?/g, "\n");
  const input = useRef<HTMLTextAreaElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const [start, setStart] = useState<number | string>(range[0] + 1);
  const [end, setEnd] = useState<number | string>(range[1] > range[0] ? range[1] : "");
  const [point, setPoint] = useState<GuidelineItem>();
  const [confirmed, setConfirmed] = useState(false);
  const [edited, setEdited] = useState(false);
  const from = Number(start) - 1;
  const to = Number(end);
  const valid = Number.isInteger(from) && Number.isInteger(to) && from >= 0 && to > from && to <= source.length
    && !/[\uDC00-\uDFFF]/.test(source.charAt(from)) && !/[\uD800-\uDBFF]/.test(source.charAt(to - 1));
  const selection = valid ? source.slice(from, to) : "";
  const remaining = valid ? [source.slice(0, from).trimEnd(), source.slice(to).trimStart()].filter(Boolean).join("\n") : source;
  const parsed = parts(selection);
  const { positions, suggested } = useMemo(() => splitOrder(doc, original, item, parsed.text),
    [doc, original, item, parsed.text]);
  const existing = useMemo(() => new Map(doc.items.map(row => [comparable(row.text), row])), [doc.items]);
  const [after, setAfter] = useState<string | null>(null);
  const insertAt = positions.findIndex(row => row.id === after);
  const next = insertAt >= 0 ? doc.items[doc.items.indexOf(positions[insertAt]) + 1] : undefined;
  const checking = !!point;
  useEffect(() => {
    heading.current?.focus();
    heading.current?.scrollIntoView({ block: "start" });
  }, [checking]);
  useEffect(() => {
    const field = input.current;
    if (!showPdf && !checking && valid && field && (field.selectionStart !== from || field.selectionEnd !== to)) {
      field.setSelectionRange(from, to);
    }
  }, [showPdf, checking, valid, from, to]);

  function toggleOriginal() {
    if (!showPdf) setPdfPage(page);
    else if (!point && valid) requestAnimationFrame(() => input.current?.focus({ preventScroll: true }));
    setShowPdf(!showPdf);
  }

  function begin() {
    if (!newId) return;
    setAfter(suggested);
    setPoint({
      id: newId,
      section_no: item.section_no, section: item.section, page: initialPage,
      text: parsed.text, comment: parsed.comment, uur: parsed.uur, udd: parsed.udd, continues: null,
    });
    setEdited(false);
    setConfirmed(false);
  }

  function change(update: Partial<GuidelineItem>) {
    setPoint(current => current && { ...current, ...update });
    setEdited(true);
    setConfirmed(false);
  }

  function discard() {
    return !edited || window.confirm("Сбросить введённые поля нового пункта? Исходный комментарий сохранится.");
  }

  const invalidPage = point && (!Number.isInteger(point.page) || point.page < 1 || point.page > doc.pages);
  const mismatch = point && compact(point.text + point.comment) !== compact(parsed.text + parsed.comment);
  const text = point && comparable(point.text);
  const duplicate = text && existing.get(text);
  const ready = point && text && point.section_no.trim() && point.section.trim() &&
    point.uur && point.udd && !mismatch && !duplicate && point.id === newId && insertAt >= 0 && !invalidPage;
  const page = point && !invalidPage ? point.page : initialPage;
  const pageConflict = point && !invalidPage && insertAt >= 0 &&
    (positions[insertAt].page > point.page || (next && next.page < point.page));
  const left = (
    <Paper withBorder p="sm" className={styles.before}>
      <Text size="sm" fw={650}>Останется в комментарии {item.id}</Text>
      <Text size="sm" mt="xs" className={styles.splitPreview}>{remaining || "Комментарий будет пустым."}</Text>
    </Paper>
  );
  const right = (
    <Paper withBorder p="sm" className={styles.after}>
      <Text size="sm" fw={650}>Переносимый фрагмент</Text>
      <Text size="sm" mt="xs" className={styles.splitPreview}>{selection || "Выберите границы фрагмента."}</Text>
    </Paper>
  );

  return (
    <Stack gap="sm" className={styles.wrap}>
      <Group justify="space-between" gap="xs">
        <Title order={3} size="h4" tabIndex={-1} ref={heading} className={styles.splitHeading}>
          {point ? "2 из 2 · Проверьте новый пункт" : "1 из 2 · Комментарий к пункту " + item.id}
        </Title>
        <Button size="sm" variant="light" onClick={toggleOriginal}>
          {showPdf ? (point ? "К полям пункта" : "К выделению") : "Оригинал PDF · с. " + page}
        </Button>
      </Group>
      <PointNumber id={newId} />
      {pdfPage !== undefined && <div hidden={!showPdf}>
        <GuidelineOriginal editor={editor} page={pdfPage} item={point ?? item}
          source={point ? { endPage: context.endPage } : context} />
      </div>}
      <div hidden={showPdf}>
        <Stack gap="sm">
          {!point ? (
            <>
              <Textarea label="Комментарий из оригинала" description="Выделите одну рекомендацию вместе с уровнями и комментарием или введите номера первого и последнего символов."
                ref={input} value={source} readOnly autosize minRows={5} maxRows={12} classNames={{ input: styles.pointText }}
                onSelect={event => {
                  const { selectionStart, selectionEnd } = event.currentTarget;
                  if (selectionEnd > selectionStart) {
                    setStart(selectionStart + 1);
                    setEnd(selectionEnd);
                  }
                }} />
              <Group gap="sm" align="end">
                <NumberInput label="Начало" value={start} onChange={setStart} min={1} max={source.length}
                  w={120} clampBehavior="none" allowDecimal={false} allowNegative={false} />
                <NumberInput label="Конец включительно" value={end} onChange={setEnd} min={1} max={source.length}
                  w={152} clampBehavior="none" allowDecimal={false} allowNegative={false} />
                <Button variant="light" onClick={() => setEnd(source.length)}>До конца текста</Button>
                <Text size="sm" c="dimmed" aria-live="polite">Выбрано {selection.length} из {source.length}</Text>
              </Group>
              <SimpleGrid cols={{ base: 1, sm: 2 }} spacing="sm">{left}{right}</SimpleGrid>
              {parsed.multiple ? <Alert color="orange">Выбрано несколько пар УУР и УДД. Отделяйте по одной рекомендации.</Alert>
                : end !== "" && !selection.trim() && <Text c="red" size="sm">Укажите границы непустого фрагмента в пределах комментария.</Text>}
              <Group justify="space-between">
                <Button variant="default" onClick={cancel}>Отмена</Button>
                <Button disabled={!selection.trim() || parsed.multiple || !newId}
                  onClick={begin}>Проверить новый пункт</Button>
              </Group>
            </>
          ) : (
            <>
              <div className={styles.splitLayout}>
                <Stack gap="sm" className={styles.wrap}>
                  {right}{left}
                  {positions.length > 1 && <details className={styles.reference}>
                    <summary>Пункты после {item.id}</summary>
                    {positions.slice(1).map(row => <Text key={row.id} size="sm" mt="xs">
                      <strong>{row.id} · с. {row.page}</strong> {row.text}
                    </Text>)}
                  </details>}
                </Stack>
                <Stack gap="sm" className={styles.wrap}>
                  {positions.length > 1
                    ? <InsertionPosition items={positions} value={after}
                        change={id => { setAfter(id); setConfirmed(false); setEdited(true); }} />
                    : <Text size="sm">Вставить после {item.id} · с. {item.page}</Text>}
                  {after && <Text size="sm" c="dimmed">
                    {after} → <strong>{point.id}</strong> → {next?.id ?? "конец документа"}
                  </Text>}
                  {!suggested && <Text size="sm" c="orange">По исходному комментарию порядок неясен. Сверьте с PDF и выберите место вставки.</Text>}
                  {suggested && after !== suggested && <Alert color="orange">По исходному комментарию пункт следует за {suggested}. Проверьте выбранное место по PDF.</Alert>}
                  {pageConflict && <Alert color="orange">Страница не согласуется с соседними пунктами. Проверьте страницу и место вставки.</Alert>}
                  <Textarea label="Текст нового пункта" value={point.text} autosize minRows={3} maxRows={10}
                    error={!text ? "Выберите фрагмент с текстом рекомендации." : undefined}
                    onChange={event => change({ text: event.currentTarget.value })} />
                  {duplicate && <Alert color="orange">Этот текст уже есть в пункте {duplicate.id} на странице {duplicate.page}. Проверьте границы перед переносом.</Alert>}
                  <Textarea label="Комментарий нового пункта" value={point.comment} autosize minRows={2} maxRows={8}
                    onChange={event => change({ comment: event.currentTarget.value })} />
                  {mismatch && <Alert color="orange">Сохраните весь текст фрагмента в этих двух полях в исходном порядке. Исправить формулировку можно после разделения.</Alert>}
                  <TextInput label="Заголовок раздела" value={point.section} error={!point.section.trim() ? "Укажите раздел." : undefined}
                    onChange={event => change({ section: event.currentTarget.value })} />
                  <SimpleGrid cols={2} spacing="xs">
                    <TextInput label="Номер раздела" value={point.section_no} error={!point.section_no.trim() ? "Укажите номер." : undefined}
                      onChange={event => change({ section_no: event.currentTarget.value })} />
                    <NumberInput label="Страница PDF" value={point.page || ""} min={1} max={doc.pages} clampBehavior="none"
                      error={invalidPage ? "От 1 до " + doc.pages : undefined} allowDecimal={false} allowNegative={false}
                      onChange={value => change({ page: typeof value === "number" ? value : 0 })} />
                  </SimpleGrid>
                  <SimpleGrid cols={{ base: 1, xs: 2 }} spacing="xs">
                    <Select label="УУР" data={["A", "B", "C"]} value={point.uur || null} allowDeselect={false}
                      placeholder="Выберите" onChange={value => value && change({ uur: value })} />
                    <Select label="УДД" data={evidenceOptions} value={point.udd ? String(point.udd) : null}
                      allowDeselect={false} placeholder="Выберите" onChange={value => value && change({ udd: evidenceValue(value) })} />
                  </SimpleGrid>
                  <Text size="xs" c="dimmed">{parsed.levels ? "Строка в исходном тексте · " + parsed.levels : "Сверьте оба уровня с подлинником."}</Text>
                  {parsed.levels && !parsed.udd && !point.udd && <Text size="sm" c="orange">
                    В выделенном фрагменте нет значения УДД. Проверьте подлинник и выберите значение вручную.
                  </Text>}
                  {point.udd === "not_stated" && <Alert color="orange">
                    Сверьте страницу PDF. Выбирайте эту отметку только при отсутствии УДД в оригинале.
                  </Alert>}
                </Stack>
              </div>
              <Checkbox checked={confirmed} disabled={!ready} onChange={event => setConfirmed(event.currentTarget.checked)}
                label="Сверены границы, место вставки, текст обоих пунктов, раздел, страница и уровни. Я подтверждаю разделение." />
              <Group justify="space-between" className={styles.footer}>
                <Group gap="xs">
                  <Button variant="default" onClick={() => { if (discard()) setPoint(undefined); }}>К границам</Button>
                  <Button variant="subtle" onClick={() => { if (discard()) cancel(); }}>Отмена</Button>
                </Group>
                <Button disabled={!ready || !confirmed} onClick={() => after && apply(remaining, point, after)}>Разделить в черновике</Button>
              </Group>
            </>
          )}
        </Stack>
      </div>
    </Stack>
  );
}
