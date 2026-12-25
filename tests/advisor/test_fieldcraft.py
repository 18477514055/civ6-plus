"""Decision-time inputs only. Synthetic margins are tested separately from replay."""
from copy import deepcopy
import json
import sqlite3
from types import SimpleNamespace

import pytest
from jsonschema import Draft202012Validator

from civ_mcp.advisor import fieldcraft, service, strategy


class Offline:
    def __getattr__(self, name):
        raise AssertionError(f'Unexpected API call: {name}')


def call(name, **kwargs):
    response = service.dispatch('advisor_' + name, kwargs, Offline())
    assert response['ok'], response
    assert not response['meta']['game_state_read'] and not response['meta']['automatic_orders']
    json.dumps(response, allow_nan=False)
    return response['result']


def review(**kwargs):
    return call('field_review', **kwargs)[next(iter(kwargs))]


def test_export_and_guard():
    assert len(fieldcraft.TOOLS) == 4
    service_names = {t['name'] for t in service.TOOLS} | set(service._LEGACY_DISPATCH)
    for t in fieldcraft.TOOLS:
        assert t['name'] in service_names
        Draft202012Validator.check_schema(t['inputSchema'])
        for bad in ({}, {'bad': 1}, {'bad': float('nan')}, None):
            result = fieldcraft.dispatch(t['name'], bad, Offline())
            assert not result['ok'] and result['error']['code'] == 'INVALID_ARGUMENTS'


def test_t250_no_hindsight_and_t282_hold_without_immediate_settlement():
    # Per §9.1, no exact contribution hammers are available at decision time.
    bid = dict(city_id=1, arrival=0, legal=True)
    worker = dict(unit_id=5, charges=5, options=[bid])
    city = dict(city_id=1, project='登月', turns_left=7, contributed_this_turn=False)
    data = dict(royal_society=True, builders=[worker], projects=[city])
    early = call('royal_society', **data)
    assert not early['assignments'] and early['comparisons'][0]['after'] is None
    city.update(project='远征', turns_left=1, tech_ready=0, power_ready=0, resource_ready=0)
    bid.update(eta_after=0)
    assert '留工' in call('royal_society', **data)['action']
    bid['settles_on_arrival'] = True
    assert call('royal_society', **data)['assignments'][0]['saved'] == 1


def test_simultaneous_assignment_is_global_not_greedy_and_never_double_spends():
    def city(cid):
        return dict(city_id=cid, project='激光', remaining=500, rate=100, contributed_this_turn=False,
                    tech_ready=0, resource_ready=0, power_ready=0)

    def bid(cid, n):
        return dict(city_id=cid, arrival=0, production=n, legal=True)

    projects = [city(1), city(2)]
    workers = [dict(unit_id=7, charges=4, options=[bid(1, 300), bid(2, 200)]),
               dict(unit_id=8, charges=5, options=[bid(1, 200)])]
    data = dict(royal_society=True, projects=projects, builders=workers)
    result = call('royal_society', **data)
    assert {(r['unit_id'], r['city_id']) for r in result['assignments']} == {(7, 2), (8, 1)}
    assert result['cost'] == {'charges': 9, 'builders': 2}
    projects[0]['power_ready'] = 5
    projects[1]['contributed_this_turn'] = True
    result = call('royal_society', **data)
    assert not result['assignments'] and result['comparisons'][0]['saved'] == 0
    workers[0]['options'][1]['arrival'] = 2
    assert call('royal_society', **data)['assignments'][0]['recheck_on_arrival']
    workers[0]['options'][1]['arrival'] = 5
    assert not call('royal_society', **data)['assignments']
    workers.append(deepcopy(workers[0]))
    assert not service.dispatch('advisor_royal_society', data, Offline())['ok']


def test_first_project_uses_fastest_other_city_as_baseline():
    projects = [dict(city_id=i, project='远征', turns_left=t, tech_ready=0, resource_ready=0,
                     power_ready=0, contributed_this_turn=False) for i, t in [(1, 7), (2, 8)]]
    bid = dict(city_id=2, arrival=0, legal=True, eta_after=7)
    data = dict(royal_society=True, objective='first', projects=projects,
                builders=[dict(unit_id=1, charges=4, options=[bid])])
    r = call('royal_society', **data)
    assert r['fastest_known_without_builder']['city_id'] == 1 and not r['assignments']
    bid['eta_after'] = 6
    assert call('royal_society', **data)['assignments'][0]['saved_vs_best'] == 1


def test_conflicts_and_missing_inputs_fail_closed():
    assert not service.dispatch('advisor_field_review', {'victory': dict(goal=50, speed=1e-320, travelled=0)}, Offline())['ok']
    assert not service.dispatch('advisor_field_review', {'food': dict(city_id=True, surplus=0)}, Offline())['ok']
    assert not service.dispatch('advisor_field_review', {'recovery': dict(city_id=1, supply=4, temporary=5)}, Offline())['ok']


def test_t283_pass_is_class_points_not_faith_and_no_immediate_refresh():
    data = dict(individual='阿尔瓦·阿尔托', points=878, threshold=855, can_recruit=True, priority='next',
                can_pass=True, pass_points=171, faith=dict(quote=2147483647, balance=4195.4))
    early = call('great_person', **data)
    assert '下一位未知' in early['action']
    assert early['cost']['pass']['points_after'] == 707 and early['cost']['pass']['pool_refresh_in'] is None
    assert early['cost']['faith'] == {'status': 'unknown'}
    late = call('great_person', **data, after=dict(individual=data['individual'], points=707, threshold=684,
                                                can_recruit=False, faith_balance=4195.4))
    assert late['action'] == early['action']
    assert late['receipt'] == dict(same_candidate=True, points_delta=-171, threshold_delta=-171,
                                   can_recruit=False, faith_delta=0)


def test_great_person_budget_activation_and_competition():
    data = dict(individual='伟工', points=100, threshold=120, can_recruit=False, priority='current',
                rate=5, rivals=[dict(name='甲', points=95, rate=10, threshold=120)],
                gold=dict(quote=400, balance=500, reserve=200, legal=True),
                faith=dict(quote=540, balance=600, reserve=60, legal=True),
                victory_in=10, useful_in=6, activation_in=1)
    r = call('great_person', **data)
    assert r['earliest_known_threshold'] == 3 and r['cost']['wait']['threshold_in'] == 4
    assert 'faith' in r['action'] and 'gold' not in r['action']
    data['activation_in'] = 7
    assert '赶不上' in call('great_person', **data)['action']
    data.update(activation_in=2, points=125)
    assert '不可招' in call('great_person', **data)['action']


def test_switch_draft_and_same_object_accounting():
    item = dict(city_id=65537, kind='project', item='实验', timing='本轮投入前', turn=10, progress=21, instance='A-1')
    data = dict(before=item, current_turn=10, temporary='抢修', reason='受灾', benefit='恢复商路', event='pending')
    assert call('production_switch', **data)['status'] == 'incomplete'
    data.update(due=13, trigger='商业区修好')
    r = call('production_switch', **data)
    assert r['advisor_plan_draft']['due'] == 13 and not r['saved']
    data['current_turn'] = 13
    assert call('production_switch', **data)['status'] == 'review_now'
    data.update(event='resumed', after=dict(item, turn=13, progress=33, instance='A-2'))
    assert call('production_switch', **data)['status'] == 'unmatched'
    data['after']['instance'] = 'A-1'
    assert call('production_switch', **data)['unexplained'] is None
    data.update(added=5, bonus=3, overflow=4)
    assert call('production_switch', **data)['status'] == 'balanced'
    data['after']['progress'] = 30
    assert call('production_switch', **data)['unexplained'] == -3


def test_t276_concurrent_purchase_never_claims_switch():
    result = call('production_switch', current_turn=276, temporary='宇航中心', reason='瑞娜购区',
                  before=dict(city_id=1, kind='building', item='码头', timing='购区前', turn=276),
                  event='parallel_purchase', price=7200, balance=11556.75)
    assert result['cost']['balance_after'] == 4356.75
    assert result['status'] == 'parallel_purchase' and result['unexplained'] is None


def test_t262_slot_event_requires_comparable_refreshed_samples():
    policy = dict(before_cards=['国际宇航局'], now_cards=['国际宇航局', '空槽'])
    assert review(policy=policy)['status'] == 'sample'
    m = dict(metric='科技', before=1123.4, now=702.3, comparable=True)
    policy.update(metrics=[m, dict(metric='不同商人', before=8, now=4, comparable=False)], refreshed=True)
    result = review(policy=policy)
    assert result['status'] == 'confounded' and result['metrics'][1]['delta'] is None
    assert result['metrics'][0]['percent'] == -37.48
    m['expected_floor'] = 1000
    policy.update(changed_context=False, legal_window=False)
    assert review(policy=policy)['status'] == 'anomaly'
    assert '等合法窗口' in review(policy=policy)['action']


def test_t287_live_speed_not_planned_stations_or_victory():
    v = dict(travelled=6, goal=50, speed=4, research_exhausted=True)
    result = review(victory=v)
    assert result['remaining'] == 44 and result['eta'] == 11 and result['backup'] is None
    assert '不默认学院' in result['action']
    v.update(diplomatic=18, diplomatic_goal=20, opportunity_points=2, opportunity_in=10)
    assert review(victory=v)['primary'] == '外交'
    v.update(speed=0, opportunity_points=1)
    assert review(victory=v)['primary'] is None


def test_wonder_levy_recovery_and_food():
    r = call('field_review', wonder=dict(name='奇观', alternative='学院', invested=110, recoverable=20),
             war=dict(peace_benefit='恢复发展', levy_required=True, levy_turns=3, capture_in=3, can_capture=False),
             recovery=dict(city_id=1, supply=5, temporary=5, demand=5, district_damaged=True, buildings_damaged=True),
             food=dict(city_id=2, storage=2, surplus=-1, alternatives=[dict(option='鱼格', food_delta=1, price=0,
                                                                            production_loss=1, ready_in=0)]))
    assert r['wonder']['race'] == 'unknown' and r['wonder']['cost']['loss_if_beaten'] == 90
    assert {'levy_expiry', 'can_capture'} <= set(r['war']['blocked_or_unknown'])
    assert r['recovery']['shortage_after_expiry'] == 5 and '先修受损区域' in r['recovery']['action']
    assert r['food']['storage_exhaustion_in'] == 2 and '鱼格' in r['food']['action']


def test_player_turn_routes_actual_project_and_field_advisors():
    row = dict(turn=287, game={'player': 0}, phase='PLAYER_TURN', overview={'city_count': 1},
               kit={'civilization': {'type': 'CIVILIZATION_ROME'}, 'leader': {'type': 'LEADER_TRAJAN'}},
               facts=dict(no_prophet=True, prophet_rate=2, religion=-1, flight_speed=4, royal_society=True),
               victory={'players': {'0': dict(science=6, science_needed=50)}},
               cities={'65537': dict(name='罗马', project='激光', project_turns=1, majority='NONE')},
               notifications={'1': dict(type='GREAT_PERSON')})
    r = strategy.recommend(row)
    assert r['victory']['flight']['eta'] == 11 and 'religion' in r['victory']['unavailable']
    assert {'advisor_great_person', 'advisor_research', 'advisor_city'} <= {
        j.get('after_read') for j in r['agenda']}
    assert any('留工' in j['next'] for j in r['agenda'])
    row['phase'] = 'AI_TURN'
    assert strategy.recommend(row)['agenda'] == []


def test_review_uses_only_earlier_same_branch_player_endpoints(tmp_path):
    game = {'boot': '1' * 24, 'player': 0}
    key = service._dump([game, 'player'])
    prior = dict(game=game, perspective='player', turn=261, overview={'science': 1123.4},
                 cities={'65537': {'production_hash': 101}})
    current = dict(game=game, turn=262, overview={'science': 707.3}, cities={'65537': {'production_hash': 102}})
    db = sqlite3.connect(tmp_path / 'observations.sqlite3')
    try:
        db.execute('CREATE TABLE heads(game,branch,last_turn)')
        db.execute('CREATE TABLE turns(game,turn,data)')
        db.execute('INSERT INTO heads VALUES(?,?,?)', (key, 1, 262))
        db.execute('INSERT INTO turns VALUES(?,?,?)', (key + ':1', 261, json.dumps(prior)))
        db.execute('INSERT INTO turns VALUES(?,?,?)', (key + ':1', 263, 'not a permitted baseline'))
        db.commit()
        result = service._review(SimpleNamespace(data=tmp_path), current, None)
        assert result['baseline_turn'] == 261
        assert {f['card'] for f in result['follow_up']} == {'A03', 'A06'}
    finally:
        db.close()
