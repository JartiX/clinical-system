import { useElementSize, usePagination } from "@mantine/hooks";
import { IconArrowRight, IconChevronLeft, IconChevronRight, IconDots, IconX } from "@tabler/icons-react";
import { type RefObject, useEffect, useRef, useState } from "react";
import styles from "./PageNavigation.module.css";

type Props = {
  value: number;
  total: number;
  onChange: (page: number) => void;
  className?: string;
  label?: string;
  disabled?: boolean;
  align?: "start" | "center" | "end";
  inline?: boolean;
  returnTo?: RefObject<HTMLElement | null>;
};

const maxVisible = 14;

/** Соседние страницы остаются доступными даже в узкой колонке редактора. */
export function PageNavigation({
  value, total, onChange, className, label = "Страницы списка", disabled = false, align = "center", inline = false, returnTo,
}: Props) {
  const { ref, width } = useElementSize<HTMLDivElement>();
  const current = Math.min(Math.max(1, value), Math.max(1, total));
  const [jump, setJump] = useState<string | null>(null);
  const numberField = useRef<HTMLInputElement>(null);
  const activeButton = useRef<HTMLButtonElement>(null);
  const restoreFocus = useRef(false);
  const buttonWidth = Math.max(32, String(total).length * 9 + 12);
  const space = Math.floor((width + 4) / (buttonWidth + 4)) - 2;
  const siblings = space >= 11 ? 3 : space >= 9 ? 2 : 1;
  const { range } = usePagination({ total, page: current, siblings });
  const all = total <= Math.min(space, maxVisible);
  const compact = !all && space < 7;
  const visible = compact ? Math.min(total, 3) : total;
  const first = Math.max(1, Math.min(current - Math.floor(visible / 2), total - visible + 1));
  const pages = all || compact ? Array.from({ length: visible }, (_, index) => first + index) : range;
  const target = Number(jump);
  const valid = Number.isSafeInteger(target) && target >= 1 && target <= total;

  useEffect(() => {
    if (jump !== null) return;
    if (restoreFocus.current) {
      activeButton.current?.focus({ preventScroll: true });
      restoreFocus.current = false;
    }
  }, [jump, current]);

  if (total <= 1) return null;
  const choose = (page: number, focus = false) => {
    if (disabled || page < 1 || page > total) return;
    restoreFocus.current = focus;
    setJump(null);
    if (page !== current) {
      onChange(page);
      if (returnTo) requestAnimationFrame(() => {
        const el = returnTo.current;
        if (!el) return;
        const minY = (el.closest('[role="dialog"]')?.getBoundingClientRect().top ?? 0) + 72;
        if (el.getBoundingClientRect().top < minY) {
          el.focus({ preventScroll: true });
          el.scrollIntoView({ block: "start" });
        }
      });
    }
    else if (jump === null) restoreFocus.current = false;
  };
  const open = () => {
    setJump(String(current));
    requestAnimationFrame(() => numberField.current?.select());
  };
  const caption = "Страница " + current + " из " + total;
  return (
    <nav aria-label={label} data-align={align} data-inline={inline || undefined}
      className={[styles.navigation, className].filter(Boolean).join(" ")}>
      <div ref={ref} aria-hidden />
      <span className={styles.announcement} aria-live="polite" aria-atomic="true">{caption}</span>
      {jump !== null ? (
        <div className={styles.jump} onKeyDown={event => {
          if (event.key === "Escape" || (event.key === "Enter" && event.target === numberField.current)) {
            event.preventDefault();
            event.stopPropagation();
            if (event.key === "Escape") choose(current, true);
            else if (valid) choose(target, true);
          }
        }}>
          <label>
            <span className={styles.jumpLabel}>Страница</span>
            <input ref={numberField} aria-label="Номер страницы" inputMode="numeric"
              autoComplete="off" disabled={disabled} value={jump} aria-invalid={!valid}
              maxLength={String(total).length + 1}
              onChange={event => setJump(event.currentTarget.value.replace(/[^0-9]/g, ""))} />
            <span>из {total}</span>
          </label>
          <button type="button" aria-label="Перейти" title="Перейти" disabled={!valid || disabled}
            onClick={() => choose(target, true)}><IconArrowRight size={17} /></button>
          <button type="button" aria-label="Отменить переход" title="Отменить переход"
            onClick={() => choose(current, true)}><IconX size={15} /></button>
        </div>
      ) : (
        <div className={styles.pages} data-compact={compact || undefined}
          style={{ "--page-width": buttonWidth + "px" } as React.CSSProperties}>
          <button type="button" aria-label="Предыдущая страница" title="Предыдущая страница"
            disabled={disabled || current === 1} onClick={() => choose(current - 1)}>
            <IconChevronLeft size={17} />
          </button>
          {pages.map((page, index) => page === "dots" ? (
            <button type="button" key={"gap-" + index} className={styles.more} disabled={disabled}
              aria-label="Перейти к странице по номеру" title="Перейти к странице по номеру" onClick={open}>
              <IconDots size={16} aria-hidden />
            </button>
          ) : (
            <button type="button" key={page} ref={page === current ? activeButton : undefined}
              aria-current={page === current ? "page" : undefined}
              disabled={disabled} aria-label={"Страница " + page + " из " + total}
              title={page === current ? "Перейти к странице по номеру" : "Страница " + page}
              onClick={() => page === current ? open() : choose(page, true)}>{page}</button>
          ))}
          <button type="button" aria-label="Следующая страница" title="Следующая страница"
            disabled={disabled || current === total} onClick={() => choose(current + 1)}>
            <IconChevronRight size={17} />
          </button>
          {compact && visible < total && <button type="button" className={styles.more}
            title="Перейти к странице по номеру" aria-label={caption + ". Перейти по номеру"}
            onClick={open} disabled={disabled}>из {total}</button>}
        </div>
      )}
    </nav>
  );
}
