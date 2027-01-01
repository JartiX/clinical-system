import { createContext, useContext } from "react";
import type { useScopedNotice } from "../../lib/useScopedNotice";

// Диалоги закрываются после сохранения. Сообщение остаётся у вкладки до следующего действия.
export const TermNotice = createContext<ReturnType<typeof useScopedNotice>["notify"]>(() => {});
export const useTermNotice = () => useContext(TermNotice);
