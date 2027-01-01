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
  "GET /guidelines/checks": "Состояние сверки рекомендаций",
  "POST /guidelines/checks": "Запуск сверки документа",
  "GET /guidelines/checks/{}": "Результаты сверки документа",
  "GET /guidelines/checks/{}/pages/{}": "Изображение страницы оригинала",
  "GET /guidelines/originals/{}/pages/{}": "Оригинал рекомендации",
  "POST /guidelines/checks/{}/control": "Управление сверкой документа",
  "POST /guidelines/checks/{}/decision": "Решение по замечанию к рекомендации",
  "POST /guidelines/checks/{}/draft": "Открытие черновика для сверки",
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
  "POST /patients/{}/documents/{}/assist": "Разбор фрагмента",
  "GET /patients/{}/assistant/hints": "Подсказки из документов",
  "POST /patients/{}/assistant/hints/{}": "Решение по подсказке",
  "POST /patients/{}/assistant/review": "Сопоставление фактов",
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
  "GET /patients/{}/context-links": "Просмотр связей",
  "POST /patients/{}/context-links/{}/decision": "Решение по связи",
  "GET /patients/{}/facts": "Просмотр фактов",
  "POST /patients/{}/facts/accept": "Принятие группы фактов",
  "POST /patients/{}/comparisons/review": "Сверка повторов",
  "POST /patients/{}/comparisons/assist": "Сопоставление контекста",
  "POST /patients/{}/facts/import": "Проверка файла решений",
  "POST /patients/{}/facts/export": "Выгрузка решений",
  "GET /admin/document-rules": "Правила приёма документов",
  "GET /admin/document-rules/export.csv": "Выгрузка правил приёма",
  "GET /admin/document-rules/{}/history": "Версии правила приёма",
  "POST /admin/document-rules/trial": "Проверка распознавания на примере",
  "POST /admin/document-rules/preview": "Проверка правил приёма",
  "POST /admin/document-rules/apply": "Публикация правил приёма",
  "GET /instruments": "Список опросников",
  "GET /instruments/{}": "Версия опросника",
  "GET /instruments/{}/export": "Выгрузка опросника",
  "POST /instruments/import": "Чтение опросника из CSV",
  "POST /instruments/preview": "Проверка ключа опросника",
  "POST /instruments/publish": "Публикация опросника",
  "GET /admin/reference-data": "Просмотр служебного справочника",
  "GET /admin/reference-data/export.csv": "Выгрузка служебного справочника",
  "POST /admin/reference-data/preview": "Проверка правок справочника",
  "POST /admin/reference-data/apply": "Публикация изменений справочника",
  "GET /guidelines/template.csv": "Скачивание шаблона КР",
  "GET /guidelines/editions/{}": "Открытие редакции КР",
  "GET /guidelines/editions/{}/export.csv": "Выгрузка редакции КР в CSV",
  "GET /guidelines/editions/{}/export.json": "Выгрузка редакции КР в JSON",
  "GET /guidelines/{}/history": "История публикаций КР",
  "GET /guidelines/drafts": "Список черновиков КР",
  "GET /guidelines/drafts/{}": "Чтение черновика КР",
  "POST /guidelines/drafts": "Сохранение черновика КР",
  "POST /guidelines/drafts/{}/discard": "Удаление черновика КР",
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
  "GET /terminology/base/{}/versions": "История названия базового понятия",
  "POST /terminology/base/{}/preview": "Проверка названия базового понятия",
  "POST /terminology/base/{}/edit": "Изменение названия базового понятия",
  "GET /terminology/snapshots": "История публикаций словаря",
  "GET /terminology/snapshots/{}/compare": "Сравнение версий словаря",
  "GET /terminology/snapshots/{}/export.csv": "Скачивание версии словаря",
  "GET /admin/terminology/snapshots": "История публикаций словаря для администратора",
  "GET /admin/terminology/snapshots/{}/compare": "Сравнение версий словаря администратором",
  "GET /admin/terminology/snapshots/{}/export.csv": "Скачивание версии словаря администратором",
  "GET /terminology": "Просмотр клинического словаря",
  "POST /terminology": "Предложение в клинический словарь",
  "POST /terminology/publish": "Добавление записи экспертом в словарь",
  "POST /terminology/{}/decision": "Решение по предложению в словарь",
  "GET /terminology/template.csv": "Скачивание шаблона словаря",
  "GET /terminology/export.csv": "Выгрузка актуального словаря",
  "GET /terminology/export.zip": "Выгрузка словаря по частям",
  "GET /admin/terminology/export.zip": "Выгрузка словаря по частям администратором",
  "GET /terminology/imports": "История импорта в словарь",
  "GET /terminology/imports/{}": "Просмотр партии словаря",
  "POST /terminology/imports/preview": "Проверка строк CSV для словаря",
  "POST /terminology/imports": "Импорт предложений в словарь",
  "POST /terminology/imports/publish": "Публикация партии экспертом в словаре",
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
    {entry.route === "local" ? "Локальный" : entry.route === "synthetic" ? "Для синтетики" : entry.route === "openrouter" ? "OpenRouter" : entry.route}
    <Text size="xs" c="dimmed">{entry.class === "guideline" ? "Публичная рекомендация" : dataClassLabel(entry.class)}</Text>
  </>],
  ["Время, мс", entry => entry.elapsed_ms],
  ["Цена, USD", entry => entry.cost_usd ?? "—"],
  ["Результат", entry => <Badge variant="light" color={entry.status === "ok" ? "teal" : "red"}>
    {entry.status === "ok" ? "Успех" : "Ошибка"}
  </Badge>],
];
