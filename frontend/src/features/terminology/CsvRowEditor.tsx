import { Button, Group, Modal, Select, Stack, Text, Textarea, TextInput } from "@mantine/core";
import { useState } from "react";
import { useIsMobile } from "../../lib/useIsMobile";
import type { CsvValues } from "./csv";
import { codeFields, factTypeOptions, generatedCode } from "./terminology";

export function CsvRowEditor({ expert, line, values, close, save }: {
  expert: boolean;
  line: number;
  values: CsvValues;
  close: () => void;
  save: (values: CsvValues) => void;
}) {
  const mobile = useIsMobile();
  const [type, setType] = useState<string | null>(
    factTypeOptions.some(option => option.value === values.fact_type) ? values.fact_type : null,
  );
  const [label, setLabel] = useState(values.label);
  const [code, setCode] = useState(values.code ?? "");
  const [unit, setUnit] = useState(values.unit ?? "");
  const [alias, setAlias] = useState(values.alias ?? "");
  const internal = generatedCode(values.code) && code === values.code;
  const external = type && codeFields[type];
  const diagnosis = type === "diagnosis" && !alias.trim();
  const changed = type !== values.fact_type || label.trim() !== values.label ||
    code.trim() !== (values.code ?? "") || unit.trim() !== (values.unit ?? "") || alias.trim() !== (values.alias ?? "");
  const invalidUnit = type !== "measurement" && !!unit.trim();
  const canSave = changed && !!type && !!label.trim() && !invalidUnit;

  return (
    <Modal opened fullScreen={mobile} title={`Исправить строку ${line}`} onClose={close}
      closeButtonProps={{ "aria-label": "Закрыть" }}>
      <form autoComplete="off" onSubmit={event => {
        event.preventDefault();
        if (type && canSave) {
          save({
            fact_type: type, label: label.trim(), code: code.trim() || null,
            unit: unit.trim() || null, alias: alias.trim() || null,
          });
        }
      }}>
        <Stack>
          <Select label="Тип понятия" data={factTypeOptions} value={type} onChange={setType} required />
          <Textarea label="Название понятия" value={label} onChange={event => setLabel(event.currentTarget.value)}
            required maxLength={120} autosize />
          {internal ? <Group gap="xs">
            <Text size="sm">Сохранена связь с понятием из файла.</Text>
            <Button size="xs" variant="subtle" onClick={() => setCode("")}>Убрать связь из строки</Button>
          </Group> : <>
            <TextInput label={external && !code.startsWith("local:") ? external.label : "Код понятия"}
              description={diagnosis ? expert
                ? "Чтобы опубликовать новый диагноз, укажите код и повторно проверьте CSV."
                : "Если код неизвестен, его укажет эксперт перед публикацией." : undefined}
              placeholder={diagnosis ? "Например, F41.1" : "Необязательно"}
              value={code} maxLength={128} onChange={event => setCode(event.currentTarget.value)} />
            {generatedCode(values.code) && <Button size="xs" variant="subtle"
              onClick={() => setCode(values.code ?? "")}>Вернуть связь с понятием из файла</Button>}
          </>}
          {(type === "measurement" || !!unit) && <TextInput label="Единица измерения" value={unit} maxLength={32}
            error={invalidUnit && "Единица нужна только для измерений. Очистите поле или измените тип."}
            onChange={event => setUnit(event.currentTarget.value)} />}
          <Textarea label="Синоним" value={alias} onChange={event => setAlias(event.currentTarget.value)}
            maxLength={120} autosize />
          <Text size="sm" c="dimmed">Используйте только термины и синонимы без сведений о пациентах.</Text>
          <Group justify="flex-end">
            <Button variant="default" onClick={close}>Отмена</Button>
            <Button type="submit" disabled={!canSave}>
              Сохранить правку
            </Button>
          </Group>
        </Stack>
      </form>
    </Modal>
  );
}
