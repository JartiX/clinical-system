import { Alert, Box, Button, Center, Paper, Stack, Text, TextInput, ThemeIcon, Title } from "@mantine/core";
import { IconActivityHeartbeat, IconArrowRight, IconLock, IconUser } from "@tabler/icons-react";
import { useMutation } from "@tanstack/react-query";
import { http } from "../../api/client";
import { sessionChanged } from "./session";

export function Login() {
  const login = useMutation({
    gcTime: 0,
    mutationFn: (form: FormData) => http.post("/api/auth/login", {
      login: String(form.get("login")).trim(), password: form.get("password"),
    }),
    onSuccess: sessionChanged,
  });
  return (
    <Center component="main" mih="100dvh" p="md" bg="var(--mantine-color-default-hover)">
      <Box w="100%" maw={410}>
        <Stack align="center" gap="sm" mb="xl">
          <ThemeIcon size={52} radius="lg"><IconActivityHeartbeat size={34} stroke={1.7} /></ThemeIcon>
          <Title order={1} size="h3" ta="center">Клиническое рассуждение</Title>
        </Stack>
        <Paper withBorder shadow="xs" p={{ base: "lg", sm: 32 }}>
          <form onSubmit={event => {
            event.preventDefault();
            login.mutate(new FormData(event.currentTarget));
          }}>
            <Stack>
              <Title order={2} size="h4">Вход в систему</Title>
              <TextInput name="login" autoComplete="username" label="Логин" required maxLength={64}
                leftSection={<IconUser size={17} />} />
              <TextInput name="password" type="password" autoComplete="current-password" label="Пароль"
                required leftSection={<IconLock size={17} />} />
              {login.error && <Alert color="red">{login.error.message}</Alert>}
              <Button type="submit" mt="xs" loading={login.isPending} rightSection={<IconArrowRight size={17} />}>
                Войти
              </Button>
            </Stack>
          </form>
        </Paper>
        <Text size="sm" c="dimmed" ta="center" mt="lg">Сеанс завершится через 30 минут бездействия.</Text>
      </Box>
    </Center>
  );
}
