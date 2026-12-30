import { Modal } from "@mantine/core";
import { SplitGuidelinePoint } from "./SplitGuidelinePoint";
import styles from "./GuidelineEditor.module.css";
import { GuidelineConfirmation } from "./GuidelineConfirmation";
import { GuidelineWorkspace } from "./GuidelineWorkspace";
import { useGuidelineEditor, type GuidelineEditorProps } from "./useGuidelineEditor";

const editorTitles = {
  import: "Вычитка новой редакции",
  edit: "Исправить пункт",
  restore: "Сверка для восстановления",
};

export function GuidelineEditor(props: GuidelineEditorProps) {
  const editor = useGuidelineEditor(props);
  const {
    mobile, restoring, active, pending, visibleStage, closeEditor, seed, splitRange,
  } = editor;
  return (
    <Modal
      opened
      size={visibleStage === "workspace" ? "min(1250px, 96vw)" : "xl"}
      fullScreen={mobile}
      title={splitRange ? "Выделить в новый пункт" : visibleStage === "publish" ? (restoring ? "Восстановить редакцию" : "Проверить изменения")
        : visibleStage === "save" ? "Сохранить личный черновик" : editorTitles[seed.kind]}
      onClose={closeEditor}
      closeOnClickOutside={false}
      classNames={{ title: styles.dialogTitle, body: styles.wrap }}
      closeButtonProps={{ "aria-label": splitRange ? "Отменить разделение" : "Закрыть редактор", disabled: pending }}
    >
      {splitRange && active ? (
        <SplitGuidelinePoint editor={editor} range={splitRange} />
      ) : visibleStage === "workspace" ? (
        <GuidelineWorkspace editor={editor} />
      ) : (
        <GuidelineConfirmation editor={editor} />
      )}
    </Modal>
  );
}
