import { Badge, Text } from "@mantine/core";
import { type ReactNode } from "react";
import { dataClassLabel, formatDateTime } from "../../lib/format";

export interface Audit {
  id: string;
  created_at: string;
  actor: string | null;
  action: string;
  object_id: string | null;
  status: number;
}

export interface Gateway {
  at: string;
  actor: string;
  route: string;
  class: string;
  model: string;
  cost_usd: string | null;
  status: "ok" | "failed";
  elapsed_ms: number;
}

const actions: Record<string, string> = {
  "GET /auth/me": "Проверка сеанса",
  "POST /auth/activity": "Продление сеанса",
  "POST /auth/login": "Вход",
  "POST /auth/logout": "Выход",
  "POST /auth/password": "Смена пароля",
  "GET /admin/users": "Список пользователей",
  "POST /admin/users": "Создание пользователя",
  "PATCH /admin/users/{}": "Изменение пользователя",
  "GET /admin/audit": "Журнал действий",
  "GET /admin/gateway": "Вызовы шлюза",
  "GET /patients": "Список пациентов",
  "GET /patients/{}/documents": "Список документов",
  "GET /documents/{}": "Просмотр документа",
  "GET /patients/{}/measurements": "Измерения",
  "POST /patients/{}/files/check": "Проверка файлов",
  "POST /tables/names": "Предпросмотр таблиц",
  "POST /patients/{}/files": "Загрузка файлов",
  "GET /patients/{}/runs": "История пациента",
  "GET /runs/{}": "Отчёт обработки",
  "GET /patients/{}/export.ttl": "Экспорт",
  "GET /patients/{}/validate": "Проверка данных",
  "PATCH /documents/{}": "Правка документа",
  "GET /patients/{}/files": "Список файлов",
  "POST /files/{}/retract": "Отзыв файла",
  "POST /files/{}/restore": "Возврат файла",
  "POST /files/{}/delete": "Удаление файла",
  "GET /patients/{}/facts": "Просмотр фактов",
  "POST /patients/{}/extract": "Извлечение фактов",
  "POST /facts/{}/review": "Проверка факта",
  "GET /facts/{}/versions": "Версии факта",
  "GET /vocabulary": "Справочник",
};

export const auditColumns: [string, (entry: Audit) => ReactNode][] = [
  ["Когда", entry => formatDateTime(entry.created_at)],
  ["Пользователь", entry => entry.actor ?? "—"],
  ["Действие", entry => actions[entry.action.replace("/api/", "/").replace(/\{\w+\}/g, "{}")] ?? entry.action],
  ["Объект", entry => <Text size="xs" c="dimmed">{entry.object_id ?? "—"}</Text>],
  ["Результат", entry => <Badge variant="light" color={entry.status < 400 ? "teal" : "red"}>
    {entry.status < 400 ? "Успех" : "Ошибка"} · {entry.status}
  </Badge>],
];

export const gatewayColumns: [string, (entry: Gateway) => ReactNode][] = [
  ["Когда", entry => formatDateTime(entry.at)],
  ["Пользователь", entry => entry.actor],
  ["Модель", entry => entry.model],
  ["Маршрут", entry => <>
    {entry.route === "local" ? "Локальный" : entry.route === "synthetic" ? "Для синтетики" : entry.route}
    <Text size="xs" c="dimmed">{dataClassLabel(entry.class)}</Text>
  </>],
  ["Время, мс", entry => entry.elapsed_ms],
  ["Цена, USD", entry => entry.cost_usd ?? "—"],
  ["Результат", entry => <Badge variant="light" color={entry.status === "ok" ? "teal" : "red"}>
    {entry.status === "ok" ? "Успех" : "Ошибка"}
  </Badge>],
];
