"""Settings data model (pydantic v2). Unknown keys are ignored so older/newer files still load."""

from __future__ import annotations

from typing import Any, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ElementType = Literal[
    "name", "price", "change", "chart", "open", "prev_close", "day_range",
    "volume", "range_52w", "currency", "market_state", "updated", "extended",
]

ELEMENT_ORDER: tuple[str, ...] = (
    "name", "price", "change", "chart", "open", "prev_close", "day_range",
    "volume", "range_52w", "currency", "market_state", "updated", "extended",
)

ELEMENT_DEFAULT_OPTIONS: dict[str, dict[str, Any]] = {
    "name": {"show": "name"},  # name|ticker|both
    "price": {"decimals": 2},
    "change": {"show": "both"},  # pct|abs|both
    "chart": {"period": "1d", "show_limits": True},  # 1d|5d|1mo|1y
    "open": {},
    "prev_close": {},
    "day_range": {},
    "volume": {},
    "range_52w": {},
    "currency": {},
    "market_state": {},
    "updated": {},
    "extended": {},
}

_DEFAULT_ENABLED = {"name", "price", "change", "chart", "open", "prev_close"}


class _Model(BaseModel):
    model_config = ConfigDict(extra="ignore")


class Element(_Model):
    type: ElementType
    enabled: bool = True
    options: dict[str, Any] = Field(default_factory=dict)


def default_template() -> list[Element]:
    return [
        Element(
            type=t,  # type: ignore[arg-type]
            enabled=t in _DEFAULT_ENABLED,
            options=dict(ELEMENT_DEFAULT_OPTIONS[t]),
        )
        for t in ELEMENT_ORDER
    ]


class PriceLimit(_Model):
    id: str
    direction: Literal["above", "below"]
    level: float = Field(gt=0)
    repeat: bool = False
    margin_pct: float = Field(default=0.5, ge=0, le=20)
    armed: bool = True


class Stock(_Model):
    id: str
    symbol: str = Field(min_length=1, max_length=32)
    name: str
    elements: list[Element] | None = None  # None = use the settings template
    limits: list[PriceLimit] = Field(default_factory=list)


class Display(_Model):
    mode: Literal["rows", "grid"] = "rows"
    rows_per_page: int = Field(default=5, ge=1, le=8)
    page_seconds: int = Field(default=10, ge=3, le=120)


class Refresh(_Model):
    open_s: int = Field(default=60, ge=30, le=3600)
    closed_s: int = Field(default=900, ge=60, le=86400)


_HHMM = r"^([01]\d|2[0-3]):[0-5]\d$"


class NightWindow(_Model):
    start: str = Field(default="23:00", pattern=_HHMM)
    end: str = Field(default="07:00", pattern=_HHMM)


class Night(_Model):
    enabled: bool = False
    action: Literal["dim", "off"] = "off"
    weekday: NightWindow = Field(default_factory=NightWindow)
    weekend: NightWindow = Field(default_factory=lambda: NightWindow(start="23:00", end="09:00"))


class Settings(_Model):
    schema_version: int = 1
    stocks: list[Stock] = Field(default_factory=list, max_length=16)
    template: list[Element] = Field(default_factory=default_template)
    display: Display = Field(default_factory=Display)
    refresh: Refresh = Field(default_factory=Refresh)
    timezone: str = "Europe/Stockholm"
    night: Night = Field(default_factory=Night)
    wifi_country: str = Field(default="SE", pattern=r"^[A-Z]{2}$")

    @field_validator("timezone")
    @classmethod
    def _tz_loads(cls, v: str) -> str:
        try:
            ZoneInfo(v)
        except Exception as e:  # ZoneInfoNotFoundError, ValueError for malformed keys
            raise ValueError(f"unknown timezone: {v!r}") from e
        return v

    @model_validator(mode="after")
    def _unique_stock_ids(self) -> "Settings":
        ids = [s.id for s in self.stocks]
        if len(ids) != len(set(ids)):
            raise ValueError("stock ids must be unique")
        return self


def elements_for(settings: Settings, stock: Stock) -> list[Element]:
    return settings.template if stock.elements is None else stock.elements


def preserve_backend_state(incoming: Settings, current: Settings) -> Settings:
    """The backend owns `limit.armed` (the alert engine flips it) and `wifi_country` (only
    PUT /api/wifi/country changes it, since it must also be applied); a client PUT carries a
    snapshot that may predate either. Existing limits (same stock id and limit id) keep the
    stored value, new limits keep what the client sent. Returns a new Settings; inputs are
    untouched."""
    armed = {(s.id, lim.id): lim.armed for s in current.stocks for lim in s.limits}
    stocks = [
        s.model_copy(
            update={
                "limits": [
                    lim.model_copy(update={"armed": armed.get((s.id, lim.id), lim.armed)}) for lim in s.limits
                ]
            }
        )
        for s in incoming.stocks
    ]
    return incoming.model_copy(update={"stocks": stocks, "wifi_country": current.wifi_country})


CURRENT_SCHEMA_VERSION = 1


def migrate(raw: dict) -> dict:
    """Bring an old settings dict up to the current schema. v1 is current, so nothing to do yet."""
    version = raw.get("schema_version", 1)
    if not isinstance(version, int) or isinstance(version, bool):
        raise ValueError(f"invalid schema_version: {version!r}")
    if version > CURRENT_SCHEMA_VERSION:
        # Never guess at a newer layout; the store treats this like an unreadable file
        # and leaves it untouched on disk.
        raise ValueError(f"settings schema_version {version} is newer than supported")
    return raw
