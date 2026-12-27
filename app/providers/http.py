import random
import re
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from email.utils import parsedate_to_datetime
from time import monotonic, sleep
from typing import Any

import httpx

from app.config import Settings
from app.ingest import IngestIssue


class ProviderError(IngestIssue):
    def __init__(self, provider: str, code: str, status: int | None = None) -> None:
        self.code = code
        self.status = status
        super().__init__(f"{provider}:{code}" + (f":{status}" if status else ""))


class BudgetStop(ProviderError):
    """Another request would exceed a configured or reported limit."""


def retry_after_seconds(headers: httpx.Headers, now: datetime) -> float | None:
    retry = headers.get("Retry-After")
    if retry:
        try:
            if retry.isascii() and retry.isdecimal():
                return float(retry)
            when = parsedate_to_datetime(retry)
            return max(0.0, (when.astimezone(UTC) - now).total_seconds())
        except (TypeError, ValueError, OverflowError):
            pass
    for field in headers.get_list("RateLimit"):
        remaining = re.search(r"(?:^|;)\s*r=(\d+)", field)
        reset = re.search(r"(?:^|;)\s*t=(\d+)", field)
        if remaining and remaining[1] == "0" and reset:
            return float(reset[1])
    reset = headers.get("X-RateLimit-Reset")
    if headers.get("X-RateLimit-Remaining") == "0" and reset and reset.isdecimal():
        value = float(reset)
        return max(0.0, value - now.timestamp()) if value > 1_000_000_000 else value
    return None


class JsonClient:
    def __init__(
        self,
        name: str,
        base_url: str,
        settings: Settings,
        *,
        interval: float,
        budget: int,
        headers: dict[str, str] | None = None,
        record: Callable[[str], None] | None = None,
        defer: Callable[[float], None] | None = None,
        reserve: Callable[[], None] | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.name = name
        self.calls = 0
        self.last_status: int | None = None
        self.rate_headers: dict[str, str] = {}
        self.interval = interval
        self.budget = budget
        self.settings = settings
        self.reserve = reserve
        self.defer = defer
        self.record = record
        self.next_request = 0.0
        self.stopped = False
        self.transient_failures = 0
        self.client = httpx.Client(
            base_url=base_url,
            timeout=settings.request_timeout,
            headers={
                "Accept": "application/json",
                "User-Agent": "TCGValueLab/0.1",
                **(headers or {}),
            },
            transport=transport,
            follow_redirects=False,
        )

    def __enter__(self) -> "JsonClient":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.client.close()

    def request(
        self,
        path: str,
        *,
        params: dict | None = None,
        body: list[dict] | None = None,
    ) -> Any:
        error: ProviderError | None = None
        for index in range(self.settings.request_attempts):
            if self.stopped or self.calls >= self.budget:
                raise BudgetStop(self.name, "request_budget_or_cooldown")
            delay = self.next_request - monotonic()
            if delay > self.settings.request_max_wait:
                self.stopped = True
                raise BudgetStop(self.name, "rate_wait_exceeds_limit")
            if delay > 0:
                sleep(delay)
            if self.reserve:
                try:
                    self.reserve()
                except BudgetStop:
                    self.stopped = True
                    raise
            self.calls += 1
            if self.record:
                self.record("requests")
                if index:
                    self.record("retries")
            self.next_request = monotonic() + self.interval
            self.last_status = None
            self.rate_headers = {}
            try:
                response = self.client.request(
                    "GET" if body is None else "POST",
                    path,
                    params=params,
                    json=body,
                )
            except httpx.TransportError:
                error = ProviderError(self.name, "transport_failure")
            else:
                self.last_status = response.status_code
                self.rate_headers = {
                    key: val.split("; pk=")[0]
                    for key, val in response.headers.items()
                    if re.search(r"ratelimit|rate-limit|retry-after|^date$", key)
                }
                told_to_wait = retry_after_seconds(response.headers, datetime.now(UTC))
                if told_to_wait is not None:
                    self.next_request = max(self.next_request, monotonic() + told_to_wait)
                    if self.defer and told_to_wait > 0:
                        self.defer(told_to_wait)
                if response.is_success:
                    self.transient_failures = 0
                    try:
                        return response.json(parse_float=Decimal)
                    except (ValueError, UnicodeError):
                        raise ProviderError(self.name, "invalid_json") from None
                error = ProviderError(self.name, "http_error", response.status_code)
                if response.status_code not in {408, 429} and not response.is_server_error:
                    if response.status_code in {401, 403}:
                        self.stopped = True
                        if self.defer:
                            self.defer(120)
                    raise error
                if told_to_wait is not None and told_to_wait > self.settings.request_max_wait:
                    self.stopped = True
                    raise BudgetStop(self.name, "rate_wait_exceeds_limit", response.status_code)
            if index + 1 < self.settings.request_attempts:
                wait = min(2**index + random.uniform(0, 0.4), self.settings.request_max_wait)
                self.next_request = max(self.next_request, monotonic() + wait)
        self.transient_failures += 1
        if self.last_status == 429 or self.transient_failures >= 3:
            self.stopped = True
            if self.defer:
                self.defer(120)
        raise error or ProviderError(self.name, "request_failed")
