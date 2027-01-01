import { Alert, Button, Group, Stack, Text } from "@mantine/core";
import { reviewReasons, type Fact } from "./facts";
import { reviewPatch } from "./reviewPatch";

export type ReviewVariant = {
  selected: "proposal" | "original" | "editing";
  toggle?: () => void;
};

type Props = {
  fact: Partial<Fact>;
  hint?: boolean;
  variant?: ReviewVariant;
};

export function ReviewGuidance({ fact, hint, variant }: Props) {
  if (fact.review_advice) {
    return (
      <Alert color="orange" title={hint ? "Рекомендация — снять подсказку" : "Рекомендация — отклонить запись"}>
        <Text size="sm">{reviewReasons[fact.review_advice]}</Text>
        <Text size="sm" mt={4}>{hint
          ? "Сверьте цитату. Если отдельного факта нет, снимите подсказку. Её можно будет вернуть."
          : "Решение за врачом. Отклоните запись, если она не подтверждает самостоятельный факт."}</Text>
      </Alert>
    );
  }
  const { rows, valid } = reviewPatch(fact);
  if (!rows.length) return null;
  if (!valid) return <Alert color="orange">Предложенные поля противоречат друг другу. Проверьте исходную запись.</Alert>;
  if (variant?.selected === "editing") return <Text size="sm" c="dimmed">Показаны ваши правки. Исходная версия останется в истории.</Text>;
  const original = variant?.selected === "original";
  const title = original ? "Исходное извлечение" : variant ? "Что изменилось" : "Предложение модели";
  const impliedIntent = fact.fact_type === "medication" &&
    ["mention", "prescribed", "taking", "not_taking"].includes(fact.model_suggestion?.action ?? "") &&
    rows.some(row => row.field === "Действие");
  return (
    <Alert color={original ? "gray" : "blue"} title={title}>
      <Stack gap={4} style={{ overflowWrap: "anywhere" }}>
        {rows.filter(row => !impliedIntent || row.field !== "Характер записи").map(({ field, before, after }) => (
          <Group key={field} gap={6} align="baseline">
            <Text size="sm" fw={500}>{field}</Text>
            <Text size="sm">
              <Text inherit component="span" c={original ? undefined : "dimmed"} fw={original ? 600 : 400}>{before}</Text>
              {" → "}
              <Text inherit component="span" fw={original ? 400 : 600} c={original ? "dimmed" : undefined}>{after}</Text>
            </Text>
          </Group>
        ))}
        {original && <Text size="sm">Изменения модели не выбраны.</Text>}
        {variant?.toggle && <Button variant="default" size="compact-sm" mt={4}
          style={{ alignSelf: "flex-start", maxWidth: "100%", height: "auto", paddingBlock: 6 }}
          styles={{ label: { whiteSpace: "normal" } }} onClick={variant.toggle}>
          {original ? "Показать предложение модели" : "Вернуть исходное извлечение"}
        </Button>}
      </Stack>
    </Alert>
  );
}
