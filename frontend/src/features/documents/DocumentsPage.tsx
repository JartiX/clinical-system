import { Button, Center, Loader, Paper, Text } from "@mantine/core";
import { IconArrowLeft } from "@tabler/icons-react";
import { Link, Navigate, useParams, useSearchParams } from "react-router-dom";
import { useDocuments } from "../../api/queries";
import { useIsCompact } from "../../lib/useIsMobile";
import { DocumentList } from "./DocumentList";
import { documentFilter, documentSuffix, filterDocuments } from "./filters";
import { DocumentView } from "./DocumentView";
import styles from "./DocumentView.module.css";

export function DocumentsPage() {
  const { code = "", docId } = useParams();
  const { data: docs = [], isLoading, error } = useDocuments(code);
  const compact = useIsCompact();
  const [params] = useSearchParams();
  const filter = documentFilter(params);
  const suffix = documentSuffix(filter);
  const path = "/patients/" + encodeURIComponent(code) + "/documents";

  if (isLoading) return <Loader />;
  if (error) return <Text c="red">{error.message}</Text>;

  // Сохраняем выбранный документ в адресе. При повороте экрана форма остаётся смонтированной.
  if (!compact && !docId) {
    const first = filterDocuments(docs, filter)[0];
    if (first) return <Navigate replace to={path + "/" + first.id + suffix} />;
  }

  return (
    <div className={styles.workspace}>
      {compact && docId ? (
        <Button component={Link} to={path + suffix} variant="subtle" leftSection={<IconArrowLeft size={16} />}
          px={0} w="fit-content">К списку документов</Button>
      ) : (
        <div className={styles.sidebar}>
          <DocumentList code={code} docs={docs} selectedId={docId} scrollable={!compact} />
        </div>
      )}
      {docId ? (
        <DocumentView key={docId} id={docId} code={code} filterSuffix={suffix} />
      ) : !compact && (
        <Paper withBorder p="xl">
          <Center>
            <Text c="dimmed">{docs.length ? "Измените фильтр, чтобы выбрать документ." : "В карте пока нет документов."}</Text>
          </Center>
        </Paper>
      )}
    </div>
  );
}
