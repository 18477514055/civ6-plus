"""Finish a stage-two ballot only by explicit ticket. Do not touch stage one."""
SPECS={'submit_special_session':{},'submit_with_abstentions':{}}
LUA=r'''
local wc=Game.GetWorldCongress()
local open=wc and wc:IsInSession() and Game.GetCurrentTurnSegment()==DB.MakeHash('TURNSEG_WORLDCONGRESS_2')
put('special_session',open==true)
put('favor',player:GetFavor())
local key=a.boot..':'..a.turn..':'..me
put('submission_requested',__civmcp_special_submit==key)
if reading then return end
check(open,'NOT_SPECIAL_SESSION')
check(__civmcp_special_submit~=key,'ALREADY_REQUESTED')
local proposals=wc:GetProposals(me)
check(proposals and type(proposals.Proposals)=='table','UNKNOWN_BALLOT')
local n,missing,seen=0,0,{}
for _,group in pairs(proposals.Proposals) do
    check(type(group)=='table' and type(group.ProposalsOfType)=='table','UNKNOWN_BALLOT')
    for _,p in pairs(group.ProposalsOfType) do
        check(type(p)=='table' and type(p.Sender)=='number' and type(p.Target)=='number','UNKNOWN_PROPOSAL')
        n=n+1
        local pair=tostring(p.Sender)..':'..tostring(p.Target)
        check(not seen[pair],'AMBIGUOUS_PROPOSAL')
        seen[pair]=true
        put('proposal.'..pair,p.TypeName)
        put('restriction.'..pair,p.VotingRestriction)
        put('disabled.'..pair,p.Disabled)
        local request=key..':'..pair
        local choice=(__civmcp_discussion_sent or {})[request]
        if choice then
            check((__civmcp_discussion_type or {})[request]==p.TypeName,'BALLOT_CHANGED')
            check((__civmcp_discussion_dispatched or {})[request],'VOTE_DISPATCH_UNKNOWN')
        end
        put('choice.'..pair,choice or 'NOT_REQUESTED')
        if not choice and not p.Disabled then missing=missing+1 end
    end
end
put('count',n)
put('unrequested',missing)
check(n>0,'EMPTY_BALLOT')
put('explicit_abstentions',a.action=='submit_with_abstentions')
check(missing==0 or a.action=='submit_with_abstentions','VOTE_FIRST_OR_EXPLICITLY_ABSTAIN')
check(PlayerOperations.WORLD_CONGRESS_SUBMIT_TURN~=nil,'OPERATION_UNAVAILABLE')
if execute then
    __civmcp_special_submit=key
    local sent=UI.RequestPlayerOperation(me,PlayerOperations.WORLD_CONGRESS_SUBMIT_TURN,{})
    check(sent~=false,'SUBMIT_REFUSED')
    if Game.GetCurrentGameTurn and Game.GetCurrentGameTurn()==a.turn and player:IsTurnActive()
       and wc:IsInSession() and Game.GetCurrentTurnSegment()==DB.MakeHash('TURNSEG_WORLDCONGRESS_2') then
        put('end_requested',true)
        UI.RequestAction(ActionTypes.ACTION_ENDTURN)
    end
end
'''
