from datetime import datetime
from typing import Optional, Literal, Any
from pydantic import BaseModel, Field, ConfigDict, field_serializer


class EventCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    eventId: str = Field(..., min_length=1)
    accountId: str = Field(..., min_length=1)
    type: Literal["CREDIT", "DEBIT"]
    amount: float = Field(..., gt=0)
    currency: str = Field(..., min_length=1)
    eventTimestamp: datetime
    metadata: Optional[dict[str, Any]] = None


class EventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    eventId: str
    accountId: str
    type: str
    amount: float
    currency: str
    eventTimestamp: datetime
    metadata: Optional[dict[str, Any]] = Field(
        default=None,
        validation_alias="event_metadata",
    )

    @field_serializer("eventTimestamp")
    def serialize_timestamp(self, value: datetime) -> str:
        if value.tzinfo is None:
            return value.isoformat() + "Z"
        return value.isoformat()


class BalanceOut(BaseModel):
    accountId: str
    balance: float
    currency: Optional[str] = None


class EventListOut(BaseModel):
    items: list[EventOut]
    total: int
    limit: int
    offset: int
