"""新图与待返扫页的一对一配对引擎。

返扫机交来的新图没有页号，只有图号与每个候选页的识别概率。
本模块按联合概率（概率乘积，等价于对数概率之和）求最大权一对一配对：

* 能完整配齐时给出总联合概率最高的配对；
* 最优配对不唯一（出现并列）时，并列页交人工复核，其余页自动锁定；
* 候选不足以覆盖全部页时，只对可配齐的子集给建议，其余页转人工。

判定“某条边是否出现在至少一个最优配对里”采用等价图（equality graph）
加强连通分量：等价图同一强连通分量内的匹配边与非匹配边可以在保持
最优总权的前提下互换，据此识别并列。
"""
from math import log

EPS = 1e-12
# 候选概率低于该值的边不参与配对，避免零概率拉低联合概率。
MIN_PROB = 1e-9


def _hungarian(cost):
    """矩形费用矩阵的最小权完美匹配（列数 >= 行数）。

    返回 (row_of_col, col_of_row, u, v)：-1 表示该列/行未匹配。
    费用矩阵允许 INF 禁边，但至少存在一个不含禁边的完整匹配。
    """
    n = len(cost)
    m = len(cost[0])
    inf = float('inf')
    u = [0.0] * (n + 1)
    v = [0.0] * (m + 1)
    row_of_col = [-1] * (m + 1)
    way = [0] * (m + 1)
    for i in range(1, n + 1):
        row_of_col[0] = i
        j0 = 0
        minv = [inf] * (m + 1)
        used = [False] * (m + 1)
        while True:
            used[j0] = True
            i0 = row_of_col[j0]
            delta = inf
            j1 = -1
            for j in range(1, m + 1):
                if not used[j]:
                    cur = cost[i0 - 1][j - 1] - u[i0] - v[j]
                    if cur < minv[j]:
                        minv[j] = cur
                        way[j] = j0
                    if minv[j] < delta:
                        delta = minv[j]
                        j1 = j
            for j in range(m + 1):
                if used[j]:
                    u[row_of_col[j]] += delta
                    v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
            if row_of_col[j0] == -1:
                break
        while j0:
            j1 = way[j0]
            row_of_col[j0] = row_of_col[j1]
            j0 = j1
    col_of_row = [-1] * (n + 1)
    for j in range(1, m + 1):
        if row_of_col[j] != -1:
            col_of_row[row_of_col[j]] = j
    return row_of_col, col_of_row, u, v


def _components(vertices, edges):
    """Tarjan 强连通分量。vertices 为节点序列，edges 为邻接表 dict。"""
    index = {}
    low = {}
    stack = []
    on_stack = set()
    counter = 0
    counter_marks = [0]
    comp = {}

    def strong(v):
        nonlocal counter
        index[v] = low[v] = counter
        counter += 1
        stack.append(v)
        on_stack.add(v)
        for w in edges.get(v, ()):
            if w not in index:
                strong(w)
                low[v] = min(low[v], low[w])
            elif w in on_stack:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            mark = counter_marks[0]
            counter_marks[0] += 1
            while True:
                w = stack.pop()
                on_stack.discard(w)
                comp[w] = mark
                if w == v:
                    break

    counter_marks = [0]
    for v in vertices:
        if v not in index:
            strong(v)
    return comp


def suggest_matches(pages, assets, candidates, locked=None):
    """求联合概率最高的一对一配对。

    pages: 待返扫页号列表（顺序固定，作为确定性排序依据）。
    assets: 候选图号列表（顺序固定）。
    candidates: {page: {asset: probability}}，只列识别概率。
    locked: {page: asset} 人工已锁定的配对，锁定页不参与自动配对，
            对应图号也不再进入候选。

    返回 {'pairs': [{'page','asset','probability','locked','status'}],
          'pending_pages': [...], 'joint_probability': float, 'complete': bool}
    status 取 'locked'（人工锁定）、'auto'（唯一最优自动锁定）、
    'review'（并列待复核）或 'manual'（无可用候选，待人工）。
    """
    locked = dict(locked or {})
    used_assets = set(locked.values())
    free_pages = [p for p in pages if p not in locked]
    free_assets = [a for a in assets if a not in used_assets]

    pairs = [{'page': p, 'asset': locked[p], 'probability': None,
              'locked': True, 'status': 'locked'} for p in pages if p in locked]

    prob = {}
    for p in free_pages:
        for a, value in candidates.get(p, {}).items():
            if a in free_assets and value is not None and value >= MIN_PROB:
                prob[(p, a)] = float(value)

    if not free_pages:
        return _assemble(pairs, pages, prob, complete=True)

    n, m = len(free_pages), len(free_assets)
    # 禁边费用取一个有限大值：任何真实边（-log 概率，量级有限）都比它划算，
    # 因而算法先追求最大配对基数（配齐尽量多的页），再在可行配对中最大化
    # 联合概率。匈牙利实现要求列数 >= 行数，图少于页时用哑列补成方阵；
    # 哑列不对应真实图，匹配到哑列的页即无图可配，转人工处理。
    big = sum(abs(-log(v)) for v in prob.values()) + 1e6 if prob else 1e6
    width = max(n, m)
    cost = [[0.0] * width for _ in range(n)]
    for i, p in enumerate(free_pages):
        for j, a in enumerate(free_assets):
            cost[i][j] = -log(prob[(p, a)]) if (p, a) in prob else big
        for j in range(m, width):
            cost[i][j] = big

    _, col_of_row, u, v = _hungarian(cost)
    matched = {}
    for i, p in enumerate(free_pages):
        j = col_of_row[i + 1] - 1
        if j < m and (p, free_assets[j]) in prob:
            matched[p] = free_assets[j]

    chosen_pages = [p for p in free_pages if p in matched]
    pending = [p for p in free_pages if p not in matched]
    if not chosen_pages:
        for p in free_pages:
            pairs.append({'page': p, 'asset': None, 'probability': None,
                          'locked': False, 'status': 'manual'})
        return _assemble(pairs, pages, prob, complete=False, pending_pages=pending)

    # 等价图只在真实（可行）边上建立，用于识别可互换的并列最优。
    # 容差按真实费用的量级缩放，避免禁边的大费用干扰零归约边判定。
    reduced = [[cost[i][j] - u[i + 1] - v[j + 1] for j in range(m)]
               for i in range(n)]
    feasible_costs = [-log(prob[(p, a)]) for (p, a) in prob]
    scale = max((abs(x) for x in feasible_costs), default=1.0)
    tol = max(EPS, scale * 1e-9)

    edges = {}
    for i, p in enumerate(free_pages):
        if p not in matched:
            continue
        for j, a in enumerate(free_assets):
            if (p, a) not in prob:
                continue
            if abs(reduced[i][j]) <= tol:
                if matched[p] == a:
                    # 匹配边：右（图）→ 左（页）
                    edges.setdefault(('a', a), []).append(('p', p))
                else:
                    # 非匹配等价边：左（页）→ 右（图）
                    edges.setdefault(('p', p), []).append(('a', a))
    vertices = [('p', p) for p in chosen_pages] + \
               [('a', a) for a in free_assets if any(
                   matched.get(pp) == a for pp in chosen_pages)]
    comp = _components(vertices, edges)

    for p in chosen_pages:
        a = matched[p]
        ambiguous = any(comp.get(w) == comp.get(('p', p))
                        for w in edges.get(('p', p), ()))
        pairs.append({'page': p, 'asset': a, 'probability': prob[(p, a)],
                      'locked': False,
                      'status': 'review' if ambiguous else 'auto'})
    for p in pending:
        pairs.append({'page': p, 'asset': None, 'probability': None,
                      'locked': False, 'status': 'manual'})
    return _assemble(pairs, pages, prob, complete=not pending,
                     pending_pages=pending)


def _assemble(pairs, pages, prob, complete, pending_pages=None):
    order = {p: i for i, p in enumerate(pages)}
    pairs.sort(key=lambda item: order[item['page']])
    joint = 1.0
    for item in pairs:
        if item['probability'] is not None:
            joint *= item['probability']
    review_pages = [item['page'] for item in pairs if item['status'] == 'review']
    manual_pages = [item['page'] for item in pairs if item['status'] == 'manual']
    return {'pairs': pairs,
            'pending_pages': sorted(set((pending_pages or []) + review_pages + manual_pages),
                                    key=order.get),
            'joint_probability': joint,
            'complete': complete and not review_pages and not manual_pages}
