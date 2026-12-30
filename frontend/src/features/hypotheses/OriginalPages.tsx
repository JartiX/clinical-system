import { ActionIcon, Alert, Button, Group, Loader, Stack, Text } from "@mantine/core";
import { IconChevronLeft, IconChevronRight, IconZoomIn, IconZoomOut } from "@tabler/icons-react";
import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { enc, http } from "../../api/client";
import { checkUrl, type Report } from "./guidelineChecks";
import styles from "./GuidelineCheckDialog.module.css";

function ImagePage({ urlBase, page, zoom, toggle, loaded }: {
  urlBase: string; page: number; zoom: boolean; toggle: () => void; loaded: (n: number) => void;
}) {
  const image = useQuery({
    queryKey: ["guideline-image", urlBase, page],
    queryFn: () => http.getBlob(urlBase + "/pages/" + page),
    staleTime: Infinity, gcTime: 60000, retry: false,
  });
  const [url, setUrl] = useState("");
  useEffect(() => {
    if (!image.data) return;
    const link = URL.createObjectURL(image.data);
    setUrl(link);
    return () => URL.revokeObjectURL(link);
  }, [image.data]);
  if (image.error) return <Alert color="red">{image.error.message} <Button size="xs" onClick={() => image.refetch()}>Повторить</Button></Alert>;
  if (!url) return <Loader m="md" />;
  return <button type="button" className={styles.image} data-zoom={zoom} onClick={toggle}
    aria-label={(zoom ? "Уменьшить" : "Увеличить") + " страницу " + page}>
    <img alt={"Оригинал, страница " + page} src={url} onLoad={() => loaded(page)} />
  </button>;
}

export function OriginalPages({ report, start, end, sectionPage, stored = false, loaded = () => {} }: {
  report: Pick<Report, "id" | "pages">; start: number; end: number; stored?: boolean; loaded?: (n: number) => void;
  sectionPage?: number;
}) {
  const urlBase = stored ? "/api/guidelines/originals/" + enc(report.id) : checkUrl(report.id);
  const [page, setPage] = useState(start);
  const [zoom, setZoom] = useState(false);
  const viewport = useRef<HTMLDivElement>(null);
  const toggle = () => setZoom(value => !value);
  useEffect(() => { viewport.current?.scrollTo(0, 0); }, [page]);
  const pair = page === start && end > start;
  return <Stack gap="xs" miw={0}>
    <Group justify="space-between" gap={4}>
      <Group gap={5} wrap="nowrap">
        <ActionIcon aria-label="Предыдущая страница PDF" variant="default" disabled={page === 1}
          onClick={() => setPage(page - 1)}><IconChevronLeft size={17} /></ActionIcon>
        <Text size="sm" fw={600}>PDF · {page}{pair ? "–" + end : ""} из {report.pages}</Text>
        <ActionIcon aria-label="Следующая страница PDF" variant="default" disabled={page === report.pages}
          onClick={() => setPage(page + 1)}><IconChevronRight size={17} /></ActionIcon>
      </Group>
      {sectionPage && sectionPage !== page && <Button variant="light" size="compact-xs"
        onClick={() => setPage(sectionPage)}>Раздел со с. {sectionPage}</Button>}
      {page !== start && sectionPage !== start && <Button variant="subtle" size="compact-xs" onClick={() => setPage(start)}>
        {sectionPage ? "К замечанию · с. " : "К с. "}{start}
      </Button>}
      {page === start && sectionPage === start && <Text size="xs" c="dimmed">Раздел со с. {start}</Text>}
      <ActionIcon aria-label={zoom ? "Уменьшить" : "Увеличить"} variant="default" onClick={toggle}>
        {zoom ? <IconZoomOut size={18} /> : <IconZoomIn size={18} />}
      </ActionIcon>
    </Group>
    {pair && <Text size="xs" c="dimmed">
      {end === start + 1 ? "Страница " + end + " ниже." : "Ниже — страницы " + (start + 1) + "–" + end + "."}
      {" "}Прокрутите оригинал или перейдите стрелкой.
    </Text>}
    <div className={styles.viewport} ref={viewport} tabIndex={0} aria-label="Оригинал PDF">
      {(pair ? Array.from({ length: end - start + 1 }, (_, i) => start + i) : [page]).map(n =>
        <ImagePage key={urlBase + "/" + n} urlBase={urlBase} page={n} zoom={zoom} toggle={toggle} loaded={loaded} />)}
    </div>
  </Stack>;
}
