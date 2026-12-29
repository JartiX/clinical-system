import { Alert, Loader, SimpleGrid, Stack, Text, Title } from "@mantine/core";
import { useParams, useSearchParams } from "react-router-dom";
import { useMeasurements } from "../../api/queries";
import { MeasurementCard } from "./MeasurementCard";

export function MeasurementsPage() {
  const { code = "" } = useParams();
  const [params] = useSearchParams();
  const focused = params.get("measurement");
  const { data, isLoading, isFetching, error } = useMeasurements(code);

  if (isLoading) return <Loader />;
  if (error) return <Text c="red">{error.message}</Text>;
  return (
    <Stack gap="sm">
      <Title order={3}>Результаты опросников</Title>
      {focused && !isFetching && !data?.some(m => m.id === focused) &&
        <Alert color="orange">Эта версия измерения больше не доступна. Проверьте текущие результаты.</Alert>}
      {!data?.length ? <Text c="dimmed">Измерений по опросникам нет.</Text> : <>
        <Text size="sm" c="dimmed">Опросники дополняют интервью. По сумме баллов диагноз не ставят.</Text>
        <SimpleGrid cols={{ base: 1, xl: 2 }} spacing="md">
          {data.map(m => <MeasurementCard key={m.id} m={m} code={code} focused={focused === m.id} />)}
        </SimpleGrid>
      </>}
    </Stack>
  );
}
