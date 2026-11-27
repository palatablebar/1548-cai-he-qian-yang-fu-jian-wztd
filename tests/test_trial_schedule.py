import pytest

from proofswatch.pipeline import execute, open_fixture, preview
from proofswatch.swatch_rescan.contracts import RISK_CUTOFF
from proofswatch.swatch_rescan.trials import (
    QUEUED, SCHEDULED, SKIP_EXCLUDED, SKIP_NO_PLAN, TrialSchedule, plan_trials,
)


def move(case, work, base, revised, *, outside=False, field='cyan_shift'):
    return {'联动推演': case, '用量': work, '先决条件': '按标准环境过机',
            '原预测': base, '替换预测': revised, '变化': round(revised - base, 4),
            '超训练域': outside, '联动量测': {field: {'原值': 10.0, '替换值': 6.0}}}


def ticket(key, plans, state='观察', zone='专色机'):
    return {'key': key, 'zone': zone, 'state': state, 'joint_experiments': list(plans)}


def test_capacity_is_leased_after_formal_dispatch():
    report = preview()
    formal = report['metrics'][-1]['value']
    ledger = dict((row['核对项'], row['数量']) for row in report['sections'][6]['trial_ledger'])
    assert ledger['正式复扫占用'] == report['capacity'] - formal
    assert ledger['试样可用工位'] == formal
    assert ledger['试样已排占用'] + ledger['试样工位余额'] == formal
    assert ledger['正式复扫占用'] + ledger['试样已排占用'] + ledger['试样工位余额'] == report['capacity']


def test_paused_and_manual_tickets_never_enter_trials():
    report = preview()
    states = {row['key']: row['state'] for row in report['rows']}
    excluded = {row['单号'] for row in report['sections'][6]['trial_skips'] if row['排程'] == '不参加'}
    assert excluded == {key for key, state in states.items() if state in ('暂停', '人工判读')}
    scheduled = {row['单号'] for row in report['sections'][6]['trial_rows']}
    assert scheduled.isdisjoint(excluded)


def test_only_reducing_in_domain_plans_are_eligible():
    report = preview()
    by_key = {row['key']: row for row in report['rows']}
    for entry in report['sections'][6]['trial_rows']:
        source = by_key[entry['单号']]
        match = [item for item in source['joint_experiments'] if item['联动推演'] == entry['试样方案']]
        assert match and not match[0]['超训练域']
        assert entry['试样风险'] < entry['原风险']
        assert entry['试样风险'] == match[0]['替换预测']


def test_one_plan_per_ticket_and_no_duplicates():
    report = preview()
    keys = [row['单号'] for row in report['sections'][6]['trial_rows']]
    assert len(keys) == len(set(keys))
    for row in report['rows']:
        assert row['trial'] is not None
        assert row['trial']['排程'] in (SCHEDULED, QUEUED, '不参加', '无合格方案')


def test_tight_capacity_prefers_tickets_crossing_the_line():
    records = [
        ticket('cross', [move('青红成对修版', 2, 0.6, 0.4)]),
        ticket('steady', [move('青红成对修版', 2, 0.4, 0.01)]),
    ]
    plan = plan_trials(records, 2)
    assert [order.plan.key for order in plan.scheduled()] == ['cross']
    assert [order.plan.key for order in plan.queued()] == ['steady']
    assert plan.used == 2 and plan.balance == 0


def test_spare_capacity_still_lowers_total_risk():
    records = [
        ticket('cross', [move('青红成对修版', 2, 0.6, 0.45)]),
        ticket('steady', [move('青红成对修版', 2, 0.4, 0.01)]),
    ]
    narrow = plan_trials(records, 2)
    wide = plan_trials(records, 4)
    assert [order.plan.key for order in wide.scheduled()] == ['cross', 'steady']
    total = sum(order.plan.reduction for order in wide.scheduled())
    assert total > sum(order.plan.reduction for order in narrow.scheduled())
    assert wide.balance == 0


def test_queued_tickets_keep_one_plan_and_their_place():
    records = [ticket(f't{i}', [move('青红成对修版', 2, 0.6, 0.5 - i / 100)]) for i in range(4)]
    plan = plan_trials(records, 2)
    assert len(plan.scheduled()) == 1 and len(plan.queued()) == 3
    assert all(order.plan.revised < order.plan.base for order in plan.queued())


def test_zero_capacity_queues_every_eligible_ticket():
    records = [ticket('a', [move('青红成对修版', 2, 0.6, 0.3)])]
    plan = plan_trials(records, 0)
    assert plan.used == 0 and plan.balance == 0
    assert [order.status for order in plan.orders] == [QUEUED]


def test_out_of_domain_and_rising_plans_are_excluded():
    records = [ticket('out', [move('青红成对修版', 2, 0.6, 0.1, outside=True)]),
               ticket('worse', [move('青红成对修版', 2, 0.3, 0.5)])]
    plan = plan_trials(records, 8)
    assert plan.orders == ()
    assert dict(plan.skipped) == {'out': SKIP_NO_PLAN, 'worse': SKIP_NO_PLAN}


def test_excluded_states_are_reported_not_scheduled():
    records = [ticket('hold', [move('青红成对修版', 2, 0.6, 0.2)], state='暂停'),
               ticket('manual', [move('青红成对修版', 2, 0.6, 0.2)], state='人工判读')]
    plan = plan_trials(records, 4)
    assert plan.orders == () and plan.used == 0
    assert dict(plan.skipped) == {'hold': SKIP_EXCLUDED, 'manual': SKIP_EXCLUDED}


def test_policy_cutoff_moves_the_crossing_boundary():
    records = [ticket('mid', [move('青红成对修版', 2, 0.52, 0.4)])]
    assert plan_trials(records, 2, cutoff=0.51).scheduled()[0].plan.crosses
    assert not plan_trials(records, 2, cutoff=0.60).scheduled()[0].plan.crosses


def test_duplicate_ticket_or_bad_usage_is_refused():
    with pytest.raises(ValueError, match='重复'):
        plan_trials([ticket('a', [move('青红成对修版', 2, 0.6, 0.3)])] * 2, 4)
    with pytest.raises(ValueError, match='整数'):
        plan_trials([ticket('a', [move('青红成对修版', 2.5, 0.6, 0.3)])], 4)
    with pytest.raises(ValueError, match='0 至 60'):
        plan_trials([ticket('a', [move('青红成对修版', 2, 0.6, 0.3)])], 61)


def test_trial_schedule_rejects_inconsistent_ledger():
    records = [ticket('a', [move('青红成对修版', 2, 0.6, 0.3)])]
    plan = plan_trials(records, 4)
    assert plan.ledger(10, 6)  # 6 + 4 == 10
    with pytest.raises(ArithmeticError, match='余额'):
        plan.ledger(9, 6)
    with pytest.raises(ValueError, match='超出'):
        TrialSchedule(4, 5, plan.orders, plan.skipped, RISK_CUTOFF)


def test_reordered_batch_keeps_the_same_schedule():
    dataset = open_fixture()
    forward = execute(dataset['records'])
    backward = execute(list(reversed(dataset['records'])))
    assert forward['sections'][6]['trial_rows'] == backward['sections'][6]['trial_rows']
    assert forward['sections'][6]['trial_ledger'] == backward['sections'][6]['trial_ledger']
    assert forward['trial_summary'] == backward['trial_summary']


def test_display_trial_matches_schedule_panel():
    report = preview()
    panel = {(row['单号']): row for row in report['sections'][6]['trial_rows']}
    for row in report['rows']:
        seen = row['trial']
        if seen['排程'] in (SCHEDULED, QUEUED):
            assert seen['试样方案'] == panel[row['key']]['试样方案']
            assert seen['累计占用'] == panel[row['key']]['累计占用']
        else:
            assert seen['排程依据'] in {entry['排程依据'] for entry in report['sections'][6]['trial_skips']}
