import { DocumentsPage } from "./features/documents/DocumentsPage";
import { GuidelinesPage } from "./features/hypotheses/Guidelines";
import { MeasurementsPage } from "./features/measurements/MeasurementsPage";
import { FactsPage } from "./features/facts/FactsPage";
import { TimelinePage } from "./features/timeline/TimelinePage";
import { HypothesesPage } from "./features/hypotheses/HypothesesPage";
import { FilesPage } from "./features/files/FilesPage";
import { HistoryPage } from "./features/history/HistoryPage";
import { Navigate, createBrowserRouter } from "react-router-dom";
import { AppLayout } from "./components/AppLayout";
import { HomePage } from "./pages/HomePage";
import { NotFoundPage } from "./pages/NotFoundPage";
import { PatientPage } from "./pages/PatientPage";


export const router = createBrowserRouter([
  {
    element: <AppLayout />,
    children: [
      { index: true, element: <HomePage /> },
      { path: "guidelines", element: <GuidelinesPage /> },
      {
        path: "patients/:code",
        element: <PatientPage />,
        children: [
          { index: true, element: <Navigate to="documents" replace /> },
          { path: "documents", element: <DocumentsPage /> },
          { path: "documents/:docId", element: <DocumentsPage /> },
          { path: "measurements", element: <MeasurementsPage /> },
          { path: "facts", element: <FactsPage /> },
          { path: "timeline", element: <TimelinePage /> },
          { path: "hypotheses", element: <HypothesesPage /> },
          { path: "files", element: <FilesPage /> },
          { path: "history", element: <HistoryPage /> },
        ],
      },
      { path: "*", element: <NotFoundPage /> },
    ],
  },
]);
