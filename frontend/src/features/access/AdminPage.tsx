import {
  Alert, AppShell, Badge, Box, Button, Checkbox, Container, Group, Loader, Modal, Paper,
  Select, Stack, Table, Tabs, Text, TextInput, Title,
} from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { IconActivity, IconHistory, IconPlus, IconRefresh, IconUsers, IconVocabulary } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { Brand } from "../../components/Brand";
import { http } from "../../api/client";
import { formatDateTime } from "../../lib/format";
import { useIsCompact, useIsMobile } from "../../lib/useIsMobile";
import { DictionaryVersions } from "../terminology/DictionaryVersions";
import { ReferenceData } from "./ReferenceData";
import { DocumentRules } from "./DocumentRules";
import { downloadCsv } from "../terminology/csv";
import { Account, NewPassword } from "./Account";
import { roles, useUser, type User } from "./session";
import { auditColumns, gatewayColumns, type Audit, type Gateway } from "./logs";

export function AdminPage() {
  const [dialog, setDialog] = useState<User | "new">();
  const mobile = useIsMobile();
  const me = useUser();
  return (
    <AppShell header={{ height: 64 }} padding={{ base: "sm", sm: "lg" }}>
      <AppShell.Header>
        <Group h="100%" px="md" justify="space-between" wrap="nowrap">
          <Brand />
          <Group gap="xs" wrap="nowrap"><Account /></Group>
        </Group>
      </AppShell.Header>
      <AppShell.Main>
        <Container size={1176} px={0}>
          <Title order={1} mt="sm" mb="md">Администрирование</Title>
          <Tabs defaultValue="users" keepMounted={false}>
            <Tabs.List mb="lg" style={mobile ? { display: "grid", gridTemplateColumns: "1fr 1fr" } : undefined}>
              <Tabs.Tab value="users" leftSection={!mobile && <IconUsers size={17} />}>Пользователи</Tabs.Tab>
              <Tabs.Tab value="audit" aria-label="Журнал действий" leftSection={!mobile && <IconHistory size={17} />}>
                {mobile ? "Журнал" : "Журнал действий"}
              </Tabs.Tab>
              <Tabs.Tab value="gateway" aria-label="Вызовы шлюза" leftSection={!mobile && <IconActivity size={17} />}>
                {mobile ? "Шлюз" : "Вызовы шлюза"}
              </Tabs.Tab>
              <Tabs.Tab value="terminology" leftSection={!mobile && <IconVocabulary size={17} />}>Справочники</Tabs.Tab>
            </Tabs.List>
            <Tabs.Panel value="users">
              <Records<User> name="users" action={
                <Button leftSection={<IconPlus size={16} />} onClick={() => setDialog("new")}>
                  Добавить пользователя
                </Button>
              } columns={[
                ["Логин", u => <Text size="sm" fw={600}>{u.login}</Text>],
                ["Роль", u => roles[u.role]],
                ["Создан", u => formatDateTime(u.created_at)],
                ["Доступ", u => <Badge variant="light" color={u.active ? "teal" : "red"}>
                  {u.active ? "Открыт" : "Заблокирован"}
                </Badge>],
                ["", u => me.id === u.id ? <Text size="sm" c="dimmed">Ваша запись</Text> :
                  <Button size="xs" variant="default" onClick={() => setDialog(u)}>Изменить</Button>],
              ]} />
            </Tabs.Panel>
            <Tabs.Panel value="terminology">
              <Tabs defaultValue="reference" variant="pills" keepMounted={false}>
                <Tabs.List mb="md">
                  <Tabs.Tab value="reference">Виды документов и специальности</Tabs.Tab>
                  <Tabs.Tab value="document-rules">Распознавание файлов</Tabs.Tab>
                  <Tabs.Tab value="clinical">Клинический словарь</Tabs.Tab>
                </Tabs.List>
                <Tabs.Panel value="reference"><ReferenceData /></Tabs.Panel>
                <Tabs.Panel value="document-rules"><DocumentRules /></Tabs.Panel>
                <Tabs.Panel value="clinical">
                  <Stack gap="lg">
                    <DictionarySummary />
                    <DictionaryVersions admin />
                  </Stack>
                </Tabs.Panel>
              </Tabs>
            </Tabs.Panel>
            <Tabs.Panel value="audit">
              <Records<Audit> name="audit" columns={auditColumns} cursor={event => event.id} />
            </Tabs.Panel>
            <Tabs.Panel value="gateway"><Records<Gateway> name="gateway" columns={gatewayColumns} /></Tabs.Panel>
          </Tabs>
          {dialog && <UserDialog user={dialog === "new" ? undefined : dialog} close={() => setDialog(undefined)} />}
        </Container>
      </AppShell.Main>
    </AppShell>
  );
}

type RecordsProps<T> = {
  name: "users" | "audit" | "gateway";
  action?: ReactNode;
  cursor?: (item: T) => string;
  columns: [string, (item: T) => ReactNode][];
};

function Records<T>({ name, action, columns, cursor }: RecordsProps<T>) {
  const compact = useIsCompact();
  const [pages, setPages] = useState<string[]>([]);
  const limit = 25;
  // Чтение журнала само добавляет запись. Привязываем страницу к последнему показанному событию.
  const anchor = pages[pages.length - 1];
  const suffix = name === "users" ? "" : `?limit=${limit + 1}${anchor ?? ""}`;
  const { data, isFetching, refetch, error } = useQuery({
    queryKey: ["admin", name, anchor],
    queryFn: () => http.get<T[]>("/api/admin/" + name + suffix),
  });
  const rows = name === "users" ? data : data?.slice(0, limit);
  const more = name !== "users" && (data?.length ?? 0) > limit;
  return (
    <Stack gap="sm">
      <Group justify="space-between" gap="xs">
        {action}
        <Button variant="subtle" leftSection={<IconRefresh size={16} />} loading={isFetching}
          onClick={() => void refetch()}>Обновить</Button>
      </Group>
      {error && <Alert color="red">{error.message}</Alert>}
      {!rows && isFetching && <Loader size="sm" />}
      {rows?.length === 0 && <Text c="dimmed">{anchor ? "Дальше записей нет" : "Записей пока нет"}</Text>}
      {!!rows?.length && (compact ? rows.map((row, i) => (
        <Paper withBorder p="md" key={i}>
          <Stack gap="xs">
            {columns.map(([label, render]) => (
              <Group key={label} justify="space-between" align="flex-start" wrap="nowrap" gap="xs">
                {label && <Text size="sm" c="dimmed" style={{ flexShrink: 0 }}>{label}</Text>}
                <Box fz="sm" ta="right" miw={0} ml="auto">{render(row)}</Box>
              </Group>
            ))}
          </Stack>
        </Paper>
      )) : (
        <Paper withBorder>
          <Table layout="fixed" verticalSpacing="sm" highlightOnHover>
            <Table.Thead>
              <Table.Tr>{columns.map(([label]) => <Table.Th key={label}>{label}</Table.Th>)}</Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {rows.map((row, i) => (
                <Table.Tr key={i}>{columns.map(([label, render]) => (
                  <Table.Td key={label}>{render(row)}</Table.Td>
                ))}</Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        </Paper>
      ))}
      {(anchor || more) && (
        <Group justify="space-between">
          <Button variant="default" disabled={!anchor} onClick={() => setPages(pages.slice(0, -1))}>Назад</Button>
          <Text size="sm">Страница {1 + pages.length}</Text>
          <Button variant="default" disabled={!more} onClick={() => {
            if (!rows?.length) return;
            const next = cursor ? "&cursor=" + cursor(rows[rows.length - 1]) : "&offset=" + (pages.length + 1) * limit;
            setPages([...pages, next]);
          }}>Далее</Button>
        </Group>
      )}
    </Stack>
  );
}

function UserDialog({ user, close }: { user?: User; close: () => void }) {
  const mobile = useIsMobile();
  const client = useQueryClient();
  const [role, setRole] = useState<string | null>(user?.role ?? null);
  const [active, setActive] = useState(user?.active ?? true);
  const save = useMutation({
    gcTime: 0,
    mutationFn: (form: FormData) => {
      const password = form.get("password");
      if (!user) return http.post<User>("/api/admin/users", { login: String(form.get("login")).trim(), password, role });
      return http.patch<User>("/api/admin/users/" + user.id, {
        role: role !== user.role ? role : undefined,
        active: active !== user.active ? active : undefined,
        password: password || undefined,
      });
    },
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["admin", "users"] });
      notifications.show({ color: "teal", message: user ? "Изменения сохранены" : "Пользователь создан" });
      close();
    },
  });
  return (
    <Modal title={user ? "Изменить пользователя" : "Новый пользователь"} opened fullScreen={mobile}
      onClose={() => !save.isPending && close()}>
      <form onSubmit={event => {
        event.preventDefault();
        save.mutate(new FormData(event.currentTarget));
      }}>
        <Stack>
          {user ? <Text fw={600}>{user.login}</Text> : (
            <TextInput name="login" autoComplete="off" label="Логин" maxLength={64} required
              description="Буквы, цифры, точка, дефис и подчёркивание" />
          )}
          <Select label="Роль" placeholder="Выберите роль" required allowDeselect={false}
            data={Object.entries(roles).map(([value, label]) => ({ value, label }))} value={role} onChange={setRole} />
          <NewPassword required={!user} />
          {user && <>
            <Checkbox label="Заблокировать доступ" checked={!active}
              onChange={event => setActive(!event.currentTarget.checked)} />
            <Text size="sm" c="dimmed">При блокировке, смене роли или пароля все сеансы пользователя завершатся.</Text>
          </>}
          {save.error && <Alert color="red">{save.error.message}</Alert>}
          <Group justify="flex-end">
            <Button variant="default" onClick={close} disabled={save.isPending}>Отмена</Button>
            <Button type="submit" disabled={!role} loading={save.isPending}>{user ? "Сохранить" : "Создать"}</Button>
          </Group>
        </Stack>
      </form>
    </Modal>
  );
}

function DictionarySummary() {
  const { data, error, refetch } = useQuery({
    queryKey: ["admin", "terminology"],
    queryFn: () => http.get<{ terms: number; aliases: number; imports: number; pending: number }>("/api/admin/terminology"),
  });
  const download = useMutation({
    mutationFn: (kind: "export" | "parts") => downloadCsv(kind, true),
  });
  return (
    <Paper withBorder p="md" maw={760}>
      <Stack gap="sm">
        <Title order={3} size="h4">Клинический словарь</Title>
        {error ? <Alert color="red">{error.message}</Alert> : !data ? <Loader size="sm" /> : (
          <Text size="sm">Понятий — {data.terms} · Синонимов — {data.aliases} · Партий — {data.imports} · На проверке — {data.pending}</Text>
        )}
        <Text size="sm" c="dimmed">
          Выгрузка включает действующие понятия и синонимы. Для восстановления истории и решений нужна резервная копия базы.
          Клинические изменения утверждает психиатр-эксперт.
        </Text>
        <Group>
          <Button size="sm" disabled={download.isPending} loading={download.isPending && download.variables === "export"}
            onClick={() => download.mutate("export")}>Выгрузить CSV</Button>
          <Button size="sm" variant="light" disabled={download.isPending} loading={download.isPending && download.variables === "parts"}
            onClick={() => download.mutate("parts")}>CSV по частям (ZIP)</Button>
          <Button size="sm" variant="default" onClick={() => void refetch()}>Обновить</Button>
        </Group>
        {download.error && <Alert color="red">{download.error.message}</Alert>}
      </Stack>
    </Paper>
  );
}
