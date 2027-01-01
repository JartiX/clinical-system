import { Alert, Button, Group, Paper, Select, SimpleGrid, Stack, Text } from "@mantine/core";
import { DateInput } from "@mantine/dates";
import { IconDeviceFloppy, IconPencil } from "@tabler/icons-react";
import { useState } from "react";
import { useSingleAction } from "../../lib/useSingleAction";
import { useNavigate } from "react-router-dom";
import { useUpdateDocument, useVocabularyOptions } from "../../api/queries";
import type { DocumentDetail, DocumentPatch } from "../../api/types";
import { DATE_SOURCE_LABELS, formatDate } from "../../lib/format";

/** Дата, вид документа и специальность автора. Сохранение создаёт новую версию документа. */
export function DocumentMetaForm({ doc, code, filterSuffix }: { doc: DocumentDetail; code: string; filterSuffix: string }) {
  const navigate = useNavigate();
  const update = useUpdateDocument();
  const typeOptions = useVocabularyOptions("document_type");
  const specialtyOptions = useVocabularyOptions("specialty");

  const [date, setDate] = useState<string | null>(doc.doc_date);
  const [docType, setDocType] = useState<string>(doc.doc_type);
  const [specialty, setSpecialty] = useState<string | null>(doc.specialty);

  const tableDate = doc.date_source === "table";
  const editable = doc.is_current && doc.source_file_status === "active";

  const [editing, setEditing] = useState(!doc.doc_date && editable && !tableDate);
  const patch: DocumentPatch = {};
  if (!tableDate && date !== doc.doc_date) patch.doc_date = date;
  if (docType !== doc.doc_type) patch.doc_type = docType;
  if (specialty !== doc.specialty) patch.specialty = specialty;
  const dirty = Object.keys(patch).length > 0;
  const saveOnce = useSingleAction(update, doc.id);

  // После ухода с документа кэш обновится, но переход к новой версии уже не нужен.
  const save = () => {
    if (!dirty || !editable || update.isPending) return;
    saveOnce({ id: doc.id, patch }, {
      onSuccess: updated => navigate(
        `/patients/${encodeURIComponent(code)}/documents/${updated.id}` + filterSuffix, { replace: true },
      ),
    });
  };

  if (!editing || !editable) {
    return (
      <Group gap="xs" justify="space-between" py={4}>
        <Text size="sm" fw={530} style={{ flex: "1 1 190px" }}>
          {[doc.doc_date ? formatDate(doc.doc_date) : "Без даты", doc.doc_type_label, doc.specialty_label]
            .filter(Boolean).join(" · ")}
        </Text>
        {editable && <Button size="xs" variant="default" leftSection={<IconPencil size={14} />}
          onClick={() => setEditing(true)}>Изменить реквизиты</Button>}
      </Group>
    );
  }
  const cancel = () => {
    update.reset();
    setDate(doc.doc_date);
    setDocType(doc.doc_type);
    setSpecialty(doc.specialty);
    setEditing(false);
  };

  return (
    <Paper withBorder p="sm" bg="var(--mantine-color-default-hover)">
      <Stack gap="sm">
        {tableDate && <Text size="sm" c="dimmed">
          {doc.doc_date ? "Дата документа по отметкам времени в таблице · " + formatDate(doc.doc_date)
            : "Даты записей определяются по отметкам времени в таблице."}
        </Text>}
        <SimpleGrid cols={{ base: 1, "580px": 2 }} type="container" spacing="sm">
          {!tableDate && <DateInput
            label="Дата документа"
            description={doc.doc_date ? (DATE_SOURCE_LABELS[doc.date_source] ?? doc.date_source) : "Не найдена при загрузке"}
            placeholder="ДД.ММ.ГГГГ"
            valueFormat="DD.MM.YYYY"
            value={date}
            onChange={setDate}
            disabled={update.isPending}
            error={!date ? "Укажите дату" : undefined}
            clearable
          />}
          <Select
            label="Вид документа"
            description="Выберите из справочника"
            data={typeOptions}
            value={docType}
            onChange={(v) => v && setDocType(v)}
            allowDeselect={false}
            disabled={update.isPending}
            searchable
          />
          <Select
            label="Специальность автора"
            description="Если известна"
            data={specialtyOptions}
            value={specialty}
            onChange={setSpecialty}
            disabled={update.isPending}
            clearable
            searchable
            placeholder="Не указана"
          />
        </SimpleGrid>
        {update.error && <Alert color="red" title="Не сохранено">{update.error.message}</Alert>}
        <Group justify="space-between" gap="sm">
          <Text size="xs" c="dimmed">
            Система создаст новую версию. Предыдущая останется в истории.
          </Text>
          <Group gap="xs">
            <Button variant="default" disabled={update.isPending} onClick={cancel}>Отмена</Button>
            <Button
              leftSection={<IconDeviceFloppy size={16} />}
              onClick={save}
              disabled={!dirty || !editable}
              loading={update.isPending}
            >
              Сохранить
            </Button>
          </Group>
        </Group>
      </Stack>
    </Paper>
  );
}
