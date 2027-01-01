import { Button, Checkbox, Group, Select, SimpleGrid, Stack, Text, Textarea, TextInput } from "@mantine/core";
import {
  actions, allowsIntakePeriod, authors, durationLabel, eventIntents, intakePeriodLabel, intakePeriods,
  isLiteralObservation, medicationIntents, types, type Fields,
} from "./facts";

const options = (values: Record<string, string>) => Object.entries(values).map(([value, label]) => ({ value, label }));

export function Correction({ fact, original, update }: { fact: Fields; original: Fields; update: (patch: Partial<Fields>) => void }) {
  const literal = fact.fact_type === "measurement" && isLiteralObservation(original);
  const period = intakePeriodLabel(fact);
  const priorPeriod = intakePeriodLabel(original);
  const prior = (label: string, before: string | null | undefined, restore: () => void) => (
    <Group gap={5}>
      <Text size="xs" c="dimmed">Было · {before || "Не указано"}</Text>
      <Button type="button" aria-label={label} size="compact-xs" variant="subtle" onClick={restore}>Вернуть</Button>
    </Group>
  );
  const field = (key: "dose" | "strength" | "duration_text" | "unit" | "reason" | "date" | "end_date" | "frequency" | "measurement_context", label: string) => (
    <TextInput
      label={label}
      type={key === "date" || key === "end_date" ? "date" : "text"}
      maxLength={["dose", "duration_text", "strength", "frequency", "measurement_context"].includes(key) ? 128 : undefined}
      value={(key === "duration_text" ? durationLabel(fact) : fact[key]) ?? ""}
      onChange={(e) => {
        const value = e.currentTarget.value || null;
        if (key !== "date") return update({ [key]: value });
        const precision = fact.precision !== "unknown" ? fact.precision
          : original.date && original.precision !== "unknown" ? original.precision : "day";
        update({ date: value, precision: value ? precision : "unknown" });
      }}
    />
  );
  const changeAction = (action: string | null) => {
    if (!action) return;
    if (action === "taking" || action === "not_taking") {
      update({ action, intent: "actual", negated: action === "not_taking" });
    } else {
      const intent =
        action === "prescribed"
          ? "prescription"
          : action === "mention"
            ? "mention"
            : fact.intent === "actual"
              ? "actual"
              : "prescription";
      update({ action, intent, negated: false, intake_period: null });
    }
  };
  const changeIntent = (intent: Fields["intent"]) => {
    if (!intent) return;
    if (intent === "mention") return changeAction("mention");
    if (!fact.action || ["taking", "not_taking", "prescribed", "mention"].includes(fact.action)) {
      changeAction(intent === "prescription" ? "prescribed" : "taking");
    } else update({ intent, intake_period: null });
  };
  return (
    <Stack gap="xs">
      <Textarea
        autosize
        minRows={1}
        maxRows={8}
        required
        maxLength={250}
        label={literal ? "Результат из источника" : "Формулировка"}
        description={literal ? "Сохраните результат целиком, включая отрицание, если оно есть." : undefined}
        value={fact.label}
        onChange={event => {
          const label = event.currentTarget.value;
          const keepCode = fact.fact_type === original.fact_type && (fact.qualitative || label.trim() === original.label);
          update({ label, code: keepCode ? original.code : null });
        }}
      />
      <SimpleGrid cols={{ base: 1, sm: 2 }} spacing="xs">
        <Select
          label="Тип факта"
          data={options(types)}
          value={fact.fact_type}
          allowDeselect={false}
          onChange={(value) => {
            if (!value || value === fact.fact_type) return;
            const reset = value === original.fact_type;
            update({
              fact_type: value,
              code: reset && fact.label.trim() === original.label ? original.code : null,
              action: reset ? original.action : null,
              intake_period: reset && allowsIntakePeriod(original) ? original.intake_period ?? null : null,
              intent: reset ? original.intent : null,
              dose: reset ? original.dose : null,
              strength: reset ? original.strength : null,
              duration_text: reset ? original.duration_text : null,
              frequency: reset ? original.frequency : null,
              amount: reset ? original.amount : null,
              unit: reset ? original.unit : null,
              comparator: reset ? original.comparator : null,
              measurement_context: reset ? original.measurement_context : null,
            });
          }}
        />
        <Select
          label="Автор сведений"
          data={options(authors)}
          value={fact.author}
          allowDeselect={false}
          onChange={(value) => value && update({ author: value })}
        />
        {!literal && <TextInput
          label="Код"
          value={fact.code ?? ""}
          maxLength={128}
          placeholder="По словарю при сохранении"
          onChange={(e) => update({ code: e.currentTarget.value.trim() || null })}
        />}
        {field("date", "Дата события")}
        {fact.date && (
          <Select
            label="Точность даты"
            allowDeselect={false}
            value={fact.precision}
            data={options({ day: "День", month: "Месяц", year: "Год", approximate: "Приблизительно" })}
            onChange={(value) => value && update({ precision: value })}
          />
        )}
        {fact.fact_type === "medication" && (
          <>
            <Select
              label="Характер записи"
              value={fact.intent ?? "mention"}
              allowDeselect={false}
              data={options(medicationIntents)}
              onChange={(value) => changeIntent(value as Fields["intent"])}
            />
            <Select
              label="Действие"
              data={options(actions)}
              value={fact.action ?? "mention"}
              allowDeselect={false}
              onChange={changeAction}
            />
            {period && <Stack gap={3}>
              <Select label="Период приёма" allowDeselect={false}
                value={fact.intake_period ?? "unknown"} data={options(intakePeriods)}
                onChange={value => update({ intake_period: value === "past" || value === "current" ? value : null })} />
              {period !== priorPeriod && priorPeriod && prior("Вернуть исходный период приёма", priorPeriod,
                () => update({ intake_period: original.intake_period ?? null }))}
              {fact.intake_period === "past" && <Text size="xs" c="dimmed">
                Сведения о прошлом не означают отмену препарата.
              </Text>}
            </Stack>}
            <Stack gap={3}>
              {field("dose", "Доза")}
              {(fact.dose ?? "") !== (original.dose ?? "") && prior("Вернуть исходную дозу", original.dose,
                () => update({ dose: original.dose ?? null }))}
            </Stack>
            {field("strength", "Дозировка препарата")}
            {field("frequency", "Режим приёма")}
            {field("duration_text", "Срок по источнику")}
            {field("end_date", "Дата окончания")}
          </>
        )}
        {fact.fact_type === "event" && <Select
          label="Характер события"
          placeholder="Уточнить по источнику"
          data={options(eventIntents)}
          value={fact.intent ?? null}
          clearable
          onChange={value => update({ intent: value as Fields["intent"] })}
        />}
        {["symptom", "event"].includes(fact.fact_type) && field("frequency", "Частота по источнику")}
        {fact.fact_type === "measurement" && field("measurement_context", "Условия измерения")}
        {fact.fact_type === "measurement" && !fact.qualitative && (
          <>
            <Select
              label="Соотношение"
              value={fact.comparator ?? "="}
              allowDeselect={false}
              data={options({ "=": "Равно", "<": "Меньше", ">": "Больше", "≤": "Не больше", "≥": "Не меньше" })}
              onChange={(value) => update({ comparator: value === "=" ? null : value })}
            />
            <TextInput
              label="Значение"
              inputMode="decimal"
              defaultValue={fact.amount ?? ""}
              pattern="[-+]?[0-9]+([.,][0-9]+)?"
              title="Введите число, например 2,5"
              onChange={(e) => {
                const value = e.currentTarget.value.replace(",", ".");
                update({ amount: value ? Number(value) : null });
              }}
            />
            {field("unit", "Единица измерения")}
          </>
        )}
        {field("reason", "Причина события")}
      </SimpleGrid>
      <Group>
        {!literal && <Checkbox
          label="Отрицание"
          checked={fact.negated}
          onChange={(e) => {
            const negated = e.currentTarget.checked;
            if (fact.action === "taking" || fact.action === "not_taking")
              changeAction(negated ? "not_taking" : "taking");
            else update({ negated });
          }}
        />}
        <Checkbox
          label="Под вопросом"
          checked={!!fact.uncertain}
          onChange={(e) => update({ uncertain: e.currentTarget.checked })}
        />
      </Group>
    </Stack>
  );
}
