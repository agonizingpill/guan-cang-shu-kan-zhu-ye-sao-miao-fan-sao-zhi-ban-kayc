"""返扫新图交割配对的业务规则。

规则来源（现场约定）：

* 新图没有页号，只有图号与各候选页的识别概率；系统按联合概率最高的
  一对一配对给建议，最优并列的页交复核员人工定。
* 人工定下的配对锁住，余页重新配对。
* 上游图档更新（同一值班单交来新版本）后，旧建议一律作废；拿来签收会被
  退回；新版本里图号未变的人工配对照旧保留。
* 两单同时提交撞上同一图时，图归先签收的一单，后单剔除该图重新配对。
* 待返扫页全部配齐后，才允许签发逐页交割凭证。
"""
from datetime import datetime, timezone
from hashlib import sha256
import json
from math import isfinite
from re import fullmatch

from sqlalchemy import select

from core.records import get, insert, need, update
from domain.matching import suggest_matches
from domain.rescan_matching_model import (asset_suggestions, claimed_assets,
                                          rescan_batches)
from domain.rescan_slots_model import rescan_slots

CODE_RE = r'[A-Z][A-Z0-9-]{2,63}'


def _check_code(value):
    need(fullmatch(CODE_RE, value) is not None,
         '编号须为 3 到 64 位英文大写、数字或连字符')


def _check_asset(value):
    # 机台图号形态各异，只约束非空与长度，保证可索引、可跨单去重。
    need(isinstance(value, str) and 1 <= len(value) <= 160,
         '图号须为 1 到 160 位非空字符串')


def _canonical(payload):
    return json.dumps(payload, sort_keys=True, ensure_ascii=False,
                      separators=(',', ':')).encode()


def _int_candidates(raw):
    """JSON 回填时对象键是字符串，统一转回整数页号。"""
    return {int(page): {a: float(p) for a, p in row.items()}
            for page, row in (raw or {}).items()}


def _claimed_set(conn):
    return {row[0] for row in conn.execute(select(claimed_assets.c.asset)).all()}


def receive_batch(conn, user, data):
    _check_code(data.code)
    slot = get(conn, rescan_slots, data.slot, lock=True)
    need(slot['state'] == '已预约', '值班单已交割，不再接收新图档')
    need(conn.execute(select(rescan_batches.c.code).where(
        rescan_batches.c.code == data.code)).scalar() is None, '图档批次号已存在')

    assets = data.assets
    need(len(assets) == len(set(assets)), '图号清单不得重复')
    for asset in assets:
        _check_asset(asset)

    candidates = data.candidates
    pages = list(slot['pages'])
    for page, row in candidates.items():
        need(page in pages, f'页 {page} 不在该值班单的待返扫清单内')
        for asset, probability in row.items():
            need(asset in assets, f'图号 {asset} 不在本批交图清单内')
            need(isfinite(probability) and 0.0 <= probability <= 1.0,
                 f'页 {page} 对图 {asset} 的识别概率须在 0 到 1 之间')

    checksum = sha256(_canonical({'assets': assets, 'candidates': candidates})).hexdigest()
    previous = conn.execute(select(rescan_batches.c.version).where(
        rescan_batches.c.slot == slot['code'])).all()
    version = (max((row[0] for row in previous), default=0) + 1)

    # 图档更新：同一值班单此前的工作簿全部作废，不得再据以签收。
    prior = conn.execute(select(asset_suggestions).where(
        asset_suggestions.c.slot == slot['code'],
        asset_suggestions.c.state.in_(('待复核', '可签收'))).with_for_update()).mappings().all()
    carried_locked = {}
    for row in prior:
        conn.execute(asset_suggestions.update().where(
            asset_suggestions.c.code == row['code']).values(state='已作废'))
        if not carried_locked:
            # 未变图的人工配对照留：图号仍在新批次、页仍待配、候选关系仍在。
            for page, asset in (row['locked'] or {}).items():
                page = int(page)
                if (page in pages and asset in assets
                        and asset in candidates.get(page, {})
                        and asset not in _claimed_set(conn)):
                    carried_locked[page] = asset

    batch = insert(conn, rescan_batches, code=data.code, slot=slot['code'], version=version,
                   checksum=checksum, assets=list(assets),
                   candidates={str(p): row for p, row in candidates.items()},
                   received_at=datetime.now(timezone.utc))
    workbook = _build_workbook(conn, slot, batch, carried_locked, user['sub'])
    return {'batch': batch, 'workbook': workbook}


def lock_match(conn, user, data):
    _check_code(data.code)
    workbook = get(conn, asset_suggestions, data.code, lock=True)
    need(workbook['state'] in ('待复核', '可签收'), '工作簿已作废或已签收，不能再改配对')
    slot = get(conn, rescan_slots, workbook['slot'], lock=True)
    need(slot['state'] == '已预约', '值班单已交割，配对已锁定')
    batch = get(conn, rescan_batches, workbook['batch'])
    need(batch['version'] == workbook['version'], '图档已更新，请基于最新工作簿操作')
    need(data.page in slot['pages'], f'页 {data.page} 不在待返扫清单内')
    need(data.asset in batch['assets'], f'图号 {data.asset} 不在当前图档内')
    candidates = _int_candidates(batch['candidates'])
    need(data.asset in candidates.get(data.page, {}),
         '机台未给出该页对这张图的候选概率，不能人工锁定')
    need(data.asset not in _claimed_set(conn), '该图已被其他交割单签收占用')

    locked = {int(p): a for p, a in (workbook['locked'] or {}).items()}
    # 一对一：同一张图不能被两个待返扫页同时锁定（本页改配同一图除外）。
    need(all(a != data.asset or p == data.page for p, a in locked.items()),
         f'图号 {data.asset} 已被另一页锁定，违反一对一配对')
    locked[data.page] = data.asset
    return _build_workbook(conn, slot, batch, locked, user['sub'])


def rematch(conn, user, data):
    workbook = get(conn, asset_suggestions, data.code, lock=True)
    need(workbook['state'] in ('待复核', '可签收'), '工作簿已作废或已签收，不能重配')
    slot = get(conn, rescan_slots, workbook['slot'], lock=True)
    need(slot['state'] == '已预约', '值班单已交割，配对已锁定')
    batch = get(conn, rescan_batches, workbook['batch'])
    locked = {int(p): a for p, a in (workbook['locked'] or {}).items()}
    return _build_workbook(conn, slot, batch, locked, user['sub'])


def _build_workbook(conn, slot, batch, locked, actor):
    """依据锁定与最新图档，对余页重新跑联合概率配对并落库。"""
    assets = list(batch['assets'])
    candidates = _int_candidates(batch['candidates'])
    claimed = _claimed_set(conn)
    # 已被其他单签收的图从候选池剔除，后单自动绕开重配。
    pool = [a for a in assets if a not in claimed]
    result = suggest_matches(list(slot['pages']), pool, candidates, locked=locked)

    locked_pairs = {p: a for p, a in locked.items()}
    state = '可签收' if result['complete'] else '待复核'
    code = f"WB-{slot['code']}-V{batch['version']}"
    payload = dict(code=code, slot=slot['code'], batch=batch['code'],
                   version=batch['version'], locked=locked_pairs,
                   suggestion=result, joint_probability=result['joint_probability'],
                   state=state, updated_by=actor)

    exists = conn.execute(select(asset_suggestions.c.code).where(
        asset_suggestions.c.code == code)).scalar()
    if exists is None:
        insert(conn, asset_suggestions, **payload)
    else:
        update(conn, asset_suggestions, code,
               locked=locked_pairs, suggestion=result,
               joint_probability=result['joint_probability'],
               state=state, updated_by=actor)
    return get(conn, asset_suggestions, code)
