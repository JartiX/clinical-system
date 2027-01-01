import { Anchor, Stack, Text } from "@mantine/core";
import { Link } from "react-router-dom";
import { enc } from "../../api/client";
import { useBoard } from "./board";

export function RelatedHypotheses({
  code,
  factId,
  verified = false,
}: {
  code: string;
  factId: string;
  verified?: boolean;
}) {
  const { data = [], error } = useBoard(code);
  const links = data.filter((h) => h.pro.includes(factId) || h.contra.includes(factId));
  if (error)
    return (
      <Text c="red" size="sm">
        Не удалось получить связанные гипотезы
      </Text>
    );
  if (!links.length && !verified) return null;
  return (
    <Stack gap={4}>
      {!!links.length && (
        <Text size="sm" fw={600}>
          Связанные гипотезы
        </Text>
      )}
      {links.map((h) => (
        <Anchor key={h.id} size="sm" component={Link} to={`/patients/${enc(code)}/hypotheses?id=${enc(h.id)}`}>
          {h.title} · {h.pro.includes(factId) ? "за" : "против"}
          {h.needs_review && " · пересмотреть"}
        </Anchor>
      ))}
      {verified && (
        <Anchor component={Link} size="sm" to={`/patients/${enc(code)}/hypotheses?fact=${enc(factId)}`}>
          Использовать в гипотезе
        </Anchor>
      )}
    </Stack>
  );
}
