"""Маршрутизация, ограничения и журналирование вызовов LiteLLM Proxy."""

import json
import math
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from time import monotonic

import httpx
from pydantic import SecretStr

from .config import settings


class GatewayError(Exception):
    """Без текста запроса, ответа модели, заголовков и адресов."""


@dataclass(frozen=True)
class Route:
    url: str
    model: str
    key: SecretStr | None
    local: bool


def route_for(data_class: str) -> Route | None:
    if data_class not in ("synthetic", "deidentified", "personal"):
        return None
    local = data_class != "synthetic" or not settings.litellm_url
    url, model, key = (
        (
            settings.local_litellm_url,
            settings.local_litellm_model,
            settings.local_litellm_key,
        )
        if local
        else (settings.litellm_url, settings.litellm_model, settings.litellm_key)
    )
    if not url or not model or not model.strip() or re.search(r"[\\\s?#@]", url):
        return None
    try:
        # Проверяем адрес тем же парсером, который выполнит отправку.
        parsed = httpx.URL(url)
        if parsed.port is not None and not 1 <= parsed.port <= 65535:
            return None
        host = parsed.host
    except (ValueError, httpx.InvalidURL):
        return None
    loopback = host in {"127.0.0.1", "::1", "localhost"}
    if (
        parsed.scheme not in {"http", "https"}
        or not host
        or parsed.userinfo
        or (not loopback and (local or parsed.scheme != "https"))
    ):
        return None
    return Route(str(parsed).rstrip("/") + "/chat/completions", model, key, local)


def _unique_keys(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError()
    return result


def _content(
    response: httpx.Response, *, suggestions: bool = False, comparison: bool = False, links: bool = False
) -> str:
    choice = response.json(object_pairs_hook=_unique_keys)["choices"][0]
    message = choice["message"]
    if choice.get("finish_reason", "stop") != "stop" or message.get("refusal"):
        raise ValueError()
    result = message["content"]
    if not isinstance(result, str):
        raise TypeError()
    if len(result) > 65536:
        raise ValueError()
    parsed = json.loads(result, object_pairs_hook=_unique_keys)
    if links:
        if not isinstance(parsed, dict) or set(parsed) != {"links"} or not isinstance(parsed["links"], list):
            raise ValueError()
        return result
    if comparison:
        if not isinstance(parsed, dict) or set(parsed) != {"assessment", "first", "second"}:
            raise ValueError()
        return result
    if suggestions:
        if (
            not isinstance(parsed, dict)
            or set(parsed) != {"suggestions"}
            or not isinstance(parsed["suggestions"], list)
        ):
            raise ValueError()
        return result
    extractions = parsed.get("extractions")
    if not isinstance(extractions, list):
        raise TypeError()
    # Пустые и обрезанные записи библиотека может молча принять за отсутствие фактов.
    for group in extractions:
        if not isinstance(group, dict) or not group:
            raise ValueError()
        for key, value in group.items():
            if key.endswith("_attributes"):
                if key.removesuffix("_attributes") not in group or not isinstance(value, dict):
                    raise ValueError()
            elif not isinstance(value, str) or not value.strip() or key + "_attributes" not in group:
                raise ValueError()
    return result


@dataclass
class Gateway:
    route: Route | None
    data_class: str
    calls: list[dict] = field(default_factory=list)

    def complete(
        self, prompt: str, *, suggestions: bool = False, comparison: bool = False, links: bool = False
    ) -> str:
        # Проверяем маршрут заново у самой границы передачи. URL из документов не открываем.
        if (
            not self.route
            or self.route != route_for(self.data_class)
            or len(self.calls) >= settings.model_max_calls
        ):
            raise GatewayError("blocked")
        start = monotonic()
        entry = {
            "route": "local" if self.route.local else "synthetic",
            "class": self.data_class,
            "at": datetime.now(UTC).isoformat(),
            "cost_usd": None,
            "model": self.route.model,
            "status": "failed",
        }
        self.calls.append(entry)
        payload = {
            "model": self.route.model,
            "temperature": 0,
            "messages": [{"role": "user", "content": prompt}],
        }
        headers = {}
        if self.route.key:
            headers["Authorization"] = "Bearer " + self.route.key.get_secret_value()
        try:
            with httpx.Client(
                timeout=settings.model_timeout, trust_env=False, follow_redirects=False
            ) as client:
                response = client.post(self.route.url, json=payload, headers=headers)
                response.raise_for_status()
                # Для нового тарифа локальная оценка прокси может равняться нулю.
                # При наличии суммы провайдера берём её в первую очередь.
                usage = response.json().get("usage")
                cost = response.headers.get("x-litellm-response-cost", "")
                if isinstance(usage, dict) and usage.get("cost") is not None:
                    cost = str(usage["cost"])
                if (
                    len(cost) <= 48
                    and re.fullmatch(r"[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?", cost)
                    and math.isfinite(float(cost))
                ):
                    entry["cost_usd"] = cost
                result = _content(response, suggestions=suggestions, comparison=comparison, links=links)
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            raise GatewayError(
                "unavailable" if status in {408, 429} or status >= 500 else "refused"
            ) from None
        except httpx.HTTPError:
            raise GatewayError("unavailable") from None
        except (
            ValueError,
            IndexError,
            KeyError,
            TypeError,
            AttributeError,
            RecursionError,
        ):
            raise GatewayError("invalid_response") from None
        finally:
            entry["elapsed_ms"] = round((monotonic() - start) * 1000)
        entry["status"] = "ok"
        return result
