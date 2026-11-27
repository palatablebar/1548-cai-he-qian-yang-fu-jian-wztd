from dataclasses import dataclass
from math import isfinite
from typing import Mapping

from .contracts import RISK_CUTOFF

EXCLUDED_STATES = frozenset(('暂停', '人工判读'))
SCHEDULED = '已排'
QUEUED = '候补'
SKIP_EXCLUDED = '暂停或待人工判读，不参加试样'
SKIP_NO_PLAN = '没有降险且不超训练域的联动方案'
QUEUED_REASON = '工位容量不足'
SCHEDULED_REASON = '正式复扫后仍有余量'


@dataclass(frozen=True, slots=True)
class TrialPlan:
    key: str
    zone: str
    state: str
    case: str
    work: int
    base: float
    revised: float
    prerequisites: str
    changes: tuple[tuple[str, tuple[float, float]], ...]
    crosses: bool

    def __post_init__(self):
        if not self.key or not self.zone or not self.case:
            raise ValueError('试样方案缺少单号、作业区或情形')
        if type(self.work) is not int or not 1 <= self.work <= 12:
            raise ValueError('试样工位用量不在有效范围')
        if not isfinite(self.base) or not isfinite(self.revised):
            raise ValueError('试样风险必须有限')
        if not self.revised < self.base:
            raise ValueError('只有压低风险的方案可以排入试样')
        if not self.changes:
            raise ValueError('试样方案缺少联动量测')

    @property
    def reduction(self):
        return round(self.base - self.revised, 4)

    @property
    def units(self):
        return int(round(self.reduction * 10000))

    @property
    def score(self):
        return (int(self.crosses), self.units)

    def evidence(self):
        return {'单号': self.key, '作业区': self.zone, '原处置': self.state, '试样方案': self.case,
                '先决条件': self.prerequisites, '工位用量': self.work,
                '原风险': round(self.base, 4), '试样风险': round(self.revised, 4),
                '降险': self.reduction, '跨复检线': self.crosses,
                '联动量测': {name: {'原值': before, '替换值': after} for name, (before, after) in self.changes}}


@dataclass(frozen=True, slots=True)
class TrialOrder:
    plan: TrialPlan
    status: str

    def __post_init__(self):
        if self.status not in (SCHEDULED, QUEUED):
            raise ValueError('试样排程状态未知')


@dataclass(frozen=True, slots=True)
class TrialSchedule:
    capacity: int
    used: int
    orders: tuple[TrialOrder, ...]
    skipped: tuple[tuple[str, str], ...]
    cutoff: float

    def __post_init__(self):
        if type(self.capacity) is not int or not 0 <= self.capacity <= 60:
            raise ValueError('试样额度必须为 0 至 60 的整数')
        if not 0 <= self.used <= self.capacity:
            raise ValueError('试样占用超出实际余额')
        keys = [order.plan.key for order in self.orders]
        if len(keys) != len(set(keys)):
            raise ValueError('同一张票排入了多个试样方案')

    @property
    def balance(self):
        return self.capacity - self.used

    def scheduled(self):
        return tuple(order for order in self.orders if order.status == SCHEDULED)

    def queued(self):
        return tuple(order for order in self.orders if order.status == QUEUED)

    def evidence(self):
        result = []
        running = 0
        for order in self.orders:
            if order.status == SCHEDULED:
                running += order.plan.work
            row = order.plan.evidence()
            row.update({'排程': order.status,
                        '排程依据': QUEUED_REASON if order.status == QUEUED else SCHEDULED_REASON,
                        '累计占用': running, '工位余额': self.capacity - running})
            result.append(row)
        return result

    def skipped_evidence(self):
        return [{'单号': key, '排程': '不参加' if reason == SKIP_EXCLUDED else '无合格方案', '排程依据': reason,
                 '累计占用': 0, '工位余额': self.balance} for key, reason in self.skipped]

    def lookup(self, key):
        running = 0
        for order in self.orders:
            if order.status == SCHEDULED:
                running += order.plan.work
            if order.plan.key == key:
                row = order.plan.evidence()
                row.update({'排程': order.status,
                            '排程依据': QUEUED_REASON if order.status == QUEUED else SCHEDULED_REASON,
                            '累计占用': running, '工位余额': self.capacity - running})
                return row
        for skipped_key, reason in self.skipped:
            if skipped_key == key:
                return {'单号': key, '排程': '不参加' if reason == SKIP_EXCLUDED else '无合格方案',
                        '排程依据': reason, '累计占用': 0, '工位余额': self.balance}
        return None

    def counts(self):
        crossing = sum(order.plan.crosses for order in self.scheduled())
        return {'已排': len(self.scheduled()), '排队': len(self.queued()), '跨复检线': crossing,
                '不参加': sum(reason == SKIP_EXCLUDED for _, reason in self.skipped),
                '无合格方案': sum(reason == SKIP_NO_PLAN for _, reason in self.skipped)}

    def ledger(self, total_capacity, formal_used):
        if formal_used + self.capacity != total_capacity:
            raise ArithmeticError('试样可用工位与正式复扫余额不符')
        if formal_used + self.used + self.balance != total_capacity:
            raise ArithmeticError('试样排程与工位余额不平')
        counts = self.counts()
        return [{'核对项': '当班工位总额度', '数量': total_capacity},
                {'核对项': '正式复扫占用', '数量': formal_used},
                {'核对项': '试样可用工位', '数量': self.capacity},
                {'核对项': '试样已排占用', '数量': self.used},
                {'核对项': '试样工位余额', '数量': self.balance},
                {'核对项': '已排试样票', '数量': counts['已排']},
                {'核对项': '其中跨复检线', '数量': counts['跨复检线']},
                {'核对项': '排队合格票', '数量': counts['排队']},
                {'核对项': '不参加试样票', '数量': counts['不参加']},
                {'核对项': '无合格方案票', '数量': counts['无合格方案']}]


def _number(value, label):
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not isfinite(value):
        raise ValueError(f'联动推演的{label}必须有限')
    return float(value)


def _qualified(row, cutoff):
    plans = []
    for move in row.get('joint_experiments', ()):
        if not isinstance(move, Mapping):
            raise ValueError('联动推演条目应为对象')
        if move.get('超训练域'):
            continue
        change = _number(move.get('变化'), '预测变化')
        base = _number(move.get('原预测'), '原预测')
        revised = _number(move.get('替换预测'), '替换预测')
        delta = revised - base
        if abs(delta - change) > .0002:
            raise ValueError('联动推演的预测变化与替换预测不符')
        if not delta < 0:
            continue
        work = move.get('用量')
        if type(work) is not int:
            raise ValueError('联动推演的用量必须为整数')
        readings = move.get('联动量测') or {}
        if not readings:
            continue
        changes = tuple((name, (reading.get('原值'), reading.get('替换值')))
                        for name, reading in sorted(readings.items()))
        crosses = base >= cutoff and revised < cutoff
        plans.append(TrialPlan(row['key'], row['zone'], row['state'], move['联动推演'], work,
                               base, revised, str(move.get('先决条件', '')), changes, crosses))
    if not plans:
        return ()
    return tuple(sorted(plans, key=lambda plan: (plan.revised, plan.work, plan.case)))


def _select(tickets, capacity):
    """Pick one plan per ticket. First maximise tickets that cross the review line, then total risk cut."""
    best = [None] * (capacity + 1)
    best[0] = (0, 0)
    trace = []
    for options in tickets:
        current = list(best)
        chosen = [-1] * (capacity + 1)
        for index, plan in enumerate(options):
            crosses, units = plan.score
            for slot in range(plan.work, capacity + 1):
                prior = best[slot - plan.work]
                if prior is None:
                    continue
                value = (prior[0] + crosses, prior[1] + units)
                if current[slot] is None or value > current[slot]:
                    current[slot] = value
                    chosen[slot] = index
        trace.append(chosen)
        best = current
    filled = [(slot, value) for slot, value in enumerate(best) if value is not None]
    occupied, _ = max(filled, key=lambda pair: (pair[1][0], pair[1][1], -pair[0]))
    selected = {}
    for index in range(len(tickets) - 1, -1, -1):
        choice = trace[index][occupied]
        if choice >= 0:
            plan = tickets[index][choice]
            selected[plan.key] = plan
            occupied -= plan.work
    return selected


def _order(order):
    plan = order.plan
    return (order.status != SCHEDULED, not plan.crosses, -plan.units, plan.work, plan.key)


def _check_capacity(capacity, label):
    if type(capacity) is not int or not 0 <= capacity <= 60:
        raise ValueError(f'{label}须为 0 至 60 的整数')


def plan_trials(rows, capacity, *, cutoff=RISK_CUTOFF):
    _check_capacity(capacity, '试样可用工位')
    if not isinstance(cutoff, (int, float)) or isinstance(cutoff, bool) or not isfinite(cutoff):
        raise ValueError('复检线必须为有限数值')
    ordered = []
    seen = set()
    for row in rows:
        if not isinstance(row, Mapping):
            raise ValueError('试样排程需要单据视图')
        key = row.get('key')
        if not key or not isinstance(key, str):
            raise ValueError('试样排程缺少单号')
        if key in seen:
            raise ValueError('试样排程的单号重复')
        seen.add(key)
        ordered.append(row)
    plans_by_key = {}
    skipped = []
    for row in sorted(ordered, key=lambda item: item['key']):
        key = row['key']
        state = row.get('state')
        if state in EXCLUDED_STATES:
            skipped.append((key, SKIP_EXCLUDED))
            continue
        plans = _qualified(row, cutoff)
        if not plans:
            skipped.append((key, SKIP_NO_PLAN))
            continue
        plans_by_key[key] = plans
    tickets = tuple(plans_by_key[key] for key in sorted(plans_by_key))
    selected = _select(tickets, capacity)
    orders = [TrialOrder(selected.get(plans[0].key, plans[0]),
                         SCHEDULED if plans[0].key in selected else QUEUED) for plans in tickets]
    orders.sort(key=_order)
    used = sum(order.plan.work for order in orders if order.status == SCHEDULED)
    return TrialSchedule(capacity, used, tuple(orders), tuple(sorted(skipped)), float(cutoff))
