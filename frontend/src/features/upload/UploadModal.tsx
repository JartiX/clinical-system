import {
  Alert,
  Autocomplete,
  Button,
  CloseButton,
  Group,
  Modal,
  Radio,
  Select,
  Stack,
  Text,
} from "@mantine/core";
import { Dropzone } from "@mantine/dropzone";
import { IconAlertTriangle, IconFile, IconUpload, IconX } from "@tabler/icons-react";
import { useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { ApiError } from "../../api/client";
import { checkFiles, previewTableNames, usePatients, useUploadFiles } from "../../api/queries";
import type { TableNames, UploadResult } from "../../api/types";
import { DATA_CLASS_OPTIONS, dataClassLabel, formatDateTime, nameKey, plural, sha256 } from "../../lib/format";
import { useIsMobile } from "../../lib/useIsMobile";
import { useUser } from "../access/session";
import { AliasPicker, mergeNames } from "./AliasPicker";
import { IngestReportView } from "./IngestReportView";

type Choice = "version" | "separate";

// Заранее читаем имена только из файлов, похожих на таблицы; вид файла окончательно определяет сервер.
const looksLikeTable = (f: File) => /\.(xlsx|xls|csv)$/i.test(f.name);

interface Props {
  initialCode: string;
  onClose: () => void;
}

/** Загрузка файлов пациента: выбор файлов, проверка совпадающих имён, отчёт и ввод недостающих дат. */
export function UploadModal({ initialCode, onClose }: Props) {
  const navigate = useNavigate();
  const upload = useUploadFiles();
  const mobile = useIsMobile();
  const { data: patients, isError, refetch } = usePatients();
  const [code, setCode] = useState(initialCode);
  const [searching, setSearching] = useState(false);
  const [newCode, setNewCode] = useState<string>();
  const expert = useUser().role === "expert";
  const [dataClass, setDataClass] = useState<string | null>(null);
  const [aliases, setAliases] = useState<string[]>([]);
  const query = code.trim().toLowerCase();
  const suggestions = useMemo(() => {
    const filtered = patients?.filter((p) => p.code.toLowerCase().includes(query)) ?? [];
    if (!query) return filtered;
    const rank = (value: string) => value === query ? 0 : value.startsWith(query) ? 1 : 2;
    return filtered.sort((a, b) => rank(a.code.toLowerCase()) - rank(b.code.toLowerCase()));
  }, [patients, query]);
  const byCode = useMemo(() => new Map(suggestions.map(patient => [patient.code, patient])), [suggestions]);
  const matches = suggestions.filter((p) => p.code.toLowerCase() === query);
  const existing = matches.length === 1 ? matches[0] : matches.find((p) => p.code === code.trim());
  const ambiguous = matches.length > 1 && !existing;
  const patientCode = existing?.code ?? code.trim();
  const invalidCode = [".", ".."].includes(patientCode) || [...patientCode].length > 128 ||
    [...patientCode].some(char => char === "/" || char === "\\" || char.charCodeAt(0) < 32);
  const partial = !!query && !!suggestions.length && !existing && !ambiguous && !invalidCode &&
    !isError && newCode !== patientCode;
  const effectiveClass = !patients || isError || ambiguous || invalidCode || partial ? null :
    existing?.data_class ?? (expert ? "synthetic" : dataClass);
  const synthetic = effectiveClass === "synthetic";
  const prepared = effectiveClass === "deidentified" && !expert;
  const knownAliases = existing?.aliases ?? [];
  const existingCode = existing?.code;
  const [files, setFiles] = useState<File[]>([]);
  // Файлы можно выбрать до кода. Запоминаем назначение, когда оно определено.
  const destination = { code: patientCode, kind: effectiveClass, existing: !!existing, aliasesRevision: existing?.aliases_revision };
  const [bound, setBound] = useState<typeof destination | null>(null);
  const aliasesChanged = !!bound && bound.existing && bound.code === patientCode && synthetic &&
    bound.aliasesRevision !== destination.aliasesRevision && files.some(looksLikeTable);
  const createdElsewhere = bound && !bound.existing && bound.code === patientCode && existing;
  const changed = !!bound && (
    (!!bound.code && (bound.code !== patientCode || bound.existing !== !!existing)) ||
    (!!bound.kind && bound.kind !== effectiveClass) || aliasesChanged
  );
  const hasPackage = files.some((file) => /\.deidentified\.json$/i.test(file.name));
  const packageMismatch = prepared && files.length > 0 && (files.length !== 1 || !hasPackage);
  const incompatible = (synthetic && hasPackage) || packageMismatch;
  const [previewAllowed, setPreviewAllowed] = useState(false);
  const needsPreview = synthetic && !incompatible && !changed && !previewAllowed && files.some(looksLikeTable);
  const [tables, setTables] = useState<TableNames[] | null>(null);
  const [readingNames, setReadingNames] = useState(false);
  const [previewError, setPreviewError] = useState(false);

  // Если файлы выбраны до карты или класса, перед отправкой таблиц нужно подтверждение.
  const previewEnabled = synthetic && !incompatible && !changed && previewAllowed && !!patientCode;
  const tableFiles = useMemo(() => previewEnabled ? files.filter(looksLikeTable) : [], [files, previewEnabled]);
  useEffect(() => {
    setPreviewError(false);
    setTables(null);
    if (!tableFiles.length) {
      if (!files.some(looksLikeTable)) setAliases([]);
      setReadingNames(false);
      return;
    }
    let cancelled = false;
    setReadingNames(true);
    previewTableNames(tableFiles, "synthetic")
      .then(({ tables: found }) => {
        if (cancelled) return;
        setTables(found);
        const available = new Set(mergeNames(found).map((n) => nameKey(n.name)));
        setAliases((prev) => {
          const kept = prev.filter((a) => available.has(nameKey(a)));
          if (kept.length || existingCode) return kept;
          // единственный человек во всех таблицах — скорее всего, это и есть пациент
          const all = mergeNames(found);
          return all.length === 1 ? [all[0].name] : [];
        });
      })
      .catch(() => !cancelled && setPreviewError(true))
      .finally(() => !cancelled && setReadingNames(false));
    return () => {
      cancelled = true;
    };
  }, [tableFiles, files, existingCode]);
  const [fileCheck, setFileCheck] = useState<Awaited<ReturnType<typeof checkFiles>> | null>(null);
  const conflicts = fileCheck?.conflicts;
  const [choices, setChoices] = useState(new Map<string, Choice>());
  const [checking, setChecking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<UploadResult | null>(null);

  const busy = checking || upload.isPending;
  const canAdd = !busy && !changed && (!effectiveClass || prepared || synthetic);
  const resetChecks = () => {
    setAliases([]);
    setTables(null);
    setFileCheck(null);
    setChoices(new Map());
    setError(null);
  };

  const addFiles = (added: File[]) => {
    if (!added.length || !canAdd) return;
    const names = [...files, ...added].map(item => item.name);
    if (new Set(names).size !== names.length) {
      setError("Среди выбранных файлов есть одинаковые имена. Новые файлы не добавлены. Загрузите их по очереди или переименуйте.");
      return;
    }
    if (prepared && (files.length || added.length !== 1)) {
      setError("За один раз можно загрузить один подтверждённый пакет. Чтобы заменить его, уберите выбранный файл.");
      return;
    }
    setBound(partial ? { ...destination, code: "" } : destination);
    setError(null);
    if (!files.some(looksLikeTable)) setPreviewAllowed(synthetic && !!patientCode);
    setFiles((prev) => [...prev, ...added]);
    setFileCheck(null);
    setChoices(new Map());
  };

  const submit = async () => {
    if (busy || changed || partial || !effectiveClass || (!prepared && !synthetic)) return;
    setChecking(true);
    setError(null);
    try {
      let verified = fileCheck;
      if (synthetic && !verified) {
        const fingerprints = await Promise.all(files.map(async f => ({ name: f.name, sha256: await sha256(f) })));
        verified = await checkFiles(patientCode, fingerprints, !!existing);
        if (verified.conflicts.length) {
          setFileCheck(verified);
          return;
        }
      }
      const separate = verified?.conflicts.filter(c => choices.get(c.file) === "separate").map(c => c.file) ?? [];
      setResult(await upload.mutateAsync({
        code: patientCode, files, dataClass: effectiveClass, aliases, separate, existing: !!existing,
        revision: verified?.revision,
        aliasesRevision: files.some(looksLikeTable) ? destination.aliasesRevision : undefined,
      }));
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) {
        setFileCheck(null);
        setChoices(new Map());
        await refetch();
      }
      setError(String((e as Error).message));
    } finally {
      setChecking(false);
    }
  };

  const unresolved = conflicts?.some((c) => !choices.has(c.file)) ?? false;
  const needsName = synthetic && !knownAliases.length && !aliases.length && tables?.some(t => t.names.length);

  if (result) {
    return (
      <Modal opened onClose={onClose} title="Отчёт о приёме" size="xl" closeOnEscape={false} fullScreen={mobile}>
        <IngestReportView result={result} />
        <Group justify="flex-end" mt="md">
          <Button variant="default" onClick={onClose}>
            Закрыть
          </Button>
          {result.run_id && <Button
            onClick={() => {
              onClose();
              navigate(`/patients/${encodeURIComponent(result.report.patient)}/documents`);
            }}
          >
            Открыть пациента
          </Button>}
        </Group>
      </Modal>
    );
  }

  return (
    <Modal
      opened onClose={() => { if (!busy) onClose(); }} title="Загрузка файлов пациента" size="lg" fullScreen={mobile}
      closeButtonProps={{ disabled: busy, "aria-label": "Закрыть загрузку" }}
      closeOnClickOutside={!files.length}
      onPaste={(event) => {
        if (!canAdd || event.defaultPrevented || !event.clipboardData.files.length) return;
        if ((event.target as HTMLElement).closest('[role="dialog"]') !== event.currentTarget.querySelector('[role="dialog"]')) return;
        event.preventDefault();
        event.stopPropagation();
        addFiles(Array.from(event.clipboardData.files));
      }}
    >
      <Stack>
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
            if (card && files.length && !bound?.code && (!bound?.kind || bound.kind === card.data_class)) {
              setBound({ code: card.code, kind: card.data_class, existing: true, aliasesRevision: card.aliases_revision });
            }
          }}
          onChange={(value) => {
            if (existing) setDataClass(null);
            setNewCode(undefined);
            setCode(value);
            setError(null);
          }}
          onBlur={() => {
            if (existing) setCode(existing.code);
            if (files.length && !changed && patientCode && patients && !ambiguous && !invalidCode && !partial) setBound(destination);
          }}
          disabled={busy}
          required
        />
        {isError && <Button variant="default" onClick={() => refetch()}>Повторить загрузку списка карт</Button>}
        {partial ? (
          <Group style={{ visibility: searching ? "hidden" : "visible" }}>
            <Button size="xs" variant="default" disabled={searching} onClick={() => {
              setNewCode(patientCode);
              if (files.length && !bound?.code) setBound({ ...destination, kind: expert ? "synthetic" : dataClass });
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
              if (files.length && !changed && !bound?.kind) setBound({ ...destination, kind: v });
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
              {!createdElsewhere && (bound.code !== patientCode || bound.kind !== effectiveClass) ? <Button size="xs" variant="default" onClick={() => {
                setCode(bound.code);
                setDataClass(bound.kind);
              }}>Вернуть выбор</Button> : null}
              {patientCode && (synthetic || prepared) && !incompatible && (!bound.kind || bound.kind === effectiveClass) && (
                <Button size="xs" onClick={() => {
                  resetChecks();
                  setBound(destination);
                }}>{aliasesChanged ? "Проверить имена" : bound.code === patientCode && existing ? "Добавить в эту карту" : "Перенести файлы"}</Button>
              )}
              <Button size="xs" variant="subtle" color="red" onClick={() => {
                resetChecks();
                setFiles([]);
                setBound(null);
              }}>Убрать все файлы</Button>
            </Group>
          </Alert>
        )}
        {effectiveClass === "personal" && (
          <Alert color="orange" title="Персональные данные остаются на вашем компьютере">
            Перед загрузкой подготовьте обезличенную копию на своём компьютере и проверьте отчёт.
            Затем выберите класс «Обезличенные» и укажите отдельный код пациента.
          </Alert>
        )}
        {prepared && (
          <Alert title="Проверка до отправки">
            Выберите файл approved.deidentified.json, созданный после проверки отчёта на вашем компьютере.
            Перед отправкой браузер проверит код пациента и целостность пакета.
          </Alert>
        )}
        {(!effectiveClass || synthetic || prepared) && <Dropzone onDrop={addFiles} multiple disabled={!canAdd}>
          <Group justify="center" gap="md" mih={110} wrap={mobile ? "wrap" : "nowrap"} style={{ pointerEvents: "none" }}>
            <Dropzone.Accept>
              <IconUpload size={40} stroke={1.5} />
            </Dropzone.Accept>
            <Dropzone.Reject>
              <IconX size={40} stroke={1.5} />
            </Dropzone.Reject>
            <Dropzone.Idle>
              <IconFile size={36} stroke={1.5} style={{ flexShrink: 0 }} />
            </Dropzone.Idle>
            <div>
              <Text size="md" fw={550} ta={mobile ? "center" : undefined}>
                {prepared ? "Выберите подтверждённый пакет" : mobile ? "Нажмите, чтобы выбрать файлы" : "Перетащите файлы сюда или нажмите, чтобы выбрать"}
              </Text>
              {!effectiveClass && <Text size="sm" c="dimmed">
                Можно вставить файлы через Ctrl+V. До выбора класса данных файлы остаются в браузере.
              </Text>}
              {synthetic && <Text size="sm" c="dimmed">
                Только вымышленные данные. TXT, DOCX, XLSX и CSV. Таблицы отправляются для проверки
                {needsPreview || !patientCode ? " после подтверждения." : " сразу после выбора."}
              </Text>}
              {synthetic && <Text size="xs" c="dimmed" mt={4}>
                Дату можно указать в имени файла «беседа 2025-10-20.txt» или после загрузки.
              </Text>}
            </div>
          </Group>
        </Dropzone>}

        {files.length > 0 && (
          <Stack gap={4}>
            {files.map((f) => (
              <Group key={f.name} justify="space-between" wrap="nowrap" align="flex-start">
                <Text size="sm" style={{ minWidth: 0, overflowWrap: "anywhere" }}>
                  {f.name}
                </Text>
                <Group gap="xs" wrap="nowrap">
                  <Text size="xs" c="dimmed" style={{ whiteSpace: "nowrap" }}>
                    {f.size < 1024 ? f.size + " Б" : (f.size / 1024).toFixed(1) + " КБ"}
                  </Text>
                  <CloseButton
                    size="sm"
                    disabled={busy}
                    aria-label="Убрать файл"
                    onClick={() => {
                      if (files.length === 1) {
                        resetChecks();
                        setBound(null);
                      }
                      setFiles(files.filter((x) => x !== f));
                      setFileCheck(null);
                      setChoices(new Map());
                      setError(null);
                    }}
                  />
                </Group>
              </Group>
            ))}
          </Stack>
        )}

        {incompatible && <Alert color="orange">{packageMismatch
          ? "Уберите выбранные файлы и добавьте один подтверждённый пакет."
          : "Для подтверждённого пакета выберите класс «Обезличенные»."}</Alert>}
        {needsPreview && <Button variant="light" disabled={!patientCode} onClick={() => {
          setBound(destination);
          setPreviewAllowed(true);
        }}>Проверить синтетические таблицы</Button>}
        {synthetic && previewError && (
          <Alert color="red">Не удалось проверить имена. Выберите таблицу заново.</Alert>
        )}
        {synthetic && !changed && <AliasPicker
          disabled={busy}
          tables={tables}
          loading={readingNames}
          known={knownAliases}
          selected={aliases}
          onChange={setAliases}
        />}

        {conflicts && !changed && (
          <Alert color="yellow" icon={<IconAlertTriangle />} title="Файлы с такими именами уже загружены">
            <Stack gap="sm">
              <Text size="sm">
                Содержимое отличается. Это исправленная версия прежнего файла или другой документ?
              </Text>
              {conflicts.map((c) => (
                <Stack key={c.file} gap={4}>
                  <Text size="sm" fw={500}>
                    {c.file}{" "}
                    <Text span size="xs" c="dimmed">
                      (прежний загружен {formatDateTime(c.existing_received_at)})
                    </Text>
                  </Text>
                  <Radio.Group
                    value={choices.get(c.file) ?? null}
                    onChange={(v) => setChoices(new Map(choices).set(c.file, v as Choice))}
                  >
                    <Group gap="lg" mt={4}>
                      <Radio size="sm" disabled={busy} value="version" label="Исправленная версия прежнего" />
                      <Radio size="sm" disabled={busy} value="separate" label="Другой документ, сохранить отдельно" />
                    </Group>
                  </Radio.Group>
                </Stack>
              ))}
            </Stack>
          </Alert>
        )}

        {error && !createdElsewhere && !aliasesChanged && (
          <Alert color="red" title="Не удалось загрузить">
            {error}
          </Alert>
        )}

        <Group justify="flex-end" mt="xs">
          <Button variant="default" disabled={busy} onClick={onClose}>
            Отмена
          </Button>
          <Button
            onClick={submit}
            loading={checking || upload.isPending}
            disabled={changed || incompatible || needsPreview || (!synthetic && !prepared) || !patientCode || files.length === 0 || unresolved || readingNames ||
              !!needsName || (tableFiles.length > 0 && !tables)}
          >
            {patientCode && !partial && !existing && !ambiguous && !invalidCode && patients && !isError ? "Создать карту и загрузить" : "Загрузить"}
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}
