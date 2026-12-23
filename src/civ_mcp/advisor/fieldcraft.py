"""Offline decision sheets for the A02–A10 field review. No state or commands.

Only observations supplied by the caller enter the calculations. A draft is
deliberately not a saved commitment; advisor_plan owns branch and boot checks.
"""
from __future__ import annotations

from math import ceil, isfinite

from jsonschema import Draft202012Validator

from ..plus.plus_api import tool


def _obj(required='', **fields):
    return dict(type='object', properties=fields, required=required.split(), additionalProperties=False)


def _rows(row, limit=16, minimum=1):
    return dict(type='array', items=row, minItems=minimum, maxItems=limit)


def _enum(words):
    return dict(type='string', enum=words.split())


def _desc(schema, description):
    return dict(schema, description=description)


_ID = dict(type='integer', minimum=0, maximum=2147483647)
_T = dict(type='integer', minimum=0, maximum=100000)
_N = dict(type='number', minimum=0, maximum=1e12)
_POS = dict(_N, minimum=1e-9)
_SIGNED = dict(_N, minimum=-1e12)
_B = dict(type='boolean')
_S = dict(type='string', minLength=1, maxLength=120, pattern=r'\S')
_RULE = '纯离线，仅传本局玩家可见读数，未知省略，明确无等待才填 0；不代操作。'


def _sheet(card, action, cost, alternative, review, verify, **detail):
    return dict(card=card, action=action, cost=cost, alternative=alternative,
                review=review, verify=verify, **detail)


def _unique(rows, key):
    if len({r[key] for r in rows}) != len(rows):
        raise ValueError(f'{key} 重复，不能重复计算同一对象')


def _turns(remaining, rate):
    if remaining is not None and remaining <= 0:
        return 0
    if remaining is not None and rate:
        ratio = remaining / rate
        if not isfinite(ratio):
            raise ValueError('速率过小，无法可靠外推')
        return ceil(ratio)


# A02. An edge models one builder going to one project, never a chain of
# repeated contributions. Maximum-weight matching keeps simultaneous plans legal.
_PROJECT = _obj('city_id project', city_id=_ID, project=_S, remaining=_N,
                rate=_desc(_N, '本项目实际锤/轮，非未加成的面板总锤'),
                turns_left=_desc(_T, '引擎显示工期；与锤数推算冲突时暂停外推'),
                contributed_this_turn=_B, tech_ready=_T, power_ready=_T, resource_ready=_T)
_BID = _obj('city_id arrival', city_id=_ID, arrival=_T,
            legal=_desc(_B, '到位时贡献资格；未来仅作条件估计，到达后重验'),
            production=_desc(_N, '这名工人对这个项目的预计贡献锤，不按余次套常数'),
            eta_after=_desc(_T, '若有直接工期预估，填献后距现在总轮数，含赶路'),
            settles_on_arrival=_desc(_B, '仅有明确即时结算证据才填 true'))
_WORKER = _obj('unit_id charges options', unit_id=_ID, charges=_T, options=_rows(_BID, 10))


def _baseline(city):
    remaining, rate = city.get('remaining'), city.get('rate')
    estimate = _turns(remaining, rate)
    before = city.get('turns_left', estimate)
    waits = {k: city.get(k) for k in ('tech_ready', 'power_ready', 'resource_ready')}
    gate = max(waits.values()) if None not in waits.values() else None
    start = max(before, gate) if None not in (before, gate) else None
    return dict(city, estimate=estimate, before=before, gates=waits, gate=gate, stage_before=start)


def _edge(city, worker, bid, built):
    arrival = bid['arrival']
    remaining, rate = city.get('remaining'), city.get('rate')
    estimate, before, gate = city['estimate'], city['before'], city['gate']
    after = bid.get('eta_after')
    if after is None and remaining is not None and rate and 'production' in bid:
        after = arrival + _turns(remaining - arrival * rate - bid['production'], rate)
    if after is not None and after < arrival:
        raise ValueError('eta_after 必须包括 arrival')
    if after == arrival and bid.get('settles_on_arrival') is not True:
        after += 1  # conservative end-of-turn settlement, not an observed engine rule
    reasons = []
    if not built or bid.get('legal') is not True or not worker['charges']:
        reasons.append('皇家学会、贡献资格或剩余次数未满足/未确认')
    if arrival == 0 and city.get('contributed_this_turn') is not False:
        reasons.append('同城本轮已贡献或未核实')
    if before is not None and arrival >= before:
        reasons.append('到位时原项目已预计完工')
    if before == 1 and after != 0:
        reasons.append('仅余一轮且无本轮提前结算证据，留工')
    if estimate is not None and estimate != before and 'eta_after' not in bid:
        reasons.append('面板工期和恒速推算冲突，先核项目倍率')
    if None in (gate, before, after):
        reasons.append('缺工期、献后预估或就绪时间')
    start = city['stage_before']
    boosted = max(after, gate) if None not in (after, gate) else None
    saved = start - boosted if None not in (start, boosted) else None
    if saved is not None and saved <= 0:
        reasons.append('下一阶段不提前；工期不变不代表未注入生产')
    return dict(city_id=city['city_id'], project=city['project'], unit_id=worker['unit_id'],
                charges=worker['charges'], arrival=arrival, before=before, after=after,
                gates=city['gates'], stage_before=start, stage_after=boosted, saved=saved,
                reasons=reasons, eligible=not reasons, recheck_on_arrival=arrival > 0)


def _royal(a):
    cities, workers = [_baseline(c) for c in a['projects']], a['builders']
    _unique(cities, 'city_id')
    _unique(workers, 'unit_id')
    first_only = a.get('objective') == 'first'
    if first_only and len({c['project'] for c in cities}) > 1:
        raise ValueError('同一项目跨城竞速时 project 必须一致')
    best = min((c for c in cities if c['stage_before'] is not None),
               key=lambda c: c['stage_before'], default=None)
    by_id = {c['city_id']: (1 << i, c) for i, c in enumerate(cities)}
    comparisons = []
    # Tie-break: fewer builders, then fewer charges and earlier arrival.
    states = {0: ((0, 0, 0, 0), [])}
    for worker in workers:
        _unique(worker['options'], 'city_id')
        updated = states.copy()
        for bid in worker['options']:
            if bid['city_id'] not in by_id:
                raise ValueError('工人目的城不在 projects 中')
            bit, city = by_id[bid['city_id']]
            edge = _edge(city, worker, bid, a['royal_society'])
            comparisons.append(edge)
            if not edge['eligible']:
                continue
            if first_only:
                edge['saved_vs_best'] = best['stage_before'] - edge['stage_after']
                if edge['saved_vs_best'] <= 0:
                    edge['eligible'] = False
                    edge['reasons'].append('另一城不献即能同轮或更早交付')
                    continue
            for mask, ((saved, count, charges, arrival), chosen) in states.items():
                if mask & bit or (first_only and mask):
                    continue
                score = (saved + edge.get('saved_vs_best', edge['saved']), count - 1,
                         charges - edge['charges'], arrival - edge['arrival'])
                if (mask | bit) not in updated or score > updated[mask | bit][0]:
                    updated[mask | bit] = score, [*chosen, edge]
        states = updated
    score, chosen = max(states.values(), key=lambda state: state[0])
    return _sheet('A02', '优先复核：' + '；'.join(
        f"工人 {e['unit_id']} → 城 {e['city_id']} {e['project']}，下一阶段 T+{e['stage_before']}→T+{e['stage_after']}"
        for e in chosen) if chosen else '留工；未找到已确认能提前下一阶段的分配',
        {'builders': -score[1], 'charges': -score[2]}, '修井、补电或预置下一港；不为清空队列献工',
        '下一轮或到位、项目切换、科技/资源/供电变化时重算',
        '预览 project_production；回读工人、项目累计锤、完工和实际航速，不凭单位消失归因',
        assignments=chosen, comparisons=comparisons, baselines=cities,
        fastest_known_without_builder=best if first_only else None,
        objective=('同一目标仅选一城，比较已知最快不献与献后就绪点；未知城市不排名。' if first_only else
                   '每城至多一人、每人至多一城，最大化独立阶段节省轮数之和，不是胜利提前量。'),
        timing='T+0 为现在；按恒速估算，未确认即时结算则至少到抵达后下一轮；未来资格须复核。')


# A04. The threshold, the recruitment permission and the individual in the pool
# are separate observations. Neither a pass nor reaching the threshold changes all three.
_COMPETITOR = _obj('name', name=_S, points=_N, rate=_N, threshold=_POS)
_PRICE = _obj('balance', quote=_N, balance=_N, reserve=_N, legal=_B)
_GP = dict(individual=_S, points=_N, threshold=_POS, rate=_N, can_recruit=_B,
           can_pass=_B, pass_points=_desc(_N, '当前放弃报价，职业点数，不是信仰'),
           gold=_PRICE, faith=_PRICE, rivals=_rows(_COMPETITOR, 16, 0),
           next_individual=_desc(_S, '仅在确知下一位时填'),
           priority=_enum('current next undecided'), activation_in=_desc(_T, '招到后抵达并能使用所需轮数'),
           victory_in=_T, useful_in=_desc(_T, '末批有用项目距今轮数'),
           after=_obj('individual points threshold can_recruit', individual=_S, points=_N,
                      threshold=_POS, can_recruit=_B, faith_balance=_N, gold_balance=_N))


def _gp(a):
    natural = _turns(a['threshold'] - a['points'], a.get('rate'))
    limits = [a[k] for k in ('victory_in', 'useful_in') if k in a]
    deadline = min(limits, default=None)
    travel = a.get('activation_in')
    wait_use = natural + travel if None not in (travel, natural) else None
    rivals = []
    for rival in a.get('rivals', []):
        eta = None
        if 'points' in rival and 'threshold' in rival:
            eta = _turns(rival['threshold'] - rival['points'], rival.get('rate'))
        rivals.append(dict(name=rival['name'], threshold_in=eta))
    first = min((r['threshold_in'] for r in rivals if r['threshold_in'] is not None), default=None)
    risk = first <= natural if None not in (first, natural) else None
    toll = a.get('pass_points')
    valid = toll is not None and toll < 2147483647 and toll <= a['points']
    can_pass = valid and a.get('can_pass') is True
    options = {'recruit': dict(legal=a['can_recruit'], cost_points=a['threshold'], use_in=travel),
               'wait': dict(threshold_in=natural, use_if_eligible_in=wait_use, rival_no_later=risk),
               'pass': dict(eligible=can_pass, cost_points=toll if valid else None,
                            points_after=a['points'] - toll if valid else None,
                            next_individual=a.get('next_individual'), pool_refresh_in=None)}
    paid = []
    for currency in ('gold', 'faith'):
        price = a.get(currency)
        row = options[currency] = {'status': 'unknown'}
        if not price or 'quote' not in price or price['quote'] >= 2147483647:
            continue
        left = price['balance'] - price['quote']
        enough = left >= price['reserve'] if 'reserve' in price else None
        usable = price.get('legal') is True and left >= 0 and enough is True
        row.update(status='available' if usable else 'blocked_or_unverified', cost=price['quote'],
                   balance_after=left, reserve_met=enough, legal=price.get('legal'), use_in=travel)
        if usable:
            paid.append(currency)
    if a['priority'] == 'next':
        if not a.get('next_individual'):
            action = '暂缓放弃：下一位未知。对照现在招走推进候选池与保点等待。'
        elif not can_pass or first is None or deadline is None or first >= deadline:
            action = '不依赖跳过换人：资格、他人接手或有效窗口不足；比较现在招走的点数成本。'
        else:
            action = '可比较放弃保点与招走推进候选池；对手过线不保证接手，放弃不会保证立即刷新。'
    elif a['priority'] != 'current' or travel is None or deadline is None:
        action = '暂不付费；先确认目标、激活位置和剩余有效窗口。'
    elif travel > deadline:
        action = '即使现在取得也赶不上激活期限，停止为当期目标投入。'
    elif a['can_recruit']:
        action = '优先按点数招募，按目标项目安排激活；不必额外赞助。'
    elif natural == 0:
        action = '点数过线但引擎不可招；核禁招、已放弃和候选身份，不归因于点数不足。'
    elif paid and (risk or (wait_use is not None and wait_use > deadline) or a.get('rate') == 0):
        action = '自然等待有竞争或超期风险，比较可用赞助：' + ' / '.join(paid) + '；金信不直接折算。'
    elif wait_use is not None and wait_use <= deadline:
        action = '可等自然积点；每轮复查竞争、报价和激活地点，过线仍需引擎许可。'
    else:
        action = '未确认可及时招募，复核点速、预算保留额及赞助许可，过期则退出。'
    receipt = None
    if 'after' in a:
        after = a['after']
        receipt = dict(same_candidate=after['individual'] == a['individual'], can_recruit=after['can_recruit'],
                       points_delta=after['points'] - a['points'], threshold_delta=after['threshold'] - a['threshold'])
        for currency in ('gold', 'faith'):
            if currency in a and currency + '_balance' in after:
                receipt[currency + '_delta'] = after[currency + '_balance'] - a[currency]['balance']
    return _sheet('A04', action, options, '等积点/保留预算；跳过要等其他文明领走，不能预支下一位的收益',
                  '下轮或候选、门槛、竞争者点速、激活窗口改变时重算',
                  'get_great_people 与国库前后对照；点数和货币分列，差额不证明因果',
                  rivals=rivals, earliest_known_threshold=first, deadline=deadline, receipt=receipt,
                  assumption='对手仅按各自门槛及现速外推；未知与未列竞争者不视为零竞争，报价只在当前时点有效。')


# A03. A new iteration of the same repeatable project is not a return to A.
_ITEM = _obj('city_id kind item turn timing', city_id=_ID, kind=_enum('unit building district wonder project'),
             item=_S, x=_ID, y=_ID, turn=_T, progress=_N,
             timing=_desc(_S, '如：本轮自然生产结算前，或砍树后'),
             instance=_desc(_S, '可重复生产的批次标识；需有证据确认同一批次'))
_SWITCH = dict(current_turn=_T, before=_ITEM, temporary=_S, reason=_S, benefit=_S,
               due=_desc(_T, '回切复查的绝对回合'), trigger=_S, trigger_met=_B,
               event=_enum('pending resumed obsolete wonder_lost refunded parallel_purchase cancelled'),
               after=_ITEM, added=_desc(_N, '两次读数之间 A 已核自然投入及其他常规新增锤'),
               bonus=_N, overflow=_N, refund=_S, price=_N, balance=_N, reserve=_N)


def _switch(a):
    before, after = a['before'], a.get('after')
    turn, event, due = a['current_turn'], a['event'], a.get('due')
    if before['turn'] > turn or (after and not before['turn'] <= after['turn'] <= turn):
        raise ValueError('读数必须按切前、回切、当前轮排序，不能使用未来证据')
    if due is not None and due < before['turn']:
        raise ValueError('截止轮早于暂存轮')
    for item in (before, after):
        if item and (('x' in item) != ('y' in item) or
                     (item['kind'] in ('district', 'wonder') and 'x' not in item)):
            raise ValueError('坐标须成对；区域、奇观必须标明地块')
    if after and event != 'resumed':
        raise ValueError('after 只用于实际回切；并行购买、退款等不能充当回切')
    cost = {'refund': a.get('refund'), 'price': a.get('price')}
    if 'price' in a and 'balance' in a:
        left = a['balance'] - a['price']
        cost.update(balance_after=left, reserve_met=left >= a['reserve'] if 'reserve' in a else None)
    draft = raw = residual = None
    if event == 'resumed':
        keys = ('city_id', 'kind', 'item', 'x', 'y', 'instance')
        if not after or any(before.get(k) != after.get(k) for k in keys):
            status, action = 'unmatched', '缺少同城同对象回切证据，不结算。'
        elif before['kind'] in ('project', 'unit') and 'instance' not in before:
            status, action = 'unmatched', '核实单位或可重复项目批次，不跨次比较。'
        elif 'progress' not in before or 'progress' not in after:
            status, action = 'missing_progress', '缺切前或回切累计生产，剩余轮数不能证明无损。'
        else:
            raw = after['progress'] - before['progress']
            if all(k in a for k in ('added', 'bonus', 'overflow')):
                residual = raw - a['added'] - a['bonus'] - a['overflow']
                status = 'balanced' if abs(residual) < 1e-8 else 'discrepancy'
                action = '此样本累计生产对账相符。' if status == 'balanced' else '存在未解释差额，核对结算时点、奖励和溢出。'
            else:
                status, action = 'partial', '仅报告锤差；补常规投入、奖励和溢出，不能宣称无损。'
    elif event != 'pending':
        status = event
        action = {'obsolete': '单位过时，另核升级或转产。', 'wonder_lost': '奇观被抢，另查返还与替代项。',
                  'refunded': '单列资源退款，不当作生产损益。', 'cancelled': '明确记录作废原因。',
                  'parallel_purchase': '并行购买不是回切；核预算、队列是否仍在和购买替代用途。'}[event]
    elif a.get('trigger_met') or (due is not None and due <= turn):
        status, action = 'review_now', '立即核对 B、原对象资格及进度；可回切则回切，否则明确延期或作废。'
    elif due is None or 'trigger' not in a or 'progress' not in before or 'benefit' not in a:
        status, action = 'incomplete', '暂缓切换：补 A 累计锤、B 收益、回切条件和截止轮，避免遗忘。'
    else:
        status, action = 'planned', '保留暂存单，先比较 B 的短期收益是否覆盖 A 延误，再决定是否切换。'
        draft = dict(op='add', task_id=f"switch-{before['city_id']}-{before['turn']}", due=due,
                     title=f"城 {before['city_id']} 回切 {before['item']}",
                     condition=f"{a['trigger']}；原 {before['kind']} {before['item']} "
                               f"坐标 {before.get('x')},{before.get('y')} 批次 {before.get('instance','待核')}，"
                               f"T{before['turn']} {before['timing']} 累计 {before['progress']} 锤，临时 {a['temporary']}")
    return _sheet('A03', action, cost, '维持 A，或在预算允许时并行购买；不把并购当回切',
                  {'due': due, 'trigger': a.get('trigger')}, '同城同类型同格同批次比累计锤；退款、奖励、溢出分列',
                  status=status, before=before, temporary=a['temporary'], reason=a['reason'], benefit=a.get('benefit'),
                  after=after, progress_delta=raw, unexplained=residual, advisor_plan_draft=draft, saved=False)


# A05–A10: review the opportunity costs that a tactical recommendation omits.
_WONDER = _obj('name alternative', name=_S, alternative=_desc(_S, '同城最强替代项'), legal_tile=_B,
               completion_in=_T, alternative_in=_T, rival_in=_T, invested=_N, recoverable=_N,
               advances_goal=_B, reduces_risk=_B, fallback=_S, tile_loss=_S)
_METRIC = _obj('metric before now', metric=_desc(_S, '同口径指标；商路需含商人及起讫城，单位需含类型'),
               before=_SIGNED, now=_SIGNED, comparable=_B, expected_floor=_SIGNED)
_POLICY = _obj('before_cards now_cards', before_cards=_rows(_S, 32, 0), now_cards=_rows(_S, 32, 0),
               refreshed=_B, legal_window=_B, changed_context=_B, metrics=_rows(_METRIC))
_WAR = _obj('peace_benefit', peace_benefit=_S, objective=_S, can_capture=_B, capture_in=_T,
            wall_in=_T, arrival_in=_T, loyalty_stable=_B, supply_secure=_B, better_than_peace=_B,
            levy_required=_B, levy_turns=_desc(_T, '含当前回合的剩余征召轮数'), suzerain_stable=_B, levy_cost=_N)
_RECOVERY = _obj('city_id', city_id=_ID, demand=_N, supply=_desc(_N, '总供电，含临时'), temporary=_N,
                 expires_in=_T, fuel_sustainable=_B, district_damaged=_B, buildings_damaged=_B,
                 routes_restored=_B, yields_restored=_B)
_FOOD = _obj('city_id surplus', city_id=_ID, surplus=_SIGNED, storage=_N, housing=_N, population=_T,
             loyalty_rate=_SIGNED, alternatives=_rows(_obj('option food_delta', option=_S,
                                                         food_delta=_SIGNED, production_loss=_N, price=_N, ready_in=_T)))
_VICTORY = _obj('travelled goal speed', travelled=_N, goal=_POS, speed=_desc(_N, '已生效光年/轮，不计在建站'),
                diplomatic=_N, diplomatic_goal=_POS, opportunity_points=_N, opportunity_in=_T,
                research_exhausted=_B, rival_in=_T)


def _wonder(r):
    finish, rival, other = r.get('completion_in'), r.get('rival_in'), r.get('alternative_in')
    lead = rival - finish if None not in (finish, rival) else None
    loss = max(0, r['invested'] - r['recoverable']) if 'invested' in r and 'recoverable' in r else None
    justified = r.get('advances_goal') or r.get('reduces_risk')
    consider = justified and r.get('legal_tile') and finish is not None and (lead is None or lead > 0)
    return _sheet('A05', '可考虑奇观；先核抢建风险与备用生产' if consider else '降级或补证，先比较同城替代项',
                  {'loss_if_beaten': loss, 'tile': r.get('tile_loss')}, r['alternative'],
                  '竞速、地块或关键节点变化时重跑 advisor_wonder', '核合法地块、实际成型收益和被抢后返还',
                  lead=lead, alternative_ready_first=other < finish if None not in (other, finish) else None,
                  fallback=r.get('fallback'), race='unknown' if lead is None else 'ahead' if lead > 0 else 'tie' if not lead else 'behind')


def _policy(r):
    rows = []
    for m in r.get('metrics', []):
        compare = m.get('comparable') is True
        delta = m['now'] - m['before'] if compare else None
        rows.append(dict(metric=m['metric'], delta=delta,
                         percent=round(100 * delta / m['before'], 2) if compare and m['before'] > 0 else None,
                         below_floor=m['now'] < m['expected_floor'] if compare and 'expected_floor' in m else None))
    changed = r['before_cards'] != r['now_cards']
    if not r.get('refreshed') or not rows:
        status, action = 'sample', '等待界面刷新，保存槽位及同商路、同类单位上限和科研哨兵。'
    elif r.get('changed_context') is not False:
        status, action = 'confounded', '隔离时代、宗主、商路端点等变化后复测，不归因于政策。'
    elif any(m['below_floor'] for m in rows):
        status = 'anomaly'
        action = '合法窗口内比较单项换卡前后实收；不自动清空卡槽。' if r.get('legal_window') else '记录异常，等合法窗口再测。'
    elif any(m['below_floor'] is None for m in rows):
        status, action = 'unverified', '补同口径对照和预期下限；降幅本身不证明政策失效。'
    else:
        status, action = 'normal', '所列指标达到下限，停止额外换卡。'
    return _sheet('A06', action, '换卡机会及被替代卡收益', '先刷新与隔离变量', '加槽、过期或收益突变后复测',
                  'get_policies 与实际收益两组读数；差值不证明因果', cards_changed=changed, metrics=rows, status=status)


def _war(r):
    required = ['can_capture', 'loyalty_stable', 'supply_secure', 'better_than_peace']
    if r.get('levy_required'):
        required.append('suzerain_stable')
    gates = [k for k in required if r.get(k) is not True]
    eta = r.get('capture_in')
    if eta is None or 'objective' not in r or 'levy_required' not in r:
        gates.append('missing_plan')
    if any(k not in r or eta is None or r[k] > eta for k in ('arrival_in', 'wall_in')):
        gates.append('timeline')
    if r.get('levy_required') and (eta is None or 'levy_turns' not in r or eta >= r['levy_turns']):
        gates.append('levy_expiry')
    return _sheet('A07', '优先撤回借兵、保防线或谈和' if gates else '可比较有限攻势；不据总军力决定宣战',
                  {'levy': r.get('levy_cost')}, r['peace_benefit'], '宗主打平、借期缩短或援军到场立即重跑 advisor_campaign',
                  '复核末击单位、补给与战后忠诚，不用清空城血代替占领', blocked_or_unknown=gates)


def _recovery(r):
    shortage = permanent = None
    if 'supply' in r and 'temporary' in r and r['temporary'] > r['supply']:
        raise ValueError('临时供电不能超过含临时的总供电')
    if 'supply' in r and 'demand' in r:
        shortage = max(0, r['demand'] - r['supply'])
        if 'temporary' in r:
            permanent = max(0, r['demand'] - r['supply'] + r['temporary'])
    if r.get('district_damaged'):
        action = '先修受损区域，再修依赖建筑。'
    elif r.get('district_damaged') is False and r.get('buildings_damaged'):
        action = '区域已核，按断链损失修复建筑。'
    elif shortage or permanent or r.get('fuel_sustainable') is False:
        action = '补稳定电源或燃料；不要把临时供电视为永久装机。'
    elif (permanent == 0 and r.get('fuel_sustainable') and r.get('district_damaged') is False
          and r.get('buildings_damaged') is False and r.get('routes_restored') and r.get('yields_restored')):
        action = '所列依赖与产出已恢复，停止维修投入。'
    else:
        action = '补核区域、建筑、电力、燃料和下游实收。'
    return _sheet('A08', action, '维修工期、燃料维护', '先保关键商路或科研链',
                  {'next_in': 1, 'temporary_expires_in': r.get('expires_in')}, 'get_city_recovery、商路容量和实收同时复核',
                  city_id=r['city_id'], shortage=shortage, shortage_after_expiry=permanent)


def _food(r):
    net = r['surplus']
    runway = _turns(r.get('storage'), -net) if net < 0 else None
    choices = []
    for option in r.get('alternatives', []):
        ready = option.get('ready_in')
        in_time = True if ready == 0 else (ready < runway if None not in (ready, runway) else None)
        choices.append(dict(option, net_after=net + option['food_delta'],
                            covers_deficit=net + option['food_delta'] >= 0, timely=in_time))
    viable = [c for c in choices if c['covers_deficit'] and c['timely'] and 'production_loss' in c and c.get('price') == 0]
    best = min(viable, key=lambda c: (c['production_loss'], c['ready_in']), default=None)
    if net < 0:
        action = '优先复核免金且少损锤方案：' + best['option'] if best else '立即查市民替换、换线或买楼的到账时点与预算。'
    elif 'loyalty_rate' not in r or r['loyalty_rate'] < 0:
        action = '净粮非负；复核忠诚，未确认恢复前不关单。'
    else:
        action = '当前无负粮或负忠诚；核住房余量再决定增长。'
    return _sheet('A09', action, choices, '保留关键生产，对照锁粮格、换线和购买', '下一轮或人口变化后复核',
                  'inspect_city 查净粮及忠诚；设置焦点不是实际恢复', city_id=r['city_id'],
                  storage_exhaustion_in=runway, housing_margin=r['housing'] - r['population'] if 'housing' in r and 'population' in r else None)


def _victory(r):
    left = max(0, r['goal'] - r['travelled'])
    eta = _turns(left, r['speed'])
    deficit = max(0, r['diplomatic_goal'] - r['diplomatic']) if 'diplomatic_goal' in r and 'diplomatic' in r else None
    dip = None
    if deficit == 0:
        dip = 0
    elif deficit is not None and r.get('opportunity_points', 0) >= deficit:
        dip = r.get('opportunity_in')
    candidates = sorted((n, label) for n, label in [(eta, '科技'), (dip, '外交')] if n is not None)
    primary = candidates[0][1] if candidates else None
    action = f'优先复核{primary}时间线。' if primary else '缺明确抵达或得分时点，补核可兑现机会。'
    if candidates and r.get('rival_in') is not None and r['rival_in'] <= candidates[0][0]:
        action += '对手可能不晚于我方，优先复核防守与反制。'
    if r.get('research_exhausted'):
        action += '一次性研究枯竭，改比供工、工业物流、商业、铝和电力，不默认学院项目。'
    return _sheet('A10', action, '加速站资源、供电、工人或议会预算', '比较实际可得外交点与当前航速',
                  '发射、航速或议会机会变化后重算', 'get_space_race_details 与 advisor_victory；不计在建站，达线须查引擎结算',
                  remaining=left, eta=eta, diplomatic_deficit=deficit, conditional_diplomacy_in=dip,
                  primary=primary, backup=candidates[1][1] if len(candidates) > 1 else None)


_REVIEWS = {'wonder': (_WONDER, _wonder), 'policy': (_POLICY, _policy), 'war': (_WAR, _war),
            'recovery': (_RECOVERY, _recovery), 'food': (_FOOD, _food), 'victory': (_VICTORY, _victory)}


def _review(a):
    return {k: fn(a[k]) for k, (_, fn) in _REVIEWS.items() if k in a}


TOOLS = [
    tool('advisor_royal_society', _RULE + 'A02 皇家学会跨城献工。inspect_city、get_unit_reach、贡献预览；'
         '每城一个独立项目，tech_ready、power_ready、resource_ready 是下一阶段距今就绪轮数。',
         dict(royal_society=_B, projects=_rows(_PROJECT, 10), builders=_rows(_WORKER, 24, 0),
              objective=_desc(_enum('parallel first'), '默认 parallel 为独立项目；first 为同一目标跨城选最快一城')),
         ['royal_society', 'projects', 'builders']),
    tool('advisor_great_person', _RULE + 'A04 按 get_great_people、国库和可见激活点比较招、等、放弃、金信赞助；'
         '时间为距今轮数，reserve 是保留预算，after 是可选的操作后对账。',
         _GP, ['individual', 'points', 'threshold', 'can_recruit', 'priority']),
    tool('advisor_production_switch', _RULE + 'A03 临时转产与回切。inspect_city 取 A 进度，temporary 为 B；'
         '使用绝对回合。只返回 advisor_plan 草案，另补 boot、turn 后自行登记。',
         _SWITCH, ['current_turn', 'before', 'temporary', 'reason', 'event']),
    tool('advisor_field_review', _RULE + 'A05–10 至少传一块：奇观（结合 advisor_wonder）、政策哨兵、'
         '战和（结合 advisor_campaign）、灾损供电、净粮、航天与外交。时间均为距今轮数。',
         {k: spec for k, (spec, _) in _REVIEWS.items()}),
]
TOOLS[-1]['inputSchema']['minProperties'] = 1
_HANDLERS = {'advisor_royal_society': _royal, 'advisor_great_person': _gp, 'advisor_production_switch': _switch,
             'advisor_field_review': _review}
_VALIDATORS = {t['name']: Draft202012Validator(t['inputSchema']) for t in TOOLS}


def _finite(value):
    if isinstance(value, dict):
        return all(map(_finite, value.values()))
    if isinstance(value, list):
        return all(map(_finite, value))
    return not isinstance(value, float) or isfinite(value)


def dispatch(name, args, api=None):
    if name not in _HANDLERS:
        raise ValueError('未知实战顾问')
    try:
        if not _finite(args):
            raise ValueError('数字必须有限')
        error = next(_VALIDATORS[name].iter_errors(args), None)
        if error:
            raise ValueError(f'{error.json_path}: {error.message[:240]}')
        result = _HANDLERS[name](args)
    except ValueError as exc:
        return dict(ok=False, tool=name, error=dict(code='INVALID_ARGUMENTS', message=str(exc)))
    sheets = result.values() if name == 'advisor_field_review' else [result]
    return dict(ok=True, tool=name, result=result,
                summary='\n'.join(f"{r['card']}：{r['action']}" for r in sheets),
                meta=dict(offline_calculator=True, game_state_read=False, api_used=False, automatic_orders=False))
