import { Stack, Text } from "@mantine/core";
import { type CsvValues } from "./csv";
import { factTypeLabel, generatedCode } from "./terminology";

export function CsvTerm({ row }: { row: CsvValues }) {
  const meta = [factTypeLabel(row.fact_type), !generatedCode(row.code) && row.code, row.unit].filter(Boolean).join(" · ");
  return (
    <Stack gap={3}>
      <Text fw={600} size="sm">{row.alias || row.label || "Название отсутствует"}</Text>
      {row.alias && <Text size="sm">Синоним понятия «{row.label}»</Text>}
      {meta && <Text c="dimmed" size="sm">{meta}</Text>}
    </Stack>
  );
}
