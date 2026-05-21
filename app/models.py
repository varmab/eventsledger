from sqlalchemy import Column, String, Float, DateTime, JSON, Index
from .database import Base


class Event(Base):
    __tablename__ = "events"

    eventId = Column(String, primary_key=True, index=True)
    accountId = Column(String, nullable=False, index=True)
    type = Column(String, nullable=False)
    amount = Column(Float, nullable=False)
    currency = Column(String, nullable=False)
    eventTimestamp = Column(DateTime, nullable=False, index=True)
    event_metadata = Column("metadata", JSON, nullable=True)

    __table_args__ = (
        Index("ix_account_timestamp", "accountId", "eventTimestamp"),
    )
