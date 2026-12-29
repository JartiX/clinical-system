import { Alert, Badge, Button, Checkbox, Group, Loader, Paper, Select, Stack, Text, TextInput, Title } from "@mantine/core";
import { IconChevronRight, IconClipboardCheck, IconFolder, IconSearch, IconUpload } from "@tabler/icons-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { PageNavigation } from "../components/PageNavigation";
import { usePatients } from "../api/queries";
import { useUpload } from "../features/upload/UploadContext";
import { useUser } from "../features/access/session";
import { DATA_CLASS_OPTIONS, dataClassLabel, plural } from "../lib/format";
import styles from "./HomePage.module.css";

const pageSize = 20;

export function HomePage() {
  const upload = useUpload();
  const expert = useUser().role === "expert";
  const { data = [], isLoading, error, refetch } = usePatients();
  const [query, setQuery] = useState("");
  const [kind, setKind] = useState<string | null>(null);
  const [review, setReview] = useState(false);
  const [page, setPage] = useState(1);
  const matches = data.filter(item =>
    (!kind || item.data_class === kind) && item.code.toLowerCase().includes(query.trim().toLowerCase()));
  const rows = review ? matches.filter(item => item.needs_review > 0) : matches;
  const pages = Math.ceil(rows.length / pageSize);
  const current = Math.min(page, Math.max(1, pages));
  const count = matches.filter(item => item.needs_review > 0).length;

  return (
    <Stack gap="lg">
      <Group align="center" gap="sm">
        <Title order={1}>Пациенты</Title>
        {!isLoading && !error && <Badge color="gray" variant="light">{data.length}</Badge>}
      </Group>
      {expert && <Text size="sm" c="dimmed">Вам доступны только карты с синтетическими данными.</Text>}
      {isLoading ? <Loader /> : error ? (
        <Alert color="red" title="Не удалось загрузить список пациентов">
          {error.message}
          <Button mt="sm" display="block" variant="default" onClick={() => void refetch()}>Повторить</Button>
        </Alert>
      ) : !data.length ? (
        <Paper withBorder p="xl">
          <Stack gap="sm" align="center" ta="center" py="xl" maw={490} mx="auto">
            <IconFolder size={36} stroke={1.5} color="var(--accent)" />
            <Title order={2} size="h3">Загрузите первый документ</Title>
            <Text c="dimmed" size="sm">Укажите код пациента и добавьте выписку, запись беседы или таблицу с ответами на опросник.</Text>
            <Button leftSection={<IconUpload size={17} />} onClick={() => upload.open()}>Загрузить файлы</Button>
          </Stack>
        </Paper>
      ) : (
        <Paper withBorder className={styles.register}>
          <div className={styles.filters}>
            <TextInput className={styles.search} placeholder="Поиск по коду пациента" aria-label="Поиск по коду пациента"
              leftSection={<IconSearch size={17} />} value={query} onChange={event => {
                setQuery(event.currentTarget.value); setPage(1);
              }} />
            {!expert && <Select data={DATA_CLASS_OPTIONS} value={kind} aria-label="Класс данных" clearable
              placeholder="Все классы данных" onChange={value => { setKind(value); setPage(1); }} />}
            <Checkbox label={"Проверить документы · " + count} checked={review} onChange={e => {
              setReview(e.currentTarget.checked); setPage(1);
            }} />
          </div>
          <div className={styles.columns} aria-hidden>
            <span>Код пациента</span><span>Класс данных</span><span>Документы</span><span>Проверка документов</span>
          </div>
          <div aria-live="polite">
            {rows.slice((current - 1) * pageSize, current * pageSize).map(item => {
              const base = "/patients/" + encodeURIComponent(item.code) + "/documents";
              return (
                <div key={item.code} className={styles.row}>
                  <Link to={base} className={styles.code}>
                    <IconFolder size={19} stroke={1.7} aria-hidden />{item.code}
                  </Link>
                  <span className={styles.kind}>{dataClassLabel(item.data_class)}</span>
                  <span className={styles.count}>{plural(item.documents, "документ", "документа", "документов")}</span>
                  {item.needs_review ? (
                    <Link to={base + "?filter=review"} className={styles.review} aria-label={"Проверить документы " + item.code}>
                      <IconClipboardCheck size={16} aria-hidden />Проверить · {item.needs_review}
                    </Link>
                  ) : <Text size="sm" c="dimmed" className={styles.status}>{item.documents ? "Проверка не требуется" : "Нет документов"}</Text>}
                  <IconChevronRight className={styles.arrow} size={17} aria-hidden />
                </div>
              );
            })}
          </div>
          {!rows.length && <Stack align="center" gap="xs" py="xl">
            <Text fw={550}>Пациентов по этим условиям нет</Text>
            <Button variant="light" onClick={() => { setKind(null); setQuery(""); setReview(false); setPage(1); }}>
              Сбросить фильтры
            </Button>
          </Stack>}
          {pages > 1 && <Group p="md" justify="space-between">
            <Text size="sm" c="dimmed">{plural(rows.length, "карта", "карты", "карт")}</Text>
            <PageNavigation inline align="end" label="Страницы пациентов" value={current} total={pages} onChange={next => {
              setPage(next); window.scrollTo(0, 0);
            }} />
          </Group>}
        </Paper>
      )}
    </Stack>
  );
}
