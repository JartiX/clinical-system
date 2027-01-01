import { Alert, Box, Button, Center, Paper, Stack, Text, TextInput, PasswordInput, Title } from "@mantine/core";
import { Brand } from "../../components/Brand";
import { IconArrowRight, IconLock, IconUser } from "@tabler/icons-react";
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
    <Center component="main" mih="100dvh" p="md" bg="var(--workspace)">
      <Box w="100%" maw={430}>
        <Center mb="xl"><Brand /></Center>
        <Paper withBorder shadow="xs" p={{ base: "lg", sm: 32 }} radius="lg">
          <form onSubmit={event => {
            event.preventDefault();
            login.mutate(new FormData(event.currentTarget));
          }}>
            <Stack>
              <Title order={1} size="h2">Вход в систему</Title>
              <TextInput name="login" autoComplete="username" label="Логин" required maxLength={64}
                leftSection={<IconUser size={17} />} />
              <PasswordInput name="password" visibilityToggleButtonProps={{ "aria-label": "Показать или скрыть пароль" }} autoComplete="current-password" label="Пароль"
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
