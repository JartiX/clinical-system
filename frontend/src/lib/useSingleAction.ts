import type { UseMutationResult } from "@tanstack/react-query";
import { useCallback, useLayoutEffect, useRef } from "react";

/** Закрывает окно между первым кликом и отрисовкой isPending. Для разных записей передавайте разный scope. */
export function useSingleAction<Data, Failure, Variables, Context>(
  mutation: UseMutationResult<Data, Failure, Variables, Context>,
  scope?: string,
): typeof mutation.mutate {
  const { mutateAsync, reset, isIdle } = mutation;
  const active = useRef<Promise<Data> | null>(null);
  const previous = useRef(scope);
  useLayoutEffect(() => {
    if (previous.current !== scope) {
      previous.current = scope;
      // Отписываемся от результата предыдущей записи. Уже отправленный запрос продолжает выполняться.
      reset();
      active.current = null;
    } else if (isIdle) {
      active.current = null;
    }
  }, [scope, reset, isIdle]);

  return useCallback<typeof mutation.mutate>((...args) => {
    if (active.current || previous.current !== scope) return;
    const request = mutateAsync(...args);
    active.current = request;
    const release = () => {
      if (active.current === request) active.current = null;
    };
    // Как и у mutate, ошибка остаётся в состоянии операции и доступна в onError.
    void request.then(release, release);
  }, [mutateAsync, scope]);
}
