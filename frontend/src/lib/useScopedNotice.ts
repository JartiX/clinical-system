import { notifications, type NotificationData } from "@mantine/notifications";
import { useLayoutEffect, useMemo } from "react";

/** Уведомление принадлежит одному экрану. Поздний ответ не переходит в другую карту. */
export function useScopedNotice(scope: string) {
  const notice = useMemo(() => {
    let active = false;
    let id: string | undefined;
    const dismiss = () => {
      if (id) notifications.hide(id);
      id = undefined;
    };
    return {
      dismiss,
      notify: (data: Omit<NotificationData, "id">) => {
        if (!active) return;
        dismiss();
        id = notifications.show(data);
      },
      mount: () => {
        active = true;
        return () => {
          active = false;
          dismiss();
        };
      },
    };
  }, [scope]);
  useLayoutEffect(notice.mount, [notice]);
  return notice;
}
