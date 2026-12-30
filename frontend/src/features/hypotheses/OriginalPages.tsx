import { ActionIcon, Alert, Button, Group, Loader, Stack, Text } from "@mantine/core";
import { IconChevronLeft, IconChevronRight, IconZoomIn, IconZoomOut } from "@tabler/icons-react";
import { useQuery } from "@tanstack/react-query";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { enc, http } from "../../api/client";
import { checkUrl, type GradeRegion, type Report, type VisualGrade } from "./guidelineChecks";
import styles from "./GuidelineCheckDialog.module.css";

function ImagePage({ urlBase, page, zoom, toggle, loaded, region }: {
  urlBase: string; page: number; zoom: boolean; toggle: () => void; loaded: (n: number) => void;
  region?: GradeRegion;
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
    {region && <span aria-hidden className={styles.gradeRegion} data-region-page={page}
      style={{ top: region.top * 100 + "%", height: (region.bottom - region.top) * 100 + "%" }} />}
  </button>;
}

function centerRegion(box: HTMLDivElement | null, target?: number, signature = false) {
  const mark = box?.querySelector<HTMLElement>(`[data-region-page="${target}"]`);
  if (!box || !mark) return;
  const rect = mark.getBoundingClientRect();
  const viewport = box.getBoundingClientRect();
  if (!rect.height) return;
  // У длинного пункта показываем начало, у подписи — нижний край.
  const gap = Math.max(16, (box.clientHeight - rect.height) / 2);
  box.scrollTop += signature ? rect.bottom - viewport.bottom + gap : rect.top - viewport.top - gap;
  box.scrollLeft = (box.scrollWidth - box.clientWidth) / 2;
}

export type FindingLocations = { point?: GradeRegion; section?: GradeRegion };
type Focus = "point" | "section" | "grade" | "page";

function validRegion(region: GradeRegion | undefined, first: number, last: number): region is GradeRegion {
  return !!region && Number.isInteger(region.page) && region.page >= first && region.page <= last
    && region.top >= 0 && region.bottom <= 1 && region.top < region.bottom && (region.top > 0 || region.bottom < 1);
}

export function OriginalPages({ report, start, end, sectionPage, stored = false, loaded = () => {}, grade, locations, pointId }: {
  report: Pick<Report, "id" | "pages">; start: number; end: number; stored?: boolean; loaded?: (n: number) => void;
  sectionPage?: number; grade?: VisualGrade; locations?: FindingLocations; pointId?: string;
}) {
  const urlBase = stored ? "/api/guidelines/originals/" + enc(report.id) : checkUrl(report.id);
  const [page, setPage] = useState(start);
  const [zoom, setZoom] = useState(false);
  const viewport = useRef<HTMLDivElement>(null);
  const toggle = () => setZoom(value => !value);
  const [highlight, setHighlight] = useState(true);
  const [focus, setFocus] = useState<Focus>();
  const point = validRegion(locations?.point, start, end) ? locations.point : undefined;
  const section = validRegion(locations?.section, 1, report.pages) ? locations.section : undefined;
  const grades = grade?.pages.filter(r => validRegion(r, start, end)) ?? [];
  const signature = grades.at(-1);
  const mode = focus ?? (signature ? "grade" : "point");
  const regions = mode === "grade" ? grades : mode === "section" && section ? [section]
    : mode === "point" && point ? [point] : [];
  const target = regions.at(-1);
  const pair = page === start && end > start;
  const focused = highlight && target && ((pair && target.page >= start && target.page <= end) || page === target.page)
    ? target.page : undefined;
  useLayoutEffect(() => { viewport.current?.scrollTo(0, 0); }, [page]);
  useLayoutEffect(() => {
    if (focused) centerRegion(viewport.current, focused, mode === "grade");
  }, [page, focused, mode, zoom, target?.top, target?.bottom]);
  const onLoaded = (n: number) => {
    loaded(n);
    if (focused && n <= focused) centerRegion(viewport.current, focused, mode === "grade");
  };
  const go = (n: number, destination: Focus = "page") => {
    setPage(n);
    setFocus(destination);
    setHighlight(true);
    // Повторное нажатие возвращает к месту после ручной прокрутки на той же странице.
    if (n === page && mode === destination) {
      if (target) requestAnimationFrame(() => centerRegion(viewport.current, target.page, destination === "grade"));
      else viewport.current?.scrollTo(0, 0);
    }
  };
  const headingPage = section?.page ?? sectionPage;
  const showPoint = !!point || page !== start || mode === "section" || !!sectionPage;
  return <Stack gap="xs" miw={0}>
    <Group justify="space-between" gap={4}>
      <Group gap={5} wrap="nowrap">
        <ActionIcon aria-label="Предыдущая страница PDF" variant="default" disabled={page === 1}
          onClick={() => go(page - 1)}><IconChevronLeft size={17} /></ActionIcon>
        <Text size="sm" fw={600}>PDF · {page}{pair ? "–" + end : ""} из {report.pages}</Text>
        <ActionIcon aria-label="Следующая страница PDF" variant="default" disabled={page === report.pages}
          onClick={() => go(page + 1)}><IconChevronRight size={17} /></ActionIcon>
      </Group>
      <ActionIcon aria-label={zoom ? "Уменьшить" : "Увеличить"} variant="default" onClick={toggle}>
        {zoom ? <IconZoomOut size={18} /> : <IconZoomIn size={18} />}
      </ActionIcon>
    </Group>
    {(headingPage || showPoint || signature) && <Group gap={5}>
      {headingPage && <Button variant="light" size="compact-xs" onClick={() => go(headingPage, "section")}>
        {section ? "Заголовок раздела на с. " : "Раздел со с. "}{headingPage}
      </Button>}
      {showPoint && <Button variant="light" size="compact-xs" onClick={() => go(start, "point")}>
        {point || pointId || sectionPage ? "К пункту" + (pointId ? " " + pointId : "") + " · с. " : "К с. "}{point?.page ?? start}
      </Button>}
      {signature && <Button size="compact-xs" variant="light" onClick={() => go(start, "grade")}>
        К подписи · с. {signature.page}
      </Button>}
      {target && <Button size="compact-xs" variant="subtle" aria-pressed={highlight}
        onClick={() => setHighlight(value => !value)}>
        {highlight ? "Скрыть выделение" : "Показать выделение"}
      </Button>}
    </Group>}
    {grade && mode !== "section" && <Text size="xs" c="dimmed">
      {signature
        ? mode === "grade" ? "Рамка служит ориентиром. Проверьте конец пункта и подпись под ним."
          : "Для проверки уровней перейдите к подписи."
        : "Точное место подписи не определено. Найдите её под текстом пункта."}
    </Text>}
    {pair && <Text size="xs" c="dimmed">
      {end === start + 1 ? "Страница " + end + " ниже." : "Ниже — страницы " + (start + 1) + "–" + end + "."}
      {" "}Прокрутите оригинал или перейдите стрелкой.
    </Text>}
    <div className={styles.viewport} ref={viewport} tabIndex={0} aria-label="Оригинал PDF">
      {(pair ? Array.from({ length: end - start + 1 }, (_, i) => start + i) : [page]).map(n =>
        <ImagePage key={urlBase + "/" + n} urlBase={urlBase} page={n} zoom={zoom} toggle={toggle}
          region={highlight ? regions.find(r => r.page === n) : undefined} loaded={onLoaded} />)}
    </div>
  </Stack>;
}
