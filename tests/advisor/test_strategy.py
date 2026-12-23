import pytest

from civ_mcp.advisor.strategy import recommend, ROUTES, MODES


@pytest.mark.parametrize(('query','expected'),[
    ('什么时候该打邻居','military-war-and-peace'),('工业区相邻','districts-cluster'),
    ('先知','religion-found'),('抢奇观','wonders-worth-it'),('要不要种一辈子田','expansion-vs-build'),
    ('city loyalty','cities-loyalty-occupation'),('siege','military-siege'),('什么时候该练兵','military-army-mix'),
    ('打不动城墙','military-siege'),('征兵','military-army-mix'),('怎么选胜利方向','victory-path-review')])
def test_local_search_questions(query, expected):
    from civ_mcp.advisor.service import dispatch
    result=dispatch('advisor_search',dict(query=query,mode='keyword'),None)
    assert result['mode']=='local' and result['results'][0]['id']==expected


def position():
    return dict(turn=50, game={'player':0,'boot':'1'*24}, phase='PLAYER_TURN',
                overview={'city_count':1,'gold':30,'gold_per_turn':-12,'max_turns':500},
                kit={'civilization':{'type':'CIVILIZATION_UNKNOWN'},'leader':{'type':'LEADER_UNKNOWN'}},
                facts={}, cities={'65537':{'x':9,'y':10,'queue':0,'loyalty':22,'loyalty_per_turn':-12}},
                known={}, units={}, major_count=8, notifications={}, modes={})


@pytest.mark.parametrize('route',ROUTES)
def test_supported_paths_and_disabled_rules(route):
    row=position(); row['turn']=490 if route=='score' else 50
    assert recommend(row,route)['victory']['primary']==route
    row['enabled']={route:False}
    assert route in recommend(row,route)['victory']['unavailable']


def test_stop_unknown_and_defense():
    row=position();result=recommend(row)
    assert result['victory']['primary']=='undecided'
    assert all(j['card']!='expansion-vs-build' for j in result['agenda'])
    assert result['watch'] and any('归零：2' in j['reason'] for j in result['agenda'])
    row['cities']['65537']['danger']=2
    assert recommend(row)['agenda'][0]['tool']=='advisor_front'
    for phase in ('AI_TURN','GAME_OVER'):
        row['phase']=phase
        assert recommend(row)['agenda']==[]


def test_known_threats_only_and_modes():
    r=position(); r['modes']=dict.fromkeys(MODES.values(), True)
    r['known']={'1':{'culture_eta':5,'speed':3,'majority':3,'founded':3,'owns_capital':False},'2':{'owns_capital':False}}
    r['facts']={'majority':3,'religion':-1,'no_prophet':True,'era_score':11,'gold_threshold':16}
    r['victory']={'players':{'1':{'science':27,'science_needed':50,'diplomatic':18},'4':{'diplomatic':19}},'diplomatic_needed':20}
    r['notifications']={'0':{'type':'HERO_AVAILABLE'},'1':{'type':'WORLD_CONGRESS'}}
    result=recommend(r)
    threats=result['victory']['threats']
    assert {t['route'] for t in threats}==set(ROUTES)-{'score'}
    assert not any(t.get('player')=='4' for t in threats)
    assert 'religion' in result['victory']['unavailable']
    assert {'get_heroes','get_council_panel','get_dramatic_ages_status'}<={j['tool'] for j in result['agenda']}
