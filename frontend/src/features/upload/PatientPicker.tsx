import { Alert, Autocomplete, Button, Group, Select, Stack, Text } from "@mantine/core";
import { useMemo, useState } from "react";
import { usePatients } from "../../api/queries";
import { DATA_CLASS_OPTIONS, dataClassLabel, plural } from "../../lib/format";
import { useIsMobile } from "../../lib/useIsMobile";
import { useUser } from "../access/session";
import { resolvePatient, type Destination, type uploadSelection } from "./uploadSelection";

export function usePatientSelection(initialCode: string) {
  const { data: patients, isError, refetch } = usePatients();
  const expert = useUser().role === "expert";
  const [code, setCode] = useState(initialCode);
  const [newCode, setNewCode] = useState<string>();
  const [dataClass, setDataClass] = useState<string | null>(null);
  // Пока код или класс неизвестны, файлы остаются привязанными только к уже выбранным полям.
  const [bound, setBound] = useState<Destination | null>(null);
  const match = useMemo(
    () => resolvePatient(code, patients, isError, expert, dataClass, newCode),
    [code, patients, isError, expert, dataClass, newCode],
  );
  return {
    ...match, patients, isError, refetch, expert, code, setCode, setNewCode, dataClass, setDataClass, bound, setBound,
  };
}

interface Props {
  patient: ReturnType<typeof usePatientSelection>;
  selection: Pick<ReturnType<typeof uploadSelection>, "changed" | "aliasesChanged" | "createdElsewhere" | "canTransfer">;
  busy: boolean;
  clearError: () => void;
  clearFiles: () => void;
  transfer: () => void;
}

export function PatientPicker({ patient, selection, busy, clearError, clearFiles, transfer }: Props) {
  const mobile = useIsMobile();
  const [searching, setSearching] = useState(false);
  const { changed, aliasesChanged, createdElsewhere, canTransfer } = selection;
  const {
    patients, isError, refetch, expert, code, setCode, setNewCode, dataClass, setDataClass, bound, setBound,
    suggestions, existing, ambiguous, invalidCode, partial, ready, destination,
  } = patient;
  const { code: patientCode, kind: effectiveClass } = destination;
  const byCode = useMemo(() => new Map(suggestions.map(item => [item.code, item])), [suggestions]);

  return (
    <>
      <Autocomplete
        label="Код пациента"
        description={
          <span role="status" style={{ overflowWrap: "anywhere" }}>
            {isError ? "Список карт недоступен." :
              !patients ? "Загрузка списка карт…" :
              ambiguous ? "Совпадает несколько кодов. Выберите точный код из списка." :
              invalidCode ? "Проверьте код пациента." :
              !patientCode ? "Выберите карту или введите новый код." :
              partial ? "Найдено " + plural(suggestions.length, "совпадение", "совпадения", "совпадений") + ". Выберите карту из списка." :
              <>{existing ? "Выбрана карта" : "Будет создана новая карта"} <strong>{patientCode}</strong></>}
          </span>
        }
        placeholder="Поиск по части кода или новый код"
        error={invalidCode ? "Код до 128 символов. Уберите разделители пути и служебные символы." : undefined}
        data={isError ? [] : suggestions.map(p => p.code)}
        filter={({ options }) => options}
        renderOption={({ option }) => {
          const patient = byCode.get(option.value);
          return <Stack gap={2} miw={0}>
            <Text fw={600} size="sm">{option.value}</Text>
            {patient && <Text size="xs" c="dimmed">
              {dataClassLabel(patient.data_class)} · {plural(patient.documents, "документ", "документа", "документов")}
            </Text>}
          </Stack>;
        }}
        maxDropdownHeight={mobile ? 195 : 245}
        styles={{ option: { overflowWrap: "anywhere", whiteSpace: "normal" } }}
        clearable
        clearButtonProps={{ "aria-label": "Очистить код пациента" }}
        spellCheck={false}
        value={code}
        onDropdownOpen={() => setSearching(true)}
        onDropdownClose={() => setSearching(false)}
        onOptionSubmit={value => {
          const card = byCode.get(value);
          if (card && bound && !bound.code && (!bound.kind || bound.kind === card.data_class)) {
            setBound({ code: card.code, kind: card.data_class, existing: true, aliasesRevision: card.aliases_revision });
          }
        }}
        onChange={(value) => {
          if (existing) setDataClass(null);
          setNewCode(undefined);
          setCode(value);
          clearError();
        }}
        onBlur={() => {
          if (existing) setCode(existing.code);
          if (bound && !changed && ready) setBound(destination);
        }}
        disabled={busy}
        required
      />
      {isError && <Button variant="default" onClick={() => refetch()}>Повторить загрузку списка карт</Button>}
      {partial ? (
        <Group style={{ visibility: searching ? "hidden" : "visible" }}>
          <Button size="xs" variant="default" disabled={searching || busy} onClick={() => {
            setNewCode(patientCode);
            if (bound && !bound.code) setBound({ ...destination, kind: expert ? "synthetic" : dataClass });
          }}>Использовать «{patientCode}» как новый код</Button>
        </Group>
      ) : existing ? (
        <Group gap="xs">
          <Text size="sm" fw={550}>{dataClassLabel(existing.data_class)}</Text>
          <Text size="sm" c="dimmed">{plural(existing.documents, "документ", "документа", "документов")} в карте</Text>
        </Group>
      ) : expert ? (
        <Text size="sm" fw={500}>Психиатр-эксперт может загружать только синтетические данные.</Text>
      ) : (
        <Select
          label="Класс данных"
          description="Для новой карты укажите класс данных."
          data={DATA_CLASS_OPTIONS}
          value={effectiveClass}
          placeholder="Выберите класс данных"
          onChange={(v) => {
            setDataClass(v);
            if (bound && !changed && !bound.kind) setBound({ ...destination, kind: v });
          }}
          allowDeselect={false}
          disabled={!patients || isError || ambiguous || busy}
        />
      )}

      {bound && changed && (
        <Alert color="orange" title={aliasesChanged ? "Имена в карте изменились" :
          createdElsewhere ? "Карта с этим кодом уже создана" : "Изменилось назначение файлов"}>
          <Text size="sm" style={{ overflowWrap: "anywhere" }}>
            {aliasesChanged ? "Сверьте заново, чьи ответы брать из таблицы. Файлы ещё не загружены."
              : createdElsewhere ? <>Вы собирались создать новую карту. Проверьте, относятся ли файлы к карте <strong>{patientCode}</strong>, или введите другой код.</>
              : <>Вы выбрали файлы {bound.code ? <>для карты <strong>{bound.code}</strong></> : "до ввода кода"}
                {bound.kind && <> (класс «{dataClassLabel(bound.kind)}»)</>}. Отправка приостановлена.</>}
          </Text>
          <Group gap="xs" mt="xs">
            {!createdElsewhere && (bound.code !== patientCode || bound.kind !== effectiveClass) ? <Button size="xs" variant="default" disabled={busy} onClick={() => {
              setCode(bound.code);
              setDataClass(bound.kind);
            }}>Вернуть выбор</Button> : null}
            {canTransfer && (
              <Button size="xs" onClick={transfer}>{aliasesChanged ? "Проверить имена" : bound.code === patientCode && existing ? "Добавить в эту карту" : "Перенести файлы"}</Button>
            )}
            <Button size="xs" variant="subtle" color="red" disabled={busy} onClick={clearFiles}>Убрать все файлы</Button>
          </Group>
        </Alert>
      )}
    </>
  );
}
