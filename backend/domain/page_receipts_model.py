from sqlalchemy import Boolean, CheckConstraint, Column, Float, ForeignKey, Integer, JSON, String, Table

from core.db import metadata


page_receipts = Table('page_receipts', metadata,
    Column('code', String(64), primary_key=True),
    Column('slot', String(64), ForeignKey('rescan_slots.code'), nullable=False, unique=True),
    # 据以签收的配对工作簿；服务层强制每张凭证都引用一份可签收的工作簿。
    Column('suggestion', String(64), ForeignKey('asset_suggestions.code'), nullable=True),
    Column('mapped_pages', JSON, nullable=False),
    Column('checked_by', String(64), nullable=False),
    Column('receipt_hash', String(64), nullable=False),
)
