from sqlalchemy import CheckConstraint, Column, DateTime, Float, ForeignKey, Integer, JSON, String, Table, UniqueConstraint

from core.db import metadata


# 返扫机交来的新图图档：没有页号，只有图号与各候选页识别概率。
# 同一值班单每次交图产生一个新版本；图档更新后 checksum 变化，旧建议作废。
rescan_batches = Table('rescan_batches', metadata,
    Column('code', String(64), primary_key=True),
    Column('slot', String(64), ForeignKey('rescan_slots.code'), nullable=False),
    Column('version', Integer, nullable=False),
    Column('checksum', String(64), nullable=False),
    Column('assets', JSON, nullable=False),
    Column('candidates', JSON, nullable=False),
    Column('received_at', DateTime, nullable=False),
    UniqueConstraint('slot', 'version', name='uq_batch_slot_version'),
)


# 交割配对工作簿：一个批次一份，保存人工锁定与引擎对余页的重配建议。
# state:
#   待复核 —— 仍有并列(review)或无候选(manual)页，需复核员处理；
#   可签收 —— 每页都已锁定或唯一最优自动配对，待签收凭证；
#   已作废 —— 上游图档更新，本工作簿依据的批次不再是最新；
#   已签收 —— 已据此签发逐页交割凭证。
asset_suggestions = Table('asset_suggestions', metadata,
    Column('code', String(64), primary_key=True),
    Column('slot', String(64), ForeignKey('rescan_slots.code'), nullable=False),
    Column('batch', String(64), ForeignKey('rescan_batches.code'), nullable=False, unique=True),
    Column('version', Integer, nullable=False),
    Column('locked', JSON, nullable=False),
    Column('suggestion', JSON, nullable=False),
    Column('joint_probability', Float, nullable=False),
    Column('state', String(160), nullable=False),
    Column('updated_by', String(64), nullable=False),
    CheckConstraint('version>=1'),
    CheckConstraint("state in ('待复核','可签收','已作废','已签收')"),
)


# 图档全局占用：每个图号最多被一张已交割凭证占用。
# 两单同时提交撞同一图时，唯一约束只放行先签收的一单。
claimed_assets = Table('claimed_assets', metadata,
    Column('asset', String(160), primary_key=True),
    Column('receipt', String(64), ForeignKey('page_receipts.code'), nullable=False),
    Column('slot', String(64), ForeignKey('rescan_slots.code'), nullable=False),
    Column('claimed_at', DateTime, nullable=False),
)
