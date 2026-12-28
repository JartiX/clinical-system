import { Alert, Badge, Button, Center, Loader, MantineProvider, createTheme } from "@mantine/core";
import { DatesProvider } from "@mantine/dates";
import { Notifications } from "@mantine/notifications";
import { QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";
import { ApiError, bindSession } from "./api/client";
import { Login } from "./features/access/Login";
import { getUser, resetPage, useSessionWatch, UserContext } from "./features/access/session";
import { AdminPage } from "./features/access/AdminPage";
import { RouterProvider } from "react-router-dom";
import { useIsMobile } from "./lib/useIsMobile";
import { router } from "./router";
import "./lib/format";

const theme = createTheme({
  primaryColor: "indigo",
  defaultRadius: "md",
  fontFamily: "Inter, system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif",
  components: {
    // надпись значка по умолчанию обрезается многоточием, а в таблицах сжимается до нуля;
    // в приложении значки всегда показываются целиком
    Badge: Badge.extend({ styles: { root: { flexShrink: 0 }, label: { overflow: "visible", textOverflow: "clip" } } }),
  },
});

const queryClient = new QueryClient({
  defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: false } },
});

export function App() {
  return (
    <MantineProvider theme={theme} defaultColorScheme="auto">
      <DatesProvider settings={{ locale: "ru", firstDayOfWeek: 1 }}>
        <QueryClientProvider client={queryClient}>
          <Session />
        </QueryClientProvider>
      </DatesProvider>
    </MantineProvider>
  );
}

function Session() {
  const { data: user, error, refetch } = useQuery({
    queryKey: ["session"],
    retry: false,
    staleTime: Infinity,
    queryFn: async () => {
      try {
        const current = await getUser();
        bindSession(current.id, resetPage);
        return current;
      } catch (e) {
        if (e instanceof ApiError && e.status === 401) return null;
        throw e;
      }
    },
  });
  useSessionWatch(user);
  if (error) return (
    <Center mih="100dvh" p="md">
      <Alert color="red" title="Не удалось проверить сеанс">
        {error.message}
        <Button display="block" mt="md" onClick={() => void refetch()}>Повторить</Button>
      </Alert>
    </Center>
  );
  if (user === undefined) return <Center mih="100dvh"><Loader /></Center>;
  if (!user) return <Login />;
  return (
    <UserContext.Provider value={user}>
      <AdaptiveNotifications />
      {user.role === "admin" ? <AdminPage /> : <RouterProvider router={router} />}
    </UserContext.Provider>
  );
}

/** На телефоне уведомления снизу, чтобы не закрывать заголовок и кнопки окон. */
function AdaptiveNotifications() {
  const mobile = useIsMobile();
  return <Notifications position={mobile ? "bottom-center" : "top-right"} />;
}
