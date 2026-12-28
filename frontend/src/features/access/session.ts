import { createContext, useContext, useEffect } from "react";
import { http } from "../../api/client";

export const roles = { doctor: "Врач", expert: "Психиатр-эксперт", admin: "Администратор" };
export type User = {
  id: string;
  login: string;
  role: keyof typeof roles;
  active: boolean;
  created_at: string;
};

export const UserContext = createContext<User | null>(null);

export function useUser() {
  const user = useContext(UserContext);
  if (!user) throw new Error("Сеанс не найден");
  return user;
}

type SessionUser = User & { idle_seconds_left: number };
export const getUser = () => http.get<SessionUser>("/api/auth/me");
const expiry = (user: SessionUser) => Date.now() + (user.idle_seconds_left ?? 30 * 60) * 1000;

const sessionKey = "clinical-session";
let leaving = false;

// Закрываем и порталы модальных окон. Новый документ получает свой кэш запросов и уведомлений.
export function resetPage() {
  if (leaving) return;
  leaving = true;
  document.body.hidden = true;
  window.location.replace("/");
}

export function sessionChanged() {
  try {
    localStorage.setItem(sessionKey, String(Date.now()));
  } finally {
    resetPage();
  }
}

export function useSessionWatch(user?: SessionUser | null) {
  useEffect(() => {
    const changed = (event: StorageEvent) => {
      if (event.key === sessionKey) resetPage();
    };
    const hide = (event: PageTransitionEvent) => {
      if (event.persisted) document.body.hidden = true;
    };
    const restore = (event: PageTransitionEvent) => {
      if (event.persisted) resetPage();
    };
    window.addEventListener("storage", changed);
    window.addEventListener("pagehide", hide);
    window.addEventListener("pageshow", restore);
    return () => {
      window.removeEventListener("storage", changed);
      window.removeEventListener("pagehide", hide);
      window.removeEventListener("pageshow", restore);
    };
  }, []);

  useEffect(() => {
    if (!user) return;
    let lastActivity = 0;
    let deadline = expiry(user);
    let timer: number;
    let disposed = false;
    let checking = false;
    const schedule = () => {
      window.clearTimeout(timer);
      timer = window.setTimeout(verify, Math.max(100, Math.min(30_000, deadline - Date.now())));
    };
    const verify = async () => {
      if (checking || document.hidden) return;
      checking = true;
      // Другая вкладка могла продлить общий сеанс. До подтверждения скрываем и содержимое окон.
      if (Date.now() >= deadline) document.body.hidden = true;
      try {
        const current = await getUser();
        if (disposed || leaving) return;
        if (current.id !== user.id || current.role !== user.role || !current.active) return resetPage();
        deadline = expiry(current);
        document.body.hidden = false;
      } catch {
        if (Date.now() >= deadline) resetPage();
      } finally {
        checking = false;
        if (!disposed && !leaving) schedule();
      }
    };
    // Только взаимодействия человека продлевают сеанс, в том числе при долгом вводе текста.
    const activity = (event: Event) => {
      if (!event.isTrusted || document.hidden || Date.now() - lastActivity < 10_000) return;
      lastActivity = Date.now();
      void http.post("/api/auth/activity").catch(() => { lastActivity = 0; });
    };
    const events = ["pointerdown", "keydown", "wheel", "touchmove"];
    events.forEach(name => window.addEventListener(name, activity, { passive: true }));
    schedule();
    document.addEventListener("visibilitychange", verify);
    window.addEventListener("focus", verify);
    return () => {
      events.forEach(name => window.removeEventListener(name, activity));
      disposed = true;
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", verify);
      window.removeEventListener("focus", verify);
    };
  }, [user]);
}
