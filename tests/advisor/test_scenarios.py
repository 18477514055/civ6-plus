"""advisor.scenarios 独立测试：导出形状、三工具边界、未知不编造与情景算术案例。

案例读数均为合成夹具，只作为只读参照；测试不读取游戏、不联网、不写台账。
"""

from __future__ import annotations

import ast
import copy
import json
import math
import sys
from pathlib import Path

import pytest

_SRC = Path(__file__).resolve().parents[2] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from civ_mcp.advisor import scenarios as S  # noqa: E402


# ══════════════════════════════════════════════════════════════════════════
# 公共辅助
# ══════════════════════════════════════════════════════════════════════════
def _ok(tool: str, args: dict, api=None) -> dict:
    r = S.dispatch(tool, args, api=api)
    assert r["ok"] is True, r.get("error")
    assert r["tool"] == tool
    assert isinstance(r["summary"], str) and len(r["summary"]) > 200
    assert isinstance(r["result"], dict)
    assert r["meta"]["offline_calculator"] is True
    assert r["meta"]["api_used"] is False
    return r


def _bad(tool: str, args) -> dict:
    r = S.dispatch(tool, args, api=None)
    assert r["ok"] is False, r
    assert r["tool"] == tool
    assert set(r["error"]) >= {"code", "message", "issues"}
    return r


def _bad_paths(tool: str, args) -> list[str]:
    r = _bad(tool, args)
    assert r["error"]["code"] == "INVALID_ARGUMENTS", r
    return [i["path"] for i in r["error"]["issues"]]


def _plan(res: dict, plan_id: str) -> dict:
    """接受 dispatch 返回的信封或 result 本体，按 id 取方案。"""
    if "result" in res:
        res = res["result"]
    return next(p for p in res["plans"] if p["id"] == plan_id)


def _wonder_of(res: dict, name: str) -> dict:
    if "result" in res:
        res = res["result"]
    return next(c for c in res["candidates"] if c["name"] == name)


# ── campaign 构造器 ────────────────────────────────────────────────────────
def _u(name="单位", power=100, hp=100, arrival=0, wall=10, city=10):
    d = {"name": name, "power": power, "arrival_turn": arrival, "wall_damage_per_turn": wall, "city_damage_per_turn": city}
    d['can_capture'] = True
    if hp is not None:
        d["hp"] = hp
    return d


def _defender(**over):
    base = {"city_name": "目标城", "city_hp": 100, "walls_hp": 0, "garrison_power": 50}
    base.update(over)
    return base


def _camp(units, defender=None, **extra):
    args = {"attacker": {"label": "我方", "units": units}, "defender": defender or _defender()}
    args.update(extra)
    return args


# ── wonder 构造器 ──────────────────────────────────────────────────────────
def _w(name="奇观", city="首都", rem=100, ppt=10, prereq=True, **extra):
    d = {"name": name, "city": city, "production_remaining": rem, "production_per_turn": ppt, "prerequisites_met": prereq}
    d.update(extra)
    return d


def _wonder(cands, **extra):
    args = {"candidates": cands}
    args.update(extra)
    return args


# ── religion 构造器 ────────────────────────────────────────────────────────
def _rel(player=None, prophet=None, **extra):
    p = {"can_found_religion": True}
    p.update(player or {})
    pr = {"our_points": 0, "our_points_per_turn": 4, "cost_points": 60}
    pr.update(prophet or {})
    args = {"player": p, "prophet": pr}
    args.update(extra)
    return args


# ══════════════════════════════════════════════════════════════════════════
# 一、导出形状、schema 质量、纯离线约束
# ══════════════════════════════════════════════════════════════════════════
def test_tools_export_exact_names_and_shape():
    assert isinstance(S.TOOLS, list)
    assert [t["name"] for t in S.TOOLS] == ["advisor_campaign", "advisor_wonder", "advisor_religion"]
    for t in S.TOOLS:
        assert set(t) == {"name", "description", "inputSchema"}
        assert isinstance(t["description"], str) and len(t["description"]) > 80
        assert "取数工具" in t["description"]  # 每个工具都说明用哪些已有工具取数
        assert isinstance(t["inputSchema"], dict)
        assert t["inputSchema"]["type"] == "object"
        assert t["inputSchema"]["additionalProperties"] is False
        # 可 JSON 序列化（MCP 分派层要求）
        dumped = json.dumps(t, ensure_ascii=False)
        assert "胜率" not in dumped
        assert json.loads(dumped) == t


def _walk_schema(node, path):
    """每个 properties 下的字段都必须带非空中文描述；对象数组的元素 schema 也要有描述。"""
    if isinstance(node, dict):
        for key, sub in node.get("properties", {}).items():
            assert isinstance(sub, dict), f"{path}.{key}"
            assert isinstance(sub.get("description"), str) and sub["description"].strip(), f"缺少描述：{path}.{key}"
            _walk_schema(sub, f"{path}.{key}")
        items = node.get("items")
        if isinstance(items, dict):
            if items.get("type") == "object":
                assert isinstance(items.get("description"), str) and items["description"].strip(), f"缺少 items 描述：{path}[]"
            _walk_schema(items, f"{path}[]")


def test_schema_every_field_has_description():
    for t in S.TOOLS:
        _walk_schema(t["inputSchema"], t["name"])


def test_module_imports_are_pure_stdlib_offline():
    src = Path(S.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert imported <= {"__future__", "math", "typing"}, imported
    for banned in ("socket", "urllib", "http", "requests", "subprocess", "sqlite3", "pathlib", "os"):
        assert banned not in imported


def test_dispatch_unknown_tool_and_non_dict_args():
    r = S.dispatch("advisor_nope", {}, api=None)
    assert r["ok"] is False and r["error"]["code"] == "UNKNOWN_TOOL"
    assert "advisor_campaign" in r["error"]["message"]
    assert S.dispatch(None, {}, api=None)["error"]["code"] == "UNKNOWN_TOOL"  # type: ignore[arg-type]

    for tool in ("advisor_campaign", "advisor_wonder", "advisor_religion"):
        r = S.dispatch(tool, ["not", "an", "object"], api=None)  # type: ignore[arg-type]
        assert r["ok"] is False and r["error"]["code"] == "INVALID_ARGUMENTS"
        assert r["error"]["issues"][0]["path"] == "$"
        r2 = S.dispatch(tool, None, api=None)  # type: ignore[arg-type]
        assert r2["ok"] is False and r2["error"]["code"] == "INVALID_ARGUMENTS"


class _ExplodingApi:
    """api 保留不用：任何属性访问/调用都视为失败。"""

    def __getattr__(self, item):
        raise AssertionError(f"api 不应被访问：{item}")

    def __call__(self, *a, **k):
        raise AssertionError("api 不应被调用")


def _sample_campaign():
    return {
        "current_turn": 55,
        "attacker": {"label": "德国", "units": [_u("剑客", power=60, hp=100, arrival=0, wall=0, city=20)]},
        "defender": _defender(city_name="雅典", city_hp=100, walls_hp=0, garrison_power=50, city_ranged_attack_per_turn=5),
    }


def _sample_wonder():
    return _wonder(
        [
            _w(
                "基尔瓦基斯瓦尼",
                city="法兰克福",
                rem=100,
                ppt=10,
                coverage={"covered_cities": 5, "effect_summary": "沿海城市加成", "yield_type": "science", "extra_yield_per_turn": 4},
                race={"known_rivals": [{"name": "对手甲", "turns_to_complete": 12, "source": "截图"}]},
                failure={"production_invested": 60, "refund_on_loss": 10, "fallback_project": "学院"},
            )
        ],
        empire={"city_count": 7},
    )


def _sample_religion():
    return _rel(
        player={"civ_name": "测试文明", "faith_now": 90, "faith_per_turn": 10},
        prophet={
            "our_points": 20,
            "our_points_per_turn": 8,
            "cost_points": 60,
            "patronize_faith_cost": 150,
            "remaining_prophets": 2,
            "rivals": [{"name": "对手A", "points": 10, "points_per_turn": 5}],
        },
        fallback={"pantheon_founded": False, "pantheon_faith_cost": 40, "missionary_faith_cost": 80, "spread_targets": 2},
    )


@pytest.mark.parametrize(
    "tool,args_factory",
    [
        ("advisor_campaign", _sample_campaign),
        ("advisor_wonder", _sample_wonder),
        ("advisor_religion", _sample_religion),
    ],
)
def test_dispatch_ignores_api_is_deterministic_and_never_mutates_inputs(tool, args_factory):
    args = args_factory()
    snapshot = copy.deepcopy(args)
    r1 = _ok(tool, args, api=_ExplodingApi())
    r2 = _ok(tool, copy.deepcopy(args), api={"anything": 1})
    assert r1 == r2
    assert args == snapshot  # 输入不被修改
    # 不输出概率/胜率式措辞
    blob = json.dumps(r1, ensure_ascii=False)
    for banned in ("胜率", "概率", "几率", "胜算", "赔率"):
        assert banned not in blob, banned
    # 建议必须包含执行、复查、假设与数据来源
    res = r1["result"]
    for key in ("execution_steps", "recheck_triggers", "assumptions", "data_sources"):
        assert res[key], key
    for banned in ("胜率", "概率", "几率", "胜算"):
        assert banned not in r1["summary"]
    assert "取数" in r1["summary"] or "数据来源" in r1["summary"]


# ══════════════════════════════════════════════════════════════════════════
# 二、advisor_campaign
# ══════════════════════════════════════════════════════════════════════════
def test_winnable_does_not_imply_worth_fighting():
    args = _camp([_u(city=50)], _defender(city_ranged_attack_per_turn=1,city_regen_per_turn=0))
    def strategy():return _ok('advisor_campaign',args)['result']['strategic_check']
    assert strategy()['verify']
    args['strategy']=dict(at_war=False,objective='保住关隘',diplomacy_allows=True,home_defended=True,
                          supply_secure=True,occupation_viable=True,beats_peaceful_alternative=False)
    assert '暂不宣战' in strategy()['verdict']
    args['strategy']['beats_peaceful_alternative']=True
    assert '可考虑有限战争' in strategy()['verdict']
    args['strategy'].update(rival_eta=1,at_war=True)
    assert '议和' in strategy()['verdict']


def test_campaign_needs_a_finisher():
    archer = dict(_u(city=200), can_capture=False)
    for group in [[archer], [archer,_u(arrival=3)], [{k:v for k,v in archer.items() if k!='can_capture'}]]:
        result = _ok('advisor_campaign',_camp(group))['result']
        assert result['recommendation']['choice']=='withdraw'


def test_campaign_basic_capture_wall_break_and_attrition():
    args = _camp(
        [_u("剑客", power=100, hp=100, arrival=0, wall=20, city=15)],
        _defender(city_hp=100, walls_hp=60, garrison_power=50, city_ranged_attack_per_turn=5),
    )
    r = _ok("advisor_campaign", args)
    res = r["result"]
    p = _plan(r, "immediate")
    # 城墙 60/20 = 3 回合，T+2 归零；内血 100/15 → 第 7 个回合 T+6 归零
    assert p["wall_break_turn"] == 2
    assert p["capture_turn"] == 6
    assert p["first_turn_state"] == {"walls_hp": 40, "city_hp": 85}
    assert p["city_damage_per_turn_at_capture"] == 15
    assert p["net_city_damage_per_turn_at_capture"] == 15
    attr = p["attrition"]
    assert attr["available"] is True
    assert attr["exposed_turns"] == 7  # T+0..T+6，含两端
    assert attr["damage_taken"] == 35
    assert attr["hp_pool"] == 100
    assert attr["pct"] == 35
    assert attr["level"] == "可控"
    assert p["status"] == "可行"
    assert res["recommendation"]["choice"] == "immediate"
    assert res["recommendation"]["base"] == "feasible"
    assert "T+6" in res["recommendation"]["reason"]
    # 无征兵数据：不生成 levy 方案，且明确说明未评估
    assert [q["id"] for q in res["plans"]] == ["immediate", "assemble"]
    assert res["levy"]["provided"] is False and "未评估" in res["levy"]["verdict"]
    assert any("未提供征兵数据" in u for u in res["unknowns"])
    assert "T+6" in r["summary"] and "局部战役顾问" in r["summary"]
    assert "退出触发条件" in r["summary"] and "复查触发条件" in r["summary"]


def test_campaign_arrivals_and_enemy_reinforcements():
    args = _camp(
        [
            _u("剑士A", power=80, hp=100, arrival=0, wall=10, city=10),
            _u("剑士B", power=60, hp=100, arrival=2, wall=20, city=15),
        ],
        _defender(
            city_hp=90,
            walls_hp=30,
            garrison_power=70,
            city_ranged_attack_per_turn=4,
            reinforcements=[{"name": "敌方援军", "power": 40, "arrival_turn": 3}],
        ),
    )
    res = _ok("advisor_campaign", args)["result"]
    imm = _plan(res, "immediate")
    asm = _plan(res, "assemble")
    # 立即攻城（仅 A）：10/回合破 30 墙（T+2），10/回合打 90 内血 → T+8
    assert imm["capture_turn"] == 8 and imm["wall_break_turn"] == 2
    # 集结：T+2 B 到位，对城 10→25，对墙 10→30；内血 90−10−10−25−25−25 = -5 → T+4；墙 T+2 归零
    assert asm["wall_break_turn"] == 2
    assert asm["capture_turn"] == 4
    assert asm["first_turn_state"] == {"walls_hp": 20, "city_hp": 80}
    assert asm["attrition"]["pct"] == 10  # 5 回合 × 4 = 20 / 生命池 200（A+B 都在场）
    assert asm["attrition"]["hp_pool"] == 200
    assert res["recommendation"]["choice"] == "assemble"
    assert "早 4 回合" in res["recommendation"]["reason"]
    tl = {row["turn"]: row for row in res["power_timeline"]}
    assert tl[0] == {"turn": 0, "turn_abs": None, "attacker_power": 80, "defender_power": 70, "ratio": 1.14}
    assert tl[2] == {"turn": 2, "turn_abs": None, "attacker_power": 140, "defender_power": 70, "ratio": 2}
    assert tl[3] == {"turn": 3, "turn_abs": None, "attacker_power": 140, "defender_power": 110, "ratio": 1.27}
    assert res["force"]["total_power"] == 140 and res["force"]["power_now"] == 80
    assert res["force"]["last_arrival_turn"] == 2
    assert res["force"]["enemy_reinforcements"][0]["effective_turn"] == 3
    # 敌方援军不改变伤害时间表（只进战力时间线）
    assert asm["capture_turn"] == 4
    assert any("敌方援军「敌方援军」" in t for t in res["exit_triggers"])
    # 带 current_turn 时绝对回合标签
    args["current_turn"] = 40
    tl2 = {row["turn"]: row for row in _ok("advisor_campaign", args)["result"]["power_timeline"]}
    assert tl2[3]["turn_abs"] == 43


def test_campaign_history_s06_regen_stalemate_recommends_exit():
    """案例 S06：T55 雅典 189→175，T56 回到 195；每轮 14 伤害打不过 20 回复，T59 收下议和。"""
    args = {
        "current_turn": 55,
        "attacker": {"label": "德国", "units": [_u("剑客甲", power=45, hp=60, arrival=0, wall=0, city=7), _u("剑客乙", power=45, hp=45, arrival=0, wall=0, city=7)]},
        "defender": _defender(city_name="雅典", city_hp=189, city_max_hp=200, walls_hp=0, walls_max_hp=0, garrison_power=60, city_regen_per_turn=20),
    }
    r = _ok("advisor_campaign", args)
    res = r["result"]
    for pid in ("immediate", "assemble"):
        p = _plan(res, pid)
        assert p["capture_turn"] is None
        assert p["status"] == "不可行"
        assert any("999 回合模型上限内无法破城" in b for b in p["blockers"])
        assert p["first_turn_state"] == {"walls_hp": 0, "city_hp": 195}  # 189 − 14 + 20 = 195（与 T56 读数一致）
    assert res["recommendation"]["choice"] == "withdraw"
    assert res["recommendation"]["base"] == "none"
    assert any(("14" in t and "20" in t and "无法破城" in t) for t in res["exit_triggers"])
    assert "无法破城" in res["recommendation"]["reason"]
    assert res["withdraw"]["preserved_power"] == 90 and res["withdraw"]["preserved_hp_pool"] == 105


def test_campaign_history_s10_siege_tower_hits_walls_and_city_together():
    """案例 S10：T77 带攻城塔的披甲兵一击令内血 200→160（−40）、墙 100→96（−4）。"""
    args = _camp(
        [_u("披甲战士(攻城塔)", power=70, hp=100, arrival=0, wall=4, city=40)],
        _defender(city_name="雅典", city_hp=200, city_max_hp=200, walls_hp=100, walls_max_hp=100, garrison_power=60, city_ranged_attack_per_turn=6),
    )
    res = _ok("advisor_campaign", args)["result"]
    p = _plan(res, "immediate")
    # 第一回合后：墙 100→96、内血 200→160 —— 与实测一击一致
    assert p["first_turn_state"] == {"walls_hp": 96, "city_hp": 160}
    # 内血 200 / 40 = 5 回合 → T+4 破城；此时城墙只挨了 5×4=20，剩 80 未破（破城不要求先破墙）
    assert p["capture_turn"] == 4
    assert p["wall_break_turn"] is None
    assert p["walls_hp_at_capture"] == 80
    assert p["wall_damage_per_turn_at_breach"] == 4
    assert p["attrition"]["pct"] == 30  # 5 回合 × 6 = 30 / 100
    assert p["status"] == "可行"
    assert "城墙尚未破" in _ok("advisor_campaign", args)["summary"]


def test_campaign_history_s08_levy_laheyr():
    """案例 S08：T71 拉合尔征兵报价 350、金库 350.48→0.48、限期 15 回合；当回合 0 移动。"""
    levy = {
        "available": True,
        "already_active": False,
        "cost_gold": 350,
        "gold_now": 350.48,
        "duration_turns": 15,
        "units": [_u("披甲战士(征召)", power=50, hp=100, arrival=0, wall=0, city=72)],
    }
    args = _camp(
        [_u("剑客", power=60, hp=100, arrival=0, wall=0, city=20)],
        _defender(city_name="新城", city_hp=157, walls_hp=0, garrison_power=80, city_ranged_attack_per_turn=0),
        levy=levy,
        current_turn=71,
    )
    r = _ok("advisor_campaign", args)
    res = r["result"]
    asm = _plan(res, "assemble")
    lv = _plan(res, "levy")
    assert asm["capture_turn"] == 7  # 157/20 → 8 回合，T+7
    assert lv["capture_turn"] == 1  # (20+72)=92/回合 → 157/92 → 2 回合，T+1
    info = res["levy"]
    assert info["gold_ok"] is True
    assert info["gold_after"] == 0.48
    assert info["cost_now"] == 350
    assert info["duration_remaining_turns"] == 15
    assert info["turns_saved"] == 6
    assert info["covers_capture"] is True
    assert info["turns_needed_including_current"] == 2
    assert info["adds_city_damage_per_turn"] == 72 and info["adds_power"] == 50
    assert "可征召且划算" in info["verdict"]
    assert res["recommendation"]["choice"] == "levy"
    assert "另有征召战力 +50" in res["recommendation"]["reason"]
    assert "执行征兵" in " ".join(res["execution_steps"])
    assert "350" in r["summary"] and "0.48" in r["summary"] and "披甲战士(征召)" in r["summary"]
    # 同回合把金库读数改小 → 不可负担，退回常备军方案
    args2 = copy.deepcopy(args)
    args2["levy"]["gold_now"] = 300
    res2 = _ok("advisor_campaign", args2)["result"]
    assert res2["levy"]["gold_ok"] is False and res2["levy"]["gold_after"] == -50
    assert _plan({"result": res2}, "levy")["status"] == "不可行"
    assert any("金币不足" in b for b in _plan({"result": res2}, "levy")["blockers"])
    assert res2["recommendation"]["choice"] == "immediate"


def test_campaign_levy_duration_boundary_and_already_active():
    base_levy = {
        "available": True,
        "already_active": False,
        "cost_gold": 350,
        "gold_now": 500,
        "duration_turns": 15,
        "units": [_u("披甲战士(征召)", power=50, hp=100, arrival=0, wall=0, city=72)],
    }

    def run(**levy_over):
        levy = dict(base_levy)
        levy.update(levy_over)
        return _ok("advisor_campaign", _camp([_u("剑客", power=60, hp=100, wall=0, city=20)], _defender(city_hp=157), levy=levy))["result"]

    # 破城 T+1 → 需要 2 个回合（含当前回合）。期限 1 不足 → 阻碍；期限 2 恰好覆盖（边界）
    r1 = run(duration_turns=1)
    assert _plan({"result": r1}, "levy")["status"] == "不可行"
    assert any("征召期限不足" in b for b in _plan({"result": r1}, "levy")["blockers"])
    assert r1["levy"]["covers_capture"] is False
    assert r1["recommendation"]["choice"] == "immediate"  # 回到不依赖征召的常备军方案
    r2 = run(duration_turns=2)
    assert r2["levy"]["covers_capture"] is True
    assert _plan({"result": r2}, "levy")["status"] == "可行"
    assert r2["recommendation"]["choice"] == "levy"

    # 已生效：不再扣成本；用 expires_in_turns 判断覆盖
    r3 = run(already_active=True, expires_in_turns=5, gold_now=0.48)
    assert r3["levy"]["cost_now"] == 0 and r3["levy"]["gold_ok"] is True
    assert r3["levy"]["gold_after"] == 0.48
    assert r3["levy"]["duration_remaining_turns"] == 5
    assert r3["recommendation"]["choice"] == "levy"
    r4 = run(already_active=True, expires_in_turns=1, gold_now=0.48)
    assert r4["levy"]["covers_capture"] is False
    assert r4["recommendation"]["choice"] == "immediate"

    # 已生效但没给 expires_in_turns → 覆盖未知 → 待核实，不自动推荐
    r5 = run(already_active=True, gold_now=0.48)
    assert _plan({"result": r5}, "levy")["status"] == "待核实"
    assert r5["levy"]["covers_capture"] is None
    assert r5["recommendation"]["choice"] != "levy"

    # 与城邦交战：即使 available=true 也不可征召
    r6 = run(at_war_with_city_state=True)
    assert r6["levy"]["feasible"] is False
    assert "交战" in r6["levy"]["verdict"]
    assert all(p["id"] != "levy" for p in r6["plans"])

    # available=false → 不可征召，无 levy 方案
    r7 = run(available=False)
    assert r7["levy"]["feasible"] is False and "不可征召" in r7["levy"]["verdict"]
    assert all(p["id"] != "levy" for p in r7["plans"])


def test_campaign_levy_plan_overdue_and_premium_verdicts():
    def run(counter, deadline=None):
        args = _camp(
            [_u("剑客", power=60, hp=100, wall=0, city=20)],
            _defender(city_hp=157, walls_hp=0, garrison_power=80, city_ranged_attack_per_turn=counter),
            levy={
                "available": True,
                "already_active": False,
                "cost_gold": 350,
                "gold_now": 500,
                "duration_turns": 15,
                "units": [_u("披甲战士(征召)", power=50, hp=100, wall=0, city=72)],
            },
            constraints={"deadline_turns": deadline} if deadline is not None else {},
        )
        return _ok("advisor_campaign", args)["result"]

    # 征兵方案 T+1 破城；期限 0 → levy 方案“超限”，verdict 不得为空
    res = run(25, deadline=0)
    assert _plan({"result": res}, "assemble")["status"] == "不可行"  # 不征召：8 回合 ×25 = 200% 耗尽
    lp = _plan({"result": res}, "levy")
    assert lp["status"] == "超限"
    assert "不满足期限" in res["levy"]["verdict"]
    assert res["recommendation"]["base"] == "overdue" and res["recommendation"]["choice"] == "withdraw"

    # 不设期限、反击 70：征兵方案承伤 2×70/200 = 70% > 60 → “代价偏高”，verdict 不得为空
    res2 = run(70)
    lp2 = _plan({"result": res2}, "levy")
    assert lp2["status"] == "代价偏高" and lp2["attrition"]["pct"] == 70
    assert "代价偏高" in res2["levy"]["verdict"]
    assert res2["recommendation"]["base"] == "premium" and res2["recommendation"]["choice"] == "withdraw"
    assert res2["recommendation"]["best_attack_plan"] == "levy"


def test_campaign_attrition_threshold_boundaries():
    # 内血 50、每回合 10 → 第 5 回合（T+4）破城；交战回合 = T+0..T+4 = 5；hp 池 100
    def run(counter, **cons):
        return _ok(
            "advisor_campaign",
            _camp(
                [_u("剑客", power=60, hp=100, arrival=0, wall=0, city=10)],
                _defender(city_hp=50, walls_hp=0, city_ranged_attack_per_turn=counter),
                constraints=cons,
            ),
        )["result"]

    r = run(12)  # 5×12=60/100 = 60%，恰好等于默认警戒线 → 仍“可控”
    p = _plan({"result": r}, "immediate")
    assert p["attrition"]["pct"] == 60 and p["attrition"]["level"] == "可控"
    assert p["status"] == "可行" and r["recommendation"]["choice"] == "immediate"

    r = run(12.5)  # 62.5% > 60 → 超警戒线 → 代价偏高
    p = _plan({"result": r}, "immediate")
    assert p["attrition"]["pct"] == 62.5 and p["attrition"]["level"] == "超警戒线"
    assert p["status"] == "代价偏高"
    assert r["recommendation"]["base"] == "premium" and r["recommendation"]["choice"] == "withdraw"
    assert r["recommendation"]["best_attack_plan"] == "immediate"
    assert "超过警戒线" in r["recommendation"]["reason"]

    r = run(20)  # 100% → 将耗尽 → 不可持续（不可行）
    p = _plan({"result": r}, "immediate")
    assert p["attrition"]["pct"] == 100 and p["attrition"]["level"] == "将耗尽"
    assert p["status"] == "不可行"
    assert any("不可持续" in b for b in p["blockers"])
    assert r["recommendation"]["choice"] == "withdraw"

    # 自定义警戒线 30%：60% 变成超线
    r = run(12, max_attrition_pct=30)
    p = _plan({"result": r}, "immediate")
    assert p["attrition"]["threshold_pct"] == 30 and p["attrition"]["level"] == "超警戒线"
    assert r["recommendation"]["base"] == "premium"

    # 阈值上边界 100 允许（schema max 100）；反击 0 → 0% 可控
    r = run(0, max_attrition_pct=100)
    assert _plan({"result": r}, "immediate")["attrition"]["level"] == "可控"


def test_campaign_deadline_boundary():
    # 内血 40、每回合 10 → T+3 破城（4 个回合）
    def run(deadline):
        return _ok(
            "advisor_campaign",
            _camp([_u("剑客", wall=0, city=10)], _defender(city_hp=40), constraints={"deadline_turns": deadline}),
        )["result"]

    r = run(3)  # 恰好等于期限 → 不超期
    assert _plan({"result": r}, "immediate")["capture_turn"] == 3
    assert _plan({"result": r}, "immediate")["over_deadline"] is False
    assert r["recommendation"]["choice"] == "immediate"
    assert r["recommendation"]["base"] == "feasible"

    r = run(2)  # T+3 > 2 → 超限
    p = _plan({"result": r}, "immediate")
    assert p["over_deadline"] is True and p["status"] == "超限"
    assert r["recommendation"]["base"] == "overdue" and r["recommendation"]["choice"] == "withdraw"
    assert "超过期限" in r["recommendation"]["reason"]
    assert any("T+2 仍未破城" in t for t in r["exit_triggers"])


def test_campaign_unknowns_are_not_fabricated():
    # 缺 hp、反击、恢复、征兵、援军：全部只标未知，不补数
    args = _camp([_u("剑客", power=50, hp=None, arrival=0, wall=0, city=20)], _defender(city_hp=157, walls_hp=0, garrison_power=80))
    r = _ok("advisor_campaign", args)
    res = r["result"]
    p = _plan(res, "assemble")
    assert p["capture_turn"] == 7
    attr = p["attrition"]
    assert attr["available"] is False and attr["pct"] is None and attr["level"] == "未知"
    assert "city_ranged_attack_per_turn" in attr["reason"]
    assert res["force"]["hp_pool_all_units"] is None and res["force"]["hp_missing_units"] == ["剑客"]
    joined = " ".join(res["unknowns"])
    for key in ("hp", "city_ranged_attack_per_turn", "city_regen_per_turn", "levy", "reinforcements"):
        assert key in joined, key
    assert p["status"] == "可行"  # 损耗未知不停用算术，但输出必须标未知
    assert "未知" in r["summary"]

    # 只有征兵方案可能破城，但金币未知 → 待核实，绝不自动推荐开战或征兵
    attacker = [_u("剑客", power=50, hp=100, arrival=0, wall=0, city=0)]
    levy = {
        "available": True,
        "already_active": False,
        "cost_gold": 350,
        "duration_turns": 15,  # 故意不给 gold_now
        "units": [_u("征召兵", power=50, hp=100, arrival=0, wall=0, city=72)],
    }
    res2 = _ok("advisor_campaign", _camp(attacker, _defender(city_hp=157, walls_hp=0), levy=levy))["result"]
    lp = _plan({"result": res2}, "levy")
    assert lp["status"] == "待核实"
    assert any("金币" in q for q in lp["pending"])
    assert res2["levy"]["gold_ok"] is None and res2["levy"]["gold_after"] is None
    assert res2["recommendation"]["base"] == "pending"
    assert res2["recommendation"]["choice"] == "withdraw"
    assert "核实" in res2["recommendation"]["label"]

    # 已标记可征召但缺部队清单 → 不编造征召部队的伤害/战力
    levy2 = {"available": True, "already_active": False, "cost_gold": 350, "gold_now": 500, "duration_turns": 15}
    res3 = _ok("advisor_campaign", _camp(attacker, _defender(city_hp=157, walls_hp=0), levy=levy2))["result"]
    lp3 = _plan({"result": res3}, "levy")
    assert lp3["status"] == "待核实"
    assert res3["levy"]["adds_power"] is None and res3["levy"]["units_added"] is None
    assert any("levy.units" in q or "征召部队明细" in q for q in lp3["pending"])


def test_campaign_zero_states_fractional_arrival_and_wall_regen():
    # 内血已 0、墙已 0 → 立即可占（T+0）
    res = _ok("advisor_campaign", _camp([_u("剑客", wall=0, city=10)], _defender(city_hp=0, walls_hp=0)))["result"]
    p = _plan(res, "immediate")
    assert p["capture_turn"] == 0 and p["wall_break_turn"] == 0 and p["status"] == "可行"
    assert p["first_turn_state"] == {"walls_hp": 0, "city_hp": 0}

    # 到达回合小数向上取整：1.2 → 2
    res = _ok("advisor_campaign", _camp([_u("迟到军", wall=0, city=10, arrival=1.2)], _defender(city_hp=10, walls_hp=0)))["result"]
    p = _plan(res, "immediate")
    assert p["status"] == "不可行" and p["capture_turn"] is None  # 当前无在位部队
    a = _plan(res, "assemble")
    assert a["capture_turn"] == 2 and a["units"][0]["effective_turn"] == 2
    assert a["first_turn_state"] == {"walls_hp": 0, "city_hp": 10}  # T+0 无人到位，不掉血

    # 城墙每回合净伤害为 0（10 伤害 vs 10 恢复）：城墙永不破，但内血独立结算仍在 T+2 归零
    res = _ok(
        "advisor_campaign",
        _camp([_u("剑客", wall=10, city=10)], _defender(city_hp=30, walls_hp=100, wall_regen_per_turn=10)),
    )["result"]
    p = _plan(res, "immediate")
    assert p["wall_break_turn"] is None and p["walls_hp_at_capture"] == 100
    assert p["capture_turn"] == 2 and p["status"] == "可行"
    assert p["wall_net_damage_per_turn_at_breach"] == 0 and p["wall_damage_per_turn_at_breach"] == 10

    # 当前回合恰好为 0 且首回合就破城：只接敌 1 个回合（T+0）
    res = _ok(
        "advisor_campaign",
        _camp([_u("剑客", wall=0, city=10)], _defender(city_hp=10, walls_hp=0, city_ranged_attack_per_turn=0)),
    )["result"]
    p = _plan(res, "immediate")
    assert p["capture_turn"] == 0 and p["status"] == "可行"
    assert p["attrition"]["exposed_turns"] == 1 and p["attrition"]["pct"] == 0


def test_campaign_power_zero_and_loyalty_trends():
    units = [_u("剑客", power=80, hp=100, wall=0, city=10)]
    # 守方战力为 0 → 比值 None，不除零
    res = _ok("advisor_campaign", _camp(units, _defender(city_hp=20, walls_hp=0, garrison_power=0)))["result"]
    assert all(row["ratio"] is None and row["defender_power"] == 0 for row in res["power_timeline"])
    assert res["loyalty"]["provided"] is False

    # 历史 S09：占领后忠诚 −24.20；驻军+总督后 −8.41；T76 仍 −3.41 → 线性外推仍有归零风险
    ly = _ok("advisor_campaign", _camp(units, _defender(loyalty_now=24.2, loyalty_change_per_turn=-8.41)))["result"]["loyalty"]
    assert ly["trend"] == "falling" and ly["turns_to_zero"] == 2.88
    assert "自由城市" in ly["text"]
    ly2 = _ok("advisor_campaign", _camp(units, _defender(loyalty_now=3.41, loyalty_change_per_turn=-3.41)))["result"]["loyalty"]
    assert ly2["turns_to_zero"] == 1
    ly3 = _ok("advisor_campaign", _camp(units, _defender(loyalty_now=40, loyalty_change_per_turn=2)))["result"]["loyalty"]
    assert ly3["trend"] == "rising" and ly3["turns_to_zero"] is None
    ly4 = _ok("advisor_campaign", _camp(units, _defender(loyalty_now=40, loyalty_change_per_turn=0)))["result"]["loyalty"]
    assert ly4["trend"] == "flat"
    ly5 = _ok("advisor_campaign", _camp(units, _defender(loyalty_now=40)))["result"]["loyalty"]
    assert ly5["trend"] == "unknown" and ly5["turns_to_zero"] is None


def test_campaign_validation_errors():
    good = _sample_campaign()
    assert _bad_paths("advisor_campaign", {"attacker": good["attacker"]}) == ["defender"]
    assert _bad_paths("advisor_campaign", {"defender": good["defender"]}) == ["attacker"]

    a = copy.deepcopy(good)
    a["attacker"]["units"][0]["power"] = "60"
    assert "attacker.units[0].power" in _bad_paths("advisor_campaign", a)

    a = copy.deepcopy(good)
    a["attacker"]["units"][0]["power"] = True  # bool 不是 number
    assert "attacker.units[0].power" in _bad_paths("advisor_campaign", a)

    a = copy.deepcopy(good)
    a["defender"]["city_hp"] = -1
    assert "defender.city_hp" in _bad_paths("advisor_campaign", a)

    a = copy.deepcopy(good)
    a["defender"]["city_hp"] = float("nan")
    assert "defender.city_hp" in _bad_paths("advisor_campaign", a)

    a = copy.deepcopy(good)
    a["surprise"] = 1
    assert "surprise" in _bad_paths("advisor_campaign", a)

    a = copy.deepcopy(good)
    a["defender"]["city_max_hp"] = 50  # 小于 city_hp=100
    assert "defender.city_max_hp" in _bad_paths("advisor_campaign", a)

    a = copy.deepcopy(good)
    a["defender"].update({"walls_hp": 60, "walls_max_hp": 40})
    assert "defender.walls_max_hp" in _bad_paths("advisor_campaign", a)

    a = copy.deepcopy(good)
    a["attacker"]["units"] = []
    assert "attacker.units" in _bad_paths("advisor_campaign", a)

    a = copy.deepcopy(good)
    a["attacker"]["units"][0]["hp"] = 101
    assert "attacker.units[0].hp" in _bad_paths("advisor_campaign", a)

    a = copy.deepcopy(good)
    a["attacker"]["units"][0]["arrival_turn"] = 1000
    assert "attacker.units[0].arrival_turn" in _bad_paths("advisor_campaign", a)

    a = copy.deepcopy(good)
    a["constraints"] = {"max_attrition_pct": 120}
    assert "constraints.max_attrition_pct" in _bad_paths("advisor_campaign", a)

    a = copy.deepcopy(good)
    a["levy"] = {"already_active": False}
    assert "levy.available" in _bad_paths("advisor_campaign", a)

    a = copy.deepcopy(good)
    a["levy"] = {"available": True, "units": []}
    assert "levy.units" in _bad_paths("advisor_campaign", a)


# ══════════════════════════════════════════════════════════════════════════
# 三、advisor_wonder
# ══════════════════════════════════════════════════════════════════════════
def test_wonder_basic_turns_and_ranking():
    args = _wonder([_w("金字塔", city="伦敦", rem=60, ppt=4), _w("巨石阵", city="伦敦", rem=100, ppt=10)])
    r = _ok("advisor_wonder", args)
    res = r["result"]
    a = _wonder_of(res, "巨石阵")
    b = _wonder_of(res, "金字塔")
    assert a["turns_point"] == 10 and a["turns_point_exact"] == 10 and a["completion_turn_estimate"] == 10
    assert b["turns_point"] == 15 and b["turns_conservative"] is None and b["turns_basis"] == 15
    assert res["recommendation"]["primary"] == "巨石阵"
    assert res["recommendation"]["ranked_names"] == ["巨石阵", "金字塔"]
    assert res["recommendation"]["basis"] == "relative_with_uncertainty"
    assert "竞速不确定" in res["recommendation"]["label"]
    # 未提供覆盖/竞速 → 标未知而不是编造
    assert a["coverage"]["provided"] is False
    assert a["race"]["status"] == "unknown" and a["race"]["margin_turns"] is None
    assert any("对手竞速数据" in u for u in res["unknowns"])
    assert any("覆盖数据" in u for u in res["unknowns"])
    # 同城互斥
    assert len(res["same_city_conflicts"]) == 1 and res["same_city_conflicts"][0]["city"] == "伦敦"
    assert "同城互斥" in r["summary"]
    # 剩余生产力为 0 → 0 回合（本回合可完成）
    z = _ok("advisor_wonder", _wonder([_w("已完成边缘", rem=0, ppt=7)]))["result"]["candidates"][0]
    assert z["turns_point"] == 0 and z["completion_turn_estimate"] == 0


def test_wonder_prerequisites_and_eta():
    args = _wonder(
        [
            _w("奇观甲", rem=100, ppt=10, prereq=False, missing_prerequisites=["需要河岸"], prerequisites_eta_turns=5),
            _w("奇观乙", rem=100, ppt=8),
        ]
    )
    res = _ok("advisor_wonder", args)["result"]
    a = _wonder_of(res, "奇观甲")
    b = _wonder_of(res, "奇观乙")
    assert a["turns_basis"] == 10 and a["start_ready_turn"] == 5 and a["completion_turn_estimate"] == 15
    assert a["within_deadline"] is None
    assert "前置未满足" in a["verdict"] and "5 回合补齐" in a["verdict"]
    assert b["completion_turn_estimate"] == 13
    assert res["recommendation"]["primary"] == "奇观乙"
    assert res["recommendation"]["ranked_names"] == ["奇观乙"]  # 前置未满足者不进排序

    # 只有前置未满足的候选 → 不给“优先”，明确说没有可开工候选
    res2 = _ok("advisor_wonder", _wonder([_w("奇观甲", prereq=False, missing_prerequisites=["需要河岸"], prerequisites_eta_turns=5)]))["result"]
    assert res2["recommendation"]["primary"] is None
    assert res2["recommendation"]["label"] == "当前没有可按期开工的候选"
    assert "奇观甲" in res2["recommendation"]["reason"] and "前置未满足" in res2["recommendation"]["reason"]

    # 补齐回合小数向上取整；没给 eta → 完成回合未知并列入未知项
    a2 = _ok("advisor_wonder", _wonder([_w("奇观丙", prereq=False, missing_prerequisites=["需要市政"], prerequisites_eta_turns=2.5)]))["result"]["candidates"][0]
    assert a2["start_ready_turn"] == 3 and a2["completion_turn_estimate"] == 13
    a3_res = _ok("advisor_wonder", _wonder([_w("奇观丁", prereq=False, missing_prerequisites=["需要科技"])]))["result"]
    a3 = a3_res["candidates"][0]
    assert a3["start_ready_turn"] is None and a3["completion_turn_estimate"] is None
    assert any("奇观丁" in u and "补齐回合" in u for u in a3_res["unknowns"])
    # 未列缺失项 → notes 提醒，不编造原因
    a4 = _ok("advisor_wonder", _wonder([_w("奇观戊", prereq=False, prerequisites_eta_turns=1)]))["result"]["candidates"][0]
    assert a4["missing_prerequisites"] == []
    assert any("未列明缺失项" in n for n in a4["notes"])


def test_wonder_conservative_estimate_and_race_margins():
    rival = {"name": "对手甲", "turns_to_complete": 11, "source": "截图"}
    # 有点估计 10 回合 + 保守下限 8 锤/回合 → 13 回合；用保守回合对照对手 11 → 落后 2
    a = _ok("advisor_wonder", _wonder([_w("奇观A", rem=100, ppt=10, production_per_turn_min=8, race={"known_rivals": [rival]})]))["result"]["candidates"][0]
    assert a["turns_point"] == 10 and a["turns_point_exact"] == 10
    assert a["turns_conservative"] == 13 and a["turns_basis"] == 13
    assert a["race"]["status"] == "behind" and a["race"]["margin_turns"] == 2
    assert a["race"]["our_turns_used"] == 13
    assert "落后 2 回合" in a["race"]["status_label"]

    # 同样对手，不给保守下限 → 用点估计 10 → 领先 1
    b = _ok("advisor_wonder", _wonder([_w("奇观B", rem=100, ppt=10, race={"known_rivals": [rival]})]))["result"]["candidates"][0]
    assert b["race"]["status"] == "leading" and b["race"]["margin_turns"] == 1

    # 同回合 → tie（先后手未知）；保守下限等于点估计时两者一致
    c = _ok("advisor_wonder", _wonder([_w("奇观C", rem=100, ppt=10, production_per_turn_min=10, race={"known_rivals": [{"name": "对手乙", "turns_to_complete": 10}]})]))["result"]["candidates"][0]
    assert c["turns_conservative"] == 10 and c["turns_point"] == 10
    assert c["race"]["status"] == "tie" and c["race"]["margin_turns"] == 0
    assert "先后手未知" in c["race"]["status_label"]

    # 对手用 remaining/per_turn 估算：40/5 = 8 回合
    d = _ok("advisor_wonder", _wonder([_w("奇观D", rem=100, ppt=10, race={"known_rivals": [{"name": "对手丙", "production_remaining": 40, "production_per_turn": 5}]})]))["result"]["candidates"][0]
    assert d["race"]["known_rivals"][0]["turns"] == 8
    assert d["race"]["status"] == "behind" and d["race"]["margin_turns"] == 2

    # 对手数据不全 → 该对手未知，不参与比较；没有已知对手 → unknown
    e = _ok("advisor_wonder", _wonder([_w("奇观E", rem=100, ppt=10, race={"known_rivals": [{"name": "对手丁"}]})]))["result"]["candidates"][0]
    assert e["race"]["status"] == "unknown"
    assert e["race"]["unknown_rival_names"] == ["对手丁"]
    assert any("对手丁" in u for u in e["race"]["uncertainty"])

    # 一个已知落后 + 一个未知 → 仍按已知判落后，并提示未知对手
    f = _ok("advisor_wonder", _wonder([_w("奇观F", rem=100, ppt=10, race={"known_rivals": [{"name": "快敌", "turns_to_complete": 4}, {"name": "神秘敌"}]})]))["result"]["candidates"][0]
    assert f["race"]["status"] == "behind" and f["race"]["unknown_rival_names"] == ["神秘敌"]
    assert any("神秘敌" in u for u in f["race"]["uncertainty"])


def test_wonder_coverage_and_opportunity_cost():
    args = _wonder(
        [
            _w(
                "奇观A",
                rem=120,
                ppt=10,
                coverage={"covered_cities": 5, "effect_summary": "全国科研加成", "yield_type": "science", "extra_yield_per_turn": 6},
                alternatives=[{"name": "市场", "cost": 60, "benefit": "金币"}, {"name": "图书馆", "cost": 50}],
            )
        ],
        empire={"city_count": 7},
    )
    res = _ok("advisor_wonder", args)["result"]
    a = res["candidates"][0]
    cov = a["coverage"]
    assert cov["covered_cities"] == 5 and cov["share_pct"] == 71.4
    assert cov["cumulative_extra_yield"] == {"after_10_turns": 60, "after_20_turns": 120}
    assert cov["zero_coverage"] is False and a["verdict"] == "可考虑"
    alts = a["alternatives"]
    assert alts[0]["build_turns_if_built_alone"] == 6 and alts[0]["affordable_count_with_remaining_production"] == 2 and alts[0]["remainder_production"] == 0
    assert alts[1]["build_turns_if_built_alone"] == 5 and alts[1]["affordable_count_with_remaining_production"] == 2 and alts[1]["remainder_production"] == 20
    assert "可完成 2 个" in a["opportunity_cost_summary"] and "金币" in a["opportunity_cost_summary"]
    assert res["recommendation"]["primary"] == "奇观A"

    # 覆盖 0 城 → 收益不落地，不进推荐排序
    res0 = _ok("advisor_wonder", _wonder([_w("空覆盖", coverage={"covered_cities": 0, "effect_summary": "只对海外城市生效"})]))["result"]
    c0 = res0["candidates"][0]
    assert c0["coverage"]["zero_coverage"] is True
    assert "覆盖为 0" in c0["verdict"]
    assert res0["recommendation"]["primary"] is None

    # 覆盖城市数 > 帝国城市数 → 校验失败
    bad = _wonder([_w("越界", coverage={"covered_cities": 8})], empire={"city_count": 7})
    assert "candidates[0].coverage.covered_cities" in _bad_paths("advisor_wonder", bad)

    # 缺 coverage.yield_type 时提醒；无 alternatives → 机会成本未知
    a2 = _ok("advisor_wonder", _wonder([_w("奇观B", coverage={"covered_cities": 1, "extra_yield_per_turn": 2})]))["result"]["candidates"][0]
    assert a2["coverage"]["cumulative_extra_yield"] == {"after_10_turns": 20, "after_20_turns": 40}
    assert any("yield_type" in n for n in a2["notes"])
    assert "机会成本未知" in a2["opportunity_cost_summary"]

    # 成本为 0 的备选不除零
    a3 = _ok("advisor_wonder", _wonder([_w("奇观C", rem=50, ppt=10, alternatives=[{"name": "免费项目", "cost": 0}])]))["result"]["candidates"][0]
    assert a3["alternatives"][0]["build_turns_if_built_alone"] == 0
    assert a3["alternatives"][0]["affordable_count_with_remaining_production"] is None
    assert a3["alternatives"][0]["remainder_production"] == 50


def test_wonder_failure_branch_and_deadline():
    # 失败净损失 = max(0, 已投入 − 可回收)；只在两者都给时计算
    a = _ok("advisor_wonder", _wonder([_w("奇观A", failure={"production_invested": 80, "refund_on_loss": 20, "fallback_project": "学院"})]))["result"]["candidates"][0]
    assert a["failure"]["net_loss"] == 60
    assert "学院" in a["failure"]["plan"] and "60" in a["failure"]["plan"]
    a2 = _ok("advisor_wonder", _wonder([_w("奇观B", failure={"production_invested": 80})]))["result"]["candidates"][0]
    assert a2["failure"]["net_loss"] is None and "可回收量未知" in a2["failure"]["plan"]
    assert any("fallback_project" in u for u in _ok("advisor_wonder", _wonder([_w("奇观B", failure={"production_invested": 80})]))["result"]["unknowns"])
    a3 = _ok("advisor_wonder", _wonder([_w("奇观C", failure={"production_invested": 20, "refund_on_loss": 30, "fallback_project": "市场"})]))["result"]["candidates"][0]
    assert a3["failure"]["net_loss"] == 0  # 可回收超过已投入时不为负

    # 期限：A 10 回合、B 9 回合；期限 9 → A 超期、B 恰好按期（边界）
    cands = [_w("奇观A", rem=100, ppt=10), _w("奇观B", rem=90, ppt=10)]
    res = _ok("advisor_wonder", _wonder(cands, constraints={"deadline_turns": 9}))["result"]
    a, b = res["candidates"]
    assert a["within_deadline"] is False and "超期" in a["verdict"]
    assert b["within_deadline"] is True
    assert res["recommendation"]["primary"] == "奇观B"
    assert res["recommendation"]["ranked_names"] == ["奇观B"]
    # 期限 8 → 全部超期 → 没有可开工候选
    res2 = _ok("advisor_wonder", _wonder(copy.deepcopy(cands), constraints={"deadline_turns": 8}))["result"]
    assert all(c["within_deadline"] is False for c in res2["candidates"])
    assert res2["recommendation"]["primary"] is None
    assert "超期" in res2["recommendation"]["reason"]
    assert res2["recommendation"]["label"] == "当前没有可按期开工的候选"


def test_wonder_ranking_tiebreakers_coverage_then_race():
    # 回合相同：覆盖更广者优先
    res = _ok(
        "advisor_wonder",
        _wonder(
            [
                _w("窄覆盖", rem=100, ppt=10, coverage={"covered_cities": 2, "effect_summary": "少"}),
                _w("广覆盖", rem=100, ppt=10, coverage={"covered_cities": 5, "effect_summary": "多"}),
            ]
        ),
    )["result"]
    assert res["recommendation"]["primary"] == "广覆盖"
    assert res["recommendation"]["ranked_names"] == ["广覆盖", "窄覆盖"]

    # 回合与覆盖都相同：竞速 unknown 排在 leading 之后，但 both 仍可开工；tie/behind 更后
    res2 = _ok(
        "advisor_wonder",
        _wonder(
            [
                _w("落后", rem=100, ppt=10, race={"known_rivals": [{"name": "敌", "turns_to_complete": 5}]}),
                _w("领先", rem=100, ppt=10, race={"known_rivals": [{"name": "敌", "turns_to_complete": 20}]}),
            ]
        ),
    )["result"]
    assert res2["recommendation"]["primary"] == "领先"
    assert res2["recommendation"]["ranked_names"] == ["领先", "落后"]
    by_name = {c["name"]: c for c in res2["candidates"]}
    assert by_name["落后"]["race"]["status"] == "behind" and "竞速落后" in by_name["落后"]["verdict"]
    assert by_name["领先"]["race"]["status"] == "leading"
    # 相对优先者竞速落后时，标签必须点明风险
    res3 = _ok("advisor_wonder", _wonder([_w("落后", race={"known_rivals": [{"name": "敌", "turns_to_complete": 5}]})]))["result"]
    assert "竞速" in res3["recommendation"]["label"] and "落后" in res3["recommendation"]["label"]
    assert res3["recommendation"]["basis"] == "relative_with_race_risk"


def test_wonder_history_s01_frankfurt_production_change():
    """案例 S01：T26 法兰克福自动分配产能 4；锁定香蕉后 6。同为 60 锤剩余 → 15 回合 vs 10 回合。"""
    args = _wonder(
        [
            _w("奇观(自动分配)", city="法兰克福", rem=60, ppt=4),
            _w("奇观(锁定香蕉)", city="法兰克福", rem=60, ppt=6),
        ]
    )
    res = _ok("advisor_wonder", args)["result"]
    by_name = {c["name"]: c for c in res["candidates"]}
    assert by_name["奇观(自动分配)"]["turns_point"] == 15
    assert by_name["奇观(锁定香蕉)"]["turns_point"] == 10
    assert res["recommendation"]["primary"] == "奇观(锁定香蕉)"
    # 同城互斥被点出
    assert res["same_city_conflicts"][0]["city"] == "法兰克福"
    assert set(res["same_city_conflicts"][0]["candidates"]) == {"奇观(自动分配)", "奇观(锁定香蕉)"}


def test_wonder_history_nalanda_modded_prerequisites_and_zero_coverage():
    """需求/可玩性评估：那烂陀寺（学院改）造价 2 倍、前置“相邻 4 座奇观”、上限 8。"""
    args = _wonder(
        [
            _w(
                "那烂陀寺（学院改）",
                city="戒日首都",
                rem=360,
                ppt=12,
                prereq=False,
                missing_prerequisites=["相邻 4 座奇观（当前不足）"],
                prerequisites_eta_turns=6,
                coverage={"covered_cities": 0, "effect_summary": "相邻 4 座奇观→科技转产能（上限 8）"},
            )
        ]
    )
    r = _ok("advisor_wonder", args)
    res = r["result"]
    c = res["candidates"][0]
    assert c["turns_point"] == 30 and c["start_ready_turn"] == 6 and c["completion_turn_estimate"] == 36
    assert c["prerequisites_met"] is False and c["coverage"]["zero_coverage"] is True
    assert "前置未满足" in c["verdict"]
    assert res["recommendation"]["primary"] is None
    assert "相邻 4 座奇观" in res["recommendation"]["reason"]
    assert "那烂陀寺（学院改）" in r["summary"] and "相邻 4 座奇观" in r["summary"]


def test_wonder_validation_errors():
    _bad("advisor_wonder", {})
    assert "candidates" in _bad_paths("advisor_wonder", {})
    assert "candidates" in _bad_paths("advisor_wonder", {"candidates": []})
    assert "candidates" in _bad_paths("advisor_wonder", {"candidates": [_w() for _ in range(9)]})

    c = _w()
    del c["production_remaining"]
    assert "candidates[0].production_remaining" in _bad_paths("advisor_wonder", _wonder([c]))

    assert "candidates[0].production_per_turn" in _bad_paths("advisor_wonder", _wonder([_w(ppt=0)]))
    assert "candidates[0].production_per_turn" in _bad_paths("advisor_wonder", _wonder([_w(ppt=-3)]))
    assert "candidates[0].production_remaining" in _bad_paths("advisor_wonder", _wonder([_w(rem=-1)]))
    assert "candidates[0].production_per_turn_min" in _bad_paths("advisor_wonder", _wonder([_w(ppt=10, production_per_turn_min=12)]))
    assert "candidates[0].production_per_turn_min" in _bad_paths("advisor_wonder", _wonder([_w(ppt=10, production_per_turn_min=0)]))

    # 重名
    p = _bad_paths("advisor_wonder", _wonder([_w("同名"), _w("同名", city="第二城")]))
    assert "candidates[1].name" in p

    # 前置已满足却列缺失项 → 矛盾
    p = _bad_paths("advisor_wonder", _wonder([_w("矛盾", prereq=True, missing_prerequisites=["不需要的东西"])]))
    assert "candidates[0].missing_prerequisites" in p

    # 枚举与类型
    assert "candidates[0].coverage.yield_type" in _bad_paths("advisor_wonder", _wonder([_w("枚举", coverage={"yield_type": "mana"})]))
    assert "candidates[0].coverage.covered_cities" in _bad_paths("advisor_wonder", _wonder([_w("小数城", coverage={"covered_cities": 1.5})]))
    assert "candidates[0].prerequisites_met" in _bad_paths("advisor_wonder", _wonder([_w(prereq="yes")]))

    # 顶层未知字段 / empire 非法
    assert "extra" in _bad_paths("advisor_wonder", _wonder([_w()], extra=1))
    assert "empire.city_count" in _bad_paths("advisor_wonder", _wonder([_w()], empire={"city_count": 0}))
    assert any("deadline_turns" in p for p in _bad_paths("advisor_wonder", _wonder([_w()], constraints={"deadline_turns": -1})))

    # 备选与对手结构
    assert "candidates[0].alternatives[0].cost" in _bad_paths("advisor_wonder", _wonder([_w("备选", alternatives=[{"name": "市场", "cost": -1}])]))
    assert "candidates[0].race.known_rivals[0].name" in _bad_paths("advisor_wonder", _wonder([_w("竞速", race={"known_rivals": [{"turns_to_complete": 3}]})]))


# ══════════════════════════════════════════════════════════════════════════
# 四、advisor_religion
# ══════════════════════════════════════════════════════════════════════════
def test_religion_basic_points_paths_and_leading():
    args = _rel(
        player={"civ_name": "测试文明", "faith_now": 120, "faith_per_turn": 10},
        prophet={
            "our_points": 20,
            "our_points_per_turn": 8,
            "cost_points": 60,
            "patronize_faith_cost": 150,
            "remaining_prophets": 2,
            "rivals": [{"name": "对手A", "points": 10, "points_per_turn": 5}, {"name": "对手B", "points": 0, "points_per_turn": 3}],
        },
    )
    r = _ok("advisor_religion", args)
    res = r["result"]
    pp = res["point_progress"]
    assert pp["points_needed"] == 40 and pp["natural_turns"] == 5  # 40/8
    assert pp["faith_needed"] == 30 and pp["faith_turns"] == 3  # 30/10
    assert pp["best_turns"] == 3 and pp["best_path"] == "patronize"
    race = res["prophet_race"]
    assert race["status"] == "leading"
    assert [x["turns_to_recruit"] for x in race["rivals"]] == [10, 20]
    assert race["rivals_ahead"] == [] and race["rivals_tied"] == []
    rec = res["recommendation"]
    assert rec["basis"] == "leading" and rec["choice"] == "patronize"
    assert "信仰赞助" in rec["label"] and "领先" in rec["label"]
    assert rec["stoploss"] == {"check_after_turns": 3, "path": "patronize", "target_faith": 150}
    assert any("3 回合后信仰未达约 150" in t for t in res["exit_triggers"])
    assert "T+5" in r["summary"] and "T+3" in r["summary"] and "对手A" in r["summary"]
    assert "执行步骤" in r["summary"] and "复查触发条件" in r["summary"]

    # 自然路径更快 → 选 natural；止损目标按点数计算
    args2 = _rel(
        player={"faith_now": 0, "faith_per_turn": 10},
        prophet={"our_points": 40, "our_points_per_turn": 10, "cost_points": 60, "patronize_faith_cost": 100, "remaining_prophets": 3},
    )
    res2 = _ok("advisor_religion", args2)["result"]
    assert res2["point_progress"]["natural_turns"] == 2 and res2["point_progress"]["faith_turns"] == 10
    assert res2["recommendation"]["choice"] == "natural" and res2["recommendation"]["basis"] == "unknown"
    assert res2["recommendation"]["stoploss"] == {"check_after_turns": 2, "path": "natural", "target_points": 60}
    assert any("2 回合后点数未达约 60" in t for t in res2["exit_triggers"])


def test_religion_immediate_recruit_when_points_enough():
    args = _rel(prophet={"our_points": 60, "our_points_per_turn": 0, "cost_points": 60, "remaining_prophets": 2})
    r = _ok("advisor_religion", args)
    res = r["result"]
    assert res["point_progress"]["points_needed"] == 0 and res["point_progress"]["natural_turns"] == 0
    assert res["recommendation"]["choice"] == "natural" and res["recommendation"]["basis"] == "ready_now"
    assert "本回合即可招募" in res["recommendation"]["label"]
    assert "recruit_great_person" in " ".join(res["execution_steps"])
    assert res["recommendation"]["stoploss"] is None
    # 信仰已够赞助同样立即（即使自然路径更慢）
    args2 = _rel(
        player={"faith_now": 150, "faith_per_turn": 0},
        prophet={"our_points": 0, "our_points_per_turn": 4, "cost_points": 60, "patronize_faith_cost": 150, "remaining_prophets": 2},
    )
    res2 = _ok("advisor_religion", args2)["result"]
    assert res2["point_progress"]["faith_turns"] == 0 and res2["point_progress"]["natural_turns"] == 15
    assert res2["recommendation"]["choice"] == "patronize" and res2["recommendation"]["basis"] == "ready_now"
    assert "patronize_great_person" in " ".join(res2["execution_steps"])


def test_religion_trailing_critical_and_slot_boundaries():
    # 落后：R=1，强敌 2 回合；我方自然 15 回合（0→60，每回合 4）
    args = _rel(
        prophet={"our_points": 0, "our_points_per_turn": 4, "cost_points": 60, "remaining_prophets": 1, "rivals": [{"name": "强敌", "points": 50, "points_per_turn": 5}]},
    )
    res = _ok("advisor_religion", args)["result"]
    race = res["prophet_race"]
    assert race["status"] == "trailing" and race["rivals_ahead"] == ["强敌"]
    assert race["rivals"][0]["turns_to_recruit"] == 2
    rec = res["recommendation"]
    assert rec["choice"] == "fallback" and rec["basis"] == "trailing"
    assert "退出创教竞赛" in rec["label"]
    assert "名额会在我们之前被抢完" in race["detail"]
    assert res["recommendation"]["stoploss"] is None
    assert any("退出创教" in t for t in res["exit_triggers"])

    # 同一对手但剩 2 个名额 → ahead=1 < 2 → leading（不是落后）
    args2 = copy.deepcopy(args)
    args2["prophet"]["remaining_prophets"] = 2
    res2 = _ok("advisor_religion", args2)["result"]
    assert res2["prophet_race"]["status"] == "leading"
    assert res2["recommendation"]["basis"] == "leading" and res2["recommendation"]["choice"] == "natural"

    # 临界：我方 10 回合（40/4），对手也 10 回合（40/4），R=1 → 同回合争最后 1 席
    args3 = _rel(
        prophet={"our_points": 0, "our_points_per_turn": 4, "cost_points": 40, "remaining_prophets": 1, "rivals": [{"name": "同速敌", "points": 0, "points_per_turn": 4}]},
    )
    res3 = _ok("advisor_religion", args3)["result"]
    race3 = res3["prophet_race"]
    assert race3["status"] == "critical" and race3["rivals_tied"] == ["同速敌"] and race3["rivals_ahead"] == []
    rec3 = res3["recommendation"]
    assert rec3["basis"] == "critical" and rec3["choice"] == "natural"
    assert "临界" in rec3["label"] and "止损" in rec3["label"]
    assert rec3["stoploss"]["check_after_turns"] == 3
    assert any("止损线" in t for t in res3["exit_triggers"])
    # 同回合但名额 2 个 → ahead=0,tied=1 <2 → leading（不再临界）
    args4 = copy.deepcopy(args3)
    args4["prophet"]["remaining_prophets"] = 2
    assert _ok("advisor_religion", args4)["result"]["prophet_race"]["status"] == "leading"
    # 对手本回合就能招募（点数已够）→ turns 0
    args5 = _rel(prophet={"our_points": 0, "our_points_per_turn": 4, "cost_points": 40, "remaining_prophets": 1, "rivals": [{"name": "已达标", "points": 40, "points_per_turn": 0}]})
    res5 = _ok("advisor_religion", args5)["result"]
    assert res5["prophet_race"]["rivals"][0]["turns_to_recruit"] == 0
    assert res5["prophet_race"]["status"] == "trailing"


def test_religion_remaining_prophets_zero_and_already_founded_blocked():
    # 名额已尽：即使点数够、信仰够，也不能再创教
    res = _ok(
        "advisor_religion",
        _rel(
            player={"faith_now": 999, "faith_per_turn": 50},
            prophet={"our_points": 999, "our_points_per_turn": 50, "cost_points": 60, "patronize_faith_cost": 100, "remaining_prophets": 0},
        ),
    )["result"]
    assert res["prophet_race"]["status"] == "no_prophets"
    assert res["recommendation"]["choice"] == "fallback" and res["recommendation"]["basis"] == "no_prophets"
    assert "先知名额已尽" in res["recommendation"]["label"]
    assert all(not o["feasible"] for o in res["options"] if o["id"] in ("natural", "patronize"))

    # 已创教：can_found_religion=true 但 already_founded=true → 同样不能创第二宗教
    res2 = _ok("advisor_religion", _rel(player={"can_found_religion": True, "already_founded": True}, prophet={"our_points": 30, "remaining_prophets": 2}))["result"]
    assert res2["prophet_race"]["status"] == "blocked"
    assert "already_founded=true" in res2["prophet_race"]["detail"]
    assert res2["recommendation"]["choice"] == "fallback"


def test_religion_no_path_when_no_growth_and_no_faith():
    args = _rel(prophet={"our_points": 0, "our_points_per_turn": 0, "cost_points": 60, "remaining_prophets": 2})
    res = _ok("advisor_religion", args)["result"]
    pp = res["point_progress"]
    assert pp["natural_turns"] is None and "每回合点数产出为 0" in pp["natural_reason"]
    assert pp["faith_turns"] is None and "patronize_faith_cost" in pp["faith_reason"]
    assert res["prophet_race"]["status"] == "no_path"
    assert res["recommendation"]["choice"] == "fallback" and res["recommendation"]["basis"] == "no_path"
    assert "无可行的创教路径" in res["recommendation"]["label"]

    # 点数已攒一些但产出为 0：仍然无法自然招募（不会外推成 0 回合或无穷）
    res2 = _ok("advisor_religion", _rel(prophet={"our_points": 59, "our_points_per_turn": 0, "cost_points": 60, "remaining_prophets": 2}))["result"]
    assert res2["point_progress"]["natural_turns"] is None and res2["point_progress"]["points_needed"] == 1

    # 有报价、有存量、但每回合信仰为 0 且不够 → 赞助路径也不可行，并说明原因
    res3 = _ok(
        "advisor_religion",
        _rel(player={"faith_now": 100, "faith_per_turn": 0}, prophet={"our_points": 0, "our_points_per_turn": 0, "cost_points": 60, "patronize_faith_cost": 150, "remaining_prophets": 2}),
    )["result"]
    assert res3["point_progress"]["faith_turns"] is None and res3["point_progress"]["faith_needed"] == 50
    assert "每回合信仰产出为 0" in res3["point_progress"]["faith_reason"]
    assert res3["options"][1]["feasible"] is False


def test_religion_guaranteed_prophet_boundaries():
    # R=1 + 保底：即使对手更快、我方点数路径很慢，也按特色保底 → 不判落后
    args = _rel(
        player={"guaranteed_prophet": True},
        prophet={"our_points": 0, "our_points_per_turn": 2, "cost_points": 60, "remaining_prophets": 1, "rivals": [{"name": "快敌", "points": 55, "points_per_turn": 5}]},
    )
    res = _ok("advisor_religion", args)["result"]
    assert res["prophet_race"]["status"] == "guaranteed"
    rec = res["recommendation"]
    assert rec["choice"] == "guaranteed" and rec["basis"] == "guaranteed"
    assert "保底" in rec["label"] and "保底" in res["prophet_race"]["detail"]
    assert any("保底" in t for t in res["exit_triggers"])

    # 保底 + R=1 但完全没有点数产出 → 仍不判“不可行”，按特色保底
    res_no_growth = _ok(
        "advisor_religion",
        _rel(player={"guaranteed_prophet": True}, prophet={"our_points": 0, "our_points_per_turn": 0, "cost_points": 60, "remaining_prophets": 1}),
    )["result"]
    assert res_no_growth["prophet_race"]["status"] == "guaranteed"
    assert res_no_growth["recommendation"]["choice"] == "guaranteed"

    # 保底 + R=1 + 本回合点数已够 → 立刻招募（兼得保底）
    res_ready = _ok(
        "advisor_religion",
        _rel(player={"guaranteed_prophet": True}, prophet={"our_points": 60, "our_points_per_turn": 0, "cost_points": 60, "remaining_prophets": 1}),
    )["result"]
    assert res_ready["prophet_race"]["status"] == "guaranteed"
    assert res_ready["recommendation"]["choice"] == "natural" and res_ready["recommendation"]["basis"] == "guaranteed_ready"
    assert "本回合即可招募" in res_ready["recommendation"]["label"]

    # R=2 时保底不生效：两名对手各 1 回合，我方 30 回合 → 仍是 trailing；备注提醒 >1 不触发
    res_r2 = _ok(
        "advisor_religion",
        _rel(
            player={"guaranteed_prophet": True},
            prophet={
                "our_points": 0,
                "our_points_per_turn": 2,
                "cost_points": 60,
                "remaining_prophets": 2,
                "rivals": [{"name": "快敌甲", "points": 55, "points_per_turn": 5}, {"name": "快敌乙", "points": 55, "points_per_turn": 5}],
            },
        ),
    )["result"]
    assert res_r2["prophet_race"]["status"] == "trailing"
    assert res_r2["recommendation"]["choice"] == "fallback"
    assert any("remaining_prophets=2（>1）" in n for n in res_r2["restrictions"]["notes"])
    # R=2 但只有 1 名对手更快 → 名额仍有余量 → leading（保底不参与）
    res_r2b = _ok(
        "advisor_religion",
        _rel(
            player={"guaranteed_prophet": True},
            prophet={"our_points": 0, "our_points_per_turn": 2, "cost_points": 60, "remaining_prophets": 2, "rivals": [{"name": "快敌", "points": 55, "points_per_turn": 5}]},
        ),
    )["result"]
    assert res_r2b["prophet_race"]["status"] == "leading"


def test_religion_faith_sponsorship_path_tie_and_missing_data():
    # 自然 5 回合、赞助 5 回合 → 打平优先自然（省信仰）
    args = _rel(
        player={"faith_now": 100, "faith_per_turn": 10},
        prophet={"our_points": 20, "our_points_per_turn": 8, "cost_points": 60, "patronize_faith_cost": 150, "remaining_prophets": 2},
    )
    res = _ok("advisor_religion", args)["result"]
    assert res["point_progress"]["natural_turns"] == 5 and res["point_progress"]["faith_turns"] == 5
    assert res["point_progress"]["best_paths"] == ["natural", "patronize"]
    assert res["point_progress"]["best_path"] == "natural"
    assert res["recommendation"]["choice"] == "natural"

    # 给了赞助报价但没给 faith_now → 赞助路径不可行/未知，不编造；自然仍可推荐
    res2 = _ok("advisor_religion", _rel(prophet={"our_points": 20, "our_points_per_turn": 8, "cost_points": 60, "patronize_faith_cost": 150, "remaining_prophets": 2}))["result"]
    assert res2["point_progress"]["faith_turns"] is None
    assert "faith_now" in res2["point_progress"]["faith_reason"]
    assert res2["recommendation"]["choice"] == "natural"
    # 赞助报价为 0 且 faith_now=0 → 0 回合可赞助
    res3 = _ok(
        "advisor_religion",
        _rel(player={"faith_now": 0, "faith_per_turn": 0}, prophet={"our_points": 0, "our_points_per_turn": 1, "cost_points": 60, "patronize_faith_cost": 0, "remaining_prophets": 2}),
    )["result"]
    assert res3["point_progress"]["faith_turns"] == 0 and res3["recommendation"]["choice"] == "patronize"
    # 给了报价与存量，但缺每回合信仰 → 无法外推回合
    res4 = _ok(
        "advisor_religion",
        _rel(player={"faith_now": 100}, prophet={"our_points": 0, "our_points_per_turn": 1, "cost_points": 60, "patronize_faith_cost": 150, "remaining_prophets": 2}),
    )["result"]
    assert res4["point_progress"]["faith_turns"] is None and "faith_per_turn" in res4["point_progress"]["faith_reason"]


def test_religion_unknown_competition_and_stoploss():
    # 完全没给对手：竞争未知，可尝试但必须止损、不得说成稳拿
    r0 = _ok("advisor_religion", _rel(prophet={"remaining_prophets": 2}))
    res = r0["result"]
    race = res["prophet_race"]
    assert race["status"] == "unknown" and race["rivals"] == []
    rec = res["recommendation"]
    assert rec["basis"] == "unknown" and rec["choice"] == "natural"
    assert "竞争未知" in rec["label"] and "止损" in rec["label"]
    assert rec["stoploss"]["check_after_turns"] == 3 and rec["stoploss"]["target_points"] == 12  # 0 + 4×3
    assert any("止损线" in t for t in res["exit_triggers"])
    assert "竞争未知" in r0["summary"]

    # 对手数据不全（缺 points 或缺 points_per_turn）：该对手未知，不参与判断，列出原因
    res2 = _ok(
        "advisor_religion",
        _rel(
            prophet={
                "remaining_prophets": 1,
                "rivals": [{"name": "缺分", "points_per_turn": 5}, {"name": "缺速率", "points": 30}],
            },
        ),
    )["result"]
    race2 = res2["prophet_race"]
    assert race2["status"] == "unknown" and race2["known_rival_count"] == 0
    assert race2["unknown_rivals"] == ["缺分", "缺速率"]
    reasons = {r["name"]: r["reason"] for r in race2["rivals"]}
    assert "points" in reasons["缺分"] and "points_per_turn" in reasons["缺速率"]
    assert all(r["turns_to_recruit"] is None and r["known"] is False for r in race2["rivals"])

    # 有已知对手但没给剩余名额 → 仍不能判断名额是否够 → unknown；detail 里保留“未提供剩余先知名额”
    res3 = _ok(
        "advisor_religion",
        _rel(prophet={"our_points": 0, "our_points_per_turn": 4, "cost_points": 60, "rivals": [{"name": "强敌", "points": 50, "points_per_turn": 5}]}),
    )["result"]
    assert res3["prophet_race"]["status"] == "unknown"
    assert "未提供剩余先知名额" in res3["prophet_race"]["detail"] and "强敌" in res3["prophet_race"]["detail"]
    assert res3["recommendation"]["basis"] == "unknown" and res3["recommendation"]["stoploss"] is not None

    # 每回合点数产出为 0 但对手数据也缺 → no_path 优先于 unknown
    res4 = _ok("advisor_religion", _rel(prophet={"our_points": 0, "our_points_per_turn": 0, "cost_points": 60, "remaining_prophets": 1}))["result"]
    assert res4["prophet_race"]["status"] == "no_path"


def test_religion_deadline_boundary():
    args = _rel(prophet={"our_points": 20, "our_points_per_turn": 8, "cost_points": 60, "remaining_prophets": 2}, constraints={"deadline_turns": 5})
    res = _ok("advisor_religion", args)["result"]
    assert res["point_progress"]["natural_turns"] == 5
    assert res["recommendation"]["choice"] == "natural"  # 恰好等于期限 → 不超期
    assert res["recommendation"]["basis"] == "unknown"

    args4 = copy.deepcopy(args)
    args4["constraints"]["deadline_turns"] = 4
    res4 = _ok("advisor_religion", args4)["result"]
    assert res4["recommendation"]["choice"] == "fallback" and res4["recommendation"]["basis"] == "overdue"
    assert "超出期限" in res4["recommendation"]["label"]

    # 信仰赞助更快时按最快路径对照期限：自然 10、赞助 2、期限 3 → 赞助按期
    args_fast = _rel(
        player={"faith_now": 80, "faith_per_turn": 10},
        prophet={"our_points": 0, "our_points_per_turn": 4, "cost_points": 40, "patronize_faith_cost": 100, "remaining_prophets": 2},
        constraints={"deadline_turns": 3},
    )
    res_fast = _ok("advisor_religion", args_fast)["result"]
    assert res_fast["point_progress"]["natural_turns"] == 10 and res_fast["point_progress"]["faith_turns"] == 2
    assert res_fast["recommendation"]["choice"] == "patronize" and res_fast["recommendation"]["basis"] == "unknown"


def test_religion_fallback_pantheon_and_missionary_estimates():
    args = _rel(
        player={"faith_now": 30, "faith_per_turn": 5},
        prophet={"our_points": 0, "our_points_per_turn": 0, "cost_points": 60, "remaining_prophets": 2},
        fallback={"pantheon_founded": False, "pantheon_faith_cost": 40, "missionary_faith_cost": 80, "spread_targets": 2},
    )
    res = _ok("advisor_religion", args)["result"]
    fb = res["fallback"]
    assert fb["provided"] is True
    assert fb["pantheon"]["turns_to_afford"] == 2  # (40−30)/5
    assert fb["missionary"]["turns_to_afford"] == 10  # (80−30)/5
    joined = " ".join(fb["texts"])
    assert "约 2 回合可立" in joined and "约 10 回合可购买 1 个" in joined and "2 个目标城市" in joined
    assert res["options"][2]["eta_turns"] == 2

    # 信仰已够 → 0 回合且措辞为“本回合即可”
    res2 = _ok(
        "advisor_religion",
        _rel(
            player={"faith_now": 50, "faith_per_turn": 5},
            prophet={"our_points": 0, "our_points_per_turn": 0, "cost_points": 60, "remaining_prophets": 2},
            fallback={"pantheon_founded": False, "pantheon_faith_cost": 40, "missionary_faith_cost": 50},
        ),
    )["result"]
    assert res2["fallback"]["pantheon"]["turns_to_afford"] == 0
    assert "本回合即可立" in " ".join(res2["fallback"]["texts"])
    assert "本回合即可购买" in " ".join(res2["fallback"]["texts"])

    # 已立万神殿 → 不再需要存信仰
    res3 = _ok(
        "advisor_religion",
        _rel(
            player={"faith_now": 0, "faith_per_turn": 5},
            prophet={"our_points": 0, "our_points_per_turn": 0, "cost_points": 60, "remaining_prophets": 2},
            fallback={"pantheon_founded": True, "pantheon_faith_cost": 40},
        ),
    )["result"]
    assert res3["fallback"]["pantheon"]["turns_to_afford"] == 0
    assert "已立" in " ".join(res3["fallback"]["texts"])

    # 未给 fallback → 视为未评估，提醒去查，不编造
    res4 = _ok("advisor_religion", _rel(prophet={"our_points": 0, "our_points_per_turn": 0, "cost_points": 60, "remaining_prophets": 2}))["result"]
    assert res4["fallback"]["provided"] is False
    assert "未提供 fallback" in " ".join(res4["fallback"]["texts"])


def test_religion_validation_errors():
    assert "player" in _bad_paths("advisor_religion", {"prophet": {"our_points": 0, "our_points_per_turn": 1, "cost_points": 60}})
    assert "prophet" in _bad_paths("advisor_religion", {"player": {"can_found_religion": True}})
    assert "player.can_found_religion" in _bad_paths("advisor_religion", {"player": {}, "prophet": {"our_points": 0, "our_points_per_turn": 1, "cost_points": 60}})
    assert "player.can_found_religion" in _bad_paths("advisor_religion", _rel(player={"can_found_religion": "yes"}))

    bad = _rel()
    del bad["prophet"]["cost_points"]
    assert "prophet.cost_points" in _bad_paths("advisor_religion", bad)

    assert "prophet.our_points" in _bad_paths("advisor_religion", _rel(prophet={"our_points": -1}))
    assert "prophet.our_points_per_turn" in _bad_paths("advisor_religion", _rel(prophet={"our_points_per_turn": -0.5}))
    assert "prophet.cost_points" in _bad_paths("advisor_religion", _rel(prophet={"cost_points": "60"}))
    assert "prophet.remaining_prophets" in _bad_paths("advisor_religion", _rel(prophet={"remaining_prophets": 2.5}))
    assert "prophet.remaining_prophets" in _bad_paths("advisor_religion", _rel(prophet={"remaining_prophets": -1}))
    assert "prophet.remaining_prophets" in _bad_paths("advisor_religion", _rel(prophet={"remaining_prophets": 101}))
    assert "prophet.rivals[0].name" in _bad_paths("advisor_religion", _rel(prophet={"rivals": [{}]}))
    assert "prophet.rivals[0].points" in _bad_paths("advisor_religion", _rel(prophet={"rivals": [{"name": "甲", "points": -2}]}))
    assert "player.faith_now" in _bad_paths("advisor_religion", _rel(player={"faith_now": -5}))
    assert "fallback.pantheon_faith_cost" in _bad_paths("advisor_religion", _rel(fallback={"pantheon_faith_cost": -1}))
    assert "surprise" in _bad_paths("advisor_religion", _rel(surprise=1))
    assert "constraints.deadline_turns" in _bad_paths("advisor_religion", _rel(constraints={"deadline_turns": 1000}))
    assert "prophet.rivals" in _bad_paths("advisor_religion", _rel(prophet={"rivals": [{"name": f"敌{i}"} for i in range(13)]}))
