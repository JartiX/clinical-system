import { Button, Checkbox, Group, Modal, Stack, Textarea } from "@mantine/core";
import { useState } from "react";
import { useIsMobile } from "../../lib/useIsMobile";
import { csvMaxSize } from "./csv";

const columnNames = ["fact_type", "label", "code", "unit", "alias"];

export function CsvPaste({ close, receive }: { close: () => void; receive: (source: File) => void }) {
  const mobile = useIsMobile();
  const [text, setText] = useState("");
  const [addHeader, setAddHeader] = useState(false);
  const [tooLarge, setTooLarge] = useState(false);

  return (
    <Modal opened fullScreen={mobile} size="lg" title="Вставить данные из таблицы" onClose={close}
      closeButtonProps={{ "aria-label": "Закрыть" }}>
      <form onSubmit={event => {
        event.preventDefault();
        if (!text.trim()) return;
        const content = addHeader ? columnNames.join("\t") + "\n" + text : text;
        const source = new File([content], "Вставленные строки.csv", { type: "text/csv" });
        if (source.size > csvMaxSize) setTooLarge(true);
        else receive(source);
      }}>
        <Stack>
          <Textarea label="Строки таблицы" description="Скопируйте ячейки из таблицы и вставьте сюда. Колонки разделяются табуляцией."
            value={text} onChange={event => { setText(event.currentTarget.value); setTooLarge(false); }}
            error={tooLarge && "Объём строк превышает 2 МиБ."} autoComplete="off" minRows={6} />
          <Checkbox label="Добавить заголовки из шаблона" checked={addHeader}
            description="Порядок столбцов — fact_type, label, code, unit, alias."
            onChange={event => setAddHeader(event.currentTarget.checked)} />
          <Group justify="flex-end">
            <Button variant="default" onClick={close}>Отмена</Button>
            <Button type="submit" disabled={!text.trim()}>Использовать строки</Button>
          </Group>
        </Stack>
      </form>
    </Modal>
  );
}
