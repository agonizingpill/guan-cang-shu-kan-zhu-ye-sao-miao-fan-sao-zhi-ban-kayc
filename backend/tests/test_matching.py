"""配对引擎的确定性用例与暴力枚举校验。"""
import itertools
import math
import random

from domain.matching import suggest_matches


def test_unique_optimal_is_auto():
    r = suggest_matches([1, 2], ['A', 'B'],
                        {1: {'A': 0.9, 'B': 0.2}, 2: {'A': 0.3, 'B': 0.8}})
    assert [(x['page'], x['asset'], x['status']) for x in r['pairs']] == \
        [(1, 'A', 'auto'), (2, 'B', 'auto')]
    assert r['complete'] is True and r['pending_pages'] == []
    assert math.isclose(r['joint_probability'], 0.72)


def test_full_tie_goes_to_review():
    r = suggest_matches([1, 2], ['A', 'B'],
                        {1: {'A': 0.5, 'B': 0.5}, 2: {'A': 0.5, 'B': 0.5}})
    assert all(x['status'] == 'review' for x in r['pairs'])
    assert r['complete'] is False
    assert set(r['pending_pages']) == {1, 2}


def test_partial_tie_keeps_unique_edge_auto():
    cand = {1: {'A': 0.8, 'B': 0.8, 'C': 0.1},
            2: {'A': 0.8, 'B': 0.8, 'C': 0.1},
            3: {'A': 0.1, 'B': 0.1, 'C': 0.9}}
    r = suggest_matches([1, 2, 3], ['A', 'B', 'C'], cand)
    assert {x['page']: x['status'] for x in r['pairs']} == \
        {1: 'review', 2: 'review', 3: 'auto'}


def test_insufficient_assets_leaves_manual_page():
    r = suggest_matches([1, 2], ['A'], {1: {'A': 0.7}, 2: {'A': 0.6}})
    assert {x['page']: x['status'] for x in r['pairs']} == \
        {1: 'auto', 2: 'manual'}
    assert r['pending_pages'] == [2] and r['complete'] is False


def test_locked_pair_removes_asset_and_page():
    r = suggest_matches([1, 2], ['A', 'B'],
                        {1: {'A': 0.9, 'B': 0.2}, 2: {'A': 0.3, 'B': 0.8}},
                        locked={1: 'B'})
    assert {(x['page'], x['asset'], x['status']) for x in r['pairs']} == \
        {(1, 'B', 'locked'), (2, 'A', 'auto')}


def test_surplus_assets_pick_best():
    r = suggest_matches([1], ['A', 'B', 'C'],
                        {1: {'A': 0.5, 'B': 0.9, 'C': 0.1}})
    assert r['pairs'][0]['asset'] == 'B'
    assert r['pairs'][0]['status'] == 'auto'


def test_three_cycle_tie_detected_by_scc():
    cand = {1: {'A': 0.5, 'B': 0.5, 'C': 0.0},
            2: {'A': 0.0, 'B': 0.5, 'C': 0.5},
            3: {'A': 0.5, 'B': 0.0, 'C': 0.5}}
    r = suggest_matches([1, 2, 3], ['A', 'B', 'C'], cand)
    assert all(x['status'] == 'review' for x in r['pairs'])


def test_joint_probability_beats_greedy_individual_pick():
    # 贪心各取最高会选 1-A(0.9)、2-A 撞车；最优联合为 1-B、2-A。
    cand = {1: {'A': 0.9, 'B': 0.6}, 2: {'A': 0.8, 'B': 0.4}}
    r = suggest_matches([1, 2], ['A', 'B'], cand)
    assert {x['page']: x['asset'] for x in r['pairs']} == {1: 'B', 2: 'A'}
    assert math.isclose(r['joint_probability'], 0.48)


def _brute(pages, assets, cand):
    n, m = len(pages), len(assets)
    width = min(n, m)

    def best_for_subset(sub):
        feasible = []
        for perm in itertools.permutations(assets, len(sub)):
            if all(cand[p].get(perm[i], 0.0) > 0 for i, p in enumerate(sub)):
                feasible.append(math.prod(cand[p][perm[i]]
                                          for i, p in enumerate(sub)))
        return feasible

    # 最大基数
    max_card = 0
    for r in range(width, 0, -1):
        if any(best_for_subset(sub) for sub in itertools.combinations(pages, r)):
            max_card = r
            break
    best = 0.0
    n_opt = 0
    for sub in itertools.combinations(pages, max_card) if max_card else [()]:
        vals = best_for_subset(sub)
        if vals:
            top = max(vals)
            if top > best:
                best, n_opt = top, sum(1 for x in vals if math.isclose(x, top))
            elif math.isclose(top, best):
                n_opt += sum(1 for x in vals if math.isclose(x, top))
    return max_card, best, n_opt


def test_dense_random_matches_brute_force():
    random.seed(7)
    for _ in range(300):
        n = random.randint(1, 5)
        m = random.randint(n, n + 2)
        pages = list(range(1, n + 1))
        assets = [chr(65 + j) for j in range(m)]
        cand = {p: {a: random.random() for a in assets} for p in pages}
        r = suggest_matches(pages, assets, cand)
        max_card, best, n_opt = _brute(pages, assets, cand)
        chosen = [x for x in r['pairs'] if x['status'] in ('auto', 'review')]
        assert len(chosen) == max_card
        got = math.prod(x['probability'] for x in chosen)
        assert math.isclose(got, best, rel_tol=0, abs_tol=1e-12)
        has_review = any(x['status'] == 'review' for x in chosen)
        assert has_review == (n_opt > 1)
        assert r['complete'] is (max_card == n)


def test_sparse_random_matches_brute_force():
    random.seed(11)
    for _ in range(300):
        n = random.randint(1, 4)
        m = random.randint(1, n + 2)
        pages = list(range(1, n + 1))
        assets = [chr(65 + j) for j in range(m)]
        cand = {p: {a: (random.random() if random.random() > 0.4 else 0.0)
                    for a in assets} for p in pages}
        r = suggest_matches(pages, assets, cand)
        max_card, best, n_opt = _brute(pages, assets, cand)
        chosen = [x for x in r['pairs'] if x['status'] in ('auto', 'review')]
        assert len({x['asset'] for x in chosen}) == len(chosen)
        assert len(chosen) == max_card
        if chosen:
            got = math.prod(x['probability'] for x in chosen)
            assert math.isclose(got, best, rel_tol=0, abs_tol=1e-12)
            has_review = any(x['status'] == 'review' for x in chosen)
            assert has_review == (n_opt > 1)
