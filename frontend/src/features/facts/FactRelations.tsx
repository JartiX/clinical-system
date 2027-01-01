import { Anchor, Badge, Group, Paper, Stack, Tabs, Text } from "@mantine/core";
import { actionLabel, factDate, periodLabel, statuses, type Fact, type Overview } from "./facts";
import styles from "./FactsPage.module.css";

type Props = Pick<Overview, "courses" | "conflicts"> & {
  byId: Map<string, Fact>;
  busy: boolean;
  show: (id: string, ids: string[]) => void;
};

export function FactRelations({ courses, conflicts, byId, busy, show }: Props) {
  const unverified = (ids: string[]) => ids.some((id) => byId.get(id)?.status === "unconfirmed");
  const links = (ids: string[]) =>
    ids.map((id) => {
      const item = byId.get(id);
      return (
        item && (
          <Anchor key={id} disabled={busy} component="button" ta="left" size="sm" onClick={() => show(id, ids)}>
            {item.label} · {factDate(item)}{item.action && " · " + actionLabel(item)}
            {item.dose && " · " + item.dose} · {statuses[item.status]}
          </Anchor>
        )
      );
    });
  return (
    <>
      <Tabs.Panel value="courses">
        <Stack gap="xs">
          {!courses.length && <Text c="dimmed">Курсов препаратов пока нет.</Text>}
          {courses.map((course, i) => (
            <Paper withBorder p="sm" key={i}>
              <Stack gap={6}>
                <Group gap="xs">
                  <Badge variant="light" color={course.basis === "actual" ? "teal" : "indigo"}>
                    {course.basis === "actual" ? "Фактический приём" : "Назначение"}
                  </Badge>
                  <Text fw={600}>{course.label}</Text>
                </Group>
                <Text size="sm">
                  {periodLabel(course, byId)}
                  {course.dates_estimated && " · Окончание рассчитано по длительности"}
                </Text>
                {unverified(course.fact_ids) && (
                  <Text size="sm" c="dimmed">
                    Есть непроверенные сведения
                  </Text>
                )}
                {course.fact_ids.some((id) =>
                  byId.get(id)?.comparisons?.some((group) => group.decision !== "separate")
                ) && (
                  <Text size="sm" c="orange">
                    В источниках есть похожие записи. Повтор текста сам по себе не подтверждает непрерывный приём.
                  </Text>
                )}
                {course.periods.map((period, index) => (
                  <div className={styles.period} key={index}>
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
                {links(course.fact_ids)}
              </Stack>
            </Paper>
          ))}
        </Stack>
      </Tabs.Panel>
      <Tabs.Panel value="conflicts">
        <Stack gap="xs">
          {!conflicts.length && <Text c="dimmed">Расхождений для сверки не найдено.</Text>}
          {conflicts.map((conflict, i) => (
            <Paper withBorder p="sm" key={i}>
              <Stack gap={6}>
                <Text fw={600}>{conflict.message}</Text>
                {links(conflict.fact_ids)}
              </Stack>
            </Paper>
          ))}
        </Stack>
      </Tabs.Panel>
    </>
  );
}
