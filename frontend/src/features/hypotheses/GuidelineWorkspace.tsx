import { Alert, Badge, Button, Group, Menu, Paper, Progress, Stack, Text, Title } from "@mantine/core";
import { IconDeviceFloppy, IconDots, IconDownload, IconMinus, IconPlus } from "@tabler/icons-react";
import { plural } from "../../lib/format";
import { DocumentDifferences } from "./GuidelineFields";
import { GuidelinePointList } from "./GuidelinePointList";
import { downloadWorkingCopy, publicationDate } from "./guidelineDocuments";
import { checkStatus } from "./guidelineChecks";
import { PdfWarnings } from "./CheckUpload";
import styles from "./GuidelineEditor.module.css";
import { GuidelinePointPanel } from "./GuidelinePointPanel";
import type { GuidelineEditorState } from "./useGuidelineEditor";

export function GuidelineWorkspace({ editor }: { editor: GuidelineEditorState }) {
  const {
    initialPage, initialPoint, openProof, openCheck, checks, originalId, check, incomplete, pdfIssues,
    editing, withoutLevel, restoring, original, active, differences, errors, errorIds, history,
    previous, changedCount, reviewCount, reviewedCount, stale, canEdit, dirty, changedSource,
    pending, showPoint, showIssue, changeDocument, detached, draftConflict, publishConflict,
    canCopy, blockedByCheck, cannotPublish, currentEdition, startCopy, showFirstError, beginAdd,
    requestRemoval, openCurrent, seed, doc, reviewed, draft, setUnverified, setTab, panel, setStage,
    outdatedRange, setOutdatedRange, setConsent, setVerified, setConfirmedNotStated,
  } = editor;
  return (
    <Stack gap="md">
      {editing ? (
        <div className={styles.editHeader}>
          <div className={styles.summaryTitle}>
            <Text fw={650}>{doc.title}</Text>
            <Text c="dimmed" size="sm">{doc.version} · Сверьте текст с оригиналом</Text>
          </div>
          {draft && <Text size="xs" c="dimmed">{dirty ? "Есть несохранённые правки" : "Черновик сохранён"}</Text>}
          <Menu position="bottom-end" withinPortal>
            <Menu.Target>
              <Button size="xs" variant="default" leftSection={<IconDots size={16} />}>Ещё</Button>
            </Menu.Target>
            <Menu.Dropdown>
              <Menu.Item leftSection={<IconPlus size={16} />} onClick={beginAdd}>Добавить пункт</Menu.Item>
              <Menu.Item leftSection={<IconDownload size={16} />} onClick={() => downloadWorkingCopy(doc)}>Скачать рабочий JSON</Menu.Item>
              {doc.items.length > 1 && <Menu.Item color="red" leftSection={<IconMinus size={16} />}
                onClick={requestRemoval}>
                Убрать пункт {active.id}
              </Menu.Item>}
            </Menu.Dropdown>
          </Menu>
        </div>
      ) : <Paper withBorder p="md" className={styles.summary}>
        <Stack gap="xs">
          <Group justify="space-between" align="start" gap="xs">
            <div className={styles.summaryTitle}>
              <Text c="dimmed" size="xs">{doc.id} · {doc.version}</Text>
              <Title order={2} size="h3" mt={4}>{doc.title || "Название рекомендации"}</Title>
            </div>
            {draft && <Badge variant="light" color={dirty ? "orange" : "teal"}>{dirty ? "Есть несохранённые правки" : "Черновик сохранён"}</Badge>}
          </Group>
          <Text size="sm">
            {restoring
              ? "Проверьте прежнюю редакцию и сравните её с действующей. Восстановление будет записано в историю публикаций."
              : "Сверьте все пункты с подлинником. Исправляйте только то, что расходится с оригиналом."}
          </Text>
          <Group gap="sm">
            <Text size="xs" c="dimmed">
              {reviewCount ? `Сверено ${reviewedCount} из ${reviewCount}` : "Пункты без правок"}
            </Text>
            {reviewCount > 0 && <Progress value={100 * reviewedCount / reviewCount} aria-label="Прогресс сверки пунктов" size="xs" w={88} />}
            {draft && <Text size="xs" c="dimmed">Сохранено {publicationDate(draft.updated_at)}</Text>}
          </Group>
        </Stack>
      </Paper>}
      {changedSource && (
        <Alert color="orange" title="В черновике изменены сведения об оригинале">
          <Text size="sm">Чтобы сохранить правки пунктов, верните исходные сведения. Если это другой документ, скачайте рабочую копию и загрузите её как новую редакцию.</Text>
          <Stack my="xs"><DocumentDifferences doc={doc} original={original} restore={false} /></Stack>
          <Button size="xs" variant="default" onClick={() => changeDocument({
            source_file: original.source_file, pages: original.pages, version: editing ? original.version : doc.version,
          })}>Вернуть сведения об оригинале</Button>
        </Alert>
      )}
      {(stale || draftConflict || publishConflict) && (
        <Alert color="orange" title={stale ? "Действующая публикация изменилась" : detached ? "Черновик недоступен" : "Черновик изменился"}>
          <Stack gap="xs">
            <Text size="sm">
              {stale
                ? "Сохраните копию своих правок и начните сверку с действующей редакции. Сохранённые публикации доступны в истории."
                : "В другой вкладке черновик изменили или удалили. Чтобы не потерять свои правки, сохраните их отдельной копией."}
            </Text>
            <Group gap="xs">
              {canCopy && <Button size="xs" variant="light" onClick={startCopy}>Создать копию с моими правками</Button>}
              <Button size="xs" variant="default" onClick={() => downloadWorkingCopy(doc)}>Скачать свои правки JSON</Button>
              {stale && currentEdition && (
                <Button size="xs" variant="default" onClick={openCurrent}>Начать с действующей редакции</Button>
              )}
            </Group>
          </Stack>
        </Alert>
      )}
      {(history.isError || previous.isError) && (
        <Alert color="red" title={history.error?.message ?? previous.error?.message}>
          <Button size="xs" variant="default" onClick={() => {
            if (history.isError) void history.refetch();
            if (previous.isError) void previous.refetch();
          }}>Повторить проверку публикации</Button>
        </Alert>
      )}
      {outdatedRange && (active?.id === initialPoint || !doc.items.some(item => item.id === initialPoint)) &&
        <Alert color="orange" withCloseButton onClose={() => setOutdatedRange(false)}>
        {initialPoint && "Пункт " + initialPoint + ". "}Комментарий изменился с момента сверки. Выберите границы вручную в актуальном тексте.
      </Alert>}
      {draft && !stale && !draftConflict && <Group gap="xs">
        <Text size="xs" c={blockedByCheck || incomplete ? "orange" : "dimmed"}>{checkStatus(check)}</Text>
        <Button size="compact-xs" variant="subtle" disabled={dirty || pending || !checks.data}
          onClick={() => check ? openCheck(check.id, seed.draft ? initialPoint : undefined) : openProof(draft.id, draft.version)}>
          {check ? initialPoint || initialPage ? "Вернуться к отчёту" : "Открыть отчёт" : "Сверить с PDF"}
        </Button>
        {dirty && <Text size="xs" c="dimmed">Перед переходом сохраните правки.</Text>}
        {blockedByCheck && <Text size="xs">Перед публикацией завершите сверку и разберите замечания.</Text>}
      </Group>}
      <PdfWarnings issues={pdfIssues} openPage={check || originalId ? showIssue : undefined} />
      {withoutLevel.length > 0 && <Alert color="orange" title="Проверьте отсутствие УДД в оригинале">
        <Group gap={6}>
          {withoutLevel.map(item => <Button key={item.id} variant="light" size="compact-xs"
            color="orange" onClick={() => { showPoint(item.id); setTab("fields"); }}>
            {item.id} · с. {item.page}
          </Button>)}
        </Group>
      </Alert>}
      <div className={styles.editorLayout} data-panel={panel}>
        <aside className={styles.sidebar}>
          <GuidelinePointList items={doc.items} activeId={active?.id ?? ""} open={showPoint}
            updated={differences.updated} added={differences.added} reviewed={reviewed} errorIds={errorIds} disabled={pending}
            reviewChangesOnly={seed.kind === "edit"}
            findings={check?.points} add={seed.kind === "import" ? beginAdd : undefined} />
        </aside>
        <GuidelinePointPanel editor={editor} />
      </div>
      {errors.any && (
        <Alert color="orange" title="Проверьте заполнение полей перед сохранением или публикацией">
          <Button size="xs" variant="default" onClick={showFirstError}>Перейти к первому полю с ошибкой</Button>
        </Alert>
      )}
      <Group className={styles.footer} data-editing={editing || undefined} justify="space-between" gap="xs">
        {editing ? (
          <Text size="sm" c="dimmed" aria-live="polite">
            {changedCount ? "Правки · " + plural(changedCount, "пункт", "пункта", "пунктов")
              : differences.fields.length ? "Изменены сведения о документе" : "Пока нет изменений"}
          </Text>
        ) : <Button size="sm" variant="subtle" leftSection={<IconDownload size={16} />} onClick={() => downloadWorkingCopy(doc)}>
          Скачать рабочий JSON
        </Button>}
        <Group gap="xs" className={styles.footerActions}>
          {canEdit && (
            <Button size="sm" variant="default" leftSection={<IconDeviceFloppy size={16} />} disabled={errors.any || draftConflict || changedSource || !dirty}
              onClick={() => { setConsent(false); setStage("save"); }}>Сохранить черновик</Button>
          )}
          <Button size="sm" disabled={cannotPublish} onClick={() => { setVerified(false); setUnverified(false); setConfirmedNotStated(false); setStage("publish"); }}>
            {restoring ? "К восстановлению" : editing ? "Проверить изменения" : "К публикации"}
          </Button>
        </Group>
      </Group>
    </Stack>
  );
}
