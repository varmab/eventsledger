from datetime import timezone
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import case, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .database import get_db
from .models import Event
from .schemas import EventCreate, EventOut, BalanceOut, EventListOut

router = APIRouter()


@router.post("/events", response_model=EventOut)
def create_event(payload: EventCreate, response: Response, db: Session = Depends(get_db)):
    existing = db.query(Event).filter(Event.eventId == payload.eventId).first()
    if existing is not None:
        response.status_code = status.HTTP_200_OK
        return EventOut.model_validate(existing)

    timestamp = payload.eventTimestamp
    if timestamp.tzinfo is not None:
        timestamp = timestamp.astimezone(timezone.utc).replace(tzinfo=None)

    event = Event(
        eventId=payload.eventId,
        accountId=payload.accountId,
        type=payload.type,
        amount=payload.amount,
        currency=payload.currency,
        eventTimestamp=timestamp,
        event_metadata=payload.metadata,
    )

    try:
        db.add(event)
        db.commit()
    except IntegrityError:
        # Another transaction inserted the same eventId between our SELECT and
        # INSERT. The PK constraint protects us; rehydrate and return idempotently.
        db.rollback()
        winner = db.query(Event).filter(Event.eventId == payload.eventId).first()
        if winner is None:
            raise HTTPException(
                status_code=409,
                detail="Conflict creating event",
            )
        response.status_code = status.HTTP_200_OK
        return EventOut.model_validate(winner)

    db.refresh(event)
    response.status_code = status.HTTP_201_CREATED
    return EventOut.model_validate(event)


@router.get("/events/{event_id}", response_model=EventOut)
def get_event(event_id: str, db: Session = Depends(get_db)):
    event = db.query(Event).filter(Event.eventId == event_id).first()
    if event is None:
        raise HTTPException(status_code=404, detail=f"Event '{event_id}' not found")
    return EventOut.model_validate(event)


@router.get("/events", response_model=EventListOut)
def list_events(
    account: Optional[str] = Query(None, description="Account ID to filter by"),
    limit: int = Query(50, ge=1, le=200, description="Max items to return (1-200)"),
    offset: int = Query(0, ge=0, description="Number of items to skip"),
    db: Session = Depends(get_db),
):
    if not account:
        raise HTTPException(
            status_code=400, detail="Query parameter 'account' is required"
        )

    base_query = db.query(Event).filter(Event.accountId == account)
    total = base_query.with_entities(func.count(Event.eventId)).scalar() or 0

    events = (
        base_query.order_by(Event.eventTimestamp.asc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    return EventListOut(
        items=[EventOut.model_validate(e) for e in events],
        total=int(total),
        limit=limit,
        offset=offset,
    )


@router.get("/accounts/{account_id}/balance", response_model=BalanceOut)
def get_balance(account_id: str, db: Session = Depends(get_db)):
    signed_amount = case(
        (Event.type == "CREDIT", Event.amount),
        (Event.type == "DEBIT", -Event.amount),
        else_=0,
    )
    total = (
        db.query(func.coalesce(func.sum(signed_amount), 0.0))
        .filter(Event.accountId == account_id)
        .scalar()
    )

    currency_row = (
        db.query(Event.currency)
        .filter(Event.accountId == account_id)
        .order_by(Event.eventTimestamp.desc())
        .first()
    )
    currency = currency_row[0] if currency_row else None

    return BalanceOut(accountId=account_id, balance=float(total or 0.0), currency=currency)
