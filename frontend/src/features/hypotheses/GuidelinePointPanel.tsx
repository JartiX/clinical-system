import { Alert, Button, Group, Paper, Stack, Tabs, Text, Title } from "@mantine/core";
import { IconArrowLeft, IconChevronLeft, IconChevronRight } from "@tabler/icons-react";
import { DocumentDifferences, DocumentFields, Difference, ItemDifferences, ItemFields, ItemReading, RemovedItems } from "./GuidelineFields";
import { changedItemFields, type GuidelineItem } from "./guidelineDocuments";
import { AddGuidelinePoint } from "./GuidelineInsertionFields";
import { insertAfter, splitParent } from "./guidelineInsertion";
import { GuidelineOriginal } from "./GuidelineOriginal";
import { pointSource, sourcePages } from "./guidelinePdfContext";
import styles from "./GuidelineEditor.module.css";
import type { GuidelineEditorState, Tab } from "./useGuidelineEditor";

export function GuidelinePointPanel({ editor }: { editor: GuidelineEditorState }) {
  const {
    editing, activeHeader, restoring, original, active, index, differences,
    errors, reviewCount, canEdit, pending, showPoint, changeDocument, markReviewed, requestRemoval,
    seed, doc, reviewed, setReviewed, sourcePage, tab, setTab, setPanel, action, setAction,
    setSplitRange, setOutdatedRange, lastSplit, newId, repeatSplit,
  } = editor;
  function newHeading(item: GuidelineItem, section: string): GuidelineItem {
    const before = differences.originalById.get(item.id);
    const { source_section, ...fields } = item;
    if (!before) return { ...fields, section };
    if (before.source_section != null) return { ...fields, section, source_section: before.source_section };
    return section === before.section ? { ...fields, section } : { ...fields, section, source_section: before.section };
  }

  function changeItem(fields: Partial<GuidelineItem>) {
    if (!active) return;
    changeDocument({
      items: doc.items.map((item) => item.id === active.id
        ? { ...(fields.section !== undefined ? newHeading(item, fields.section) : item), ...fields }
        : item),
    }, [active.id]);
  }

  function addPoint(after: string | null) {
    if (!newId) return;
    const neighbour = after === null ? doc.items[0] : doc.items.find(item => item.id === after);
    const item: GuidelineItem = {
      id: newId,
      section_no: neighbour?.section_no ?? "",
      section: neighbour?.section ?? "",
      page: neighbour?.page ?? 1,
      text: "",
      comment: "",
      uur: "",
      udd: 0,
      continues: null,
    };
    const items = insertAfter(doc.items, item, after);
    if (!items) return;
    changeDocument({ items });
    showPoint(newId);
    setTab("fields");
  }

  function removePoint() {
    const affected = doc.items.filter((item) => item.continues === active.id).map((item) => item.id);
    changeDocument({
      items: doc.items.filter((item) => item.id !== active.id).map((item) =>
        item.continues === active.id ? { ...item, continues: null } : item),
    }, [active.id, ...affected]);
    showPoint((doc.items[index + 1] ?? doc.items[index - 1]).id);
  }

  const originalItem = active && differences.originalById.get(active.id);
  const source = active ? pointSource(editor.sourceInfo, active) : {};
  const page = sourcePage ?? active?.page ?? 1;
  const earlierHeading = originalItem?.section;
  const sectionFixed = Boolean(canEdit && active && originalItem && originalItem.section_no === active.section_no
    && active.section.trim() && earlierHeading !== active.section);
  const sameOriginalHeading = (item: GuidelineItem) => {
    const before = differences.originalById.get(item.id);
    return before && before.section_no === active.section_no && item.section_no === active.section_no && before.section === earlierHeading;
  };
  const headingTargets = sectionFixed ? doc.items.filter((item) =>
    item.id !== active.id && item.section === earlierHeading && sameOriginalHeading(item)) : [];
  const headingGroup = sectionFixed && seed.kind === "edit" ? doc.items.filter((item) => {
    const before = sameOriginalHeading(item) && differences.originalById.get(item.id);
    return before && item.section === active.section && changedItemFields(item, before).join() === "section";
  }) : [];
  const unreviewedHeadingGroup = headingGroup.filter((item) => !reviewed.has(item.id));
  const linkedItems = active ? doc.items.filter((item) => item.continues === active.id) : [];
  const parent = active && canEdit && (
    lastSplit?.created === active
      ? doc.items.find(row => row.id === lastSplit.source.id)
      : splitParent(doc, original, active)
  );
  const showReviewAction = active && (!editing || reviewCount > 1 && (
    differences.added.has(active.id) || differences.updated.has(active.id)
  ));
  const reviewingAllowed = !active || !errors.items.has(active.id);

  return (
    <section className={styles.itemPanel}>
      <Stack gap="sm">
        <Button className={styles.mobileBack} variant="subtle" size="xs" leftSection={<IconArrowLeft size={16} />}
          onClick={() => { setPanel("points"); setAction(null); }}>К списку пунктов</Button>
        {action === "add" ? (
          <AddGuidelinePoint id={newId} items={doc.items} active={active} add={addPoint} cancel={() => setAction(null)} />
        ) : active && (
          <>
            <Group justify="space-between" align="start" gap="xs">
              <div>
                <Title tabIndex={-1} ref={activeHeader} order={3} size="h4">Пункт {active.id}</Title>
                <Text c="dimmed" size="xs">{index + 1} из {doc.items.length} · с. {sourcePages(active.page, source.endPage)}</Text>
              </div>
              <Group gap={4}>
                <Button variant="subtle" size="xs" aria-label="Предыдущий пункт" px={8} disabled={index === 0}
                  onClick={() => showPoint(doc.items[index - 1].id)}><IconChevronLeft size={19} /></Button>
                <Button variant="subtle" size="xs" aria-label="Следующий пункт" px={8} disabled={index === doc.items.length - 1}
                  onClick={() => showPoint(doc.items[index + 1].id)}><IconChevronRight size={19} /></Button>
              </Group>
            </Group>
            {parent && (
              <Group gap="xs">
                <Button size="xs" variant="light" leftSection={<IconArrowLeft size={14} />}
                  onClick={() => { showPoint(parent.id); setTab("fields"); }}>
                  К исходному пункту {parent.id}
                </Button>
                {parent.comment.trim() && <Button size="xs" variant="default" disabled={pending || !newId}
                  onClick={() => repeatSplit(parent)}>Отделить ещё из {parent.id}</Button>}
                {editor.canUndoSplit && <Button size="xs" variant="subtle" disabled={pending}
                  onClick={editor.undoSplit}>Отменить разделение</Button>}
              </Group>
            )}
            {action === "remove" && (
              <Alert color="orange" title={`Убрать пункт ${active.id} из редакции?`}>
                {parent && <Text size="sm">При удалении текст не вернётся в комментарий {parent.id}.
                  {editor.canUndoSplit && " Чтобы вернуть текст, выберите «Отменить разделение»."}</Text>}
                <Text size="sm">
                  {linkedItems.length > 0 ? "Связь с этим пунктом будет снята у продолжений: " + linkedItems.map((item) => item.id).join(", ") + "."
                    : "Пункт будет исключён из новой публикации."}
                </Text>
                <Group gap="xs" mt="xs">
                  <Button size="xs" color="red" onClick={removePoint}>Убрать пункт</Button>
                  <Button size="xs" variant="default" onClick={() => setAction(null)}>Отмена</Button>
                </Group>
              </Alert>
            )}
            <Tabs value={tab} onChange={(value) => { setTab((value ?? "fields") as Tab); setAction(null); }} keepMounted={false}>
              <Tabs.List className={styles.tabs}>
                <Tabs.Tab value="fields">{restoring ? "Текст" : "Правка"}</Tabs.Tab>
                <Tabs.Tab value="compare">{restoring ? "Сравнение" : "До и после"}</Tabs.Tab>
                <Tabs.Tab value="source">Оригинал</Tabs.Tab>
                {!editing && <Tabs.Tab value="document">Документ</Tabs.Tab>}
              </Tabs.List>
              <Tabs.Panel value="fields" pt="sm">
                {restoring ? <ItemReading item={active} source={source} /> : (
                  <ItemFields key={active.id} item={active} document={doc} change={changeItem} source={source}
                    splitComment={range => { setAction(null); setOutdatedRange(false); setSplitRange(range); }}
                    errors={errors.items.get(active.id)} disabled={pending}>
                    {headingTargets.length > 0 && (
                      <Paper withBorder p="sm">
                        <Stack gap="xs">
                          <Text size="sm" fw={650}>Общий заголовок раздела {active.section_no}</Text>
                          {action === "heading" ? (
                            <>
                              <Difference label={`Замена ещё в ${headingTargets.length} пунктах этого раздела`}
                                before={earlierHeading} after={active.section} />
                              <details className={styles.reference}>
                                <summary>Затронутые пункты</summary>
                                <Text size="sm" className={styles.lost} mt={4}>
                                  {headingTargets.map((item) => item.id + " (с. " + item.page + ")").join(", ")}
                                </Text>
                              </details>
                              <Group gap="xs">
                                <Button size="xs" onClick={() => {
                                  const ids = new Set(headingTargets.map((item) => item.id));
                                  changeDocument({
                                    items: doc.items.map((item) => ids.has(item.id) ? newHeading(item, active.section) : item),
                                  }, Array.from(ids));
                                  setAction(null);
                                  setTab("compare");
                                }}>Применить к {headingTargets.length} пунктам</Button>
                                <Button size="xs" variant="default" onClick={() => setAction(null)}>Отмена</Button>
                              </Group>
                            </>
                          ) : (
                            <Button size="xs" variant="light" className={styles.start} onClick={() => setAction("heading")}>
                              Проверить замену ещё в {headingTargets.length} пунктах
                            </Button>
                          )}
                        </Stack>
                      </Paper>
                    )}
                  </ItemFields>
                )}
              </Tabs.Panel>
              <Tabs.Panel value="compare" pt="sm">
                <Stack gap="sm">
                  <ItemDifferences item={active} original={originalItem} restore={restoring} />
                  {unreviewedHeadingGroup.length > 1 && (
                    <Paper withBorder p="sm">
                      <Stack gap="xs">
                        <Text size="sm">
                          Пункты с одинаковой правкой заголовка в разделе {active.section_no} · {unreviewedHeadingGroup.length}
                        </Text>
                        <Button size="xs" variant="light" className={styles.start}
                          onClick={() => markReviewed(unreviewedHeadingGroup.map((item) => item.id))}>
                          Подтвердить сверку заголовка в этих пунктах
                        </Button>
                      </Stack>
                    </Paper>
                  )}
                </Stack>
              </Tabs.Panel>
              <Tabs.Panel value="source" pt="sm">
                <Stack gap="sm">
                  {editing && <DocumentFields doc={doc} change={changeDocument} errors={errors.document} disabled={pending} importing={false} />}
                  {sourcePage && sourcePage !== active.page && <Text size="sm">
                    {sourcePage > active.page && source.endPage && sourcePage <= source.endPage
                      ? `На странице ${sourcePage} продолжается пункт ${active.id}.`
                      : `Открыта страница ${sourcePage}. Выбран ближайший пункт ${active.id}.`}
                  </Text>}
                  <GuidelineOriginal editor={editor} page={page} item={active} source={source} showText />
                </Stack>
              </Tabs.Panel>
              <Tabs.Panel value="document" pt="sm">
                <Stack gap="sm">
                  {canEdit ? <DocumentFields doc={doc} change={changeDocument} errors={errors.document} disabled={pending} importing />
                    : differences.fields.length > 0
                      ? <DocumentDifferences doc={doc} original={original} restore />
                      : <Text size="sm" c="dimmed">Сведения о документе совпадают с действующей редакцией.</Text>}
                  {canEdit && differences.fields.length > 0 && (
                    <details className={styles.reference}>
                      <summary>Сравнить сведения о документе</summary>
                      <Stack gap="sm" mt="xs"><DocumentDifferences doc={doc} original={original} restore={false} /></Stack>
                    </details>
                  )}
                  {differences.removed.length > 0 && <RemovedItems items={differences.removed} />}
                </Stack>
              </Tabs.Panel>
            </Tabs>
            {tab !== "document" && (
              <>
                {(active.continues || linkedItems.length > 0) && (
                  <Group gap="xs">
                    {active.continues && (
                      <Button size="xs" variant="subtle" onClick={() => showPoint(active.continues!)}>
                        К началу · {active.continues}
                      </Button>
                    )}
                    {linkedItems.map((item) => (
                      <Button size="xs" key={item.id} variant="subtle" onClick={() => showPoint(item.id)}>
                        Продолжение · {item.id}
                      </Button>
                    ))}
                  </Group>
                )}
                {action !== "remove" && (
                  <Group justify="space-between" gap="xs">
                    {showReviewAction && (reviewed.has(active.id) ? (
                      <Button size="xs" color="teal" variant="light" onClick={() => {
                        setReviewed((current) => { const next = new Set(current); next.delete(active.id); return next; });
                      }}>Сверен · снять отметку</Button>
                    ) : <Button size="xs" variant="light" disabled={!reviewingAllowed} onClick={() => markReviewed([active.id])}>Отметить как сверенный</Button>)}
                    {seed.kind === "import" && doc.items.length > 1 && (
                      <Button size="xs" variant="subtle" color="red" onClick={requestRemoval}>Убрать пункт</Button>
                    )}
                  </Group>
                )}
              </>
            )}
          </>
        )}
      </Stack>
    </section>
  );
}
