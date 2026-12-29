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
  "POST /patients/{}/measurements/{}/review": "Проверка опросника",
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
  "POST /patients/{}/context-links": "Сопоставление фрагментов",
  "GET /patients/{}/facts": "Просмотр фактов",
  "POST /patients/{}/facts/accept": "Принятие группы фактов",
  "POST /patients/{}/comparisons/review": "Сверка повторов",
  "POST /patients/{}/comparisons/assist": "Сопоставление контекста",
  "POST /patients/{}/facts/import": "Проверка файла решений",
  "POST /patients/{}/facts/export": "Выгрузка решений",
  "GET /guidelines": "Клинические рекомендации",
  "POST /guidelines/preview": "Проверка новой редакции",
  "POST /guidelines/import": "Загрузка редакции КР",
  "GET /patients/{}/hypotheses": "Гипотезы",
  "POST /patients/{}/hypotheses": "Создание гипотезы",
  "PUT /patients/{}/hypotheses/{}": "Пересмотр гипотезы",
  "POST /patients/{}/hypotheses/suggest": "Поиск гипотез",
  "POST /patients/{}/hypotheses/export": "Выгрузка гипотез",
  "POST /patients/{}/hypotheses/import": "Проверка правок гипотез",
  "POST /patients/{}/extract": "Извлечение фактов",
  "POST /facts/{}/review": "Проверка факта",
  "GET /facts/{}/versions": "Версии факта",
  "GET /vocabulary": "Справочник",
  "GET /terminology": "Просмотр клинического словаря",
  "POST /terminology": "Предложение в клинический словарь",
  "POST /terminology/{}/decision": "Решение по предложению в словарь",
  "GET /terminology/template.csv": "Скачивание шаблона словаря",
  "GET /terminology/export.csv": "Выгрузка актуального словаря",
  "GET /terminology/export.zip": "Выгрузка словаря по частям",
  "GET /admin/terminology/export.zip": "Выгрузка словаря по частям администратором",
  "GET /terminology/imports": "История импорта в словарь",
  "GET /terminology/imports/{}": "Просмотр партии словаря",
  "POST /terminology/imports/preview": "Проверка строк CSV для словаря",
  "POST /terminology/imports": "Импорт предложений в словарь",
  "POST /terminology/imports/{}/decision": "Групповое решение по партии словаря",
  "POST /terminology/imports/{}/rollback": "Откат партии словаря",
  "GET /terminology/{}/versions": "История версий записи словаря",
  "POST /terminology/{}/edit": "Исправление записи словаря",
  "GET /admin/terminology": "Просмотр словаря администратором",
  "GET /admin/terminology/export.csv": "Выгрузка словаря администратором",
  "terminology.approved": "Утверждение записи словаря",
  "terminology.rejected": "Отклонение предложения по словарю",
  "terminology.revoked": "Отзыв записи словаря",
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
