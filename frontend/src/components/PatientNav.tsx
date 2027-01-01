import { Badge, Group, Loader, Text, TextInput, Tooltip } from "@mantine/core";
import { IconSearch, IconUser } from "@tabler/icons-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { useCurrentPatientCode } from "../lib/useCurrentPatient";
import { usePatients } from "../api/queries";
import { dataClassLabel, plural } from "../lib/format";
import styles from "./Shell.module.css";

export function PatientNav({ onNavigate }: { onNavigate: () => void }) {
  const { data, isLoading, error } = usePatients();
  const code = useCurrentPatientCode();
  const [query, setQuery] = useState("");
  const items = (data ?? []).filter(p => p.code.toLowerCase().includes(query.trim().toLowerCase()));
  return (
    <>
      <Group justify="space-between" mb="sm" mt={4}>
        <Text fw={640}>Пациенты</Text>
        <Text size="xs" c="dimmed" role="status">{items.length}</Text>
      </Group>
      <TextInput mb="xs" placeholder="Поиск по коду" aria-label="Поиск по коду" value={query}
        onChange={event => setQuery(event.currentTarget.value)} leftSection={<IconSearch size={16} />} />
      {isLoading && <Loader size="sm" />}
      {error && <Text size="sm" c="red">{error.message}</Text>}
      {data && !items.length && <Text size="sm" c="dimmed">
        {data.length ? "Такого кода нет. Проверьте поисковый запрос." : "Пациентов пока нет."}
      </Text>}
      <nav className={styles.patientList} aria-label="Карты пациентов">
        {items.map(p => (
          <Link key={p.code} to={"/patients/" + encodeURIComponent(p.code)} onClick={onNavigate}
            aria-current={code === p.code ? "page" : undefined} className={styles.patient}>
            <IconUser size={16} aria-hidden />
            <div className={styles.patientInfo}>
              <Text fw={610} size="sm">{p.code}</Text>
              <Text size="xs" c="dimmed" mt={2}>{p.documents} док. · {dataClassLabel(p.data_class)}</Text>
            </div>
            {p.needs_review > 0 && (
              <Tooltip label={plural(p.needs_review, "документ", "документа", "документов") + " на проверке"}>
                <Badge color="orange" variant="light" aria-label={"Документов на проверке " + p.needs_review}>
                  {p.needs_review}
                </Badge>
              </Tooltip>
            )}
          </Link>
        ))}
      </nav>
    </>
  );
}
