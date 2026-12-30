import { Alert, Button, Checkbox, Group, Stack, Text, Textarea } from "@mantine/core";
import { IconDownload } from "@tabler/icons-react";
import { plural } from "../../lib/format";
import { EditsPreview } from "./GuidelineFields";
import { downloadWorkingCopy } from "./guidelineDocuments";
import { PdfWarnings } from "./CheckUpload";
import styles from "./GuidelineEditor.module.css";
import type { GuidelineEditorState } from "./useGuidelineEditor";

export function GuidelineConfirmation({ editor }: { editor: GuidelineEditorState }) {
  const {
    close, restart, check, incomplete, pdfIssues, editing, withoutLevel, restoring, original, active,
    differences, errors, lost, changedCount, reviewCount, reviewedCount, stale, save, publish,
    pending, blocker, visibleStage, draftConflict, publishConflict, canCopy, cannotPublish,
    currentEdition, startCopy, seed, doc, reason, setReason, draft, confirmedPdfIssues,
    setConfirmedPdfIssues, unverified, setUnverified, copy, setStage, consent, setConsent, verified,
    setVerified, confirmedNotStated, setConfirmedNotStated,
  } = editor;
  return visibleStage === "leave" || visibleStage === "restart" ? (
    <Stack>
      <Alert color="orange" title={visibleStage === "restart" ? "Начать сверку действующей редакции?" : "Закрыть редактор без сохранения?"}>
        {draft ? "Правки после последнего сохранения будут потеряны. Сохранённый черновик останется в списке."
          : "Правки этой сессии будут потеряны. Их можно сохранить в черновике или скачать в JSON."}
      </Alert>
      <Group gap="xs">
        <Button variant="default" disabled={pending} onClick={() => {
          if (blocker.state === "blocked") blocker.reset();
          setStage("workspace");
        }}>Продолжить работу</Button>
        <Button variant="default" leftSection={<IconDownload size={16} />} onClick={() => downloadWorkingCopy(doc)}>Скачать правки JSON</Button>
        <Button color="red" variant="light" disabled={pending} onClick={() => {
          if (blocker.state === "blocked") blocker.proceed();
          else if (visibleStage === "restart" && currentEdition) restart(currentEdition, active?.id);
          else close();
        }}>
          {visibleStage === "restart" ? "Открыть действующую редакцию" : "Выйти без сохранения"}
        </Button>
      </Group>
    </Stack>
  ) : (
    <Stack gap="sm">
      <Text fw={600}>{doc.title} · {doc.version}</Text>
      {visibleStage === "save" ? (
        <Text size="sm" c="dimmed">{copy
          ? "Правки и отметки сверки сохранятся отдельной копией в разделе «Мои черновики»."
          : "Черновик доступен из раздела «Мои черновики». Он сохраняет правки и отметки сверки."}</Text>
      ) : (
        <>
          <Text size="sm">
            {seed.kind === "edit"
              ? [
                changedCount > 0 && `Правки · ${plural(changedCount, "пункт", "пункта", "пунктов")}`,
                differences.fields.length > 0 && "Обновлены сведения о документе",
              ].filter(Boolean).join(" · ")
              : `Будет опубликовано ${plural(doc.items.length, "пункт", "пункта", "пунктов")}.`}
          </Text>
          {editing && <EditsPreview doc={doc} original={original} differences={differences} />}
          {reviewCount > (editing ? 1 : 0) && reviewedCount < reviewCount && (
            <Alert color="orange" title="Остались пункты без отметки о сверке">
              {plural(reviewCount - reviewedCount, "пункт", "пункта", "пунктов")} без отметки.
              Вернитесь к редактору для проверки или подтвердите ниже, что сверили весь материал по подлиннику.
            </Alert>
          )}
          {seed.previous && <Text size="sm" c="dimmed">
            Прежняя редакция останется в истории. Гипотезы со ссылками на неё потребуется пересмотреть.
          </Text>}
          {lost.length > 0 && (
            <Alert color="orange" title={`Из действующей редакции уйдут пункты · ${lost.length}`}>
              <Text size="sm" className={styles.lost}>{lost.map((item) => item.id + " (с. " + item.page + ")").join(", ")}</Text>
            </Alert>
          )}
          {stale && <Alert color="orange">Действующая публикация изменилась. Вернитесь к сверке.</Alert>}
        </>
      )}
      <Textarea
        label={visibleStage === "publish" ? "Причина публикации" : "Заметка о правках"}
        description={visibleStage === "save" ? "Необязательно. Без данных пациентов." : "Кратко опишите правку без данных пациентов. Не менее трёх символов."}
        placeholder={visibleStage === "publish" ? "Например, исправлен разрыв в заголовке по подлиннику" : undefined}
        disabled={pending}
        required={visibleStage === "publish"}
        minRows={2}
        autosize
        maxRows={6}
        maxLength={500}
        value={reason}
        onChange={(event) => {
          setReason(event.currentTarget.value);
          setVerified(false);
        }}
      />
      {visibleStage === "save" ? (
        <Checkbox disabled={pending} checked={consent} onChange={(event) => setConsent(event.currentTarget.checked)}
          label="Подтверждаю, что в документе и заметке нет данных пациентов." />
      ) : (
        <Checkbox disabled={pending} checked={verified} onChange={(event) => setVerified(event.currentTarget.checked)}
          label={seed.kind === "edit"
            ? "Я сверил правки с оригиналом. Клинический смысл сохранён."
            : "Я сверил все пункты с подлинником и подтвердил сохранение клинического смысла."} />
      )}
      {visibleStage === "publish" && pdfIssues.length > 0 && <>
        <PdfWarnings issues={pdfIssues} />
        <Checkbox disabled={pending} checked={confirmedPdfIssues}
          onChange={event => setConfirmedPdfIssues(event.currentTarget.checked)}
          label="Я проверил перечисленные места по оригиналу и внёс необходимые исправления." />
      </>}
      {visibleStage === "publish" && withoutLevel.length > 0 && (
        <Alert color="orange" title="УДД не указан в оригинале">
          <Stack gap="xs">
            <Text size="sm" className={styles.lost}>{withoutLevel.map(item => item.id + " (с. " + item.page + ")").join(", ")}</Text>
            <Checkbox disabled={pending} checked={confirmedNotStated}
              onChange={event => setConfirmedNotStated(event.currentTarget.checked)}
              label="Я сверил перечисленные пункты с подлинником и подтверждаю, что УДД в нём отсутствует." />
          </Stack>
        </Alert>
      )}
      {visibleStage === "publish" && incomplete && check && <Alert color="orange">
        <Checkbox disabled={pending} checked={unverified}
          onChange={event => setUnverified(event.currentTarget.checked)}
          label={"Публикую после ручной проверки. Модель не обработала " + (check.pages - check.done) + " стр. Эту сверку нельзя будет продолжить."} />
      </Alert>}
      {(visibleStage === "save" ? save.error : publish.error) && (
        <Alert color="red">{(visibleStage === "save" ? save.error : publish.error)?.message}</Alert>
      )}
      {canCopy && <Group><Button size="sm" variant="light" onClick={startCopy}>Создать копию с моими правками</Button></Group>}
      {(draftConflict || publishConflict || stale) &&
        <Button variant="default" size="xs" onClick={() => downloadWorkingCopy(doc)}>Скачать свои правки JSON</Button>}
      <Group gap="xs">
        <Button variant="default" disabled={pending} onClick={() => { setStage("workspace"); setVerified(false); }}>К редактору</Button>
        {visibleStage === "save" ? (
          <Button loading={save.isPending} disabled={!consent || errors.any || draftConflict} onClick={() => save.mutate()}>
            Сохранить черновик
          </Button>
        ) : (
          <Button loading={publish.isPending} disabled={!verified || incomplete && !unverified ||
            pdfIssues.length > 0 && !confirmedPdfIssues || withoutLevel.length > 0 && !confirmedNotStated ||
            reason.trim().length < 3 || cannotPublish} onClick={() => publish.mutate()}>
            {restoring ? "Восстановить редакцию" : "Опубликовать редакцию"}
          </Button>
        )}
      </Group>
    </Stack>
  );
}
