"""Separate last-load evidence, live probes and static configuration."""
import collections
import os
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from .plus_api import tool

from civ_mcp.paths import LOCAL as ROOT
TABLES={'technology':('Technologies','TechnologyType'),'civic':('Civics','CivicType'),
        'resource':('Resources','ResourceType'),'unit':('Units','UnitType'),
        'district':('Districts','DistrictType'),'building':('Buildings','BuildingType'),
        'project':('Projects','ProjectType'),'modifier':('Modifiers','ModifierId'),
        'leader':('Leaders','LeaderType'),'trait':('Traits','TraitType')}
TOOLS=[tool('get_active_mods','区分常驻服务当前可见模组与最近加载日志，统计回滚、数据库和 Lua 错误；不推断已生效。'),
       tool('plan_unlocks','只读：按最近 Gameplay 缓存展开科技/市政依赖并去重。返回可预览的 lab_prepare 步骤分组，不执行。',
            {'targets':{'type':'array','items':{'type':'string'},'minItems':1,'maxItems':20}},['targets']),
       tool('lookup_game_type','在最近一次 Gameplay 缓存中查 Type；可用于准备科技、市政、资源或单位测试。',
            {'kind':{'type':'string','enum':list(TABLES)},'contains':{'type':'string'}},['kind','contains']),
       tool('get_modifier_breakdown','查最近 Gameplay 库的静态修饰符来源、参数、条件；不是运行时激活证明。',
            {'modifier':{'type':'string'}},['modifier'])]


def report(api):
    text={}; times={}
    for kind in ('Lua','Modding','Database'):
        p=ROOT/'Logs'/(kind+'.log')
        if p.is_file():
            times[kind]=p.stat().st_mtime
            text[kind]=p.read_text(encoding='utf-8-sig',errors='replace')
    session=api.session()
    out={'session':session,'log_mtime':times,'live_ids':None,'source':'last logs, not necessarily live'}
    mod=text.get('Modding','')
    out['log_mods']=dict(re.findall(r'\]\s+([\da-fA-F-]{36}) \(([^\r\n]+)\)',mod))
    out['rollback']=('rollback to vanilla' in mod.lower()) if mod else None
    out['apply_count']=mod.count('Finished Apply Settings') if mod else None
    for key,pattern in [('Lua',r'Runtime Error|\bERROR\b|handler error|hook failed'),('Database',r'\bERROR\b')]:
        if key in text:
            counts=collections.Counter(line.partition('] ')[-1][:240] for line in text[key].splitlines() if re.search(pattern,line,re.I))
            out[key]={'count':sum(counts.values()),'examples':counts.most_common(8)}
    if session.get('gameCoreReady'):
        try:
            status=api.get('/api/test/ai-mod-status')
            if status.get('active_mods_available'): out['live_ids']=status.get('active_mods')
        except Exception as exc:
            out['live_error']=str(exc)[:300]
    return out


def unlocks(c, targets):
    if not isinstance(targets,list) or not 1<=len(targets)<=20:
        raise ValueError('targets: 1–20')
    complete,visiting=set(),set()
    steps=[]
    def visit(key):
        if not re.fullmatch(r'(TECH|CIVIC)_[A-Za-z0-9_]{1,100}',key):
            raise ValueError('请输入科技或市政内部 Type')
        if key in visiting: raise ValueError('循环依赖: '+key)
        if key in complete: return
        visiting.add(key)
        op='technology' if key.startswith('TECH_') else 'civic'
        table,col=TABLES[op]
        if not c.execute(f'SELECT 1 FROM {table} WHERE {col}=?',(key,)).fetchone():
            raise ValueError('未知 Type: '+key)
        sql=('SELECT PrereqTech FROM TechnologyPrereqs WHERE Technology=? ORDER BY 1' if op=='technology'
             else 'SELECT PrereqCivic FROM CivicPrereqs WHERE Civic=? ORDER BY 1')
        for prereq, in c.execute(sql,(key,)): visit(prereq)
        visiting.remove(key)
        complete.add(key)
        steps.append({'action':op,'key':key})
    for key in targets: visit(key)
    return {'count':len(steps),'batches':[steps[i:i+20] for i in range(0,len(steps),20)]}


def dispatch(name,args,api):
    if name=='get_active_mods': return report(api)
    db=ROOT/'Cache'/'DebugGameplay.sqlite'
    out={'source':'Gameplay cache / static only','mtime':db.stat().st_mtime}
    with closing(sqlite3.connect(db.resolve().as_uri()+'?mode=ro',uri=True,timeout=1)) as c:
        c.row_factory=sqlite3.Row
        if name=='plan_unlocks': return dict(out,**unlocks(c,args['targets']))
        def rows(sql,*params): return [dict(r) for r in c.execute(sql,params)]
        if name=='lookup_game_type':
            table,col=TABLES[args['kind']]
            out['matches']=[v[0] for v in c.execute(f'SELECT {col} FROM {table} WHERE instr(upper({col}),upper(?))>0 ORDER BY 1 LIMIT 101',(args['contains'],))]
            out['truncated']=len(out['matches'])>100
            out['matches']=out['matches'][:100]
            return out
        key=args['modifier']
        item=rows('SELECT * FROM Modifiers WHERE ModifierId=?',key)
        if not item: raise ValueError('未在 Gameplay 缓存中找到该修饰符')
        out.update(modifier=item[0],active=None,sources={},conditions={})
        out['arguments']=rows('SELECT * FROM ModifierArguments WHERE ModifierId=?',key)
        available={r[0] for r in c.execute("select name from sqlite_master where type='table'")}
        for table in ('TraitModifiers','BuildingModifiers','DistrictModifiers','UnitAbilityModifiers','PolicyModifiers','BeliefModifiers','GovernorPromotionModifiers','ImprovementModifiers','ProjectCompletionModifiers','GameModifiers'):
            if table in available and 'ModifierId' in {r[1] for r in c.execute(f'pragma table_info({table})')}:
                matched=rows(f'SELECT * FROM {table} WHERE ModifierId=? LIMIT 100',key)
                if matched: out['sources'][table]=matched
        for kind in ('OwnerRequirementSetId','SubjectRequirementSetId'):
            req=item[0].get(kind)
            if req:
                out['conditions'][kind]=rows('''SELECT s.RequirementSetType,r.*,a.Name,a.Value FROM RequirementSets s
                    JOIN RequirementSetRequirements x USING(RequirementSetId) JOIN Requirements r USING(RequirementId)
                    LEFT JOIN RequirementArguments a USING(RequirementId) WHERE s.RequirementSetId=? LIMIT 100''',req)
    return out
