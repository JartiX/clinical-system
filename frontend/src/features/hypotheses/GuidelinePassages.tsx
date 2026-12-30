import { Anchor, Badge, Button, Group, Menu, Paper, Stack, Text } from "@mantine/core";
import { IconArrowUp, IconDots, IconHistory, IconPencil } from "@tabler/icons-react";
import { useEffect, useRef } from "react";
import { Link } from "react-router-dom";
import { enc } from "../../api/client";
import { plural } from "../../lib/format";
import { useIsCompact } from "../../lib/useIsMobile";
import { splitSectionContext, useSectionBoundary, type Guideline } from "./board";
import { evidenceLabel } from "./guidelineDocuments";
import { ExportEdition } from "./GuidelineHistory";
import styles from "./Workspace.module.css";

export const reference = (item: Guideline) => item.version + " · " + item.item_id + " · с. " + item.page;

export function Passage({ item }: { item: Guideline }) {
  const { comment, context, boundary } = splitSectionContext(item.comment, useSectionBoundary(item));
  return (
    <Stack gap="xs" className={styles.page}>
      <Group gap="xs">
        {!item.is_current && (
          <Badge color="orange" variant="light">
            Архив
          </Badge>
        )}
        <Text size="sm" c="dimmed">
          {reference(item)}
        </Text>
        <Badge variant="light" tt="none">
          УУР {item.uur}
        </Badge>
        <Badge variant="light" tt="none" color={item.udd === "not_stated" ? "orange" : "teal"}>
          {evidenceLabel(item.udd)}
        </Badge>
      </Group>
      <Text fw={640} size="lg">{item.title}</Text>
      <Text size="sm" fw={550}>
        {item.section_no} · {item.section}
      </Text>
      {item.source_section && (
        <details className={styles.source}>
          <summary>Заголовок после распознавания</summary>
          <Text size="sm" mt={4}>{item.source_section}</Text>
        </details>
      )}
      {item.continues && <Text size="sm">Продолжение пункта {item.continues}</Text>}
      <Text className={styles.document + " " + styles.body} size="md" lh={1.75}>
        {item.text}
      </Text>
      {comment.trim() && (
        <>
          <Text size="sm" fw={600}>
            Комментарий к рекомендации
          </Text>
          <Text size="sm" className={styles.body}>
            {comment}
          </Text>
        </>
      )}
      <Text size="xs" c="dimmed">
        Источник · {item.source_file} · с. {item.page}
      </Text>
      {boundary && context && (
        <Paper withBorder p="sm" radius="md" className={styles.page}>
          <Stack gap="xs">
            <Group gap="xs">
              <Badge variant="light" color="gray" tt="none">
                {boundary.kind === "context" ? "Контекст раздела" : "Следующий раздел · " + boundary.section_no}
              </Badge>
              {boundary.page && <Text size="xs" c="dimmed">
                {boundary.kind === "context" ? "В оригинале" : "Начало по оглавлению"} · с. {boundary.page}
              </Text>}
            </Group>
            <Text size="sm" c="dimmed">Контекст из оригинала за пределами комментария к рекомендации</Text>
            <Text size="sm" className={styles.body}>{context}</Text>
          </Stack>
        </Paper>
      )}
    </Stack>
  );
}

export function Attached({ items, ids, remove }: { items: Guideline[]; ids: string[]; remove?: (id: string) => void }) {
  return (
    <Stack gap="xs">
      {ids.map((id) => {
        const row = items.find((g) => g.id === id);
        return (
          <Paper p="sm" withBorder key={id} className={styles.page}>
            {row ? (
              <details className={styles.detail}>
                <summary>
                  {!row.is_current && "Архив · "}
                  {reference(row)} · {row.title}
                </summary>
                <Passage item={row} />
              </details>
            ) : (
              <Text c="orange">Редакция недоступна · {id.split(":")[1]}</Text>
            )}
            {remove && (
              <Button variant="subtle" color="red" size="xs" mt={4} onClick={() => remove(id)}>
                Снять ссылку
              </Button>
            )}
          </Paper>
        );
      })}
    </Stack>
  );
}

export type PassageActions = {
  onEdit?: (item: Guideline) => void;
  onProof?: (editionId: string, point?: string) => void;
  onHistory?: (item: Guideline) => void;
};

export function GuidelineReader({ active, items, pending, exactEdition, follow, back, onHistory, onProof, onEdit }: PassageActions & {
  active: Guideline;
  items: Guideline[];
  pending: number;
  exactEdition: string | null;
  follow: () => void;
  back: () => void;
}) {
  const compact = useIsCompact();
  const passage = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (passage.current) passage.current.scrollTop = 0;
  }, [active.id, active.edition_id]);
  const continuationRoot = active.continues && items.find((g) =>
    g.item_id === active.continues && g.edition_id === active.edition_id);
  const pointLink = (id: string) => "/guidelines?point=" + enc(id) + (exactEdition ? "&edition=" + enc(exactEdition) : "");
  const actions = <>
    {onHistory && (compact ? (
      <Menu.Item leftSection={<IconHistory size={15} />} onClick={() => onHistory(active)}>История публикаций</Menu.Item>
    ) : (
      <Button variant="default" size="xs" leftSection={<IconHistory size={15} />} onClick={() => onHistory(active)}>
        История публикаций
      </Button>
    ))}
    {active.edition_id && <ExportEdition menu={compact} editionId={active.edition_id} code={active.guideline_id} format="csv" />}
    {onEdit && active.edition_id && <ExportEdition menu={compact} editionId={active.edition_id} code={active.guideline_id} format="json" />}
  </>;
  return (
    <Paper withBorder p="md" className={styles.page + " " + styles.passage} ref={passage} tabIndex={0}
      aria-label="Текст выбранного пункта">
      <Group gap={6} mb="sm">
        <Button className={styles.back} variant="subtle" size="xs" px={6} leftSection={<IconArrowUp size={14} />} onClick={back}>К списку</Button>
        {onEdit && active.is_current && (
          <Button variant="light" size="xs" leftSection={<IconPencil size={15} />} onClick={() => onEdit(active)}>
            Исправить
          </Button>
        )}
        {compact ? (
          <Menu position="bottom-end">
            <Menu.Target>
              <Button size="xs" variant="default" px={8} leftSection={<IconDots size={16} />}>Ещё</Button>
            </Menu.Target>
            <Menu.Dropdown>{actions}</Menu.Dropdown>
          </Menu>
        ) : actions}
      </Group>
      {pending > 0 && (
        <Button variant="light" color="orange" size="xs" mb="sm"
          onClick={() => onProof?.(active.edition_id, active.item_id)}>
          На рассмотрении · {plural(pending, "замечание", "замечания", "замечаний")}
        </Button>
      )}
      <Passage key={active.id} item={active} />
      {continuationRoot && (
        <Anchor
          component={Link}
          size="sm"
          onClick={follow}
          to={pointLink(continuationRoot.id)}
        >
          К началу пункта {active.continues}
        </Anchor>
      )}
      <Group mt="sm">
        {items
          .filter((g) => g.continues === active.item_id && g.edition_id === active.edition_id)
          .map((g) => (
            <Anchor component={Link} size="sm" key={g.id} to={pointLink(g.id)} onClick={follow}>
              Продолжение · {g.item_id}
            </Anchor>
          ))}
      </Group>
    </Paper>
  );
}
