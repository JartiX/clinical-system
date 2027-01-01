import { ItemReading, OriginalPdf } from "./GuidelineFields";
import { OriginalPages } from "./OriginalPages";
import type { GuidelineItem } from "./guidelineDocuments";
import type { PointSource } from "./guidelinePdfContext";
import type { GuidelineEditorState } from "./useGuidelineEditor";

export function GuidelineOriginal({ editor, page, source, item, showText = false }: {
  editor: GuidelineEditorState;
  page: number;
  source: PointSource;
  item: GuidelineItem;
  showText?: boolean;
}) {
  const { check, originalId, doc, file, setFile, pdf } = editor;
  if (!check && !originalId) {
    return <OriginalPdf file={file} setFile={setFile} checked={pdf} doc={doc}
      item={item.page === page ? item : { ...item, page }} source={source} />;
  }
  const report = check ?? { id: originalId!, pages: doc.pages };
  const start = Math.max(1, Math.min(page, report.pages));
  const end = Math.min(report.pages, source.endPage && start <= source.endPage ? source.endPage : start + 1);
  return <>
    <OriginalPages key={editor.active.id + "-" + start} stored={!check} report={report} start={start} end={end} />
    {showText && <ItemReading item={item} label="Текст для сверки" source={source} />}
  </>;
}
