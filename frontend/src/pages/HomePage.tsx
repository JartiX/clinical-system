import { Button, Center, Stack, Text, Title } from "@mantine/core";
import { IconUpload } from "@tabler/icons-react";
import { useUpload } from "../features/upload/UploadContext";
import { useUser } from "../features/access/session";
import { useIsMobile } from "../lib/useIsMobile";

export function HomePage() {
  const upload = useUpload();
  const expert = useUser().role === "expert";
  const mobile = useIsMobile();
  return (
    <Center mih="60vh">
      <Stack align="center" gap="sm" maw={460}>
        <Title order={3}>Выберите пациента</Title>
        <Text c="dimmed" ta="center">
          {mobile ? "Откройте список пациентов в меню слева вверху." : "Список пациентов находится слева."}{" "}
          {expert ? "Психиатру-эксперту доступны только синтетические данные." :
            "Чтобы добавить пациента, загрузите его медкарты, выписки, транскрипты бесед или таблицы опросников."}
        </Text>
        <Button leftSection={<IconUpload size={16} />} onClick={() => upload.open()}>
          Загрузить файлы
        </Button>
      </Stack>
    </Center>
  );
}
