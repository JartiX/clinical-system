import {
  Anchor, Badge, Button, FileInput, Group, NumberInput, Paper, Select, SimpleGrid, Stack, Text, Textarea, TextInput, UnstyledButton,
} from "@mantine/core";
import { IconChevronDown, IconExternalLink } from "@tabler/icons-react";
import { type ReactNode, useEffect, useId, useRef, useState } from "react";
import { PageNavigation } from "../../components/PageNavigation";
import { plural } from "../../lib/format";
import { splitSectionContext, type SectionBoundary } from "./board";
import { sourcePages, type PointSource } from "./guidelinePdfContext";
import {
  changedItemFields, type documentDifferences, documentFieldKeys, documentFields, evidenceLabel, evidenceOptions, evidenceValue, itemFields, joinedHeading,
  type GuidelineDocument, type GuidelineItem,
} from "./guidelineDocuments";
import styles from "./GuidelineEditor.module.css";

type ItemFieldsProps = {
  item: GuidelineItem;
  document: GuidelineDocument;
  change: (fields: Partial<GuidelineItem>) => void;
  errors?: Partial<Record<keyof GuidelineItem, string>>;
  disabled: boolean;
  splitComment?: (range: [number, number]) => void;
  source?: PointSource;
  children?: ReactNode;
};

// Дополнительные поля не занимают место, пока эксперт правит только текст пункта.
function DetailSection({ label, preview, children, invalid = false, openOnRequest = false }: {
  label: string;
  preview?: string;
  children: ReactNode;
  invalid?: boolean;
  openOnRequest?: boolean;
}) {
  const [expanded, setExpanded] = useState(false);
  const id = useId();
  const open = invalid || expanded;
  // После исправления ошибки оставляем поля открытыми, чтобы не потерять фокус при вводе.
  useEffect(() => { if (invalid) setExpanded(true); }, [invalid]);
  useEffect(() => { if (openOnRequest) setExpanded(true); }, [openOnRequest]);
  return (
    <div className={styles.detail}>
      <UnstyledButton type="button" className={styles.detailToggle} aria-expanded={open}
        aria-controls={id} aria-label={label} aria-disabled={invalid} onClick={() => { if (!invalid) setExpanded(!open); }}>
        <IconChevronDown size={16} aria-hidden />
        <span className={styles.detailLabel}>{label}</span>
        {!open && preview && <span className={styles.detailValue}>{preview}</span>}
      </UnstyledButton>
      <div id={id} hidden={!open}>
        {open && <Stack gap="sm" pb="sm">{children}</Stack>}
      </div>
    </div>
  );
}

function contextLabel(boundary: SectionBoundary) {
  const label = boundary.kind === "context" ? "Контекст раздела" : "Следующий раздел " + boundary.section_no;
  return boundary.page ? label + " · с. " + boundary.page : label;
}

export function ItemFields({ item, document, change, errors, disabled, splitComment, children, source }: ItemFieldsProps) {
  const comment = useRef<HTMLTextAreaElement>(null);
  const [whole, setWhole] = useState(false);
  const parts = splitSectionContext(item.comment, source?.boundary);
  const [hasComment] = useState(!!parts.comment);
  const separate = parts.context && parts.boundary && !whole;
  const index = document.items.indexOf(item);
  const joined = joinedHeading(item.section);
  const uurOptions = ["A", "B", "C", ...(/[АВС]/.test(item.uur) ? [item.uur] : [])];
  const heading = [item.section_no, item.section].filter(Boolean).join(" ");
  const levels = [
    item.uur && "УУР " + item.uur,
    item.udd ? evidenceLabel(item.udd) : "",
    item.continues && "Продолжает " + item.continues,
  ].filter(Boolean).join(" · ");
  return (
    <Stack gap="xs">
      <Textarea label="Текст пункта" value={item.text} disabled={disabled} autosize minRows={5} maxRows={16}
        classNames={{ input: styles.pointText }} error={errors?.text}
        onChange={(event) => change({ text: event.currentTarget.value })} />
      {splitComment && (separate ? parts.comment : item.comment).trim() && (
        <Group gap="xs">
          <Button size="xs" variant="light" disabled={disabled} onClick={() => {
            const field = comment.current;
            splitComment(field ? [field.selectionStart, field.selectionEnd] : [0, 0]);
          }}>Выделить в новый пункт</Button>
          <Text size="xs" c="dimmed">Если в комментарий попала другая рекомендация</Text>
        </Group>
      )}
      <div className={styles.details}>
        {(!separate || hasComment) && <DetailSection openOnRequest={whole}
          label={whole ? "Весь фрагмент из оригинала" : item.comment ? "Комментарий к пункту" : "Добавить комментарий"}
          preview={item.comment ? "Открыть текст" : "Если он есть в оригинале"}>
          <Textarea ref={comment} label={whole ? "Комментарий и контекст" : "Комментарий из оригинала"}
            value={separate ? parts.comment : item.comment} disabled={disabled} autosize minRows={2} maxRows={12}
            onChange={(event) => change({
              comment: event.currentTarget.value + (separate ? item.comment.slice(parts.comment.length) : ""),
            })} />
        </DetailSection>}
        {separate && parts.boundary && <DetailSection label={contextLabel(parts.boundary)} preview="Не входит в комментарий">
          <Text size="sm" className={styles.preserved}>{parts.context}</Text>
          <Text size="xs" c="dimmed">При правке комментария этот текст останется без изменений.</Text>
          <Button size="xs" variant="default" disabled={disabled} className={styles.start} onClick={() => setWhole(true)}>
            Править весь фрагмент
          </Button>
        </DetailSection>}
        <DetailSection label="Раздел и страница" preview={heading + " · с. " + sourcePages(item.page, source?.endPage)}
          invalid={Boolean(errors?.section_no || errors?.section || errors?.page)}>
          <Textarea label="Заголовок раздела" value={item.section} disabled={disabled} autosize minRows={1} maxRows={8}
            error={errors?.section} onChange={(event) => change({ section: event.currentTarget.value })} />
          {joined !== item.section && (
            <Group align="center" gap="xs">
              <Text size="xs" c="dimmed">Возможен разрыв после первой буквы заголовка.</Text>
              <Button size="xs" variant="light" disabled={disabled} onClick={() => change({ section: joined })}>Соединить букву</Button>
            </Group>
          )}
          {item.source_section && item.source_section !== item.section && (
            <details className={styles.reference}>
              <summary>Заголовок после распознавания</summary>
              <Text size="sm" className={styles.preserved} mt={4}>{item.source_section}</Text>
            </details>
          )}
          <SimpleGrid cols={2} spacing="sm">
            <TextInput label="Номер раздела" value={item.section_no} disabled={disabled}
              error={errors?.section_no} onChange={(event) => change({ section_no: event.currentTarget.value })} />
            <NumberInput label="Страница PDF" value={item.page || ""} disabled={disabled} suffix={" из " + document.pages}
              error={errors?.page} min={1} max={document.pages} clampBehavior="none" allowDecimal={false} allowNegative={false}
              onChange={(value) => change({ page: typeof value === "number" ? value : 0 })} />
          </SimpleGrid>
          {children}
        </DetailSection>
        <DetailSection label="Уровни и связь пунктов" preview={levels}
          invalid={Boolean(errors?.uur || errors?.udd || errors?.continues)}>
          <SimpleGrid cols={{ base: 1, xs: 2 }} spacing="sm">
            <Select label="УУР" description="Убедительность рекомендации" data={uurOptions} value={item.uur || null}
              disabled={disabled} error={errors?.uur} allowDeselect={false} onChange={(value) => value && change({ uur: value })} />
            <Select label="УДД" description="Достоверность доказательств" data={evidenceOptions}
              value={item.udd ? String(item.udd) : null} disabled={disabled} error={errors?.udd}
              allowDeselect={false} onChange={(value) => value && change({ udd: evidenceValue(value) })} />
          </SimpleGrid>
          {item.udd === "not_stated" && <Text c="orange" size="sm">
            УДД не указан в оригинале. Сверьте страницу PDF. Если строка неразборчива, отложите публикацию до уточнения.
          </Text>}
          {(index > 0 || item.continues) && <Select
            label="Продолжение пункта"
            description="Укажите предыдущий пункт, если этот фрагмент его продолжает."
            placeholder="Самостоятельный пункт"
            value={item.continues ?? null}
            data={document.items.slice(0, index).map(({ id, page }) => ({ value: id, label: id + " · с. " + page }))}
            error={errors?.continues} searchable clearable limit={20} disabled={disabled}
            nothingFoundMessage="Подходящих пунктов нет" onChange={(value) => change({ continues: value })}
          />}
        </DetailSection>
      </div>
    </Stack>
  );
}

export function DocumentFields({ doc, change, errors, disabled, importing }: {
  doc: GuidelineDocument;
  change: (fields: Partial<GuidelineDocument>) => void;
  errors: Partial<Record<keyof GuidelineDocument, string>>;
  disabled: boolean;
  importing: boolean;
}) {
  return (
    <Stack gap="sm">
      <Text size="sm" c="dimmed">{doc.id} · {doc.version} · {doc.source_file} · {plural(doc.pages, "страница", "страницы", "страниц")}</Text>
      <DetailSection label={importing ? "Название и редакция" : "Исправить название рекомендации"}
        invalid={Boolean(errors.title || errors.version)}>
        <Textarea label="Название рекомендации" value={doc.title} disabled={disabled} autosize minRows={1} maxRows={5}
          error={errors.title} maxLength={512} onChange={(event) => change({ title: event.currentTarget.value })} />
        {importing && <Textarea label="Официальная редакция" value={doc.version}
          disabled={disabled} autosize minRows={1} maxRows={3}
          error={errors.version} maxLength={128} onChange={(event) => change({ version: event.currentTarget.value })} />}
      </DetailSection>
    </Stack>
  );
}

type FieldValue = string | number | null | undefined;

// Показываем изменившийся участок, оставляя исходные символы и пробелы в тексте.
function markedChange(value: FieldValue, other: FieldValue) {
  if (value === "" || value == null) return "—";
  if (typeof value !== "string" || typeof other !== "string" || value === other) return value;
  const text = Array.from(value);
  const previous = Array.from(other);
  const limit = Math.min(text.length, previous.length);
  let start = 0;
  let end = 0;
  while (start < limit && text[start] === previous[start]) start++;
  while (end < limit - start && text.at(-1 - end) === previous.at(-1 - end)) end++;
  if (start + end === text.length || start + end === 0) return value;
  return (
    <>
      {text.slice(0, start).join("")}
      <mark className={styles.changedText}>{text.slice(start, text.length - end).join("")}</mark>
      {end > 0 && text.slice(-end).join("")}
    </>
  );
}

export function Difference({ label, before, after, previousLabel = "До правки", nextLabel = "После правки" }: {
  label: string;
  before: FieldValue;
  after: FieldValue;
  previousLabel?: string;
  nextLabel?: string;
}) {
  return (
    <Stack gap={5}>
      <Text size="sm" fw={650}>{label}</Text>
      <SimpleGrid cols={{ base: 1, xs: 2 }} spacing="xs">
        <Paper withBorder p="xs" className={styles.before}>
          <Text c="dimmed" size="xs" fw={600}>{previousLabel}</Text>
          <Text size="sm" className={styles.preserved} mt={3}>{markedChange(before, after)}</Text>
        </Paper>
        <Paper withBorder p="xs" className={styles.after}>
          <Text c="dimmed" size="xs" fw={600}>{nextLabel}</Text>
          <Text size="sm" className={styles.preserved} mt={3}>{markedChange(after, before)}</Text>
        </Paper>
      </SimpleGrid>
    </Stack>
  );
}

export function ItemDifferences({ item, original, restore }: { item: GuidelineItem; original?: GuidelineItem; restore: boolean }) {
  const fields = original ? changedItemFields(item, original) : null;
  if (!fields) return <ItemReading item={item} label={restore ? "Пункт вернётся в действующую редакцию" : "Добавленный пункт"} />;
  if (!fields.length) return <Text size="sm" c="dimmed">{restore ? "Пункт совпадает с действующей редакцией." : "В этом пункте пока нет правок."}</Text>;
  return (
    <Stack gap="sm">
      {fields.map((key) => (
        <Difference
          key={key} label={itemFields[key]}
          before={key === "udd" && original?.udd === "not_stated" ? "Не указан в оригинале"
            : key === "source_section" ? original?.source_section ?? original?.section : original?.[key]}
          after={key === "udd" && item.udd === "not_stated" ? "Не указан в оригинале"
            : key === "source_section" ? item.source_section ?? item.section : item[key]}
          previousLabel={restore ? "Действующая редакция" : undefined}
          nextLabel={restore ? "Восстанавливаемая редакция" : undefined}
        />
      ))}
    </Stack>
  );
}

export function DocumentDifferences({ doc, original, restore }: { doc: GuidelineDocument; original: GuidelineDocument; restore: boolean }) {
  return documentFieldKeys.filter((key) => doc[key] !== original[key]).map((key) => (
    <Difference
      key={key} label={documentFields[key]} before={original[key]} after={doc[key]}
      previousLabel={restore ? "Действующая редакция" : undefined}
      nextLabel={restore ? "Восстанавливаемая редакция" : undefined}
    />
  ));
}

export function ItemReading({ item, label, source }: { item: GuidelineItem; label?: string; source?: PointSource }) {
  const parts = splitSectionContext(item.comment, source?.boundary);
  return (
    <Stack gap="xs" className={styles.wrap}>
      {label && <Text size="sm" c="dimmed" fw={600}>{label}</Text>}
      <Group gap="xs">
        <Text size="sm" c="dimmed">{item.id} · с. {sourcePages(item.page, source?.endPage)}</Text>
        <Badge variant="light" tt="none">УУР {item.uur}</Badge>
        <Badge color={item.udd === "not_stated" ? "orange" : "teal"} variant="light" tt="none">{evidenceLabel(item.udd)}</Badge>
      </Group>
      <Text fw={650} className={styles.preserved}>{item.section_no} · {item.section}</Text>
      {item.source_section && item.source_section !== item.section && (
        <Text size="sm" c="dimmed" className={styles.preserved}>
          Заголовок после распознавания · {item.source_section}
        </Text>
      )}
      <Text className={styles.reading} lh={1.7}>{item.text}</Text>
      {parts.comment && (
        <>
          <Text size="sm" fw={650}>Комментарий к рекомендации</Text>
          <Text size="sm" className={styles.preserved}>{parts.comment}</Text>
        </>
      )}
      {parts.context && parts.boundary && <details className={styles.reference}>
        <summary>{contextLabel(parts.boundary)}</summary>
        <Text size="sm" className={styles.preserved} mt="xs">{parts.context}</Text>
      </details>}
      {item.continues && <Text size="sm" c="dimmed">Продолжение пункта {item.continues}</Text>}
    </Stack>
  );
}

export function RemovedItems({ items }: { items: GuidelineItem[] }) {
  const [offset, setOffset] = useState(1);
  const top = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(false);
  const size = 6;
  const total = Math.ceil(items.length / size);
  const page = Math.max(1, Math.min(offset, total));
  return (
    <details className={styles.reference} onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary>Исключённые пункты · {items.length}</summary>
      {open && (
        <Stack gap="sm" mt="xs" ref={top} tabIndex={-1}>
          {items.slice((page - 1) * size, page * size).map((item) => (
            <Paper withBorder p="sm" key={item.id}><ItemReading item={item} /></Paper>
          ))}
          {total > 1 && <PageNavigation value={page} total={total} className={styles.pager} returnTo={top} onChange={setOffset} />}
        </Stack>
      )}
    </details>
  );
}

export function useOriginalPdf(file: File | null) {
  const [checked, setChecked] = useState<{ file: File; url?: string; error?: string }>();
  useEffect(() => {
    if (!file) return;
    let active = true;
    let url: string | undefined;
    void file.slice(0, 5).text().then((header) => {
      if (!active) return;
      if (!file.name.toLowerCase().endsWith(".pdf") || header !== "%PDF-") {
        setChecked({ file, error: "Выберите PDF-файл подлинника." });
        return;
      }
      url = URL.createObjectURL(file.slice(0, file.size, "application/pdf"));
      setChecked({ file, url });
    }).catch(() => {
      if (active) setChecked({ file, error: "Не удалось открыть PDF-файл." });
    });
    return () => {
      active = false;
      if (url) URL.revokeObjectURL(url);
    };
  }, [file]);
  return file && checked?.file === file ? checked : undefined;
}

export function FileName({ value }: { value: File | File[] | null }) {
  return <span className={styles.preserved}>{Array.isArray(value) ? value.map((file) => file.name).join(", ") : value?.name}</span>;
}

export function OriginalPdf({ file, setFile, checked, doc, item, source }: {
  file: File | null;
  setFile: (value: File | null) => void;
  checked: ReturnType<typeof useOriginalPdf>;
  doc: GuidelineDocument;
  item: GuidelineItem;
  source?: PointSource;
}) {
  return (
    <Stack gap="sm">
      <Paper withBorder p="sm">
        <Stack gap="xs">
          <FileInput label={"Оригинал в PDF · с. " + sourcePages(item.page, source?.endPage) + " из " + doc.pages}
            description="Можно выбрать PDF для сверки. Файл откроется только на вашем устройстве." accept="application/pdf,.pdf"
            classNames={{ input: styles.fileInput }} valueComponent={FileName} placeholder="Выберите PDF-файл"
            clearable clearButtonProps={{ "aria-label": "Убрать выбранный PDF" }}
            value={file} onChange={setFile} error={checked?.error} />
          {checked?.url ? (
            <Anchor size="sm" href={checked.url + "#page=" + Math.max(1, item.page)}
              target="_blank" rel="noopener noreferrer" className={styles.sourceLink}>
              Открыть страницу {item.page} в новой вкладке <IconExternalLink size={16} aria-hidden />
            </Anchor>
          ) : null}
        </Stack>
      </Paper>
      <ItemReading item={item} label="Текст для сверки" source={source} />
    </Stack>
  );
}


export function EditsPreview({ doc, original, differences }: {
  doc: GuidelineDocument;
  original: GuidelineDocument;
  differences: ReturnType<typeof documentDifferences>;
}) {
  const [offset, setOffset] = useState(1);
  const items = doc.items.filter(({ id }) => differences.updated.has(id) || differences.added.has(id));
  const size = 5;
  const pages = Math.ceil(items.length / size);
  const page = Math.max(1, Math.min(offset, pages));
  return (
    <Stack gap="sm">
      <DocumentDifferences doc={doc} original={original} restore={false} />
      {pages > 1 && <PageNavigation value={page} total={pages} onChange={setOffset} />}
      {items.slice((page - 1) * size, page * size).map((item) => {
        const before = differences.originalById.get(item.id);
        const heading = "Пункт " + item.id + " · с. " + item.page;
        const content = <ItemDifferences item={item} original={before} restore={false} />;
        return items.length === 1 ? (
          <Stack gap={4} key={item.id}>
            <Text size="sm" c="dimmed">{heading}</Text>
            {content}
          </Stack>
        ) : (
          <details className={styles.reference} key={item.id}>
            <summary>{heading} · {before ? changedItemFields(item, before).map((field) => itemFields[field]).join(", ") : "Добавлен"}</summary>
            <Stack mt="xs" c="var(--mantine-color-text)">{content}</Stack>
          </details>
        );
      })}
      {differences.removed.length > 0 && <RemovedItems items={differences.removed} />}
    </Stack>
  );
}
