"""Replay M07/08/10/11 using only in-memory Lua 5.3 and the existing fake UIs."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from civ_mcp import narrate, play_ballot
from civ_mcp.game_state import GameState
from civ_mcp.lua import congress, diplomacy
from civ_mcp.plus import plus_council, plus_observe
from community import test_play_council as council_ui
from community import test_world_congress_vote as normal_ui
from community.test_player_fixes13 import _run, _trade_lua
from plus import test_play_council_plus as panel_ui


def _diplomacy_vm():
    vm = _trade_lua()
    vm.execute('''
    turn=161; boot=string.rep('a',24); state=5; ally=-1; expire=30; war=false
    pending=false; sends={}; cash=7; iron=0; proposalCount=0
    GameConfiguration={GetValue=function(k) assert(k=='CIV6_PLUS_BOOT');return boot end}
    Game.GetCurrentGameTurn=function() return turn end
    local p=Players[0]; local d=p:GetDiplomacy(); local other=Players[1]
    d.IsAtWarWith=function()return war end
    d.CanMakePeaceWith=function()return true end
    d.IsDiplomaticActionValid=function()return true end
    d.GetAllianceType=function()return ally end
    d.GetAllianceTurnsUntilExpiration=function()return expire end
    d.GetAllianceLevel=function()return 2 end
    d.GetGrievancesAgainst=function()return 0 end; d.GetVisibilityOn=d.GetGrievancesAgainst
    d.HasDelegationAt=function()return false end; d.HasEmbassyAt=d.HasDelegationAt
    other.GetDiplomaticAI=function()return {GetDiplomaticStateIndex=function()return state end,
        GetDiplomaticModifiers=function()return {} end} end
    other.GetTreasury=function()error('private treasury')end
    other.GetResources=function()error('private stockpile')end
    other.IsMajor=function()return true end; d.HasMet=function(_,id)return id==1 end
    PlayerConfigurations[1].GetLeaderName=function()return 'Test' end
    p.GetCulture=function()return {HasCivic=function()return true end} end
    p.GetTreasury=function()return {GetGoldBalance=function()return cash end} end
    p.GetResources=function()return {IsResourceVisible=function(_,h)return h==141 end,
        GetResourceAmount=function(_,k)assert(k=='RESOURCE_IRON');return iron end} end
    GameInfo.Resources[41].ResourceType='RESOURCE_IRON'
    GameInfo.DiplomaticStates={[5]={StateType='DIPLO_STATE_DECLARED_FRIEND'},
        [6]={StateType='DIPLO_STATE_FRIENDLY'},[7]={StateType='DIPLO_STATE_ALLIED'}}
    GameInfo.Civics={CIVIC_DIPLOMATIC_SERVICE={Index=21}}
    DB={MakeHash=function(k)assert(k=='ALLIANCE_RESEARCH');return -987 end}
    GameInfo.Alliances={[3]={Index=3,Hash=-987,AllianceType='ALLIANCE_RESEARCH'},
        [4]={Index=4,Hash=97,AllianceType='ALLIANCE_ECONOMIC'}}
    GameInfo.Alliances.ALLIANCE_RESEARCH=GameInfo.Alliances[3]
    DealAgreementTypes.MAKE_PEACE=15
    local get=DealManager.GetWorkingDeal
    function DealManager.GetWorkingDeal(dir,a,b)
        local t=get(dir,a,b)
        if dir==DealDirection.OUTGOING and t then
            local add=t.AddItemOfType
            function t:AddItemOfType(kind,from)
                local item=add(self,kind,from); item.SetLocked=function(_,v)locked=v end;return item
            end
            function t:Validate()
                validated=true
                if self.items[1].subType==15 and not unilateral then
                    self:AddItemOfType(DealItemTypes.AGREEMENTS,1):SetSubType(15)
                end
                if extra then self:AddItemOfType(DealItemTypes.GOLD,0):SetAmount(500) end
            end
            t.IsValid=function()return true end
        elseif dir==DealDirection.INCOMING and change and t then t.items[1].amount=999 end
        return t
    end
    function DealManager.HasPendingDeal()return pending end
    function DealManager.SendWorkingDeal(a)
        sends[#sends+1]=a
        if a==DealProposalAction.EQUALIZE then pending=true end
        if a==DealProposalAction.PROPOSED then proposalCount=proposalCount+1 end
    end
    ''')
    return vm


class OfflineConnection:
    def __init__(self, vm, on_poll=''):
        self.vm, self.on_poll = vm, on_poll
        self.polls = 0

    async def execute_write(self, code):
        if 'observe(target,' in code:
            self.polls += 1
            assert 'SendWorkingDeal' not in code and 'RequestSession' not in code
            if self.polls == 2:
                self.vm.execute(self.on_poll)
        return _run(self.vm, code)


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(asyncio, 'sleep', AsyncMock())


def test_alliance_negative_hash_late_effect_expiry_and_no_repeat():
    vm = _diplomacy_vm()
    conn = OfflineConnection(vm, 'ally=3;state=7')
    gs = GameState(conn)
    text = asyncio.run(gs.form_alliance(1, 'RESEARCH'))
    assert 'pollDelayMs=120' in text and 'final=RELATION_CONFIRMED' in text
    assert 'turnsLeft=30' in text and 'VT|4|13|-987' in list(vm.globals().log.values())
    assert vm.eval('locked and validated and proposalCount==1')
    vm.execute('turn=162;expire=29')
    report = narrate.narrate_diplomacy(asyncio.run(gs.get_diplomacy()))
    assert 'RESEARCH alliance Lv2, 29 turns left' in report
    assert 'turn=161 observedTurn=162' in report
    assert 'ALREADY_ALLIED' in asyncio.run(gs.form_alliance(1, 'RESEARCH'))
    assert vm.globals().proposalCount == 1
    vm.execute("boot=string.rep('b',24)")
    assert 'ticket=' not in narrate.narrate_diplomacy(asyncio.run(gs.get_diplomacy()))


@pytest.mark.parametrize('mutation', ['state=7;ally=4', 'state=7;ally=3;expire=nil', 'state=7;ally=3;expire=0', 'ally=3'])
def test_alliance_wrong_kind_or_unknown_expiry_never_confirmed(mutation):
    vm = _diplomacy_vm()
    result = asyncio.run(GameState(OfflineConnection(vm, mutation)).form_alliance(1, 'RESEARCH'))
    assert 'final=UNCONFIRMED' in result and 'REJECTED' not in result
    assert vm.globals().proposalCount == 1


def test_changed_alliance_terms_never_accepted_or_closed():
    vm = _diplomacy_vm(); vm.execute('change=true')
    result = asyncio.run(GameState(OfflineConnection(vm)).form_alliance(1, 'RESEARCH'))
    assert 'COUNTER_PENDING' in result and 'openSession=501' in result
    assert list(vm.globals().sends.values()) == [1]


def test_friendship_session_not_proof_and_peace_delayed():
    vm = _diplomacy_vm(); vm.execute('state=6')
    gs = GameState(OfflineConnection(vm))
    result = asyncio.run(gs.send_diplomatic_action(1, 'DECLARE_FRIENDSHIP'))
    assert 'SESSION_RESPONDED' in result and 'final=UNCONFIRMED' in result
    assert 'ACCEPTED' not in result
    assert 'ALREADY_REQUESTED' in asyncio.run(gs.send_diplomatic_action(1, 'DECLARE_FRIENDSHIP'))
    vm.execute('turn=209;war=true')
    result = asyncio.run(GameState(OfflineConnection(vm, 'war=false')).propose_peace(1))
    assert 'final=RELATION_CONFIRMED' in result and 'war=false' in result
    assert vm.globals().proposalCount == 1


@pytest.mark.parametrize('mutation', ['unilateral=true','extra=true'])
def test_white_peace_requires_both_sides_without_concessions(mutation):
    vm = _diplomacy_vm(); vm.execute('war=true;'+mutation)
    result = asyncio.run(GameState(OfflineConnection(vm)).propose_peace(1))
    assert 'Error:' in result and vm.globals().proposalCount == 0
    assert vm.eval('locked and validated')


def test_preview_counter_can_remain_no_second_offer_or_autoaccept():
    vm = _diplomacy_vm(); gs = GameState(OfflineConnection(vm))
    items = [dict(type='GOLD', amount=35)]
    preview = asyncio.run(gs.test_trade(1, items, []))
    assert 'PREVIEW_ONLY' in preview and 'pendingDeal=true' in preview and 'openSession=501' in preview
    assert 'PENDING_DIPLOMACY' in asyncio.run(gs.propose_trade(1, items, []))
    assert list(vm.globals().sends.values()) == [4]


def test_counter_pending_cash_received_but_no_local_resource():
    vm = _diplomacy_vm(); vm.execute('change=true')
    items = [dict(type='GOLD', amount=90), dict(type='RESOURCE',name='RESOURCE_IRON',amount=20)]
    gs = GameState(OfflineConnection(vm, 'cash=cash+90'))
    result = asyncio.run(gs.propose_trade(1, [], items))
    assert 'COUNTER_PENDING' in result and 'SETTLEMENT_UNCONFIRMED' in result
    assert 'GOLD:7->97 delta=90 expected=90' in result
    assert 'RESOURCE_IRON:0->0 delta=0 expected=20' in result
    assert list(vm.globals().sends.values()) == [1]


def test_local_cash_change_not_proof_and_dispatch_error_not_replayed():
    vm = _diplomacy_vm(); gs = GameState(OfflineConnection(vm, 'cash=cash-7'))
    items = [dict(type='GOLD', amount=7)]
    result = asyncio.run(gs.propose_trade(1, items, []))
    assert 'DELTAS_MATCH_NOT_PROOF' in result and 'delta=-7 expected=-7' in result
    assert 'ALREADY_REQUESTED' in asyncio.run(gs.propose_trade(1, items, []))
    assert vm.globals().proposalCount == 1
    dispatch = AsyncMock(side_effect=TimeoutError('lost receipt'))
    result = asyncio.run(GameState(SimpleNamespace(execute_write=dispatch)).propose_peace(1))
    assert 'OUTCOME_UNKNOWN' in result and dispatch.await_count == 1


def test_active_gpt_count_excludes_older_deals_and_is_not_lump_sum():
    vm = _diplomacy_vm()
    vm.execute('''
    DealItemSubTypes={NONE=0}; active=0
    function DealManager.GetPlayerDeals(me,other)
        assert(me==0 and other==1)
        return {{FindItemsByType=function(_,kind,sub,from)
            assert(kind==DealItemTypes.GOLD and sub==0 and from==1)
            local rows={}
            for i=0,active do
                rows[#rows+1]={GetEnactedTurn=function()return i==0 and 140 or 161 end,
                    GetDuration=function()return 30 end,GetAmount=function()return 9 end}
            end
            return rows
        end}}
    end
    ''')
    gs = GameState(OfflineConnection(vm, 'active=1'))
    result = asyncio.run(gs.propose_trade(1, [], [dict(type='GOLD', amount=9, duration=30)]))
    assert 'receive GPT x9/30T enactedCountDelta=1' in result and 'GOLD:' not in result
    assert 'SETTLEMENT_UNKNOWN' in result


def test_review_separate_from_effect_and_victory_sources():
    vm = normal_ui._runtime(normal_ui._base_scenario(inSession=False, turnsLeft=0))
    vm.execute('''
    local wc=Game.GetWorldCongress(); local r=wc:GetResolutions(0)[1]
    r.Winner=0; r.ChosenOption='ACTIVE_B';r.ChosenLabel='B'
    function wc:GetReview(id)
        assert(id==0)
        return {Resolutions={Stage=4,{Type=r.Type,ChosenLabel='A',ChosenOption='OLD_A',ChosenThing=2,
            PlayerSelections={{PlayerID=0,OptionChosen=2,Votes=9,ResolutionTarget=0},
                              {PlayerID=2,OptionChosen=1,Votes=9,ResolutionTarget=2}}}}}
    end
    function PlayersStats()return {GetDiplomaticVictoryPoints=function()return 16 end,
        GetDiplomaticVictoryPointsTooltip=function()return 'Wonder +4' end}end
    Players[0].GetStats=PlayersStats
    ''')
    vm.execute(congress.build_world_congress_query())
    report = narrate.narrate_world_congress(congress.parse_world_congress_response(normal_ui._prints(vm)))
    assert 'Active effect B (中国): ACTIVE_B' in report and 'Active effect ? (学院): unknown' in report
    assert 'our recorded vote=B x9 target=0' in report
    assert 'A=9, B=9 (tie); outcome=A target=2; OLD_A' in report
    assert 'VP now=16; sources (all): Wonder +4' in report


def test_stage_change_does_not_end_special_or_revote_normal():
    vm = normal_ui._runtime(normal_ui._base_scenario())
    vm.execute('''
    stage=11;DB={MakeHash=function(k)return k=='TURNSEG_WORLDCONGRESS_1' and 11 or 12 end}
    Game.GetCurrentTurnSegment=function()return stage end
    GameConfiguration={GetValue=function()return string.rep('b',24) end}
    local dispatch=UI.RequestPlayerOperation
    UI.RequestPlayerOperation=function(p,op,params) dispatch(p,op,params); if op=='SUBMIT' then stage=12 end end
    ''')
    code = congress.build_register_wc_voter(normal_ui.EXPLICIT_VOTES)
    vm.execute(code)
    sent = vm.globals().__civmcp_wc_receipt
    assert 'rawTargets=' in sent and 'LOC_DISTRICT_CAMPUS_NAME' in sent
    assert '|resume=NOT_SENT:STAGE_CHANGED|boot='+'b'*24 in sent
    vm.execute(code)
    assert len(normal_ui._ops(vm)) == 3 and len(vm.globals().__actions) == 0


def _special(**changes):
    vm = council_ui.fresh(); vm.execute('state.in_session=true;state.segment=12')
    council_ui.prep_ballot(vm, Type=None, **changes)
    vm.execute('''
    PlayerOperations.WORLD_CONGRESS_SUBMIT_TURN=99
    Game.GetCurrentGameTurn=function()return 59 end
    Players[0].IsTurnActive=function()return false end
    ''')
    return vm


def _finish(vm, action='submit_special_session'):
    vm.globals()._order = vm.eval(council_ui._wrap(play_ballot.LUA))
    return council_ui.call(vm, action, execute=True)


VOTE = dict(discussion_type='WC_EMERGENCY_WORLD_GAMES', sender_id=1, target_id=2, votes=2)


@pytest.mark.parametrize('choice,sign', [('support_discussion', 2), ('oppose_discussion', -2)])
def test_missing_hash_votes_by_unique_sender_target_once(choice, sign):
    vm = _special()
    assert council_ui.call(vm, choice, execute=True, **VOTE)[0]
    assert vm.globals().sent_params.votes == sign and vm.globals().sent_params.discussion is None
    assert council_ui.call(vm, choice, execute=True, **VOTE)==(False,'ALREADY_REQUESTED')
    assert _finish(vm)[0]
    assert _finish(vm)==(False,'ALREADY_REQUESTED') and vm.globals().sent==2


def test_explicit_abstention_only_and_changed_ballot():
    vm = _special(VotingRestriction='WC_VOTING_BLOCKER_HAVENT_MET_TARGET')
    assert council_ui.call(vm,'support_discussion',execute=True,**VOTE)==(False,'UPVOTE_BLOCKED')
    assert _finish(vm)==(False,'VOTE_FIRST_OR_EXPLICITLY_ABSTAIN')
    assert vm.globals().sent==0 and _finish(vm,'submit_with_abstentions')[0]
    assert vm.globals().sent==1
    vm = _special()
    assert council_ui.call(vm,'support_discussion',execute=True,**VOTE)[0]
    council_ui.prep_ballot(vm, TypeName='OTHER')
    assert _finish(vm)==(False,'BALLOT_CHANGED')
    vm.execute('state.segment=11')
    assert _finish(vm,'submit_with_abstentions')==(False,'NOT_SPECIAL_SESSION')
    assert vm.globals().sent==1


def test_panel_missing_type_and_unknown_blocker_not_ineligible():
    vm, _ = panel_ui.run_query()
    vm.execute('''
    lines={}
    function wc:GetProposals(id) return {Proposals={{ProposalsOfType={
        {Sender=1,Target=2,TypeName='TEST',VotingRestriction='MISSING'},
        {Sender=1,Target=3,TypeName='TEST',VotingRestriction='WC_VOTING_BLOCKER_AM_TARGET_OF_HOSTILE'}
    }}}} end
    ''')
    vm.execute('function query()\n'+plus_observe._BASE+plus_council._QUERY+'\nend;query()')
    rows = plus_observe._parse(list(vm.globals().lines.values()))['council']['ballot_proposals']
    assert rows['1']['type_mapping']=='name_only' and not rows['1']['type_hash_required']
    assert rows['1']['support_status']=='UNKNOWN_VOTING_BLOCKER'
    assert rows['2']['support_status']=='BLOCKED' and rows['2']['oppose_status']=='PREVIEW_REQUIRED'
