import type { Fragment } from "../../api/types";

export type Quote = { start: number; end: number; quote: string };
export type Focus = { fragment: Fragment; text: string; selected: Quote | null };

// В поле ввода CRLF занимает одну позицию, а в исходном документе — две.
// Совмещаем границы с исходником, исключая разрезанные суррогатные пары.
export function selectedQuote(text: string, offset: number, from: number, to: number, textarea = false): Quote | null {
  let position = 0;
  let index = 0;
  let start = -1;
  for (const char of text) {
    if (position === from && start < 0) start = index;
    if (position >= to) break;
    position += char.length;
    if (textarea && char === "\r" && text[index + 1] === "\n") position--;
    index += char.length;
  }
  if (start < 0 || position !== to || from >= to) return null;
  const quote = text.slice(start, index);
  if (!quote.trim()) return null;
  return {
    start: offset + Array.from(text.slice(0, start)).length,
    end: offset + Array.from(text.slice(0, index)).length,
    quote,
  };
}

export function readSelection(source: Element, fragment: Fragment, text: string): Focus {
  const selection = window.getSelection();
  const focus: Focus = { fragment, text, selected: null };
  if (!selection || selection.isCollapsed) {
    focus.selected = selectedQuote(text, fragment.start, 0, text.length);
  } else if (selection.rangeCount === 1 && source.textContent === text) {
    const range = selection.getRangeAt(0);
    // Учитываем текст внутри mark, но не подписи фактов и кнопки за пределами цитаты.
    if (source.contains(range.startContainer) && source.contains(range.endContainer)) {
      const prefix = range.cloneRange();
      prefix.selectNodeContents(source);
      prefix.setEnd(range.startContainer, range.startOffset);
      const from = prefix.toString().length;
      const quote = range.toString();
      const selected = selectedQuote(text, fragment.start, from, from + quote.length);
      if (selected?.quote === quote) focus.selected = selected;
    }
  }
  selection?.removeAllRanges();
  return focus;
}
