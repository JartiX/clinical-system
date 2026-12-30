import { Alert, Button, CloseButton, Group, Modal, Stack, Text } from "@mantine/core";
import { Dropzone } from "@mantine/dropzone";
import { IconFile, IconUpload, IconX } from "@tabler/icons-react";
import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { ApiError } from "../../api/client";
import { checkFiles, previewTableNames } from "../../api/queries";
import type { UploadResult } from "../../api/types";
import { sha256 } from "../../lib/format";
import { useIsMobile } from "../../lib/useIsMobile";
import { PatientPicker, usePatientSelection } from "./PatientPicker";
import { FileConflicts } from "./FileConflicts";
import { AliasPicker } from "./AliasPicker";
import { IngestReportView } from "./IngestReportView";
import { selectedNames } from "./tableNames";
import { uploadSelection, looksLikeTable, type Choice, type Preview } from "./uploadSelection";
import { useUploadFiles } from "./useUploadFiles";

interface Props {
  initialCode: string;
  onClose: () => void;
}

/** Загрузка файлов пациента: выбор файлов, проверка совпадающих имён, отчёт и ввод недостающих дат. */
export function UploadModal({ initialCode, onClose }: Props) {
  const navigate = useNavigate();
  const upload = useUploadFiles();
  const mobile = useIsMobile();
  const patient = usePatientSelection(initialCode);
  const { existing, partial, refetch, expert, destination, bound, setBound } = patient;
  const { code: patientCode, kind: effectiveClass, existing: isExisting, aliasesRevision } = destination;
  const knownAliases = existing?.aliases ?? [];
  const [aliases, setAliases] = useState<string[]>([]);
  const [files, setFiles] = useState<File[]>([]);
  const [previewAllowed, setPreviewAllowed] = useState(false);
  const [preview, setPreview] = useState<Preview | null>(null);
  const inFlight = useRef(false);
  const [fileCheck, setFileCheck] = useState<Awaited<ReturnType<typeof checkFiles>> | null>(null);
  const conflicts = fileCheck?.conflicts;
  const [choices, setChoices] = useState(new Map<string, Choice>());
  const [checking, setChecking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<UploadResult | null>(null);

  const busy = checking || upload.isPending;
  const selection = uploadSelection({
    files, destination, bound, expert, busy, previewAllowed, preview, knownAliases, aliases, conflicts, choices,
  });

  const {
    synthetic, prepared, hasTables, aliasesChanged, createdElsewhere, changed, packageMismatch, incompatible,
    canAdd, needsPreview, previewEnabled, tables, previewError, readingNames, canSubmit,
  } = selection;

  useEffect(() => {
    if (!previewEnabled) {
      setPreview(null);
      if (!hasTables) setAliases([]);
      return;
    }
    let cancelled = false;
    const target = { code: patientCode, kind: effectiveClass, existing: isExisting, aliasesRevision };
    previewTableNames(files.filter(looksLikeTable), "synthetic")
      .then(({ tables: found }) => {
        if (cancelled) return;
        setPreview({ files, destination: target, tables: found });
        setAliases(previous => selectedNames(found, previous, isExisting));
      })
      .catch(() => {
        if (!cancelled) setPreview({ files, destination: target, tables: null });
      });
    return () => { cancelled = true; };
  }, [files, hasTables, previewEnabled, patientCode, effectiveClass, isExisting, aliasesRevision]);

  const resetConflicts = () => {
    setFileCheck(null);
    setChoices(new Map());
    setError(null);
  };

  const resetChecks = () => {
    setAliases([]);
    setPreview(null);
    resetConflicts();
  };

  const addFiles = (added: File[]) => {
    if (!added.length || !canAdd || inFlight.current) return;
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
    resetConflicts();
    if (!hasTables) setPreviewAllowed(synthetic && !!patientCode);
    setFiles((prev) => [...prev, ...added]);
  };

  const submit = async () => {
    if (!canSubmit || !effectiveClass || inFlight.current) return;
    inFlight.current = true;
    setBound(destination);
    setChecking(true);
    setError(null);
    try {
      let verified = fileCheck;
      if (synthetic && !verified) {
        const fingerprints = await Promise.all(files.map(async f => ({ name: f.name, sha256: await sha256(f) })));
        verified = await checkFiles(patientCode, fingerprints, isExisting);
        if (verified.conflicts.length) {
          setFileCheck(verified);
          return;
        }
      }
      const separate = verified?.conflicts.filter(c => choices.get(c.file) === "separate").map(c => c.file) ?? [];
      setResult(await upload.mutateAsync({
        code: patientCode, files, dataClass: effectiveClass, aliases: hasTables ? aliases : [], separate, existing: isExisting,
        revision: verified?.revision,
        aliasesRevision: hasTables ? aliasesRevision : undefined,
      }));
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) {
        resetConflicts();
        await refetch();
      }
      setError(String((e as Error).message));
    } finally {
      inFlight.current = false;
      setChecking(false);
    }
  };

  const cancel = () => {
    if (!busy && !inFlight.current) onClose();
  };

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
      opened onClose={cancel} title="Загрузка файлов пациента" size="lg" fullScreen={mobile}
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
        <PatientPicker patient={patient} selection={selection} busy={busy} clearError={() => setError(null)}
          transfer={() => { resetChecks(); setBound(destination); }}
          clearFiles={() => { resetChecks(); setFiles([]); setBound(null); }} />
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
                      } else resetConflicts();
                      setFiles(files.filter((x) => x !== f));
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

        {conflicts && !changed && <FileConflicts conflicts={conflicts} choices={choices} busy={busy}
          onChoice={(file, value) => setChoices(previous => new Map(previous).set(file, value))} />}

        {error && !createdElsewhere && !aliasesChanged && (
          <Alert color="red" title="Не удалось загрузить">
            {error}
          </Alert>
        )}

        <Group justify="flex-end" mt="xs">
          <Button variant="default" disabled={busy} onClick={cancel}>
            Отмена
          </Button>
          <Button
            onClick={submit}
            loading={busy}
            disabled={!canSubmit}
          >
            {patient.ready && !existing ? "Создать карту и загрузить" : "Загрузить"}
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}
