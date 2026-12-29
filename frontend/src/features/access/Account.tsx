import {
  ActionIcon, Alert, Button, Group, Menu, Modal, Stack, Text, TextInput, Tooltip,
  useComputedColorScheme, useMantineColorScheme,
} from "@mantine/core";
import { useDisclosure } from "@mantine/hooks";
import { notifications } from "@mantine/notifications";
import { IconKey, IconLogout, IconMoon, IconSun, IconUser, IconChevronDown } from "@tabler/icons-react";
import { useMutation } from "@tanstack/react-query";
import { http } from "../../api/client";
import { useIsMobile } from "../../lib/useIsMobile";
import { roles, sessionChanged, useUser } from "./session";

export function Account() {
  const user = useUser();
  const mobile = useIsMobile();
  const { setColorScheme } = useMantineColorScheme();
  const scheme = useComputedColorScheme("light");
  const [opened, { open, close }] = useDisclosure();
  const logout = useMutation({
    mutationFn: () => http.post("/api/auth/logout"),
    onSuccess: sessionChanged,
    onError: error => notifications.show({ title: "Не удалось выйти", message: error.message, color: "red" }),
  });
  return (
    <>
      <Tooltip label={scheme === "dark" ? "Светлая тема" : "Тёмная тема"}>
        <ActionIcon variant="default" size="lg" aria-label="Сменить тему"
          onClick={() => setColorScheme(scheme === "dark" ? "light" : "dark")}>
          {scheme === "dark" ? <IconSun size={18} /> : <IconMoon size={18} />}
        </ActionIcon>
      </Tooltip>
      <Menu position="bottom-end" width={252}>
        <Menu.Target>
          {mobile ? (
            <ActionIcon size="lg" variant="light" aria-label="Учётная запись" loading={logout.isPending}>
              <IconUser size={19} />
            </ActionIcon>
          ) : (
            <Button variant="subtle" color="gray" aria-label={"Учётная запись · " + roles[user.role]}
              leftSection={<IconUser size={17} />} rightSection={<IconChevronDown size={14} />}
              px="xs" loading={logout.isPending}>
              {roles[user.role]}
            </Button>
          )}
        </Menu.Target>
        <Menu.Dropdown>
          <Menu.Label>
            <Text size="sm" fw={600} c="var(--mantine-color-text)">{user.login}</Text>
            {roles[user.role]}
          </Menu.Label>
          <Menu.Divider />
          <Menu.Item leftSection={<IconKey size={16} />} onClick={open}>Сменить пароль</Menu.Item>
          <Menu.Item leftSection={<IconLogout size={16} />} onClick={() => logout.mutate()}>Выйти</Menu.Item>
        </Menu.Dropdown>
      </Menu>
      {opened && <PasswordDialog close={close} />}
    </>
  );
}

export function NewPassword({ required = true }: { required?: boolean }) {
  return (
    <TextInput name="password" type="password" autoComplete="new-password" label="Новый пароль"
      description={required ? "От 12 до 256 символов" : "От 12 до 256 символов. Оставьте пустым, чтобы сохранить текущий."}
      minLength={12} maxLength={256} required={required} />
  );
}

function PasswordDialog({ close }: { close: () => void }) {
  const mobile = useIsMobile();
  const change = useMutation({
    gcTime: 0,
    mutationFn: (form: FormData) => http.post("/api/auth/password", {
      current_password: form.get("current"), new_password: form.get("password"),
    }),
    onSuccess: sessionChanged,
  });
  return (
    <Modal opened title="Сменить пароль" fullScreen={mobile} onClose={() => !change.isPending && close()}>
      <form onSubmit={event => {
        event.preventDefault();
        change.mutate(new FormData(event.currentTarget));
      }}>
        <Stack>
          <TextInput name="current" type="password" autoComplete="current-password" label="Текущий пароль" required />
          <NewPassword />
          <Text size="sm" c="dimmed">После смены пароля понадобится снова войти на всех устройствах.</Text>
          {change.error && <Alert color="red">{change.error.message}</Alert>}
          <Group justify="flex-end">
            <Button variant="default" onClick={close} disabled={change.isPending}>Отмена</Button>
            <Button type="submit" loading={change.isPending}>Сменить пароль</Button>
          </Group>
        </Stack>
      </form>
    </Modal>
  );
}
