import { Alert, Badge, Button, Group, Paper, Select, SimpleGrid, Stack, Text, TextInput } from "@mantine/core";
import { useState } from "react";
import type { Finding, OpenDraft, Report } from "./guidelineChecks";
import { evidenceLabel, evidenceOptions, evidenceValue, itemFields, type EvidenceLevel } from "./guidelineDocuments";
import { Difference } from "./GuidelineFields";
import styles from "./GuidelineCheckDialog.module.css";
import { ManualReview } from "./GuidelineManualReview";

export type Decision = { action: "apply" | "reject" | "undo" | "reviewed"; details?: {
  section_no: string; section: string; uur: string; udd: EvidenceLevel;
} };
const kinds = { edit: "Исправление", addition: "Новый пункт", split: "Разделение пункта", page: "Ручная сверка", unmatched: "Пункт не сопоставлен" };
const actions = { apply: "Принято", reject: "Отклонено", reviewed: "Проверено вручную" };

export function findingLabel(row: Finding) {
  if (row.manual_complete) return "Уже разделено вручную";
  if (row.manual_ids?.length) return "Продолжить разделение";
  const grade = row.visual_grade;
  if (grade?.state === "empty") return "УДД не указан";
  if (grade?.state === "unclear") return "Сверить подпись с оценками";
  if (grade?.state === "confirmed") return (row.field === "uur" ? "УУР" : "УДД") + " · повторное чтение";
  return row.observation ? "Для сведения" : row.field ? itemFields[row.field] : kinds[row.kind];
}

function GradeEvidence({ row, source }: { row: Finding; source?: string }) {
  const grade = row.visual_grade;
  if (!grade) return null;
  const empty = grade.state === "empty";
  const unclear = grade.state === "unclear";
  return <Alert color={unclear ? "orange" : "blue"} title={empty ? "В подписи нет числа УДД"
    : unclear ? "Нужно проверить подпись" : "Модель повторно прочитала оценку"}>
    <Stack gap={6}>
      <Text size="sm">
        {empty ? row.observation
          ? "Повторное чтение совпало с исходной разметкой. Значение УДД оставлено пустым."
          : "Модель не нашла числа при повторном чтении. Сверьте подпись по оригиналу."
          : unclear
            ? "Вариант модели не подтверждён. Найдите конец пункта и подпись сразу под ним. Не переносите оценку соседнего пункта."
            : "Два чтения совпали. Перед принятием сравните предложение с подписью под этим пунктом."}
      </Text>
      {grade.quote && <div>
        <Text size="xs" fw={600}>Как модель прочитала подпись</Text>
        <Text size="sm">{grade.quote}</Text>
      </div>}
      {source && row.kind === "edit" && <Text size="sm"><strong>Конец пункта · </strong>{source.split(/\s+/).slice(-16).join(" ")}</Text>}
    </Stack>
  </Alert>;
}

export function Review({ row, report, busy, ready, decide, edit, follow }: {
  follow: (item: Finding) => void;
  row: Finding; report: Report; busy: boolean; ready: boolean; decide: (change: Decision) => void; edit: OpenDraft;
}) {
  const proposal = row.candidate;
  const [number, setNumber] = useState(proposal?.section_no ?? "");
  const [section, setSection] = useState(proposal?.section ?? "");
  const [editSection, setEditSection] = useState(!number.trim() || !section.trim());
  const currentSection = report.sections.findIndex(item => item.section_no === number && item.section === section);
  const [uur, setUur] = useState((proposal?.uur ?? "").replace("А", "A").replace("В", "B").replace("С", "C"));
  const [udd, setUdd] = useState(proposal?.udd?.toString() ?? "");
  const valid = !proposal || (number.trim() && section.trim() && uur && udd);
  const editable = !report.readonly && !row.decision && !row.observation;
  const manual = row.kind === "unmatched" || row.kind === "page";
  const ranges = row.id ? report.embedded?.[row.id] : undefined;
  const original = report.passages?.find(item => item.id === row.id);
  const split = row.split;
  return <Stack gap="sm" className={styles.review}>
    <Group gap="xs">
      <Badge color={row.observation ? "blue" : manual ? "orange" : "teal"} variant="light">
        {row.observation ? "Для сведения" : kinds[row.kind]}
      </Badge>
      <Text fw={600} size="sm">{row.id && row.id + " · "}с. {row.page}{row.end_page && row.end_page > row.page ? "–" + row.end_page : ""}</Text>
    </Group>
    <GradeEvidence row={row} source={original?.text} />
    {row.visual && !row.visual_grade && !row.observation && (
      <Text size="sm" c="dimmed">Пункт прочитан по изображению. Сверьте формулировку с оригиналом.</Text>
    )}
    {split && <>
      {row.manual_ids?.length ? (
        <Alert color={row.manual_complete ? "teal" : "blue"}
          title={row.manual_complete ? "Уже разделено вручную" : "Часть рекомендаций уже выделена"}>
          Пункты в черновике · {row.manual_ids.join(", ")}.
          {row.manual_complete ? " Текст, порядок и уровни совпадают с предложением."
            : " Продолжите с оставшимся комментарием исходного пункта."}
        </Alert>
      ) : row.modified ? (
        <Alert color="orange">Вы изменили границы в черновике. Сравните с исходным предложением. Повторный перенос отключён.</Alert>
      ) : (
        <Text size="sm">В комментарий {row.id} попали самостоятельные рекомендации. У каждой свои уровни.
          Предлагаем оставить исходный номер и вынести следующие фрагменты в отдельные пункты.</Text>
      )}
      <details className={styles.suggestions}>
        <summary className={styles.summary}>{row.manual_complete ? "Что осталось" : "Что останется"} в {row.id}</summary>
        <Text size="sm" mt="xs">{original?.text}</Text>
        <Text size="sm" mt="xs" c="dimmed">{split.remaining || "Без комментария"}</Text>
      </details>
      <div className={styles.splitList}>
        {split.items.map((item, index) => <Paper key={index} withBorder p="sm">
          <Group gap={6}>
            <Text size="sm" fw={600}>{row.manual_items?.[index] ?? row.decision?.ids?.[index] ?? "Новый пункт " + (index + 1)}</Text>
            <Badge variant="light" tt="none">УУР {item.uur}</Badge>
            <Badge variant="light" color={item.udd === "not_stated" ? "orange" : "teal"} tt="none">
              {evidenceLabel(item.udd)}
            </Badge>
          </Group>
          <Text size="xs" c="dimmed" mt={4}>{item.section_no} · {item.section} · с. {item.page}</Text>
          <Text size="sm" mt="xs">{item.text}</Text>
          {row.split_evidence?.filter(entry => entry.index === index).map(({ visual_grade: grade }) =>
            <GradeEvidence key={index} row={{ ...row, visual_grade: grade }} source={item.text} />)}
          {item.comment && <Text size="sm" c="dimmed" mt="xs">{item.comment}</Text>}
          {editable && !row.modified && ranges?.[index] && <Button mt="xs" variant="subtle" size="compact-sm" disabled={busy}
            onClick={() => edit(row.id, ranges[index])}>Изменить границы</Button>}
        </Paper>)}
      </div>
      {split.items.some(item => item.udd === "not_stated") && <Alert color="orange">
        В оригинале отсутствует число УДД. Проверьте подпись в PDF. Значение не будет подставлено по соседним пунктам.
      </Alert>}
    </>}
    {row.draft_point && row.draft_point !== row.id && <Text size="sm" c="dimmed">
      Этот фрагмент перенесён в {row.draft_point}. Правка затронет только его.
    </Text>}
    {row.field && <Difference label={itemFields[row.field]}
      before={row.field === "udd" && row.before === "not_stated" ? "Не указан" : row.before} after={row.after}
      previousLabel="В разметке" nextLabel={row.structure ? "По оригиналу" : "Предложение модели"} />}
    {proposal && <>
      <Paper withBorder p="sm">
        <Text size="sm">{proposal.text}</Text>
        {proposal.comment && <Text mt="sm" size="sm" c="dimmed">{proposal.comment}</Text>}
      </Paper>
      {proposal.incomplete_comment && <Alert color="orange">
        Модель не подтвердила комментарий целиком. В предложение вошёл только текст пункта. Сверьте и дополните комментарий в черновике.
      </Alert>}
      <Stack gap={6}>
        <Group align="center" justify="space-between" gap={4}>
          <Text size="sm" c="dimmed">Раздел {number}{proposal.section_page ? " · заголовок на с. " + proposal.section_page : ""}</Text>
          {editable && <Button variant="subtle" size="compact-xs" disabled={busy || !number.trim() || !section.trim()}
            aria-expanded={editSection} onClick={() => setEditSection(!editSection)}>
            {editSection ? "Свернуть" : "Изменить раздел"}
          </Button>}
        </Group>
        {editable && editSection ? <>
          {!!report.sections.length && <Select label="Выбрать раздел" searchable placeholder="Выберите или заполните ниже"
            data={report.sections.map((entry, i) => ({ value: String(i), label: entry.section_no + " · " + entry.section }))}
            value={currentSection < 0 ? null : String(currentSection)}
            onChange={value => {
              if (value === null) return;
              const entry = report.sections[Number(value)];
              setNumber(entry.section_no);
              setSection(entry.section);
              setEditSection(false);
            }} allowDeselect={false} nothingFoundMessage="Укажите раздел вручную" />}
          <div className={styles.section}>
            <TextInput label="Номер раздела" value={number} maxLength={48} onChange={e => setNumber(e.currentTarget.value)} />
            <TextInput label="Заголовок" value={section} maxLength={1024} onChange={e => setSection(e.currentTarget.value)} />
          </div>
        </> : <Text size="sm" fw={550}>{section}</Text>}
      </Stack>
      {editable ? <SimpleGrid cols={2} spacing="xs">
        <Select label="УУР" data={["A", "B", "C"]} value={uur || null} allowDeselect={false}
          placeholder="Уточните" onChange={value => setUur(value ?? "")} />
        <Select label="УДД" data={evidenceOptions} value={udd || null} allowDeselect={false}
          placeholder="Уточните" onChange={value => setUdd(value ?? "")} />
      </SimpleGrid> : <Group gap={6}>
        {uur && <Badge variant="light" tt="none">УУР {uur}</Badge>}
        {udd && <Badge variant="light" tt="none" color="teal">{evidenceLabel(evidenceValue(udd))}</Badge>}
      </Group>}
    </>}
    {row.observation && <>
      <Text size="sm" c="dimmed">Дополнительное подтверждение не требуется. Запись сохранена для сравнения с PDF.</Text>
      {report.findings.filter(item => row.observation?.related?.includes(item.key)).map(item =>
        <Button key={item.key} variant="light" disabled={busy} onClick={() => follow(item)}>
          {kinds[item.kind]} · {item.id} · с. {item.page}
        </Button>)}
      {!report.readonly && <Button variant="default" disabled={busy}
        onClick={() => edit(row.observation?.point ?? row.id)}>Открыть в редакторе</Button>}
    </>}
    {manual && <ManualReview row={row} report={report} busy={busy} edit={editable ? edit : undefined} />}
    {row.decision && <Group gap="xs">
      <Text size="sm" fw={600}>{actions[row.decision.action]}{row.decision.item && " · " + row.decision.item.id} · {row.decision.actor}</Text>
      {!report.readonly && <Button variant="default" size="xs" disabled={busy} onClick={() => decide({ action: "undo" })}>Отменить решение</Button>}
    </Group>}
    {editable && (manual
      ? <Button variant="default" disabled={!ready || busy} onClick={() => decide({ action: "reviewed" })}>
          {report.draft_passages ? "Сверено с черновиком" : "Оставить без изменений"}
        </Button>
      : <>
        <Group gap="xs">
          {!row.modified && <Button disabled={!ready || !valid || busy} onClick={() => decide({
            action: "apply", details: proposal ? { section_no: number, section, uur, udd: evidenceValue(udd) } : undefined,
          })}>{split ? "Разделить в черновике" : proposal ? "Добавить в черновик" : "Внести в черновик"}</Button>}
          {row.modified && row.id && <Button disabled={busy} onClick={() => edit(row.id, ranges?.[0])}>
            {ranges?.length ? "Продолжить разделение" : "Сверить границы в черновике"}
          </Button>}
          <Button variant="default" disabled={!ready || busy} onClick={() => decide({ action: "reject" })}>
            {row.modified ? "Оставить ручной вариант" : "Отклонить"}
          </Button>
          {row.id && !row.modified && <Button variant="subtle" disabled={busy}
            onClick={() => edit(row.draft_point ?? row.id)}>Открыть редактор</Button>}
        </Group>
        <Text size="xs" c="dimmed">Публикация выполняется отдельно. Решение можно отменить во вкладке «Разобрано».</Text>
      </>)}
  </Stack>;
}
