import re
from datetime import date, datetime
from enum import Enum
from typing import Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from pydantic import BaseModel, ConfigDict, Field, field_validator

MAX_AMOUNT_PAISE = 1_000_000_000  # Rs 1 crore; anything above is almost certainly a typo
HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
E164 = re.compile(r"^\+[1-9]\d{9,14}$")


class Category(str, Enum):
    cook = "cook"; cleaner = "cleaner"; driver = "driver"; dog_walker = "dog_walker"
    rent = "rent"; electricity = "electricity"; other = "other"


class Channel(str, Enum):
    push = "push"; sms = "sms"; whatsapp = "whatsapp"


def _check_tz(v: str) -> str:
    try:
        ZoneInfo(v)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise ValueError("unknown IANA timezone, e.g. 'Asia/Kolkata'")
    return v


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)  # typos in field names -> 422


class UserCreate(_Strict):
    phone: str
    tz: str = "Asia/Kolkata"
    _p = field_validator("phone")(lambda cls, v: v if E164.match(v) else (_ for _ in ()).throw(
        ValueError("phone must be E.164, e.g. +919876543210")))
    _t = field_validator("tz")(lambda cls, v: _check_tz(v))


class ReminderBase(_Strict):
    title: str = Field(min_length=1, max_length=80)
    category: Category
    payee_name: Optional[str] = Field(default=None, max_length=80)
    amount_paise: Optional[int] = Field(default=None, ge=0, le=MAX_AMOUNT_PAISE)
    due_day: int = Field(ge=1, le=31)
    days_before: int = Field(default=1, ge=0, le=7)
    notify_time: str = "09:00"
    tz: Optional[str] = None
    channel: Channel = Channel.push

    @field_validator("notify_time")
    @classmethod
    def _nt(cls, v):
        if not HHMM.match(v):
            raise ValueError("notify_time must be HH:MM (24h)")
        return v

    @field_validator("tz")
    @classmethod
    def _tz(cls, v):
        return v if v is None else _check_tz(v)


class ReminderCreate(ReminderBase):
    pass


class ReminderPatch(_Strict):
    version: int = Field(ge=1)               # required: the version the client last saw
    title: Optional[str] = Field(default=None, min_length=1, max_length=80)
    category: Optional[Category] = None
    payee_name: Optional[str] = Field(default=None, max_length=80)
    amount_paise: Optional[int] = Field(default=None, ge=0, le=MAX_AMOUNT_PAISE)
    due_day: Optional[int] = Field(default=None, ge=1, le=31)
    days_before: Optional[int] = Field(default=None, ge=0, le=7)
    notify_time: Optional[str] = None
    tz: Optional[str] = None
    channel: Optional[Channel] = None
    active: Optional[bool] = None

    _nt = field_validator("notify_time")(lambda cls, v: v if v is None or HHMM.match(v) else (_ for _ in ()).throw(
        ValueError("notify_time must be HH:MM (24h)")))
    _tz = field_validator("tz")(lambda cls, v: v if v is None else _check_tz(v))


class ReminderOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int; title: str; category: str; payee_name: Optional[str]
    amount_paise: Optional[int]; due_day: int; days_before: int; notify_time: str
    tz: str; channel: str; active: bool; next_due_date: Optional[date]
    next_fire_at: Optional[datetime]; version: int


class PaymentCreate(_Strict):
    due_date: date
    amount_paise: Optional[int] = Field(default=None, ge=0, le=MAX_AMOUNT_PAISE)


class Page(BaseModel):
    items: list
    next_cursor: Optional[int] = None
