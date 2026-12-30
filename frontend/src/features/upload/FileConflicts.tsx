import { Alert, Group, Radio, Stack, Text } from "@mantine/core";
import { IconAlertTriangle } from "@tabler/icons-react";
import type { NameConflict } from "../../api/types";
import { formatDateTime } from "../../lib/format";
import type { Choice } from "./uploadSelection";

interface Props {
  conflicts: NameConflict[];
  choices: ReadonlyMap<string, Choice>;
  busy: boolean;
  onChoice: (file: string, value: Choice) => void;
}

export function FileConflicts({ conflicts, choices, busy, onChoice }: Props) {
  return (
    <Alert color="yellow" icon={<IconAlertTriangle />} title="Файлы с такими именами уже загружены"
      styles={{ body: { minWidth: 0 } }}>
      <Stack gap="sm">
        <Text size="sm">
          Содержимое отличается. Это исправленная версия прежнего файла или другой документ?
        </Text>
        {conflicts.map((c) => (
          <Stack key={c.file} gap={4}>
            <Text size="sm" fw={500} style={{ overflowWrap: "anywhere" }}>
              {c.file}{" "}
              <Text span size="xs" c="dimmed">
                (прежний загружен {formatDateTime(c.existing_received_at)})
              </Text>
            </Text>
            <Radio.Group
              value={choices.get(c.file) ?? null}
              onChange={(v) => onChoice(c.file, v as Choice)}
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
  );
}
