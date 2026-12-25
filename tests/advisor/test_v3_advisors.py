"""Comprehensive v3.0.0 tests: tool groups, unlocked lab on normal saves,
consolidated advisors (city/front/great_person/religion/turn), 4 new daily
advisors (policies/research/builders/diplomacy), event-driven push, and cloud
active guide linkage (never auto-loading heavy local ONNX).
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from civ_mcp import preferences as prefs, tool_groups
from civ_mcp.advisor import cloud, coach, daily, events, neural, service
from civ_mcp.plus import plus_api, plus_lab as lab


def test_tool_group_tags_and_no_perspective_setting(tmp_path, monkeypatch):
    monkeypatch.setenv('CIV6PLUS_SETTINGS', str(tmp_path / 'settings.json'))
    assert 'perspective' not in prefs.settings()
    assert prefs.settings()['search'] == 'keyword'
    assert tool_groups.group_of('move_unit') == 'player'
    assert tool_groups.group_of('advisor_policies') == 'advisor'
    assert tool_groups.group_of('get_omniscient_map') == 'omniscient'
    assert tool_groups.group_of('lab_apply') == 'cheat'
    assert tool_groups.tag_description('lab_apply', 'desc').startswith('[作弊] ')
    assert tool_groups.tag_description('advisor_turn', 'desc').startswith('[顾问] ')


def test_lab_unlocked_for_normal_single_player_game_with_audit(tmp_path):
    api = plus_api.Resident(tmp_path, lambda: True)
    normal_session = {
        'phase': 'PLAYER_TURN', 'hotseat': False, 'multiplayer': False,
        'human': True, 'turn': 20, 'boot': 'a' * 24, 'run': '0',
    }
    api.session = lambda: normal_session
    api.lua = lambda code, state='InGame', *, run=None: ['BEFORE|100', 'AFTER|1100']

    # Normal game (no GC_PLUS_ run!) can prepare & apply with confirm=True
    plan = lab.dispatch('lab_prepare', {'steps': [{'action': 'gold', 'amount': 1000}]}, api)
    assert plan['status'] == 'PREVIEW' and plan['run'] == 'a' * 24
    res = lab.dispatch('lab_apply', {'plan_id': plan['plan_id'], 'confirm': True}, api)
    assert res['status'] == 'OBSERVED' and res['lab_used'] is True
    audit = json.loads((tmp_path / 'lab_audit' / ('a' * 24 + '.json')).read_text(encoding='utf-8'))
    assert audit['lab_used'] is True and audit['events'][0]['turn'] == 20

    # Multiplayer must still be blocked
    api.session = lambda: {**normal_session, 'multiplayer': True}
    with pytest.raises(ValueError, match='本地单人'):
        api.require_lab()


def test_all_new_advisor_lua_probes_compile_under_lua51():
    lua51 = pytest.importorskip('lupa.lua51').LuaRuntime()
    for name, code in [
        ('GP_LIVE', coach._GP_LIVE_LUA),
        ('RELIGION_LIVE', coach._RELIGION_LIVE_LUA),
        ('CITY_ROYAL', coach._CITY_ROYAL_LUA),
        ('POLICIES', daily._POLICIES_LUA),
        ('RESEARCH', daily._RESEARCH_LUA),
        ('BUILDERS', daily._BUILDERS_LUA),
        ('DIPLOMACY', daily._DIPLOMACY_LUA),
    ]:
        lua51.compile(code)


def test_consolidated_advisor_tool_matrix_zero_required_hand_copy():
    names = {t['name'] for t in service.TOOLS}
    assert len(service.TOOLS) == 16
    # Removed fragmented offline-only tool names
    for removed in ('advisor_wonder', 'advisor_production_switch', 'advisor_royal_society', 'advisor_campaign', 'advisor_field_review'):
        assert removed not in names
    # Present consolidated & new daily advisors
    for must in ('advisor_turn', 'advisor_city', 'advisor_front', 'advisor_great_person', 'advisor_religion',
                 'advisor_policies', 'advisor_research', 'advisor_builders', 'advisor_diplomacy'):
        assert must in names
    # Zero required hand-copied fields on all real-time/consolidated advisors
    for t in service.TOOLS:
        if t['name'] in ('advisor_city', 'advisor_front', 'advisor_great_person', 'advisor_religion',
                         'advisor_policies', 'advisor_research', 'advisor_builders', 'advisor_diplomacy'):
            assert t['inputSchema'].get('required', []) == [], f"{t['name']} should have zero required fields"


def test_offline_degradation_and_manual_override_priority(monkeypatch):
    # Offline game -> great_person / religion / city / front gracefully run offline math with manual inputs
    offline_api = Mock()
    offline_api.session.return_value = {'phase': 'OFFLINE'}

    rel = coach.run_religion(
        {'player': {'can_found_religion': False, 'faith_now': 600, 'faith_per_turn': 20},
         'prophet': {'our_points': 0, 'our_points_per_turn': 0, 'cost_points': 60}},
        offline_api,
    )
    assert rel['ok'] is True

    gp = coach.run_great_person(
        {'individual': 'Hypatia', 'points': 65, 'threshold': 60, 'can_recruit': True, 'priority': 'current'},
        offline_api,
    )
    assert gp['ok'] is True

    city_w = coach.run_city(
        {'wonder': {'candidates': [{'name': 'Pyramids', 'city': 'Vienna', 'production_remaining': 90, 'production_per_turn': 10, 'prerequisites_met': True}]}},
        offline_api,
    )
    assert city_w['ok'] is True and city_w['wonder_analysis']['ok'] is True

    front_c = coach.run_front(
        {'campaign': {
            'attacker': {'units': [{'name': 'Archer', 'power': 25, 'hp': 100, 'arrival_turn': 0, 'wall_damage_per_turn': 3, 'city_damage_per_turn': 14, 'can_capture': False}]},
            'defender': {'city_hp': 200, 'walls_hp': 100, 'garrison_power': 30, 'city_regen_per_turn': 20, 'city_max_hp': 200},
        }},
        offline_api,
    )
    assert front_c['ok'] is True


def test_policies_research_builders_diplomacy_logic_end_to_end(monkeypatch):
    fake_api = Mock()
    fake_api.session.return_value = {'phase': 'PLAYER_TURN', 'turn': 45, 'boot': 'c' * 24}

    # 1. Policies
    monkeypatch.setattr(daily, '_capture', lambda api, fn: {
        'pol': {
            'gov_type': 'GOVERNMENT_CHIEFDOM', 'num_slots': 2, 'free_change': True, 'unlock_cost': 0,
            'gold': 300, 'pantheon': -1,
            'slots': {'0': {'slot_type': 'SLOT_MILITARY', 'current': 'NONE'}, '1': {'slot_type': 'SLOT_ECONOMIC', 'current': 'NONE'}},
            'avail': {
                '1': {'type': 'POLICY_DISCIPLINE', 'name': '纪律', 'slot_type': 'SLOT_MILITARY'},
                '2': {'type': 'POLICY_GOD_KING', 'name': '君主崇拜', 'slot_type': 'SLOT_ECONOMIC'},
                '3': {'type': 'POLICY_URBAN_PLANNING', 'name': '城市规划', 'slot_type': 'SLOT_ECONOMIC'},
            },
        },
        'ctx': {'cities': 2, 'routes': 0, 'maint_units': 2, 'scouts': 1, 'turn': 45, 'at_war': False,
                'build_settlers': 0, 'build_builders': 0, 'build_mil': 0, 'build_wonders': 0, 'build_naval': 0,
                'campus': 0, 'commercial': 0, 'industrial': 0, 'harbor': 0, 'holy': 0, 'theater': 0},
    })
    pol = daily.run_policies({}, fake_api)
    assert pol['ok'] is True and pol['changes_needed'] is True
    assert '0=POLICY_DISCIPLINE,1=POLICY_GOD_KING' in pol['recommended_calls'][0]['args']['assignments']

    # 2. Research with boost overflow guard
    monkeypatch.setattr(daily, '_capture', lambda api, fn: {
        'cur': {'tech': {'type': 'TECH_BRONZE_WORKING', 'name': '青铜器', 'pct': 58, 'boosted': False, 'boost_hint': '击杀3蛮族'}},
        'avail': {
            'techs': {
                '1': {'type': 'TECH_WRITING', 'name': '书写', 'turns': 4, 'pct': 40, 'boosted': True, 'boost_hint': '遇见另一文明'},
                '2': {'type': 'TECH_BRONZE_WORKING', 'name': '青铜器', 'turns': 5, 'pct': 58, 'boosted': False, 'boost_hint': '击杀3蛮族'},
            },
            'civics': {
                '1': {'type': 'CIVIC_POLITICAL_PHILOSOPHY', 'name': '政治哲学', 'turns': 6, 'pct': 0, 'boosted': True, 'boost_hint': '遇见3城邦'},
            },
        },
        'ctx': {'at_war': False, 'my_mil': 100, 'max_enemy_mil': 90},
    })
    res = daily.run_research({}, fake_api)
    assert res['ok'] is True and res['top_techs'][0]['type'] == 'TECH_WRITING'
    assert any('58%' in w for w in res['overflow_alerts'])

    # 3. Builders enemy avoidance + priority
    monkeypatch.setattr(daily, '_capture', lambda api, fn: {
        'builders': {'1': {'unit_id': 196608, 'x': 10, 'y': 10, 'moves': 2, 'charges': 3}},
        'tasks': {
            '1': {'x': 11, 'y': 10, 'action': 'improve', 'improvement': 'IMPROVEMENT_PLANTATION', 'priority': 96, 'danger': False, 'reason': '接入新奢侈品'},
            '2': {'x': 12, 'y': 10, 'action': 'repair', 'priority': 60, 'danger': True, 'reason': '修复被掠夺改良'},
        },
    })
    bld = daily.run_builders({}, fake_api)
    assert bld['ok'] is True and bld['assignments'][0]['top_tasks'][0]['x'] == 11

    # 4. Diplomacy monetization + envoys
    monkeypatch.setattr(daily, '_capture', lambda api, fn: {
        'surplus': {'1': {'type': 'RESOURCE_SILK', 'name': '丝绸', 'class': 'RESOURCECLASS_LUXURY', 'amount': 3, 'sellable': 2}},
        'envoys': {'available': 2},
        'majors': {'1': {'player_id': 1, 'name': '罗马', 'war': False, 'relation': 'DIPLO_STATE_NEUTRAL', 'gold': 400, 'delegation': False}},
        'city_states': {'1': {'player_id': 12, 'name': '日内瓦', 'my_envoys': 0, 'suzerain': -1, 'most_envoys': 2, 'war': False}},
    })
    dip = daily.run_diplomacy({}, fake_api)
    assert dip['ok'] is True and len(dip['resource_monetization']) == 1
    assert dip['recommended_calls'][0]['tool'] == 'send_envoy' and dip['recommended_calls'][0]['args']['player_id'] == 12


def test_event_driven_push_strict_and_never_loads_local_onnx(monkeypatch):
    # Ensure cloud failure falls straight back to keyword, NEVER touching neural.search
    monkeypatch.setattr(coach, 'settings', lambda: {'search': 'cloud'})
    monkeypatch.setattr(cloud, 'status', lambda cards: {'configured': True, 'ready': True})
    monkeypatch.setattr(cloud, 'search', Mock(side_effect=RuntimeError('network down')))
    monkeypatch.setattr(neural, 'search', Mock(side_effect=AssertionError('MUST NOT auto-load heavy ONNX!')))
    coach._GUIDE_CACHE.clear()
    guides, backend = coach.match_guides('攻城 城墙', boot='d' * 24, turn=50, limit=2)
    assert backend == 'keyword' and len(guides) >= 1

    # Empty events/notifications -> zero push (strictly event-driven, no non-event scan)
    fake_api = SimpleNamespace(app=object())
    empty_out = asyncio.run(events.build_event_push_section(fake_api, 50, [], []))
    assert empty_out == ''

    # Policy + Research event triggers one-shot push
    monkeypatch.setattr(daily, 'run_policies', lambda a, api: {
        'ok': True, 'verdict': '免费换卡',
        'recommended_calls': [{'args': {'assignments': '0=POLICY_DISCIPLINE'}}],
    })
    monkeypatch.setattr(daily, 'run_research', lambda a, api: {
        'ok': True, 'top_techs': [{'name': '书写', 'type': 'TECH_WRITING', 'turns': 4, 'reason': '主线'}],
        'top_civics': [], 'overflow_alerts': [],
    })
    notifs = [SimpleNamespace(type_name='CIVIC_COMPLETED', blocking_type='ENDTURN_BLOCKING_FILL_CIVIC_SLOT', message='法典完成')]
    pushed = asyncio.run(events.build_event_push_section(fake_api, 17, [], notifs))
    assert '== Event Advisors ==' in pushed and '0=POLICY_DISCIPLINE' in pushed and 'TECH_WRITING' in pushed
