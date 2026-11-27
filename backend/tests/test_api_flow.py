"""HTTP 层集成测试：FastAPI 路由 + 内存 SQLite + 桩 Redis。"""
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool


class FakeBroker:
    def ping(self):
        return True


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setenv('DATABASE_URL', 'sqlite://')
    monkeypatch.setenv('REDIS_URL', 'redis://localhost:6379/0')
    monkeypatch.setenv('JWT_SECRET', 'test-secret')
    monkeypatch.setenv('SEED_DEMO', 'false')

    import core.db as db
    import core.queueing as queueing
    test_engine = create_engine('sqlite://', connect_args={'check_same_thread': False},
                                poolclass=StaticPool)
    # 必须在导入 core.app 前替换 engine，使模块级引用与事务都指向内存库。
    monkeypatch.setattr(db, 'engine', test_engine)
    monkeypatch.setattr(queueing, 'broker', FakeBroker())

    from core.app import app  # noqa: F401  导入即注册路由与表
    from core.records import insert
    from domain.rescan_slots_model import rescan_slots

    # 内存 SQLite 跨连接不共享，先用同一 StaticPool 引擎建表。
    db.metadata.create_all(test_engine)

    with TestClient(app) as client:
        with test_engine.begin() as conn:
            insert(conn, rescan_slots, code='RS-A', check_ref='QC-A', bench='ST-CR',
                   day=date(2026, 11, 27).isoformat(), begin_at=600, finish_at=660,
                   pages=[1, 2], estimate=2.0, state='已预约', token='tok-a')
            insert(conn, rescan_slots, code='RS-B', check_ref='QC-B', bench='ST-CR',
                   day=date(2026, 11, 27).isoformat(), begin_at=660, finish_at=700,
                   pages=[3], estimate=1.0, state='已预约', token='tok-b')

        def login(role):
            resp = client.post('/auth/login', json={'email': f'{role}@demo.test',
                                                     'password': 'DemoC0de!2026'})
            return {'Authorization': 'Bearer ' + resp.json()['token']}

        client.login = login
        yield client

def _batch(client, headers, code='BAT-A', slot='RS-A', assets=None, candidates=None):
    assets = assets or ['IMG-A', 'IMG-B']
    candidates = candidates or {1: {'IMG-A': 0.9, 'IMG-B': 0.2},
                                2: {'IMG-A': 0.3, 'IMG-B': 0.8}}
    return client.post('/rescan_batches/receive-batch',
                       headers=headers, json={'code': code, 'slot': slot,
                                              'assets': assets, 'candidates': candidates})


def test_full_flow_over_http_and_role_guard(client):
    viewer = client.login('viewer')
    # viewer 不能接收图档
    assert _batch(client, viewer).status_code == 403

    operator = client.login('operator')
    resp = _batch(client, operator)
    assert resp.status_code == 200, resp.text
    wb = resp.json()['workbook']
    assert wb['state'] == '可签收'

    # 列表接口可读
    assert client.get('/asset_suggestions', headers=operator).status_code == 200
    assert client.get('/rescan_batches', headers=operator).status_code == 200

    reviewer = client.login('reviewer')
    # operator 不能签收
    bad = client.post('/page_receipts/accept-pages', headers=operator, json={
        'code': 'RC-A', 'slot': 'RS-A', 'suggestion': wb['code'],
        'mapped_pages': [{'page': 1, 'asset': 'IMG-A'}, {'page': 2, 'asset': 'IMG-B'}]})
    assert bad.status_code == 403

    ok = client.post('/page_receipts/accept-pages', headers=reviewer, json={
        'code': 'RC-A', 'slot': 'RS-A', 'suggestion': wb['code'],
        'mapped_pages': [{'page': 1, 'asset': 'IMG-A'}, {'page': 2, 'asset': 'IMG-B'}]})
    assert ok.status_code == 200, ok.text
    receipts = client.get('/page_receipts', headers=reviewer).json()
    assert receipts[0]['suggestion'] == wb['code']


def test_tie_lock_then_signoff_over_http(client):
    reviewer = client.login('reviewer')
    resp = _batch(client, reviewer, code='BAT-T', assets=['IMG-A', 'IMG-B'],
                  candidates={1: {'IMG-A': 0.5, 'IMG-B': 0.5},
                              2: {'IMG-A': 0.5, 'IMG-B': 0.5}})
    wb = resp.json()['workbook']
    assert wb['state'] == '待复核'

    # 未配齐直接签收被拒
    rejected = client.post('/page_receipts/accept-pages', headers=reviewer, json={
        'code': 'RC-T', 'slot': 'RS-A', 'suggestion': wb['code'],
        'mapped_pages': [{'page': 1, 'asset': 'IMG-A'}, {'page': 2, 'asset': 'IMG-B'}]})
    assert rejected.status_code == 409 and '配齐' in rejected.json()['detail']

    locked = client.post('/asset_suggestions/lock-match', headers=reviewer,
                         json={'code': wb['code'], 'page': 1, 'asset': 'IMG-A'})
    assert locked.status_code == 200
    wb2 = locked.json()
    assert wb2['state'] == '可签收'

    ok = client.post('/page_receipts/accept-pages', headers=reviewer, json={
        'code': 'RC-T', 'slot': 'RS-A', 'suggestion': wb2['code'],
        'mapped_pages': [{'page': 1, 'asset': 'IMG-A'}, {'page': 2, 'asset': 'IMG-B'}]})
    assert ok.status_code == 200, ok.text


def test_stale_workbook_rejected_over_http(client):
    reviewer = client.login('reviewer')
    wb1 = _batch(client, reviewer, code='BAT-S1',
                 assets=['IMG-A', 'IMG-B'],
                 candidates={1: {'IMG-A': 0.9, 'IMG-B': 0.2},
                             2: {'IMG-A': 0.3, 'IMG-B': 0.8}}).json()['workbook']
    _batch(client, reviewer, code='BAT-S2',
           assets=['IMG-A', 'IMG-C'],
           candidates={1: {'IMG-A': 0.7, 'IMG-C': 0.1},
                       2: {'IMG-A': 0.2, 'IMG-C': 0.9}})
    resp = client.post('/page_receipts/accept-pages', headers=reviewer, json={
        'code': 'RC-S', 'slot': 'RS-A', 'suggestion': wb1['code'],
        'mapped_pages': [{'page': 1, 'asset': 'IMG-A'}, {'page': 2, 'asset': 'IMG-B'}]})
    assert resp.status_code == 409 and '作废' in resp.json()['detail']


def test_collision_over_http_second_order_rematches(client):
    reviewer = client.login('reviewer')
    wb_a = _batch(client, reviewer, code='BAT-CA', slot='RS-A',
                  assets=['IMG-X', 'IMG-Y'],
                  candidates={1: {'IMG-X': 0.9, 'IMG-Y': 0.4},
                              2: {'IMG-X': 0.2, 'IMG-Y': 0.8}}).json()['workbook']
    wb_b = _batch(client, reviewer, code='BAT-CB', slot='RS-B',
                  assets=['IMG-X', 'IMG-Z'],
                  candidates={3: {'IMG-X': 0.8, 'IMG-Z': 0.5}}).json()['workbook']

    client.post('/page_receipts/accept-pages', headers=reviewer, json={
        'code': 'RC-CA', 'slot': 'RS-A', 'suggestion': wb_a['code'],
        'mapped_pages': [{'page': 1, 'asset': 'IMG-X'}, {'page': 2, 'asset': 'IMG-Y'}]})

    clash = client.post('/page_receipts/accept-pages', headers=reviewer, json={
        'code': 'RC-CB', 'slot': 'RS-B', 'suggestion': wb_b['code'],
        'mapped_pages': [{'page': 3, 'asset': 'IMG-X'}]})
    assert clash.status_code == 409

    rematched = client.post('/asset_suggestions/rematch', headers=reviewer,
                            json={'code': wb_b['code']})
    wb_b2 = rematched.json()
    pair = next(p for p in wb_b2['suggestion']['pairs'] if p['page'] == 3)
    assert pair['asset'] == 'IMG-Z'

    ok = client.post('/page_receipts/accept-pages', headers=reviewer, json={
        'code': 'RC-CB', 'slot': 'RS-B', 'suggestion': wb_b2['code'],
        'mapped_pages': [{'page': 3, 'asset': 'IMG-Z'}]})
    assert ok.status_code == 200, ok.text


def test_invalid_probability_rejected_over_http(client):
    reviewer = client.login('reviewer')
    resp = _batch(client, reviewer, code='BAT-BAD',
                  candidates={1: {'IMG-A': 1.5, 'IMG-B': 0.2},
                              2: {'IMG-A': 0.3, 'IMG-B': 0.8}})
    assert resp.status_code == 409 and '概率' in resp.json()['detail']


def test_unauthenticated_request_rejected(client):
    assert client.get('/asset_suggestions').status_code == 401
