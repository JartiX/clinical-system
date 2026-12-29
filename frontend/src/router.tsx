import { Alert, Button, Center, Loader } from "@mantine/core";
import { Navigate, createBrowserRouter } from "react-router-dom";
import { AppLayout } from "./components/AppLayout";
import { HomePage } from "./pages/HomePage";
import { NotFoundPage } from "./pages/NotFoundPage";
import { PatientPage } from "./pages/PatientPage";

const documents = async () => ({ Component: (await import("./features/documents/DocumentsPage")).DocumentsPage });

export const router = createBrowserRouter([
  {
    element: <AppLayout />,
    hydrateFallbackElement: <Center mih="60vh"><Loader /></Center>,
    errorElement: <Center mih="60vh"><Alert title="Не удалось открыть раздел" color="orange">
      Проверьте соединение и обновите страницу.
      <Button display="block" mt="sm" onClick={()=>window.location.reload()}>Обновить</Button>
    </Alert></Center>,
    children: [
      { index: true, element: <HomePage /> },
      { path: "guidelines", lazy: async () => ({ Component: (await import("./features/hypotheses/Guidelines")).GuidelinesPage }) },
      { path: "instruments", lazy: async () => ({ Component: (await import("./features/instruments/InstrumentsPage")).InstrumentsPage }) },
      { path: "terminology", lazy: async () => ({ Component: (await import("./features/terminology/TerminologyPage")).TerminologyPage }) },
      {
        path: "patients/:code",
        element: <PatientPage />,
        children: [
          { index: true, element: <Navigate to="documents" replace /> },
          { path: "documents", lazy: documents },
          { path: "documents/:docId", lazy: documents },
          { path: "measurements", lazy: async () => ({ Component: (await import("./features/measurements/MeasurementsPage")).MeasurementsPage }) },
          { path: "facts", lazy: async () => ({ Component: (await import("./features/facts/FactsPage")).FactsPage }) },
          { path: "timeline", lazy: async () => ({ Component: (await import("./features/timeline/TimelinePage")).TimelinePage }) },
          { path: "hypotheses", lazy: async () => ({ Component: (await import("./features/hypotheses/HypothesesPage")).HypothesesPage }) },
          { path: "files", lazy: async () => ({ Component: (await import("./features/files/FilesPage")).FilesPage }) },
          { path: "history", lazy: async () => ({ Component: (await import("./features/history/HistoryPage")).HistoryPage }) },
        ],
      },
      { path: "*", element: <NotFoundPage /> },
    ],
  },
]);
