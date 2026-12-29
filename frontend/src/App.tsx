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
  primaryColor: "ocean",
  primaryShade: { light: 7, dark: 7 },
  colors: {
    ocean: ["#edf9fa", "#d4f0f3", "#acdee5", "#76c6d1", "#45afbf", "#1a99ad", "#078499", "#076c80", "#075c70", "#08495b"],
    dark: ["#e1eaf2", "#bfccd7", "#9cadbd", "#74869c", "#475d72", "#36495d", "#253649", "#192838", "#13202e", "#0c1723"],
  },
  headings: {
    fontWeight: "650",
    sizes: {
      h1: { fontSize: "1.65rem", lineHeight: "1.25" },
      h2: { fontSize: "1.5rem", lineHeight: "1.3" },
      h3: { fontSize: "1.25rem", lineHeight: "1.35" },
      h4: { fontSize: "1.0625rem", lineHeight: "1.4" },
    },
  },
  fontSizes: { xs: "0.78125rem", sm: "0.875rem", md: "0.9375rem", lg: "1.0625rem", xl: "1.25rem" },
  radius: { xs: "4px", sm: "6px", md: "9px", lg: "12px", xl: "16px" },
  defaultRadius: "md",
  fontFamily: "'Inter Variable', system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif",
  components: {
    // надпись значка по умолчанию обрезается многоточием, а в таблицах сжимается до нуля;
    // в приложении значки всегда показываются целиком
    Badge: Badge.extend({ defaultProps: { radius: "sm", tt: "none" }, styles: { root: { flexShrink: 0 }, label: { overflow: "visible", textOverflow: "clip" } } }),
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
