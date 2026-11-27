from contextlib import asynccontextmanager
import logging

from fastapi import Depends, FastAPI
from sqlalchemy import text

from core import auth
from core import db as db_module
from core.db import metadata, transaction
from core.config import SEED_DEMO
from core.middleware import install
from core.queueing import broker, view
from domain import rescan_matching_model as matching_tables
from domain.routes import routers
from scripts.seed_demo import seed

# 启动期自检：新业务表已登记到共享 metadata。
for _table in (matching_tables.rescan_batches, matching_tables.asset_suggestions,
               matching_tables.claimed_assets):
    assert _table.name in metadata.tables


def _migrate():
    """对已存在的库做幂等的轻量结构补齐（create_all 不改既有表）。"""
    engine = db_module.engine
    with engine.begin() as conn:
        if engine.dialect.name == 'mysql':
            rows = conn.execute(text(
                "SELECT table_name, column_name FROM information_schema.columns "
                "WHERE table_schema = DATABASE() AND table_name = 'page_receipts'"))
        else:
            rows = conn.execute(text("PRAGMA table_info(page_receipts)"))
        cols = {row[1] for row in rows}
        if cols and 'suggestion' not in cols:
            conn.execute(text(
                "ALTER TABLE page_receipts ADD COLUMN suggestion VARCHAR(64) NULL"))


@asynccontextmanager
async def lifespan(app):
    metadata.create_all(db_module.engine)
    try:
        _migrate()
    except Exception:
        logging.getLogger('uvicorn.error').exception('lightweight migration failed')
    if SEED_DEMO:
        try:
            seed()
        except Exception:
            logging.getLogger('uvicorn.error').exception('demo seed failed')
    yield

app = FastAPI(lifespan=lifespan)
install(app)
app.include_router(auth.router)
for router in routers:
    app.include_router(router)

@app.get('/health')
def health():
    with transaction() as conn:
        conn.execute(text('SELECT 1'))
    return {'ok': bool(broker.ping())}

@app.get('/compute/{token}')
def compute(token: str, user=Depends(auth.actor)):
    return view(user, token)
