from fastapi import APIRouter, Depends

from core.auth import actor, allow
from core.audit import record
from core.db import transaction
from core.records import scan
from domain import rescan_matching_service as service
from domain.rescan_matching_model import asset_suggestions, rescan_batches
from domain.rescan_matching_schemas import LockMatch, ReceiveBatch, Rematch

router = APIRouter()


@router.get('/rescan_batches')
def list_batches(user=Depends(actor)):
    with transaction() as conn:
        return scan(conn, rescan_batches)


@router.get('/asset_suggestions')
def list_suggestions(user=Depends(actor)):
    with transaction() as conn:
        return scan(conn, asset_suggestions)


@router.post('/rescan_batches/receive-batch')
def receive_batch(data: ReceiveBatch, user=Depends(actor)):
    allow(user, ('operator', 'reviewer'))
    with transaction() as conn:
        output = service.receive_batch(conn, user, data)
        record(conn, user, 'rescan_batches.receive_batch')
        return output


@router.post('/asset_suggestions/lock-match')
def lock_match(data: LockMatch, user=Depends(actor)):
    allow(user, ('reviewer',))
    with transaction() as conn:
        output = service.lock_match(conn, user, data)
        record(conn, user, 'asset_suggestions.lock_match')
        return output


@router.post('/asset_suggestions/rematch')
def rematch(data: Rematch, user=Depends(actor)):
    allow(user, ('reviewer', 'operator'))
    with transaction() as conn:
        output = service.rematch(conn, user, data)
        record(conn, user, 'asset_suggestions.rematch')
        return output
