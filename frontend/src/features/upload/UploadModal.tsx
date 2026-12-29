import {
  Alert,
  Button,
  CloseButton,
  Group,
  Modal,
  Radio,
  Select,
  Stack,
  Text,
  TextInput,
} from "@mantine/core";
import { Dropzone } from "@mantine/dropzone";
import { IconAlertTriangle, IconFile, IconUpload, IconX } from "@tabler/icons-react";
import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { checkFiles, previewTableNames, usePatients, useUploadFiles } from "../../api/queries";
import type { NameConflict, TableNames, UploadResult } from "../../api/types";
import { DATA_CLASS_OPTIONS, formatDateTime, nameKey, sha256 } from "../../lib/format";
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
  const { data: patients } = usePatients();
  const [code, setCode] = useState(initialCode);
  const expert = useUser().role === "expert";
  const [dataClass, setDataClass] = useState<string | null>(null);
  const [aliases, setAliases] = useState<string[]>([]);
  // у существующего пациента класс данных и имена берутся из хранилища
  const existing = patients?.find((p) => p.code === code.trim());
  const effectiveClass = patients ? (expert ? "synthetic" : existing?.data_class ?? dataClass) : null;
  const synthetic = effectiveClass === "synthetic";
  const prepared = effectiveClass === "deidentified";
  const knownAliases = existing?.aliases ?? [];
  const [files, setFiles] = useState<File[]>([]);
  const [tables, setTables] = useState<TableNames[] | null>(null);
  const [readingNames, setReadingNames] = useState(false);
  const [previewError, setPreviewError] = useState(false);

  // имена из таблиц опросников читаются сразу после выбора файлов
  const tableFiles = synthetic ? files.filter(looksLikeTable) : [];
  const tablesKey = tableFiles.map((f) => `${f.name}:${f.size}:${f.lastModified}`).join("|");
  useEffect(() => {
    setPreviewError(false);
    setTables(null);
    if (!tablesKey) {
      setTables(null);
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
          if (kept.length || knownAliases.length) return kept;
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
    // tableFiles меняется на каждом рендере, его содержимое отражает tablesKey
  }, [tablesKey]);
  const [conflicts, setConflicts] = useState<NameConflict[] | null>(null);
  const [choices, setChoices] = useState<Record<string, Choice>>({});
  const [checking, setChecking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<UploadResult | null>(null);

  const resetSelection = () => {
    setFiles([]);
    setAliases([]);
    setTables(null);
    setConflicts(null);
    setChoices({});
    setError(null);
  };

  const addFiles = (added: File[]) => {
    if (prepared) {
      setFiles(added);
      setError(null);
      return;
    }
    if (!synthetic) return;
    setFiles((prev) => [...prev.filter((p) => !added.some((a) => a.name === p.name)), ...added]);
    setConflicts(null);
  };

  const send = async (separate: string[]) => {
    if (!effectiveClass) return;
    setError(null);
    try {
      setResult(await upload.mutateAsync({ code: code.trim(), files, dataClass: effectiveClass, aliases, separate }));
    } catch (e) {
      setError(String((e as Error).message));
    }
  };

  const submit = async () => {
    if (prepared) return send([]);
    if (!synthetic) return;
    // если совпадения уже показаны, отправляем с выбранными ответами
    if (conflicts) {
      return send(conflicts.filter((c) => choices[c.file] === "separate").map((c) => c.file));
    }
    setChecking(true);
    setError(null);
    try {
      const fingerprints = await Promise.all(files.map(async (f) => ({ name: f.name, sha256: await sha256(f) })));
      const found = (await checkFiles(code.trim(), fingerprints)).conflicts;
      if (found.length) {
        setConflicts(found);
        return;
      }
      await send([]);
    } catch (e) {
      setError(String((e as Error).message));
    } finally {
      setChecking(false);
    }
  };

  const unresolved = conflicts?.some((c) => !choices[c.file]) ?? false;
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
    <Modal opened onClose={onClose} title="Загрузка файлов пациента" size="lg" fullScreen={mobile}>
      <Stack>
        <TextInput
          label="Код пациента"
          description="Введите новый код или укажите код существующей карты."
          value={code}
          onChange={(e) => {
            resetSelection();
            setCode(e.currentTarget.value);
          }}
          disabled={checking || upload.isPending}
          required
        />
        {patients && code.trim() && (
          <Text size="sm" style={{ overflowWrap: "anywhere" }}>
            {existing ? "Выбрана карта" : "Новый код карты"} <strong>{code.trim()}</strong>
          </Text>
        )}
        {expert ? (
          <Text size="sm" fw={500}>Психиатр-эксперт может загружать только синтетические данные.</Text>
        ) : (
          <Select
            label="Класс данных"
            description={existing ? "Для этой карты класс данных уже задан." : "Выберите класс данных, чтобы перейти к выбору файлов."}
            data={DATA_CLASS_OPTIONS}
            value={effectiveClass}
            placeholder="Выберите класс данных"
            onChange={(v) => {
              resetSelection();
              setDataClass(v);
            }}
            allowDeselect={false}
            disabled={!!existing || !patients || checking || upload.isPending}
          />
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
        {(synthetic || prepared) && <Dropzone onDrop={addFiles} multiple={synthetic} disabled={checking || upload.isPending}>
          <Group justify="center" gap="md" mih={110} wrap={mobile ? "wrap" : "nowrap"} style={{ pointerEvents: "none" }}>
            <Dropzone.Accept>
              <IconUpload size={40} stroke={1.5} />
            </Dropzone.Accept>
            <Dropzone.Reject>
              <IconX size={40} stroke={1.5} />
            </Dropzone.Reject>
            <Dropzone.Idle>
              <IconFile size={40} stroke={1.5} />
            </Dropzone.Idle>
            <div>
              <Text size="lg" ta={mobile ? "center" : undefined}>
                {prepared ? "Выберите подтверждённый пакет" : mobile ? "Нажмите, чтобы выбрать файлы" : "Перетащите файлы сюда или нажмите, чтобы выбрать"}
              </Text>
              {synthetic && <Text size="sm" c="dimmed">
                Только вымышленные данные. Таблицы отправляются для предпросмотра сразу после выбора.
                Медкарты и выписки (TXT, DOCX), транскрипты бесед (TXT), опросники (XLSX, CSV). Дата берётся из имени
                файла, например <span>«беседа 2025-10-20.txt»</span>. Если даты нет, её можно указать после загрузки.
              </Text>}
            </div>
          </Group>
        </Dropzone>}

        {files.length > 0 && (
          <Stack gap={4}>
            {files.map((f) => (
              <Group key={f.name} justify="space-between" wrap="nowrap" align="flex-start">
                <Text size="sm" style={{ minWidth: 0 }}>
                  {f.name}
                </Text>
                <Group gap="xs" wrap="nowrap">
                  <Text size="xs" c="dimmed">
                    {(f.size / 1024).toFixed(1)} КБ
                  </Text>
                  <CloseButton
                    size="sm"
                    aria-label="Убрать файл"
                    onClick={() => {
                      setFiles(files.filter((x) => x !== f));
                      setConflicts(null);
                    }}
                  />
                </Group>
              </Group>
            ))}
          </Stack>
        )}

        {synthetic && previewError && (
          <Alert color="red">Не удалось проверить имена. Выберите таблицу заново.</Alert>
        )}
        {synthetic && <AliasPicker
          tables={tables}
          loading={readingNames}
          known={knownAliases}
          selected={aliases}
          onChange={setAliases}
        />}

        {conflicts && (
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
                    value={choices[c.file] ?? null}
                    onChange={(v) => setChoices({ ...choices, [c.file]: v as Choice })}
                  >
                    <Group gap="lg" mt={4}>
                      <Radio size="sm" value="version" label="Исправленная версия прежнего" />
                      <Radio size="sm" value="separate" label="Другой документ, сохранить отдельно" />
                    </Group>
                  </Radio.Group>
                </Stack>
              ))}
            </Stack>
          </Alert>
        )}

        {error && (
          <Alert color="red" title="Не удалось загрузить">
            {error}
          </Alert>
        )}

        <Group justify="flex-end" mt="xs">
          <Button variant="default" onClick={onClose}>
            Отмена
          </Button>
          <Button
            onClick={submit}
            loading={checking || upload.isPending}
            disabled={(!synthetic && !prepared) || !code.trim() || files.length === 0 || unresolved || readingNames ||
              !!needsName || (!!tablesKey && !tables)}
          >
            Загрузить
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}
