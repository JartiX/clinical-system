import {
  Alert, Anchor, Badge, Button, FileInput, Group, NumberInput, Pagination, Paper, Select, SimpleGrid, Stack, Text, Textarea, TextInput,
} from "@mantine/core";
import { IconExternalLink } from "@tabler/icons-react";
import { useEffect, useState } from "react";
import {
  changedItemFields, documentFieldKeys, documentFields, itemFields, joinedHeading,
  type GuidelineDocument, type GuidelineItem,
} from "./guidelineDocuments";
import styles from "./GuidelineEditor.module.css";

type ItemFieldsProps = {
  item: GuidelineItem;
  document: GuidelineDocument;
  change: (fields: Partial<GuidelineItem>) => void;
  errors?: Partial<Record<keyof GuidelineItem, string>>;
  disabled: boolean;
};

export function ItemFields({ item, document, change, errors, disabled }: ItemFieldsProps) {
  const index = document.items.indexOf(item);
  const joined = joinedHeading(item.section);
  const uurOptions = ["A", "B", "C", ...(/[АВС]/.test(item.uur) ? [item.uur] : [])];
  return (
    <Stack gap="sm">
      <SimpleGrid cols={{ base: 1, xs: 2 }} spacing="sm">
        <TextInput label="Номер раздела" description="По оглавлению документа" value={item.section_no} disabled={disabled}
          error={errors?.section_no} onChange={(event) => change({ section_no: event.currentTarget.value })} />
        <NumberInput label="Страница PDF" value={item.page || ""} disabled={disabled}
          description={`От 1 до ${document.pages}`}
          error={errors?.page} min={1} max={document.pages} clampBehavior="none" allowDecimal={false} allowNegative={false}
          onChange={(value) => change({ page: typeof value === "number" ? value : 0 })} />
      </SimpleGrid>
      <Textarea label="Заголовок раздела" value={item.section} disabled={disabled} autosize minRows={2} maxRows={8}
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
      <Textarea label="Текст пункта" value={item.text} disabled={disabled} autosize minRows={5} maxRows={16}
        error={errors?.text} onChange={(event) => change({ text: event.currentTarget.value })} />
      <Textarea label="Комментарий" value={item.comment} disabled={disabled} autosize minRows={2} maxRows={10}
        onChange={(event) => change({ comment: event.currentTarget.value })} />
      <SimpleGrid cols={2} spacing="sm">
        <Select label="УУР" data={uurOptions} value={item.uur} disabled={disabled} error={errors?.uur}
          allowDeselect={false} onChange={(value) => value && change({ uur: value })} />
        <Select label="УДД" data={["1", "2", "3", "4", "5"]} value={String(item.udd)} disabled={disabled} error={errors?.udd}
          allowDeselect={false} onChange={(value) => value && change({ udd: Number(value) })} />
      </SimpleGrid>
      <Select
        label="Продолжение пункта"
        description="Выберите предшествующий пункт, если этот фрагмент его продолжает."
        placeholder="Самостоятельный пункт"
        value={item.continues ?? null}
        data={document.items.slice(0, index).map(({ id, page }) => ({ value: id, label: id + " · с. " + page }))}
        error={errors?.continues}
        searchable clearable limit={20}
        disabled={disabled || (index === 0 && !item.continues)}
        nothingFoundMessage="Подходящих пунктов нет"
        onChange={(value) => change({ continues: value })}
      />
    </Stack>
  );
}

export function DocumentFields({ doc, change, errors, disabled, canChangeVersion }: {
  doc: GuidelineDocument;
  change: (fields: Partial<GuidelineDocument>) => void;
  errors: Partial<Record<keyof GuidelineDocument, string>>;
  disabled: boolean;
  canChangeVersion: boolean;
}) {
  return (
    <Stack gap="sm">
      <Textarea label="Название рекомендации" value={doc.title} disabled={disabled} autosize minRows={1} maxRows={5}
        error={errors.title} maxLength={512} onChange={(event) => change({ title: event.currentTarget.value })} />
      <SimpleGrid cols={{ base: 1, xs: 2 }} spacing="sm">
        <Textarea label="Официальная редакция" value={doc.version}
          disabled={disabled} readOnly={!canChangeVersion} autosize minRows={1} maxRows={3}
          error={errors.version} maxLength={128} onChange={(event) => change({ version: event.currentTarget.value })} />
        <NumberInput label="Страниц в оригинале" value={doc.pages || ""} disabled={disabled} error={errors.pages}
          min={1} allowDecimal={false} allowNegative={false} onChange={(value) => change({ pages: typeof value === "number" ? value : 0 })} />
      </SimpleGrid>
      <Textarea label="Имя файла оригинала" value={doc.source_file} disabled={disabled} autosize minRows={1} maxRows={5}
        error={errors.source_file} maxLength={256} onChange={(event) => change({ source_file: event.currentTarget.value })} />
    </Stack>
  );
}

type FieldValue = string | number | null | undefined;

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
          <Text size="sm" className={styles.preserved} mt={3}>{before === "" || before == null ? "—" : before}</Text>
        </Paper>
        <Paper withBorder p="xs" className={styles.after}>
          <Text c="dimmed" size="xs" fw={600}>{nextLabel}</Text>
          <Text size="sm" className={styles.preserved} mt={3}>{after === "" || after == null ? "—" : after}</Text>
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
            before={key === "source_section" ? original?.source_section ?? original?.section : original?.[key]}
            after={key === "source_section" ? item.source_section ?? item.section : item[key]}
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

export function ItemReading({ item, label }: { item: GuidelineItem; label?: string }) {
  return (
    <Stack gap="xs" className={styles.wrap}>
      {label && <Text size="sm" c="dimmed" fw={600}>{label}</Text>}
      <Group gap="xs">
        <Text size="sm" c="dimmed">{item.id} · с. {item.page}</Text>
        <Badge variant="light" tt="none">УУР {item.uur}</Badge>
        <Badge color="teal" variant="light" tt="none">УДД {item.udd}</Badge>
      </Group>
      <Text fw={650} className={styles.preserved}>{item.section_no} · {item.section}</Text>
      {item.source_section && item.source_section !== item.section && (
        <Text size="sm" c="dimmed" className={styles.preserved}>
          Заголовок после распознавания · {item.source_section}
        </Text>
      )}
      <Text className={styles.reading} lh={1.7}>{item.text}</Text>
      {item.comment && (
        <>
          <Text size="sm" fw={650}>Комментарий к рекомендации</Text>
          <Text size="sm" className={styles.preserved}>{item.comment}</Text>
        </>
      )}
      {item.continues && <Text size="sm" c="dimmed">Продолжение пункта {item.continues}</Text>}
    </Stack>
  );
}

export function RemovedItems({ items }: { items: GuidelineItem[] }) {
  const [offset, setOffset] = useState(1);
  const [open, setOpen] = useState(false);
  const size = 6;
  const total = Math.ceil(items.length / size);
  const page = Math.max(1, Math.min(offset, total));
  return (
    <details className={styles.reference} onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary>Исключённые пункты · {items.length}</summary>
      {open && (
        <Stack gap="sm" mt="xs">
          {items.slice((page - 1) * size, page * size).map((item) => (
            <Paper withBorder p="sm" key={item.id}><ItemReading item={item} /></Paper>
          ))}
          {total > 1 && <Pagination size="sm" value={page} total={total} siblings={0} className={styles.pager} onChange={setOffset} />}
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

export function OriginalPdf({ file, setFile, checked, doc, item }: {
  file: File | null;
  setFile: (value: File | null) => void;
  checked: ReturnType<typeof useOriginalPdf>;
  doc: GuidelineDocument;
  item: GuidelineItem;
}) {
  return (
    <Stack gap="sm">
      <Paper withBorder p="sm">
        <Stack gap="xs">
          <Text size="sm" className={styles.wrap}>Источник · {doc.source_file} · с. {item.page}</Text>
          <FileInput label="Подлинник в PDF" description="Файл открывается на вашем устройстве." accept="application/pdf,.pdf"
            classNames={{ input: styles.fileInput }} valueComponent={FileName} placeholder="Выберите PDF-файл"
            clearable clearButtonProps={{ "aria-label": "Убрать выбранный PDF" }}
            value={file} onChange={setFile} error={checked?.error} />
          {checked?.url ? (
            <Anchor size="sm" href={checked.url + "#page=" + Math.max(1, item.page)}
              target="_blank" rel="noopener noreferrer" className={styles.sourceLink}>
              Открыть страницу {item.page} в новой вкладке <IconExternalLink size={16} aria-hidden />
            </Anchor>
          ) : !file && (
            <Alert color="blue">Можно открыть подлинник на компьютере и сверить указанную страницу.</Alert>
          )}
        </Stack>
      </Paper>
      <ItemReading item={item} label="Текст для сверки" />
    </Stack>
  );
}
