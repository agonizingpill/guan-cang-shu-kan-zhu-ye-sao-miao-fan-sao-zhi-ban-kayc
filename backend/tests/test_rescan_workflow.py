"""端到端业务规则测试：在内存 SQLite 上直接驱动服务层。

覆盖：联合概率最优配对、并列转人工、锁定后余页重配、图档更新作废旧建议
（未变图锁定保留）、撞图先签收者得、配齐才签发凭证。
"""
from datetime import date

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.pool import StaticPool

from core.db import metadata
from core.records import insert, get
from domain import rescan_matching_service as matching
from domain.page_operations import receive_pages
from domain.page_receipts_model import page_receipts
from domain.rescan_matching_model import asset_suggestions, claimed_assets
from domain.rescan_slots_model import rescan_slots
from domain.rescan_matching_schemas import LockMatch, ReceiveBatch, Rematch
from domain.page_receipts_schemas import AcceptPages


@pytest.fixture()
def conn():
    engine = create_engine('sqlite://', connect_args={'check_same_thread': False},
                           poolclass=StaticPool)
    metadata.create_all(engine)
    with engine.begin() as c:
        yield c


REVIEWER = {'sub': 'reviewer@demo.test', 'role': 'reviewer'}
OPERATOR = {'sub': 'operator@demo.test', 'role': 'operator'}


def _slot(c, code='RS-A', pages=(1, 2), state='已预约'):
    insert(c, rescan_slots, code=code, check_ref='QC-' + code[-1], bench='ST-CR',
           day=date(2026, 11, 27).isoformat(), begin_at=600, finish_at=660,
           pages=list(pages), estimate=float(len(pages)), state=state,
           token='tok-' + code)


def _wb(c, slot='RS-A'):
    row = c.execute(select(asset_suggestions).where(
        asset_suggestions.c.slot == slot).order_by(
        asset_suggestions.c.version.desc())).mappings().first()
    return dict(row)


def test_unique_optimal_matches_and_signs_off(conn):
    _slot(conn)
    out = matching.receive_batch(conn, OPERATOR, ReceiveBatch(
        code='BAT-001', slot='RS-A', assets=['IMG-A', 'IMG-B'],
        candidates={1: {'IMG-A': 0.9, 'IMG-B': 0.2},
                    2: {'IMG-A': 0.3, 'IMG-B': 0.8}}))
    wb = out['workbook']
    assert wb['state'] == '可签收'
    pairs = {p['page']: (p['asset'], p['status']) for p in wb['suggestion']['pairs']}
    assert pairs == {1: ('IMG-A', 'auto'), 2: ('IMG-B', 'auto')}

    receipt = receive_pages(conn, REVIEWER, AcceptPages(
        code='RC-001', slot='RS-A', suggestion=wb['code'],
        mapped_pages=[{'page': 1, 'asset': 'IMG-A'},
                      {'page': 2, 'asset': 'IMG-B'}]))
    assert receipt['receipt_hash']
    assert get(conn, rescan_slots, 'RS-A')['state'] == '已交割'
    assert get(conn, asset_suggestions, wb['code'])['state'] == '已签收'
    assert {r[0] for r in conn.execute(select(claimed_assets.c.asset))} == {'IMG-A', 'IMG-B'}


def test_tie_goes_to_review_and_blocks_signoff_until_locked(conn):
    _slot(conn)
    wb = matching.receive_batch(conn, OPERATOR, ReceiveBatch(
        code='BAT-002', slot='RS-A', assets=['IMG-A', 'IMG-B'],
        candidates={1: {'IMG-A': 0.5, 'IMG-B': 0.5},
                    2: {'IMG-A': 0.5, 'IMG-B': 0.5}}))['workbook']
    assert wb['state'] == '待复核'
    assert set(wb['suggestion']['pending_pages']) == {1, 2}

    with pytest.raises(Exception) as exc:
        receive_pages(conn, REVIEWER, AcceptPages(
            code='RC-002', slot='RS-A', suggestion=wb['code'],
            mapped_pages=[{'page': 1, 'asset': 'IMG-A'},
                          {'page': 2, 'asset': 'IMG-B'}]))
    assert '配齐' in str(exc.value.detail)

    # 复核员锁定 1-IMG-A，余页 2 重配到 IMG-B
    wb2 = matching.lock_match(conn, REVIEWER, LockMatch(
        code=wb['code'], page=1, asset='IMG-A'))
    assert wb2['state'] == '可签收'
    pairs = {p['page']: (p['asset'], p['status']) for p in wb2['suggestion']['pairs']}
    assert pairs[1] == ('IMG-A', 'locked')
    assert pairs[2][0] == 'IMG-B' and pairs[2][1] == 'auto'

    receive_pages(conn, REVIEWER, AcceptPages(
        code='RC-002', slot='RS-A', suggestion=wb2['code'],
        mapped_pages=[{'page': 1, 'asset': 'IMG-A'},
                      {'page': 2, 'asset': 'IMG-B'}]))
    assert get(conn, rescan_slots, 'RS-A')['state'] == '已交割'


def test_batch_update_voids_old_workbook_and_rejects_stale_signoff(conn):
    _slot(conn)
    wb1 = matching.receive_batch(conn, OPERATOR, ReceiveBatch(
        code='BAT-010', slot='RS-A', assets=['IMG-A', 'IMG-B'],
        candidates={1: {'IMG-A': 0.9, 'IMG-B': 0.2},
                    2: {'IMG-A': 0.3, 'IMG-B': 0.8}}))['workbook']

    # 上游图档更新：新批次到达，旧工作簿作废
    wb2 = matching.receive_batch(conn, OPERATOR, ReceiveBatch(
        code='BAT-011', slot='RS-A', assets=['IMG-A', 'IMG-C'],
        candidates={1: {'IMG-A': 0.7, 'IMG-C': 0.1},
                    2: {'IMG-A': 0.2, 'IMG-C': 0.9}}))['workbook']
    assert get(conn, asset_suggestions, wb1['code'])['state'] == '已作废'
    assert wb2['version'] == 2

    # 拿作废的旧建议签收 -> 退回
    with pytest.raises(Exception) as exc:
        receive_pages(conn, REVIEWER, AcceptPages(
            code='RC-010', slot='RS-A', suggestion=wb1['code'],
            mapped_pages=[{'page': 1, 'asset': 'IMG-A'},
                          {'page': 2, 'asset': 'IMG-B'}]))
    assert '作废' in str(exc.value.detail)


def test_carried_lock_survives_batch_update_when_asset_unchanged(conn):
    _slot(conn)
    wb1 = matching.receive_batch(conn, OPERATOR, ReceiveBatch(
        code='BAT-020', slot='RS-A', assets=['IMG-A', 'IMG-B'],
        candidates={1: {'IMG-A': 0.5, 'IMG-B': 0.5},
                    2: {'IMG-A': 0.5, 'IMG-B': 0.5}}))['workbook']
    matching.lock_match(conn, REVIEWER, LockMatch(
        code=wb1['code'], page=1, asset='IMG-A'))

    # 新批次仍含 IMG-A 且仍给出页 1 的候选 -> 人工锁定保留
    wb2 = matching.receive_batch(conn, OPERATOR, ReceiveBatch(
        code='BAT-021', slot='RS-A', assets=['IMG-A', 'IMG-C'],
        candidates={1: {'IMG-A': 0.6, 'IMG-C': 0.2},
                    2: {'IMG-A': 0.4, 'IMG-C': 0.95}}))['workbook']
    assert wb2['locked'] == {'1': 'IMG-A'} or wb2['locked'] == {1: 'IMG-A'}
    pairs = {p['page']: p['status'] for p in wb2['suggestion']['pairs']}
    assert pairs[1] == 'locked'


def test_carried_lock_dropped_when_asset_disappears(conn):
    _slot(conn)
    wb1 = matching.receive_batch(conn, OPERATOR, ReceiveBatch(
        code='BAT-030', slot='RS-A', assets=['IMG-A', 'IMG-B'],
        candidates={1: {'IMG-A': 0.9, 'IMG-B': 0.2},
                    2: {'IMG-A': 0.3, 'IMG-B': 0.8}}))['workbook']
    matching.lock_match(conn, REVIEWER, LockMatch(
        code=wb1['code'], page=1, asset='IMG-A'))
    # 新批次不再包含 IMG-A -> 锁定不保留，重新配对
    wb2 = matching.receive_batch(conn, OPERATOR, ReceiveBatch(
        code='BAT-031', slot='RS-A', assets=['IMG-B', 'IMG-C'],
        candidates={1: {'IMG-B': 0.7, 'IMG-C': 0.1},
                    2: {'IMG-B': 0.2, 'IMG-C': 0.9}}))['workbook']
    assert not wb2['locked']
    assert all(not p['locked'] for p in wb2['suggestion']['pairs'])


def _signoff(c, slot, wb, receipt_code, chosen):
    return receive_pages(c, REVIEWER, AcceptPages(
        code=receipt_code, slot=slot, suggestion=wb['code'],
        mapped_pages=[{'page': p, 'asset': a} for p, a in sorted(chosen.items())]))


def test_two_slots_collide_first_signoff_keeps_asset(conn):
    _slot(conn, 'RS-A', pages=(1,))
    _slot(conn, 'RS-B', pages=(3,))
    # 两个单的图档都含同一张图 IMG-X
    wb_a = matching.receive_batch(conn, OPERATOR, ReceiveBatch(
        code='BAT-A', slot='RS-A', assets=['IMG-X', 'IMG-Y'],
        candidates={1: {'IMG-X': 0.9, 'IMG-Y': 0.4}}))['workbook']
    wb_b = matching.receive_batch(conn, OPERATOR, ReceiveBatch(
        code='BAT-B', slot='RS-B', assets=['IMG-X', 'IMG-Z'],
        candidates={3: {'IMG-X': 0.8, 'IMG-Z': 0.5}}))['workbook']

    # A 先签收，占走 IMG-X
    _signoff(conn, 'RS-A', wb_a, 'RC-A', {1: 'IMG-X'})
    assert conn.execute(select(claimed_assets.c.slot).where(
        claimed_assets.c.asset == 'IMG-X')).scalar() == 'RS-A'

    # B 仍拿 IMG-X 签收 -> 撞图，整单退回（唯一约束冲突）
    with pytest.raises(Exception):
        _signoff(conn, 'RS-B', wb_b, 'RC-B', {3: 'IMG-X'})
    assert conn.execute(select(page_receipts.c.code).where(
        page_receipts.c.code == 'RC-B')).scalar() is None
    assert get(conn, rescan_slots, 'RS-B')['state'] == '已预约'

    # B 剔除 IMG-X 重配：该图已被占用，工作簿自动改用 IMG-Z
    wb_b2 = matching.rematch(conn, REVIEWER, Rematch(code=wb_b['code']))
    pair = next(p for p in wb_b2['suggestion']['pairs'] if p['page'] == 3)
    assert pair['asset'] == 'IMG-Z' and pair['status'] == 'auto'
    _signoff(conn, 'RS-B', wb_b2, 'RC-B', {3: 'IMG-Z'})
    assert get(conn, rescan_slots, 'RS-B')['state'] == '已交割'


def test_incomplete_mapping_rejected(conn):
    _slot(conn, pages=(1, 2))
    wb = matching.receive_batch(conn, OPERATOR, ReceiveBatch(
        code='BAT-040', slot='RS-A', assets=['IMG-A'],
        candidates={1: {'IMG-A': 0.9}}))['workbook']
    assert wb['state'] == '待复核'  # 页 2 无候选
    with pytest.raises(Exception) as exc:
        receive_pages(conn, REVIEWER, AcceptPages(
            code='RC-040', slot='RS-A', suggestion=wb['code'],
            mapped_pages=[{'page': 1, 'asset': 'IMG-A'}]))
    assert '完整匹配' in str(exc.value.detail)


def test_candidate_probability_validated(conn):
    _slot(conn)
    with pytest.raises(Exception) as exc:
        matching.receive_batch(conn, OPERATOR, ReceiveBatch(
            code='BAT-050', slot='RS-A', assets=['IMG-A', 'IMG-B'],
            candidates={1: {'IMG-A': 1.5, 'IMG-B': 0.2},
                        2: {'IMG-A': 0.3, 'IMG-B': 0.8}}))
    assert '概率' in str(exc.value.detail)


def test_batch_for_delivered_slot_rejected(conn):
    _slot(conn, state='已交割')
    with pytest.raises(Exception) as exc:
        matching.receive_batch(conn, OPERATOR, ReceiveBatch(
            code='BAT-060', slot='RS-A', assets=['IMG-A'],
            candidates={1: {'IMG-A': 0.9}, 2: {'IMG-A': 0.8}}))
    assert '已交割' in str(exc.value.detail)


def test_locking_same_asset_for_two_pages_rejected(conn):
    _slot(conn)
    wb = matching.receive_batch(conn, OPERATOR, ReceiveBatch(
        code='BAT-070', slot='RS-A', assets=['IMG-A', 'IMG-B'],
        candidates={1: {'IMG-A': 0.9, 'IMG-B': 0.2},
                    2: {'IMG-A': 0.3, 'IMG-B': 0.8}}))['workbook']
    matching.lock_match(conn, REVIEWER, LockMatch(
        code=wb['code'], page=1, asset='IMG-A'))
    # 再把页 2 也锁到 IMG-A -> 违反一对一
    with pytest.raises(Exception) as exc:
        matching.lock_match(conn, REVIEWER, LockMatch(
            code=wb['code'], page=2, asset='IMG-A'))
    assert '一对一' in str(exc.value.detail)


def test_relocking_same_page_to_another_asset_allowed(conn):
    _slot(conn)
    wb = matching.receive_batch(conn, OPERATOR, ReceiveBatch(
        code='BAT-071', slot='RS-A', assets=['IMG-A', 'IMG-B'],
        candidates={1: {'IMG-A': 0.9, 'IMG-B': 0.2},
                    2: {'IMG-A': 0.3, 'IMG-B': 0.8}}))['workbook']
    matching.lock_match(conn, REVIEWER, LockMatch(
        code=wb['code'], page=1, asset='IMG-A'))
    # 同一页改配另一张图是允许的
    wb2 = matching.lock_match(conn, REVIEWER, LockMatch(
        code=wb['code'], page=1, asset='IMG-B'))
    assert wb2['locked'] in ({'1': 'IMG-B'}, {1: 'IMG-B'})
