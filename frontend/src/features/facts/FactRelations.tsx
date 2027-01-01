import { Anchor, Badge, Button, Group, Paper, SegmentedControl, Stack, Tabs, Text, Title } from "@mantine/core";
import {
  actionLabel, factDate, periodLabel, qualityIssues, statuses,
  type CourseMode, type Fact, type MedicationCourse, type MedicationCourses, type Overview,
} from "./facts";
import styles from "./FactRelations.module.css";
import pageStyles from "./FactsPage.module.css";

type EvidenceProps = {
  byId: Map<string, Fact>;
  busy: boolean;
  show: (id: string, ids: string[]) => void;
};

type Props = EvidenceProps & Pick<Overview, "conflicts"> & {
  courses?: MedicationCourses;
  courseMode: CourseMode;
  setCourseMode: (mode: CourseMode) => void;
};

const exclusionLabels: Record<string, string> = {
  rejected: "Отклонено при проверке",
  subject: "Нужно уточнить, о ком речь",
  action: "Назначение или приём не установлены",
  proposal: "Есть предложение для проверки",
  uncertain: "Предположение или возможное назначение",
  no_source: "Нет цитаты из источника",
  not_taking: "Сообщение об отсутствии приёма",
  negated: "Действие отрицается",
  historical_interval: "В прошлом, точные границы не указаны",
};

function evidenceLinks(ids: string[], { byId, busy, show }: EvidenceProps) {
  return ids.map((id) => {
    const item = byId.get(id);
    return item && (
      <Anchor key={id} disabled={busy} component="button" type="button" ta="left" size="sm" onClick={() => show(id, ids)}>
        {item.label} · {factDate(item)}{item.action && " · " + actionLabel(item)}
        {item.dose && " · " + item.dose} · {statuses[item.status]}
      </Anchor>
    );
  });
}

function Excluded({ excluded, ...evidence }: EvidenceProps & Pick<MedicationCourses, "excluded">) {
  const groups = new Map<string, string[]>();
  for (const { fact_id, reason } of excluded) {
    const ids = groups.get(reason);
    if (ids) ids.push(fact_id);
    else groups.set(reason, [fact_id]);
  }
  return (
    <Paper withBorder className={styles.exclusions}>
      <details>
        <summary>Факты вне курсов · {excluded.length}</summary>
        <Stack gap="xs" className={styles.exclusionGroups}>
          {[...groups].sort((a, b) => b[1].length - a[1].length).map(([reason, ids]) => (
            <details key={reason} className={styles.disclosure}>
              <summary>{exclusionLabels[reason] ?? qualityIssues[reason as keyof typeof qualityIssues]?.[0] ?? "Нужна сверка"} · {ids.length}</summary>
              <Stack gap={6} pt="xs" align="start">{evidenceLinks(ids, evidence)}</Stack>
            </details>
          ))}
        </Stack>
      </details>
    </Paper>
  );
}

function CourseCard({ course, ...evidence }: EvidenceProps & { course: MedicationCourse }) {
  const { byId, busy, show } = evidence;
  const pending = course.fact_ids.filter((id) => {
    const fact = byId.get(id);
    return fact?.status === "unconfirmed" || !!fact?.review_reason;
  });
  const reviewed = course.fact_ids.length - pending.length;
  return (
    <Paper withBorder p="sm" className={styles.course}>
      <Stack gap="xs">
        <Group align="start" justify="space-between" gap="xs">
          <Title order={4} size="h5">{course.label}</Title>
          <Group gap={6}>
            <Badge variant="light" color={course.basis === "actual" ? "teal" : "indigo"}>
              {course.basis === "actual" ? "Фактический приём" : "Назначение"}
            </Badge>
            {pending.length > 0 && <Badge variant="light" color="orange">Предварительный</Badge>}
          </Group>
        </Group>
        <Text size="sm">
          {periodLabel(course, byId)}
          {course.dates_estimated && " · Окончание рассчитано по длительности"}
        </Text>
        {course.fact_ids.some((id) =>
          byId.get(id)?.comparisons?.some((group) => group.decision !== "separate")
        ) && (
          <Text size="sm" c="orange">
            Проверьте похожие записи в источниках. По повтору текста нельзя установить непрерывность приёма.
          </Text>
        )}
        {course.periods.map((period, index) => (
          <div className={pageStyles.period} key={index}>
            <Text size="sm" fw={600}>
              {period.dose || "Доза неизвестна"}
              {period.frequency && " · " + period.frequency}
            </Text>
            {(course.periods.length > 1 || period.start !== course.start || period.end !== course.end) && (
              <Text size="sm">{periodLabel(period, byId)}</Text>
            )}
          </div>
        ))}
        {course.reason && <Text size="sm">Причина: {course.reason}</Text>}
        <Group gap="xs" justify="space-between">
          <Text size="sm" c="dimmed">
            {pending.length > 0 ? `Подтверждено ${reviewed} из ${course.fact_ids.length}` : "Все основания подтверждены"}
          </Text>
          {pending[0] && (
            <Button size="xs" variant="light" disabled={busy} onClick={() => show(pending[0], pending)}>
              Проверить основание
            </Button>
          )}
        </Group>
        <details className={styles.disclosure}>
          <summary>Основания курса · {course.fact_ids.length}</summary>
          <Stack gap={6} pt="xs" align="start">{evidenceLinks(course.fact_ids, evidence)}</Stack>
        </details>
      </Stack>
    </Paper>
  );
}

export function FactRelations({ courses, courseMode, setCourseMode, conflicts, ...evidence }: Props) {
  return (
    <>
      <Tabs.Panel value="courses">
        {courses && (
          <Stack gap="sm">
            <Paper withBorder p="sm">
              <Stack gap="xs">
                <SegmentedControl
                  aria-label="Режим просмотра курсов"
                  fullWidth
                  classNames={{ label: styles.modeLabel }}
                  value={courseMode}
                  onChange={setCourseMode}
                  data={[
                    { value: "preliminary", label: `Предварительные · ${courses.preliminary.length}` },
                    { value: "verified", label: `Подтверждённые · ${courses.verified.length}` },
                  ]}
                />
                <Text size="sm" c="dimmed">
                  {courseMode === "preliminary"
                    ? "Включены явные назначения и записи о приёме, в том числе ожидающие проверки."
                    : "Курсы пересчитаны по фактам, которые врач принял или исправил."}
                </Text>
              </Stack>
            </Paper>
            {courses.excluded.length > 0 && <Excluded excluded={courses.excluded} {...evidence} />}
            {!courses[courseMode].length && (
              <Paper withBorder p="md">
                <Text fw={600}>{courseMode === "preliminary" ? "Курсов пока нет" : "Подтверждённых курсов пока нет"}</Text>
                {courseMode === "verified" && courses.preliminary.length > 0 && (
                  <Text size="sm" c="dimmed">
                    Проверьте основания во вкладке «Предварительные».
                  </Text>
                )}
              </Paper>
            )}
            {courses[courseMode].map((course) => (
              <CourseCard key={`${course.basis}:${course.fact_ids[0]}`} course={course} {...evidence} />
            ))}
          </Stack>
        )}
      </Tabs.Panel>
      <Tabs.Panel value="conflicts">
        <Stack gap="xs">
          {!conflicts.length && <Text c="dimmed">Расхождений для сверки не найдено.</Text>}
          {conflicts.map((conflict, i) => (
            <Paper withBorder p="sm" key={i}>
              <Stack gap={6}>
                <Text fw={600}>{conflict.message}</Text>
                {evidenceLinks(conflict.fact_ids, evidence)}
              </Stack>
            </Paper>
          ))}
        </Stack>
      </Tabs.Panel>
    </>
  );
}
