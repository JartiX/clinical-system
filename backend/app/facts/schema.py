"""Единый формат проверяемого утверждения и решения врача."""

from datetime import date as Day
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class CodeMismatch(ValueError):
    """Код введённого названия отличается от кода в действующем словаре."""

    def __init__(self):
        super().__init__("Код не соответствует названию в словаре. Исправьте код или очистите поле для автоподбора.")


class Fields(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)
    label: str = Field(min_length=1, max_length=250)
    fact_type: Literal["diagnosis", "symptom", "event", "medication", "measurement"]
    code: str | None = Field(default=None, max_length=128)
    author: Literal["patient", "clinician", "informant", "unknown"]
    date: Day | None = None
    negated: bool = False
    uncertain: bool = False
    dose: str | None = Field(default=None, max_length=128)
    action: Literal["start", "change", "stop", "taking", "prescribed", "mention", "not_taking"] | None = None
    intent: Literal["prescription", "actual", "mention"] | None = None
    intake_period: Literal["past", "current"] | None = None
    amount: float | None = None
    unit: str | None = Field(default=None, max_length=64)
    reason: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def check_intake_period(self):
        if self.intake_period is not None and not (
            self.fact_type == "medication" and self.intent == "actual" and self.action in {"taking", "not_taking"}
        ):
            raise ValueError("Период можно уточнить только для фактического приёма или его отсутствия")
        return self


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    status: Literal["confirmed", "corrected", "rejected"]
    reviewer: str = Field(min_length=1, max_length=128)
    verified_context: bool = Field(default=False, strict=True)
    note: str | None = Field(default=None, max_length=2000)
    changes: dict = Field(default_factory=dict)

    @model_validator(mode="after")
    def check_changes(self):
        if (self.status == "corrected") != bool(self.changes):
            raise ValueError("Укажите изменённые поля только при исправлении факта")
        if self.changes.keys() - Correction.model_fields.keys():
            raise ValueError("Недопустимое поле для исправления")
        return self


class Correction(Fields):
    measurement_context: str | None = Field(default=None, min_length=1, max_length=128)
    strength: str | None = Field(default=None, min_length=1, max_length=128)
    duration_text: str | None = Field(default=None, min_length=1, max_length=128)
    comparator: Literal["<", ">", "≤", "≥"] | None = None
    frequency: str | None = Field(default=None, max_length=128)
    end_date: Day | None = None
    precision: Literal["day", "month", "year", "unknown", "approximate"] = "unknown"


def _medication_action(fixed: dict, changes: dict) -> None:
    action = fixed.get("action") or "mention"
    intent = fixed.get("intent")
    if "intent" in changes and "action" not in changes:
        if intent == "prescription" and action in {"taking", "not_taking", "mention"}:
            action = "prescribed"
        elif intent == "actual" and action in {"prescribed", "mention"}:
            action = "not_taking" if fixed["negated"] else "taking"
        elif intent in {None, "mention"}:
            action = "mention"
    if action in {"taking", "not_taking"}:
        if "negated" in changes and "action" not in changes:
            action = "not_taking" if fixed["negated"] else "taking"
        elif "negated" in changes and fixed["negated"] != (action == "not_taking"):
            raise ValueError("Действие и отрицание противоречат друг другу")
        fixed["negated"] = action == "not_taking"
    required = {"prescribed": "prescription", "taking": "actual", "not_taking": "actual", "mention": "mention"}
    if action in required:
        if "intent" in changes and intent and intent != required[action]:
            raise ValueError("Действие не соответствует характеру записи")
        intent = required[action]
    elif intent not in {"actual", "prescription"}:
        raise ValueError("Укажите назначение или фактический приём")
    fixed.update(action=action, intent=intent)


def corrected_value(original: dict, changes: dict) -> dict:
    fields = {k: v for k, v in original.items() if k in Correction.model_fields}
    merged = fields | changes
    # Действие и характер записи могут измениться вместе. Период проверяем после их согласования.
    period = merged.pop("intake_period", None)
    if merged.get("fact_type") != "medication":
        for key in ("strength", "duration_text"):
            if changes.get(key) is not None:
                raise ValueError("Дозировка формы и срок применимы только к препарату")
            merged.pop(key, None)
    fixed = Correction.model_validate(merged).model_dump(mode="json")
    if any(fixed[key] != original.get(key) for key in ("fact_type", "label", "code")):
        from ..extraction.term_matching import normalize_candidate

        code, _ = normalize_candidate(fixed["fact_type"], fixed["label"])
        # Код из прежней версии не является выбором врача для нового названия.
        # Для свободной формулировки разрешаем явно указанный код.
        supplied = fixed["code"] if "code" in changes else None
        if code and supplied and code.casefold() != supplied.casefold():
            raise CodeMismatch()
        fixed["code"] = code or supplied or None
    if fixed["fact_type"] != "medication":
        fixed.update(action=None, dose=None)
        if fixed["fact_type"] not in {"symptom","event"}:
            fixed["frequency"] = None
        if fixed["fact_type"] != "event":
            fixed["intent"] = None
    else:
        _medication_action(fixed, changes)
    if period is not None and ("intake_period" in changes or fixed["action"] in {"taking", "not_taking"}):
        fixed["intake_period"] = Correction.model_validate({**fixed, "intake_period": period}).intake_period
    drop_document_date = (
        fixed["intake_period"] == "past" and original.get("date_origin") == "document"
        and fixed["date"] == original.get("date")
    )
    if drop_document_date:
        fixed.update(date=None, precision="unknown")
    if fixed["fact_type"] != "measurement":
        if changes.get("measurement_context"):
            raise ValueError("Условия измерения применимы только к измерению")
        fixed.update(amount=None, unit=None, comparator=None, measurement_context=None)
    elif fixed["amount"] is None and not fixed["negated"] and not original.get("qualitative"):
        raise ValueError("Добавьте значение измерения или укажите его отсутствие")
    if not fixed["date"]:
        fixed["precision"] = "unknown"
    elif fixed["date"] != original.get("date") and "precision" not in changes:
        fixed["precision"] = "day"
    if fixed["date"] and fixed["precision"] in {"month", "year"}:
        day = Day.fromisoformat(fixed["date"])
        fixed["date"] = day.replace(month=1 if fixed["precision"] == "year" else day.month, day=1).isoformat()
    if fixed["date"] and fixed["precision"] == "unknown":
        raise ValueError("Укажите точность даты")
    if fixed["end_date"] and fixed["date"] and fixed["date"] > fixed["end_date"]:
        raise ValueError("Дата позже окончания периода")
    changed = {key for key in changes if original.get(key) != fixed.get(key)}
    if "duration_text" in changes and original.get("duration_days") and not original.get("duration_text"):
        changed.add("duration_text")
    if not changed:
        raise ValueError("Измените хотя бы одно поле")
    result = original | fixed
    if drop_document_date or changed.intersection({"date", "precision"}):
        result.update(date_origin="unknown" if drop_document_date else "manual")
        result.pop("date_approximate", None)
    if "end_date" in changed:
        result["end_precision"] = "day" if fixed["end_date"] else "unknown"
        result.pop("duration_days", None)
    if "duration_text" in changed:
        from ..extraction.prescription_duration import explicit_days

        result.pop("duration_days", None)
        if days := explicit_days(fixed["duration_text"]):
            result["duration_days"] = days
    if "dose" in changed:
        for name in ("dose_text", "prior_dose", "dose_fraction"):
            result.pop(name, None)
    if fixed["fact_type"] != original["fact_type"]:
        for name in (
            "derived",
            "duration_days",
            "dose_text",
            "missing",
            "since",
            "prior_dose",
            "dose_fraction",
        ):
            result.pop(name, None)
    if fixed["fact_type"] != "measurement" or "label" in changed:
        result.pop("specimen", None)
    if fixed["fact_type"] != "measurement" or "amount" in changed or "negated" in changed:
        result.pop("result_status", None)
    if "amount" in changed:
        result.pop("missing", None)
    if "unit" in changed:
        result.pop("unit_inferred", None)
    if original.get("calculation") == "bazett":
        raise ValueError("Исправьте исходные показатели расчёта")
    if fixed["fact_type"] != "measurement" or fixed.get("code") != original.get("code"):
        for key in list(result):
            if key.startswith("reference_") or key in {"unit_inferred", "qualitative", "calculation"}:
                result.pop(key)
    elif "reference_status" in original:
        from ..extraction.measurements import reference_status

        result["reference_status"] = reference_status(result)
    if (
        fixed["fact_type"] == "measurement"
        and not result.get("qualitative")
        and not fixed["negated"]
        and fixed["amount"] is None
    ):
        raise ValueError("У числового измерения отсутствует значение")
    if result.get("qualitative") and (result.get("amount") is not None or result.get("unit")):
        raise ValueError("Качественное наблюдение не содержит числа и единицы")
    return result
