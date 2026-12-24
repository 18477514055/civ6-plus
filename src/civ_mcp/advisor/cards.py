"""原创中文决策卡库（供顾问与计划模块检索）。

每张卡只回答四件事：看到什么信号、如何比选、怎样执行、何时停止。
卡片不直接调用工具、不修改游戏状态，也不写死回合数或数值阈值；
``tools`` 只列统一服务兼容的原始工具名，执行前仍应先用
只读工具核对当前局面与规则集。
"""

from __future__ import annotations

from typing import Any, Final

TOPICS: Final[tuple[str, ...]] = (
    "opening",
    "cities",
    "expansion",
    "districts",
    "wonders",
    "religion",
    "military",
    "diplomacy",
    "economy",
    "victory",
    "modes",
    "heritage",
)


def _card(
    *,
    card_id: str,
    title: str,
    topic: str,
    signals: list[str],
    advice: str,
    stop: str,
    tools: list[str],
) -> dict[str, Any]:
    return {
        "id": card_id,
        "title": title,
        "topic": topic,
        "signals": signals,
        "advice": advice,
        "stop": stop,
        "tools": tools,
    }


CARDS: Final[list[dict[str, Any]]] = [
    # ── opening ──────────────────────────────────────────────
    _card(
        card_id="opening-recon-and-threat-read",
        title="开局先读图再落子",
        topic="opening",
        signals=["开局单位尚未行动", "周围大片地块未探明", "视野边缘出现未识别单位或营地"],
        advice=(
            "先用侦察或勇士沿河与高地探路，优先揭开首都周边、可建城的淡水方向与通向邻国的走廊；"
            "把看到的城邦、蛮族营地、天然奇观和对手城市交给地图读数核对，再决定造兵、造移民还是造工人。"
            "别在未读图时锁死研究或首造。"
        ),
        stop="当已确认首都周边安全与主要扩张方向，或蛮族已逼近需要立即回防时停止远探。",
        tools=["get_map_area", "get_strategic_map", "get_units", "get_unit_reach", "unit_action"],
    ),
    _card(
        card_id="opening-first-production",
        title="首都首个建造按缺口比选",
        topic="opening",
        signals=["首都刚建立且生产队列为空", "尚未决定先出侦察、军事还是工人", "周边威胁与地块质量刚被探明"],
        advice=(
            "比较当前最缺什么：若视野与邻国未知，先补侦察；若蛮族或邻国近在咫尺，先补可护城的军事单位；"
            "若地块已可改良且有安全时间，再考虑工人。用城市生产列表确认可造项目与所需回合，"
            "把选择排入队列，并预留后续军事升级的产能。"
        ),
        stop="当下一项建造已排入且没有新的威胁或地块信息时，不再反复重排；出现敌情再按防御卡处理。",
        tools=["get_city_production", "set_city_production", "get_cities", "get_turn_brief"],
    ),
    _card(
        card_id="opening-research-civics",
        title="研究与市政从解锁缺口倒推",
        topic="opening",
        signals=["可研究项目中有多项可选", "想建的区域、单位或政体尚未解锁", "当前研究进度长期没有推进"],
        advice=(
            "从目标反推：要在哪座城先造什么、需要哪项科技或市政解锁、前置是否已满足。"
            "先用科技与市政面板核对当前可选项与回合数，再选能尽快解锁关键单位、区域或政体的那一条；"
            "科技与市政交替推进，不要一边排队一边忘记市政。"
        ),
        stop="当关键解锁已完成或已有更紧迫的军事或胜利需求时重新评估，不为填满时间而研究无关项目。",
        tools=["get_tech_civics", "set_research", "get_turn_brief"],
    ),
    _card(
        card_id="opening-policies",
        title="政策卡随生产方向换挡",
        topic="opening",
        signals=["政体已建立或有空余政策槽", "当前政策与正在生产的内容不匹配", "需要加快扩张、建造或军备", "新政体已解锁"],
        advice=(
            "先读当前政体槽位与可用政策，对照近期重点：扩城期偏向移民与建造相关，备战期偏向军事产能与维护费，"
            "发展期偏向科技、文化、金币等产出。换卡前比较每张卡的适用条件是否真能生效，"
            "用政策面板一次换好；有新卡解锁时优先检查是否替换旧卡。新政体解锁后，先比较政策槽与固有加成是否更贴合当前路线，"
            "再决定要不要承担换政府的过渡代价。"
        ),
        stop="当所有槽位已适配当前目标且无新卡解锁时停止频繁调整；过回合前确认政策已生效即可。",
        tools=["get_policies", "set_policies", "change_government", "get_turn_brief"],
    ),
    _card(
        card_id="opening-early-defense",
        title="开局蛮族与邻国威胁分级",
        topic="opening",
        signals=["侦察单位回报蛮族营地或敌方部队", "首都附近出现蛮族侦察兵或蛮族氏族", "邻国态度转冷或军队压近边境"],
        advice=(
            "先核对威胁离首都与移民的回合距离，再比较：能远程清营地就主动清；守军不足就暂停外扩、回城驻防并让远程单位集火；"
            "邻国压边则先看外交状态与城防，不要用未成形的军队挑衅。用单位攻击与巡逻把威胁阻挡在改良区和移民路线上。"
        ),
        stop="营地清除、敌军退走且首都恢复到可自动守备时停止囤兵；不要为了清边疆营地耗尽全部兵力。",
        tools=["get_map_area", "get_units", "get_unit_targets", "unit_action", "get_diplomacy"],
    ),
    # ── cities ───────────────────────────────────────────────
    _card(
        card_id="cities-growth-capacity",
        title="住房与宜居卡住时先查缺口",
        topic="cities",
        signals=["城市人口增长停滞", "住房或宜居度显示不足或警告", "宜居度低导致产出下降"],
        advice=(
            "先确认是住房、宜居还是粮食被市民分配吃掉：打开城市详情看人口、住房、宜居与每回合粮食。"
            "住房紧就补住房类建筑、改良或区域；宜居紧就开发奢侈品、娱乐设施或调整政策；"
            "两者都紧时优先保首都与高产能城，别盲目继续涨人口。"
        ),
        stop="当人口恢复增长且宜居不造成惩罚时停止投入；接近住房上限时改为把产能转向区域或单位。",
        tools=["inspect_city", "set_city_focus", "get_city_production", "get_empire_resources"],
    ),
    _card(
        card_id="cities-citizen-tiles",
        title="市民分配与买地要按产出缺口",
        topic="cities",
        signals=["城市产出与预期不符", "有高产出地块无人工作", "自动分配让城市缺粮或低产能"],
        advice=(
            "在看板上比较各工作地块的粮、产能、金币、科技与文化，别只看单城总产出。"
            "缺粮缺锤就手动锁定关键地块或调整市民焦点；若有高价值地块无人工作且城市边界可买，"
            "再核对价格、归属与锁定状态后购买，并立刻复核产出是否改善。"
        ),
        stop="当关键地块已有人工作或买地收益不足以抵消金币机会成本时停止买地；不要为追涨单一面产出牺牲粮食到停滞。",
        tools=["inspect_city", "get_purchasable_tiles", "purchase_tile", "manage_city_tile", "set_city_focus"],
    ),
    _card(
        card_id="cities-production-queue",
        title="城市生产队列按先后与可买性取舍",
        topic="cities",
        signals=["生产队列为空或下一步不确定", "金币足够购买正在生产的项目", "多城同时在造同类单位或建筑"],
        advice=(
            "逐城比较“现在造什么最缺、能否用金币补、是否与其他城重复”。先把关键防御或核心区域排到前面，"
            "低优先级项目留后；如果金币购买能提前完成关键单位或建筑且不影响更重要的购买计划，再买。"
            "改队列后回读城市生产列表确认生效。"
        ),
        stop="当队列已排到下一关键节点或计划的金币购买完成时停止调整；不要因每回合微调而打断生产。",
        tools=["get_cities", "get_city_production", "set_city_production", "purchase_item", "get_game_overview"],
    ),
    _card(
        card_id="cities-loyalty-occupation",
        title="新占城市先稳忠诚再谈产出",
        topic="cities",
        signals=["刚占领城市忠诚度偏低或显示下降", "出现自由城市或叛乱风险提示", "占领后市民不满或邻近高人口异国城市"],
        advice=(
            "先读城市忠诚来源：驻军、总督、宜居、宗教与附近人口压力。优先派总督、留驻军并把国内商路或高粮资源引过来；"
            "若忠诚仍降，暂停在该城排长周期奇观，必要时调整驻军或放弃难守的前哨。"
            "占领时的保留、夷平或解放决策，要按城市位置与后续推进需要比较。"
        ),
        stop="当忠诚转为上升且能维持驻军成本时回到正常生产；若每回合需要投入超过该城价值，考虑不再增援。",
        tools=["inspect_city", "get_cities", "assign_governor", "city_action", "get_dramatic_ages_status"],
    ),
    _card(
        card_id="cities-power-repair",
        title="断电与遭掠夺后的恢复先修关键项",
        topic="cities",
        signals=["城市出现缺电或区域、建筑被掠夺", "灾害或攻城后城市产出骤降", "城市恢复面板提示多个待修项"],
        advice=(
            "先读城市供电与受损清单，区分生产、粮食、区域、建筑与改良的损失。"
            "受损改良交给建造者修复，被掠夺的区域、建筑与供电按城市恢复清单排回生产；"
            "电力不足则先上发电或替代来源，别在修复前继续把人塞进高耗能建筑。修完复查城市产出与供电。"
        ),
        stop="当粮仓、核心区域和电力恢复稳定后停止抢修；把非关键建筑留到正常生产阶段。",
        tools=["get_city_recovery", "inspect_city", "get_builder_tasks", "get_city_production"],
    ),
    # ── expansion ────────────────────────────────────────────
    _card(
        card_id="expansion-site-choice",
        title="移民选址比较水、产出与资源",
        topic="expansion",
        signals=["有可移动的开拓者", "附近出现多个可建城地块", "已有城位被城邦或对手挤压"],
        advice=(
            "先用定居顾问比较候选格的淡水或海岸、可工作地块、战略与奢侈品资源，以及距己方城市与敌军的距离。"
            "综合看：能否安全抵达、建城后是否有足够食物与产能起步、是否抢占关键通道。"
            "不要只看一格最高产出；路线上有敌意单位时先护送再落城。"
        ),
        stop="当候选格已确认安全且质量明显优于继续搜寻时落城；若所有可及格都缺水或紧邻强敌，先暂停扩张补军备。",
        tools=["get_settle_advisor", "get_global_settle_advisor", "get_map_area", "get_pathing_estimate", "unit_action"],
    ),
    _card(
        card_id="expansion-forward-settle",
        title="前置城要同时算扩张收益与忠诚风险",
        topic="expansion",
        signals=["准备在对手附近插城", "目标城位远离己方核心城市", "对手人口压力大或正向该方向扩张"],
        advice=(
            "先比两个方案：在争议地前置落城能否封住通道或抢到关键资源，还是后撤一格保住忠诚与防御。"
            "若前置，先确保有护送、落城后能立刻驻军或派总督，并预置商路；"
            "若忠诚前景悲观，改抢更近的城位或先压对手扩张路线。"
        ),
        stop="当目标城位的忠诚持续下跌、驻军与总督也兜不住时停止继续投入，转为谈判或防守；若对手已实控该地则换址。",
        tools=["get_global_settle_advisor", "get_settle_advisor", "get_cities", "get_diplomacy"],
    ),
    _card(
        card_id="expansion-vs-build",
        title="扩张还是先补基建",
        topic="expansion",
        signals=["金币与产能有限但既想造移民又想造区域", "可建新城数量多但现有城市产出偏低", "新移民无安全路线或无好城位"],
        advice=(
            "比较新增一城的长期产出与它的成本：需要护送、改良、区域与商路投入。"
            "核心城若连防御或基础产出都不稳，先补现有城；若附近有好城位且对手会抢先，则优先抢位。"
            "不要为了城市数量背上一串无法防御和改良的负担。"
        ),
        stop="当下一座城的边际收益低或安全无法保证时暂停造移民，把产能转回核心城；当关键城位被抢光也停止盲目扩张。",
        tools=["get_cities", "get_city_production", "get_empire_resources", "get_turn_brief"],
    ),
    _card(
        card_id="expansion-new-city-setup",
        title="新城落地后先铺安全与产出",
        topic="expansion",
        signals=["新建城市刚建立", "新城周边有未改良地块或蛮族活动", "新城生产队列为空"],
        advice=(
            "按顺序补齐：先看城防与周边威胁，排一个能守城的单位或城墙；再用工人开发粮锤地块与奢侈品；"
            "随后补纪念碑、粮仓等启动建筑。用建造任务面板定位可改良地块，"
            "别急着让新城与老城抢同一奇观或高成本项目。"
        ),
        stop="当新城能自给粮食、有基本守备且关键改良完成时并入帝国正常循环；若城位本身缺水缺锤，评估是否只做资源前哨。",
        tools=["inspect_city", "get_builder_tasks", "set_city_production", "get_city_production"],
    ),
    # ── districts ────────────────────────────────────────────
    _card(
        card_id="districts-placement-adjacency",
        title="区域落位用相邻顾问比选",
        topic="districts",
        signals=["准备新建专业区域", "城市周边有多种地形与资源", "不确定某格放下后的相邻加成"],
        advice=(
            "先定该城要主打哪种产出，再调用区域顾问按候选格排名与相邻来源比选："
            "看当前相邻加成、还能否被后续区域、奇观、山脉、河流或资源强化，同时确认不占掉未来关键区域的位置。"
            "区域一旦入队即永久锁死落点（移出队列无法改址），选定后带坐标一次落准，别直接传任意坐标。"
        ),
        stop="当已有明显高相邻且不与关键规划冲突的格子时停止反复比选；若全城候选都差，先换城或等解锁更多地形加成。",
        tools=["get_district_advisor", "set_city_production", "inspect_city", "get_map_area"],
    ),
    _card(
        card_id="districts-what-to-build",
        title="先造哪个区域看城市分工",
        topic="districts",
        signals=["城市可造多个区域但产能有限", "核心城与新城区域规划混乱", "需要为胜利路线补特定产出"],
        advice=(
            "给城市分角色：高人口核心城优先能放大相邻加成的区域与政府广场；新城市先保粮锤与住房；"
            "胜利路线所需的区域排在能持续出产出的城市。比较区域建造成本、需要的人口与后续建筑，"
            "不要每城按同一模板铺满。"
        ),
        stop="当该城核心分工区域已建成且无人口或地块支撑更多区域时停止铺新区域，把产能转向建筑、单位或项目。",
        tools=["get_city_production", "get_district_advisor", "inspect_city", "get_turn_brief"],
    ),
    _card(
        card_id="districts-cluster",
        title="多区域集群与区域相邻联动",
        topic="districts",
        signals=["城市有多个相邻区域待规划", "准备建政府广场或工业、商业区域", "区域之间互相抢相邻地块"],
        advice=(
            "把能互相加成的区域放在一起：先放区域中心与政府广场，再围绕山脉、河流、海岸等自然加成摆放专业区域；"
            "同时预留奇观与后续区域的位置，别先建普通区域堵死高加成位。"
            "用区域顾问逐个验证候选格的相邻来源，避免先建低收益区域占住关键格。"
        ),
        stop="当主要区域已落位且剩余地块的边际加成不高时停手；若城市缺乏可形成集群的地形，别强求集群而改走资源或人口优势。",
        tools=["get_district_advisor", "get_map_area", "get_city_production", "inspect_tile"],
    ),
    _card(
        card_id="districts-pop-capacity",
        title="区域数量受人口制约时先看容量",
        topic="districts",
        signals=["城市可造区域列表变少或提示人口不足", "想在同一城塞入过多专业区域", "城市粮食增长停滞但没有住房警告"],
        advice=(
            "核对城市人口、已建区域数与可用区域上限；人口不足时先补粮食与住房让城市长人，"
            "或把该区域改派到人口更充足的城市。别把关键区域硬塞进缺粮小城。"
        ),
        stop="当城市人口能支撑目标区域后再恢复排产；若该城长期长不动，停止继续规划新区域，转为功能专精。",
        tools=["inspect_city", "get_city_production", "get_district_advisor"],
    ),
    # ── wonders ──────────────────────────────────────────────
    _card(
        card_id="wonders-worth-it",
        title="奇观要不要抢",
        topic="wonders",
        signals=["城市生产列表里出现可造奇观", "对手可能正在抢同一奇观", "奇观与关键区域或单位争抢产能"],
        advice=(
            "比较收益与机会成本：该奇观的奖励是否服务当前胜利路线、落位是否会占用高相邻区域地块、"
            "城市停掉其他生产会不会丢掉防御或关键区域。若奇观不是核心，先完成区域、单位与基建；"
            "若决定抢，就集中高产能城并安排加速手段。"
        ),
        stop="当奇观已无可用地块、对手进度明显领先或抢它会让城市暴露于战争风险时放弃，转投更稳的胜利产出。",
        tools=["get_wonder_advisor", "get_city_production", "get_victory_progress", "get_game_overview"],
    ),
    _card(
        card_id="wonders-placement",
        title="奇观落位先问顾问再避让区域位",
        topic="wonders",
        signals=["决定生产奇观但不知道放哪格", "奇观与区域或特色改良争地", "候选格地形文字看不清"],
        advice=(
            "先调用奇观顾问拿可放置地块清单与取舍（地形、资源、改良、是否要移除），"
            "优先选不拆高价值改良、不占未来区域集群位的格。确认后把坐标随城市生产指令一并传入；"
            "若列表为空，换城或先清出可用地块。"
        ),
        stop="当落位已确认且不影响关键区域规划时停止比选；如果所有候选格都会拆掉核心区域或资源，放弃该奇观。",
        tools=["get_wonder_advisor", "set_city_production", "inspect_tile", "get_city_production"],
    ),
    _card(
        card_id="wonders-speed-up",
        title="奇观抢建靠产能集中与加速手段",
        topic="wonders",
        signals=["决定抢某座关键奇观", "目标城市产能偏低或还需多个回合", "可用的加速手段尚未检查"],
        advice=(
            "比较加速方式：集中政策卡、总督、区域相邻与高产能地块，能买则先买不在奇观路径上的东西省产能；"
            "特殊文明的建造次数或工人能力按当前特性核对。用城市与顾问读数核对剩余回合，不要在最后一刻临时换目标。"
        ),
        stop="当奇观已落成或对手抢先完工时立即停手，把产能转回被牺牲的区域或防御；不要为追奇观清空防御。",
        tools=["get_city_production", "get_policies", "get_wonder_advisor", "get_civ_heritage"],
    ),
    # ── religion ─────────────────────────────────────────────
    _card(
        card_id="religion-pantheon",
        title="万神殿先选能立刻生效的信条",
        topic="religion",
        signals=["信仰值足够且可创立万神殿", "尚未选择万神殿信念", "现有信念提供的收益与当前地块不匹配"],
        advice=(
            "按地图资源与胜利方向比选：有对应资源或地块就选能加成的信念，缺住房或宜居就选能缓解的，"
            "有扩张或信仰产量计划就选长期收益高的。用万神殿面板看可用信念与条件，选定后确认是否已生效。"
        ),
        stop="一旦万神殿已创立就停止等待完美选项，转向积累信仰与圣地区域；若所有可用信念都不契合当前局，选最不差的一个即可。",
        tools=["get_pantheon_beliefs", "choose_pantheon", "get_empire_resources"],
    ),
    _card(
        card_id="religion-found",
        title="抢先知与创教：先算竞争，再选信条",
        topic="religion",
        signals=["拥有可用的大预言家", "可创立宗教或已到选择信条步骤", "宗教信条与当前产出或胜利目标不匹配"],
        advice=(
            "先看剩余先知与每回合点数，比较自然招募、圣地项目和赞助的到达时间及代价。"
            "已有大预言家则核对合法激活位置，再选择仍可用的信条：传教靠信仰与传播效率，发展则比较产能、文化和科技。"
        ),
        stop="当宗教已创立且信条落定就停止反复比较；若大预言家已被抢走，改走万神殿与其他胜利路径，不要继续为正统宗教投入。",
        tools=["get_religion_beliefs", "found_religion", "get_great_people", "get_pending_decisions"],
    ),
    _card(
        card_id="religion-spread-defense",
        title="传教先派有序、防守用宗教单位",
        topic="religion",
        signals=["想扩大宗教影响或他国宗教正在本国传播", "拥有传教士或使徒等宗教单位", "宗教胜利压力接近或圣城受威胁"],
        advice=(
            "先看宗教分布，找信仰薄弱且影响大的城市，集中传教士与使徒推进；"
            "遇到对手使徒就用神学战斗或审判官清除异教，保护本国圣城和圣地。"
            "用宗教单位面板核对可用特殊动作与次数，别把传教士派到强敌境内送死。"
        ),
        stop="当目标城市已转为本宗教或传教士次数耗尽就撤下；若对手宗教已不可逆领先，停止无谓传教，改用征服或其他胜利路线。",
        tools=["get_religion_spread", "get_units", "get_unit_special_actions", "unit_action"],
    ),
    _card(
        card_id="religion-victory-condition",
        title="宗教胜利要顾全所有文明",
        topic="religion",
        signals=["走宗教胜利且多个文明尚未归信", "对手宗教也在快速扩张", "可用宗教单位与信仰储备不足"],
        advice=(
            "用胜利进度与宗教分布逐一看还有哪些文明多数未归信、哪些对手宗教可能反超。"
            "优先巩固本国后，按传教成本（距离、传教士与使徒数量、宗教防守强度）排序推进；"
            "若某文明军力强难传教，先外交安抚或转为武力保护传教路线。"
        ),
        stop="当所有文明多数归信即停；若多数对手已信他教且你有被清零风险，停止硬推，转去其他胜利或先清除敌宗教单位。",
        tools=["get_victory_progress", "get_religion_spread", "get_units", "get_diplomacy"],
    ),
    # ── military ─────────────────────────────────────────────
    _card(
        card_id="military-army-mix",
        title="军队构成按对手兵种与城防搭配",
        topic="military",
        signals=["准备对邻国开战或遭到进攻", "军队只有单一兵种且对手有反制", "军费吃紧，要比较练兵、升级与城邦征兵"],
        advice=(
            "先读邻国关系与可见地图上的敌军和城防，再配兵：近战或抗骑兵负责占线与夺城，远程负责消耗，"
            "远程单位移动后若移动力耗尽则当回合无法攻击，布阵前先留出射击所需移动力与射界；"
            "攻城单位或攻城支援对付城墙，反骑兵与防空补短板。用单位列表比较现有数量与升级空间；"
            "按实际到场回合比较升级、征兵和新造；征兵要留够行军、作战和交防时间，核对当回合报价与移动力。"
        ),
        stop="当对手主力被清、关键城市拿下或军费挤压发展时停止扩军，转入防守或议和；不要在没有明确目标时为了凑数造兵。",
        tools=["get_units", "get_diplomacy", "get_map_view", "get_levy_options", "get_city_production", "upgrade_unit"],
    ),
    _card(
        card_id="military-barbarians",
        title="清蛮族营地把血量与视野算进去",
        topic="military",
        signals=["蛮族营地出现在己方附近", "蛮族侦察兵向首都或移民方向移动", "清营地需要跨回合"],
        advice=(
            "先评估敌方血量、地形与增援：远程先手削血、近战收尾，营地最后一击用能站住或能撤出的单位；"
            "若营地守军会回血，别把半血单位留在原地硬拼。用可达图与目标清单确认每步攻击或移动，"
            "营地清除后留视野防重建。"
        ),
        stop="当营地已清除或清剿代价高于绕过（例如有城墙或守军）时停手，把兵力拉回保护核心；不要为了追逃兵深入未知。",
        tools=["get_map_area", "get_units", "get_unit_targets", "get_unit_reach", "unit_action"],
    ),
    _card(
        card_id="military-siege",
        title="围城看内血净伤害、城墙等级与攻城支援",
        topic="military",
        signals=["准备攻城或攻城进展缓慢", "城市仍有城墙但内血不掉", "有攻城塔或攻城锤等支援但没有贴着城"],
        advice=(
            "先读取目标城市的城防与驻军信息：城墙是否还在、内血下降多少、攻城支援是否覆盖到该城墙等级、"
            "支援是否贴城、受益兵种能否出手。比较实际伤害与回补。若内血几乎不动，先纠正站位或补攻城兵；"
            "若近战能安全打掉剩余内血，不必只等墙清零。远程不能代替占城单位。"
        ),
        stop="内血无净进展、不能一击占城且无可执行的破局方案时暂停强攻，考虑清援军、形成围城或议和；城破后稳忠诚。",
        tools=["get_siege_panel", "get_unit_targets", "get_units", "get_diplomacy", "get_unit_reach"],
    ),
    _card(
        card_id="military-promotions-retreat",
        title="晋升回血别当成免费掩体",
        topic="military",
        signals=["单位受伤后可晋升", "单位攻击后暴露在敌方射程或骑兵威胁内", "需要决定原地晋升还是后撤"],
        advice=(
            "先看晋升能回多少血和晋升后是否仍被敌人围杀；注意晋升会立刻回血但清空当回合剩余移动力与攻击机会，"
            "有安全退路就后撤到己方治疗区或城内，等血量稳定再上火线；没有退路且敌方近在咫尺时，比较拼晋升保命与保留输出。"
            "晋升或治疗后回读单位血量与位置，别把晋升治疗当成可再进攻的无敌掩体。"
        ),
        stop="当单位回到安全血量或战斗结束就停止优先晋升；不要把经验用来救注定保不住的孤立单位。",
        tools=["get_unit_promotions", "promote_unit", "get_unit_reach", "get_unit_targets", "get_units"],
    ),
    _card(
        card_id="military-war-and-peace",
        title="开战、停战与议和按收益结算",
        topic="military",
        signals=["邻国关系恶化或想发动战争", "战损与占领收益不成比例", "对手提出议和或自己需要停火"],
        advice=(
            "开战前核对宣战理由、双方军力与可获目标（城市、资源、通道）；战争中比较继续打与议和的边际成本——"
            "是否还能拿下关键城、军费与厌战是否拖垮发展。若已达目标或陷入拉锯，按条件提出或接受和平，"
            "并留心停战期与再战时机。"
        ),
        stop="当军事胜利不再推进、目标城市忠诚难稳或后方经济告急时停战；不接受会放弃核心城市的无条件和平。",
        tools=["get_diplomacy", "get_pending_diplomacy", "propose_peace", "get_victory_progress", "get_turn_brief"],
    ),
    # ── diplomacy ────────────────────────────────────────────
    _card(
        card_id="diplomacy-envoys",
        title="使者投给谁看类型、宗主与竞争",
        topic="diplomacy",
        signals=["获得可用使者", "城邦类型与宗主奖励未评估", "想争夺某城邦的宗主地位"],
        advice=(
            "先看各已遇城邦类型、当前使者数与你及对手的差距：优先投给能补当前短板的类型（科技、文化、军事、工业、商业、宗教等）"
            "和你能拿到宗主的城邦；若某城邦将被对手抢先宗主，比较加投防守与改投别处。"
            "一次性投完并复查宗主变化。"
        ),
        stop="当使者耗尽或目标城邦已稳拿宗主时停；不要为无关紧要的城邦和对手拼到底。",
        tools=["get_city_states", "send_envoy", "get_diplomacy"],
    ),
    _card(
        card_id="diplomacy-trade-deals",
        title="交易与开放边境按净收益和信任取舍",
        topic="diplomacy",
        signals=["对手送来交易或想主动提出交易", "有闲置资源、金币或外交支持", "需要开放边境或改善关系"],
        advice=(
            "逐项比较双方报价：金币、每回合收益、资源、开放边境、外交支持各值多少；"
            "别卖出自己后续生产或军备要用的战略资源，也别为一点金币养肥同区对手。"
            "若想改善关系，用低边际价值的资源换开放边境或双边好处；收到报价先看细节再回应。"
        ),
        stop="当交易净收益为负或对方要求触及安全底线时拒绝；不用每回合都主动发起交易，等待有明确需求的时机。",
        tools=["get_trade_options", "propose_trade", "get_pending_trades", "respond_to_trade"],
    ),
    _card(
        card_id="diplomacy-friends-alliances",
        title="友好、结盟与开放边境要看共同威胁",
        topic="diplomacy",
        signals=["可宣布友谊或组建同盟", "邻国关系紧张需要缓冲", "对手拉拢你的邻国或城邦"],
        advice=(
            "先看对方的敌人与议程：与你有共同威胁、商路互补或能稳住边境的文明值得投资；"
            "先派代表团、建使馆、争取开放边境与友谊，条件成熟再选军事、科技、文化、经济或宗教同盟。"
            "别对正在窥视你领土的文明送信任分。"
        ),
        stop="当关系改善到能保障边境或同盟收益已兑现即可；对方背刺迹象明显时停止让利，转回防御。",
        tools=["get_diplomacy", "send_diplomatic_action", "form_alliance", "get_trade_options"],
    ),
    _card(
        card_id="diplomacy-world-congress",
        title="世界议会投票按议案与对手票数集中",
        topic="diplomacy",
        signals=["世界议会开会在即或正在投票", "有外交支持可用于投票", "议案选项看不清或目标列表复杂"],
        advice=(
            "逐条读议案：每个选项的实际受益者是谁、目标是哪些文明或玩家、你能否从中得利或避免受损。"
            "注意同一胜出选项下会按各目标归票，仅在单一目标上占相对多数才会生效；"
            "把外交支持集中到最影响当前局的一两条议案，别每项都撒一点；"
            "按工具给出的目标类型与玩家标识投票，投前核对余额、票数与是否已提交。"
        ),
        stop="当票已提交或关键议案结果已定就停；若外交支持还要留给更重要的特别会议或宗主竞争，则保留不投。",
        tools=["get_world_congress", "queue_wc_votes", "get_council_panel", "get_diplomacy"],
    ),
    _card(
        card_id="diplomacy-emergencies",
        title="紧急事件与援助：先看奖励再决定出力",
        topic="diplomacy",
        signals=["出现紧急事件、灾害援助或城邦求援", "考虑发起或参与世界议会特别会议", "某个文明即将获胜或被围攻"],
        advice=(
            "先读紧急事件类型、目标、期限与奖励：若针对领先者，比较合力阻止它的收益与得罪它的代价；"
            "若是援助或竞赛类，按你现有产出与地缘位置判断能否低成本赢。用议会面板看可发起讨论与投票选项，"
            "需要走特殊会议的动作先按动作目录确认参数并预览再执行；发起前算清所需外交支持。"
        ),
        stop="当奖励不足以抵消成本或你无法影响结果时弃权；不要为不相关文明的火中取栗耗尽外交支持与军力。",
        tools=["get_council_panel", "get_world_congress", "preview_play_action", "execute_play_action", "queue_wc_votes", "get_diplomacy"],
    ),
    _card(
        card_id="diplomacy-espionage",
        title="间谍派去哪：按对手进度与任务收益",
        topic="diplomacy",
        signals=["有可用间谍或可派任务", "某对手科技、文化或军事领先", "想防对手窃取我方科技或破坏生产"],
        advice=(
            "先看间谍所在城与可执行任务：对手领先的科技或文化重点项目可派窃取或渗透，围城僵局可派破坏生产或火箭项目，"
            "本国要地则布置反间谍。比较任务成功率、预期收益与被发现后的外交代价，派往对手最痛且防守有空档的城市；"
            "出发前用间谍面板核对任务与位置，执行后回读任务状态而不是重复派单。"
        ),
        stop="当对手已无值得偷的领先项、间谍暴露风险过高或任务收益低于外交代价时停手；关键防守任务完成后改守别处。",
        tools=["get_spies", "spy_action", "get_diplomacy", "get_tech_civics", "get_victory_progress"],
    ),
    # ── economy ──────────────────────────────────────────────
    _card(
        card_id="economy-gold-spend",
        title="金币花在能立刻改变节奏的地方",
        topic="economy",
        signals=["金币达到可观数量但未使用", "关键单位、建筑或地块可购买", "同时有多项花钱需求"],
        advice=(
            "给花费排序：能立刻救急的守城单位、能解锁关键产出的区域或建筑与地块、能加速奇观或胜利项目的购买优先；"
            "买兵前先挪开城心同类单位防堆叠冲突（STACKING_CONFLICT），再比较购买价与等生产的回合差。"
            "用城市生产列表、可购买项目与可购地块逐一核对价格与位置，一次只花在收益最高的项目上。"
        ),
        stop="当金币需预留给更关键的购买（如紧急守军或胜利项目）时停止消费；若买了也来不及改变时间线，就不买。",
        tools=["get_game_overview", "get_city_production", "purchase_item", "get_purchasable_tiles", "purchase_tile"],
    ),
    _card(
        card_id="economy-trade-routes",
        title="商路选择按产出、安全与阶段目标",
        topic="economy",
        signals=["商路容量有空余或商人待派", "现有商路收益偏低或经过危险海域", "想激活国内商路支援新城"],
        advice=(
            "读商路容量与可派商人，比较目的地：国内商路能反哺缺粮或缺产能的新城与道路，"
            "国际商路给金币、科技或文化但可能被掠夺或受外交影响。按当前目标选：扩城期扶植新城用国内，"
            "发育期缺金币用国际；避开战区，按目的地收益和回合数排序。"
        ),
        stop="当商路容量用尽或剩余路线收益都很低时即可；若商路经过敌占海域且无护航，改走安全路线。",
        tools=["get_trade_routes", "get_trade_destinations", "unit_action", "get_diplomacy"],
    ),
    _card(
        card_id="economy-resources-strategics",
        title="资源与奢侈品先补缺口再换余量",
        topic="economy",
        signals=["帝国资源面板显示某战略资源不足", "奢侈品重复但宜居仍紧张", "有未改良资源在领土内"],
        advice=(
            "按资源面板区分已改良、库存和未拥有的资源：战略资源优先保证在建关键单位与维护；"
            "奢侈品先补缺的宜居种类，富余的才考虑交易或卖钱。用建造任务把领土内资源改良上，"
            "再回看库存与宜居变化。"
        ),
        stop="当关键战略有稳定来源、奢侈品覆盖宜居后停；不要把所有资源都囤死，合理换出低边际价值的部分。",
        tools=["get_empire_resources", "get_builder_tasks", "get_trade_options", "inspect_city"],
    ),
    _card(
        card_id="economy-great-people",
        title="伟人招募与买断看竞争与收益",
        topic="economy",
        signals=["有伟人可招募或可买断", "伟人点数分散在多个类别", "某类伟人对当前胜利目标很关键"],
        advice=(
            "比较各伟人的效果与当前胜利路线是否契合、同类竞争者进度、招募或买断成本。"
            "若关键伟人对手领先，可用信仰或金币买断；若当前伟人不合适，可考虑跳过等下一个，但要先比较跳过的成本与后续候选人。"
            "招募后核对伟人是否出现并安排激活或移动。"
        ),
        stop="当伟人收益不契合且没有便宜买断机会时跳过；不要为收集而耗尽金币与信仰。",
        tools=["get_great_people", "get_gp_advisor", "recruit_great_person", "patronize_great_person", "reject_great_person"],
    ),
    _card(
        card_id="economy-faith-spending",
        title="信仰值花在万神殿、传教还是买伟人",
        topic="economy",
        signals=["信仰储备增长但用途未定", "同时可买万神殿信念、宗教单位或伟人", "金币充足但信仰闲置"],
        advice=(
            "比较各用途的边际收益：未创万神殿先保万神殿；走宗教胜利或需要防守则保传教士、使徒与宗教建筑；"
            "无创教需求或禁先知文明切忌长期囤积高额信仰，应优先转化为雄伟壮丽买移民/工人、召回英雄、买断关键伟人或结社建筑。"
            "用可购项目与伟人列表核对成本，别把急需推进胜利的信仰闲置或全花在低影响单位上。"
        ),
        stop="当信仰已有明确用途且按回合收入能达成目标时停止囤积；若所有可用购买都不影响当前胜利节奏，留作后续再说。",
        tools=["get_pantheon_beliefs", "get_religion_beliefs", "get_great_people", "patronize_great_person", "get_units"],
    ),
    # ── victory ──────────────────────────────────────────────
    _card(
        card_id="victory-path-review",
        title="定期重估胜利路线与进度差",
        topic="victory",
        signals=["局势进入中段或原有胜利路线受阻", "多个文明在不同胜利进度上领先", "不确定该继续还是换线"],
        advice=(
            "用胜利进度总表逐项看各国领先与自己的排名：科技看太空项目、文化看旅游业绩、宗教看归信文明、"
            "外交看支持与票数、征服看首都归属、分数看终局；选你领先或投入产出最划算的一条集中资源，其他只做防守。"
            "若发现原路线被对手卡死，转线要果断。"
        ),
        stop="当选定路线并集中资源后，不再每回合因小波动重估；只在对手接近胜利或关键节点丢失时重评。",
        tools=["get_victory_progress", "get_game_overview", "get_turn_brief"],
    ),
    _card(
        card_id="victory-science",
        title="科技胜利：太空项目要保住高产能城与节奏",
        topic="victory",
        signals=["走科技胜利且已解锁太空竞赛项目", "对手开始抢太空项目或你在战争中被拖慢", "科技值领先但产能跟不上"],
        advice=(
            "先把科研与太空产能配对：高产能城市（配工业区、政策与伟人加成）负责太空项目，其他地方保科技与金币；"
            "核对太空竞赛各项目的解锁与剩余回合。给太空城留防御或外交缓冲，被进攻时优先守住它。"
        ),
        stop="对手先完成项目不妨碍你继续。若按现速无法追上，比较加速、干扰与转线的到达时间；太空城难以守住时准备备用发射点。",
        tools=["get_victory_progress", "get_space_race_details", "get_city_production", "set_city_production", "get_diplomacy"],
    ),
    _card(
        card_id="victory-culture",
        title="文化胜利：来访游客要超过对手最高国内游客数",
        topic="victory",
        signals=["走文化胜利但旅游业绩增长慢", "对手文化产出高于你", "有巨作、博物馆或国家公园可布局"],
        advice=(
            "用文化胜利面板看旅游业绩、国内游客与游客来访，找增长来源：巨作与主题化、国家公园、海滨度假区、"
            "奇观与改良、贸易路线与开放边境。优先在能放巨作槽且安全的文化城加码，主题化看展馆与伟人作品；"
            "非文化城做基础产出即可。"
        ),
        stop="来访游客与胜利门槛的差距持续缩小时维持投入；若主要文化城被占领或游客增长长期赶不上门槛，考虑转线。",
        tools=["get_culture_victory", "get_victory_progress", "get_great_works", "get_theming_helper", "move_great_work", "get_city_production"],
    ),
    _card(
        card_id="victory-domination",
        title="征服胜利：拿首都也要守住后方",
        topic="victory",
        signals=["走征服胜利且目标是各国首都", "推进过快导致后方空虚或忠诚偏低", "有文明被灭或首都已占但胜利未触发"],
        advice=(
            "按胜利进度与外交面板核对所有其他主要文明的原首都（含被第三人占领的）是否都在你手里；"
            "集中兵力逐一击破，别把战线拉太长。打下的非必要城市可按忠诚与推进价值选择保留、夷平或解放；"
            "首都必占且要留驻军稳忠诚。若占领后仍不结算，核对是否还有原首都未控或刚被夺回。"
        ),
        stop="当所有对手原首都已归你掌握即结束；若某城久攻不下且军费拖垮发展，改为先扫其援军或与其他文明谈和稳局。",
        tools=["get_victory_progress", "get_diplomacy", "get_siege_panel", "city_action", "get_turn_brief"],
    ),
    _card(
        card_id="victory-religion",
        title="宗教胜利：使每个存活文明的多数城市归信",
        topic="victory",
        signals=["走宗教胜利且尚有文明未归信", "对手宗教在你腹地扩张", "信仰产出高但传教单位不足"],
        advice=(
            "用一次胜利进度与宗教分布盘点：哪些文明多数尚未归信、你的宗教在哪国薄弱、对手宗教在哪些城反超。"
            "集中传教士、使徒与信仰收入，优先转化人口多且距离近的文明；同时用宗教单位守住本国核心城市。"
        ),
        stop="当所有存活文明均为你的宗教多数即完成；若对手宗教已占绝对多数且无法正面压回，评估转其他胜利或转为战争清除其宗教单位。",
        tools=["get_victory_progress", "get_religion_spread", "get_units", "unit_action"],
    ),
    _card(
        card_id="victory-diplomatic",
        title="外交胜利：攒支持、抢关键票与紧急事件",
        topic="victory",
        signals=["走外交胜利且外交支持增长慢", "世界议会将表决外交胜利点数或关键议案", "有紧急事件或援助可赚外交胜利点数"],
        advice=(
            "看外交胜利进度里的胜利点数与投票成算：平时靠结盟、城邦宗主等攒外交支持，"
            "核实援助竞赛的奖励，利用议案和外交胜利点决议得分；把额外选票留给能改变结果的议案。"
            "避免多线树敌拖慢支持增长，也别把所有支持一次性押在没把握的议案上。"
        ),
        stop="当对手已握有压倒性票数或你无法在下次议会追上时，别继续把资源全押外交；转其他胜利路线或先削弱对手支持来源。",
        tools=["get_victory_progress", "get_world_congress", "queue_wc_votes", "get_council_panel", "get_diplomacy"],
    ),
    _card(
        card_id="victory-score",
        title="分数胜利：终局前用综合产出冲刺",
        topic="victory",
        signals=["没把握在回合上限前拿其他胜利", "接近终局且你与领先者分数接近", "想稳分但不知该补什么"],
        advice=(
            "看胜利进度与总览确认剩余回合：分数来自帝国发展（城市人口、科技市政、奇观、伟人等），"
            "先补能立刻涨分的产出，别开长周期低回报项目；同时防止对手在终局前抢其他胜利。"
            "时代得分与黄金时代影响发展节奏，也值得留意。"
        ),
        stop="当有明显的其他胜利路线能更早稳拿时转走；若分差太大且无追分手段，别为分数胜利硬撑。",
        tools=["get_victory_progress", "get_game_overview", "get_tech_civics", "get_cities"],
    ),
    _card(
        card_id="victory-defense-against-leader",
        title="对手接近胜利时的止损与反制",
        topic="victory",
        signals=["某对手科技、文化、宗教、外交或征服进度明显领先", "时间压力增大且自己原路线追不上", "多个文明即将分出胜负"],
        advice=(
            "先判明对手是哪种胜利：科技就骚扰或夺取其高产能太空城并加速自己；文化可用战争或文化竞争压其旅游；"
            "宗教可清除其宗教单位或攻占圣城；外交可抢关键票与紧急事件；征服则组织防线、议和或反击其后方。"
            "比较阻止对手的成本与转线自胜的性价比。"
        ),
        stop="一旦对手胜利已锁定或阻止成本超过自分胜算，转入能最快结束的备选路线；若还来得及，优先保自己最稳的一条胜利。",
        tools=["get_victory_progress", "get_diplomacy", "get_turn_brief", "get_city_production"],
    ),
    # ── modes ────────────────────────────────────────────────
    _card(
        card_id="modes-ruleset-check",
        title="先核对本局模式与规则集再套策略",
        topic="modes",
        signals=["不确定本局启用了哪些模式", "机制表现与默认规则不符", "规划前需要确认规则集与模式组合"],
        advice=(
            "用模式面板读出本局启用的模式、规则集、地图与游戏速度，再决定下面哪张模式卡适用。"
            "不同模式会叠加改动科技树、忠诚、灾害、氏族与胜利相关机制；别把标准局经验直接套到带模式的局，"
            "也不要把未启用的模式动作安排进计划。"
        ),
        stop="当本局模式清单已确认且只需跟踪已启用项时停止重复查询；换局或模式状态变化后再重读。",
        tools=["get_enabled_game_modes", "get_session_state", "get_game_overview"],
    ),
    _card(
        card_id="mode-heroes",
        title="英雄与传奇：按寿命和技能周期使用",
        topic="modes",
        signals=["英雄与传奇模式已启用", "可发现或已拥有英雄，或英雄接近寿命终点", "英雄不在正确战区或待命过久"],
        advice=(
            "先用模式面板读已发现英雄的归属、起源城、剩余寿命、技能与可召回资格；"
            "比较英雄当前能否改变战线或产出（补空缺、清营地、支援奇观或科研），把有限寿命用在关键节点。"
            "技能目标用专项目标查询确认，英雄在非必要时别独自深入；到寿命末期按可召回资格决定召回或换其他英雄。"
        ),
        stop="当英雄寿命将尽且召回重建成本太高时放手；若当前战区不需要英雄，别硬拖出去送死。",
        tools=["get_heroes", "get_hero_targets", "get_unit_special_actions", "get_mode_city_options", "preview_play_action", "execute_play_action"],
    ),
    _card(
        card_id="mode-monopolies",
        title="垄断与公司：先占奢侈品份额，再算公司产出",
        topic="modes",
        signals=["垄断与公司模式已启用", "某奢侈品资源在你境内集中或对手争夺", "有公司可创办或产品可选但收益不清"],
        advice=(
            "用经济面板看奢侈品控制量与已开发资源：先抢你能达到高份额的奢侈品（份额领先比多拿新种类更值），"
            "在其周围保护资源与改良；有合适伟人与城市时再创办公司，比较产品槽带来的收益与投入。"
            "别为了凑公司而放弃关键防线。"
        ),
        stop="当目标奢侈品份额已稳、公司产出能覆盖成本时收手；若对手已控制绝大多数且你无法反超，转去别的奢侈品或放弃公司线。",
        tools=["get_monopolies_and_corporations", "get_empire_resources", "get_pending_decisions", "get_mode_city_options", "get_great_people"],
    ),
    _card(
        card_id="mode-secret-societies",
        title="秘密结社：按胜利路线选组织并吃透总督",
        topic="modes",
        signals=["秘密结社模式已启用且尚未加入结社", "四个结社可选但不知道选哪个", "结社总督与晋升未用"],
        advice=(
            "按胜利路线与地图比选四个结社的加成：文化、信仰与经济，科技与地脉，商业与使者或间谍，军事征服各有侧重；"
            "再看你能否及时拿到该结社的总督与晋升。选定后把总督与晋升排好，别中途贪多。"
        ),
        stop="当结社已加入且核心晋升拿到即可；若所选结社的加成对当前局触发条件极少，别再为它投入额外资源。",
        tools=["get_secret_societies", "get_governors", "get_pending_decisions", "appoint_governor", "promote_governor"],
    ),
    _card(
        card_id="mode-barbarian-clans",
        title="蛮族氏族：清、招还是等它变城邦",
        topic="modes",
        signals=["蛮族氏族模式已启用", "氏族营地出现在附近或可见氏族军队", "氏族转城邦进度接近完成"],
        advice=(
            "用氏族面板读每个可见氏族的营地位置、类型、转城邦进度、贿赂与煽动报价。"
            "若它转城邦在即且离你安全，可让其成城邦再争宗主；若它在你核心附近、军队威胁大，就清营地或分散氏族；"
            "若可雇它的兵补前线，先算报价与兵种位置。煽动、贿赂与赎金只用来让其他文明吃压力，别为小钱把邻居全变成敌人。"
        ),
        stop="当营地清除、氏族转城邦或报价超出收益时停止投入；不要与不值得的氏族长期纠缠。",
        tools=["get_barbarian_clans", "get_map_area", "preview_play_action", "execute_play_action", "get_city_states"],
    ),
    _card(
        card_id="mode-dramatic-ages",
        title="戏剧性时代：时代得分决定黄金或黑暗政策",
        topic="modes",
        signals=["戏剧性时代模式已启用", "时代得分将到阈值或即将换时代", "黑暗时代出现自由城市或忠诚压力"],
        advice=(
            "读时代状态：当前时代得分、下次黄金或黑暗阈值、可选献词、已生效黄金或黑暗政策、各城忠诚流失预估。"
            "冲刺期挑能同时推进胜利与得分的行动（奇观、时代成就、探索与城邦等）；换时代时选与胜利路线匹配的献词。"
            "进黑暗时代则装好黑暗政策、加派总督与驻军防自由城市，并在忠诚稳住后再图翻盘。"
        ),
        stop="当时代得分已稳过阈值或换时代结束就停止硬刷；不要为了一点得分而打乱核心生产。",
        tools=["get_dramatic_ages_status", "get_dedications", "choose_dedication", "get_policies", "set_policies", "get_cities"],
    ),
    _card(
        card_id="mode-apocalypse",
        title="天启：气候与灾害要当真实成本",
        topic="modes",
        signals=["天启模式已启用", "气候面板显示温升或海平面风险上升", "沿海或火山周边有高价值区域或奇观"],
        advice=(
            "先看气候面板的排放、温升与海平面阶段，以及地块风险和灾害历史：把新区域、奇观与关键改良放在低风险或内陆格，"
            "沿海城提前准备防淹没与转移；能减排就减排（少用化石燃料、多可再生能源），别把灾害只当随机坏运气。"
            "若主动用预言者的灾害类动作，先算好收益与破坏是否值得。"
        ),
        stop="当关键资产已迁离高风险格、气候代价可接受时正常发展；若温升失控且多个核心城将受灾，重新评估是否还值得在沿海堆产能。",
        tools=["get_apocalypse_zombies_state", "get_climate_state", "get_tile_risk", "get_disaster_history", "get_unit_special_actions", "preview_play_action", "execute_play_action"],
    ),
    _card(
        card_id="mode-zombies",
        title="僵尸防御：控增长、远程清场、别拿精兵换血",
        topic="modes",
        signals=["僵尸防御模式已启用", "僵尸向城市或改良聚集", "有城市项目可控制僵尸或平息刷怪"],
        advice=(
            "先读模式面板看僵尸威胁与可用城市项目，再用地图与单位列表找防线薄弱点：城墙加远程单位守城，"
            "近战少拿去无谓换血，尽量在开阔地用远程与区域清扫；按需排城市项目压住僵尸来源。"
            "僵尸强度会随局内时间与事件变强，前期主动清比后期被围划算。"
        ),
        stop="当城市防线稳固且周边僵尸已清到不威胁改良时可暂停扩张性清剿；若某城已无法守住，先撤出关键单位而非不断补兵送死。",
        tools=["get_apocalypse_zombies_state", "get_mode_city_options", "get_city_production", "get_movable_units", "get_unit_targets"],
    ),
    _card(
        card_id="mode-tree-randomizer",
        title="随机科技树：只认本局揭示的树与真实解锁",
        topic="modes",
        signals=["随机科技与市政树模式已启用", "可研究项目与记忆中的科技顺序不同", "想抢的解锁不知是否还在或当前研究无法切换"],
        advice=(
            "不要套用常规科技路线：先读本局已揭示的科技与市政选项及其可见前置连线，确认要的奇观、区域或单位是否仍在、"
            "位于哪条分支；缺口用类型检索或解锁计划辅助推演，但以本局揭示边为准。每次只从引擎判定可研究的项目里选，"
            "若切换失败先查是否缺前置或进度是否已满，而不是反复点同一项。"
        ),
        stop="当关键解锁已找到且研究路径排好就照常推进；若你记忆中的核心组合在本局不存在，立即按本局实际树重排，不硬追旧路线。",
        tools=["get_research_choices", "get_tech_civics", "set_research", "plan_unlocks", "lookup_game_type"],
    ),
    # ── heritage ─────────────────────────────────────────────
    _card(
        card_id="heritage-read-current",
        title="先以本局文明传承为准，不靠刻板印象",
        topic="heritage",
        signals=["开局或换领袖后不确定当前领袖或文明能力", "想按旧印象给当前文明定打法", "需要确认某个加成来自哪条特性"],
        advice=(
            "先用传承面板读取当前领袖、文明、特色单位、建筑、区域、改良与可触发特性；"
            "拿不准某条加成是否生效时再用修饰符拆解查来源。把能力转成具体动作：哪座城该造特色区域、"
            "哪个单位值得留、哪条政策配合；不要按网上攻略的别国版本硬套。"
        ),
        stop="当已确认本局关键特性和对应执行点就停；未在面板确认的数值和条件不要写进计划。",
        tools=["get_civ_heritage", "get_modifier_breakdown", "lookup_game_type"],
    ),
    _card(
        card_id="heritage-china-builders",
        title="中国：天命秦始皇的建造次数优先给奇观与关键改良",
        topic="heritage",
        signals=["当前为中国且领袖为秦始皇", "有工人次数可用于奇观或改良", "远古或古典奇观可抢且地块已选好"],
        advice=(
            "先确认当前是秦始皇的建造者强化：把工人次数优先用于能省下大量产能的远古与古典奇观收尾，"
            "其次才是普通工人可以补上的改良；用奇观顾问先定落位，再让工人按动作目录完成剩余建造，"
            "别把次数浪费在廉价改良或没准备好的奇观上。"
        ),
        stop="当关键奇观已完成或剩余回合用正常产能更划算时停手；若奇观无可用地块或会被抢，别浪费工人次数。",
        tools=["get_civ_heritage", "get_wonder_advisor", "get_builder_tasks", "get_units", "get_unit_special_actions", "preview_play_action", "execute_play_action"],
    ),
    _card(
        card_id="heritage-aztec-builders",
        title="阿兹特克：建造者次数能直接推区域",
        topic="heritage",
        signals=["当前为阿兹特克", "有闲置建造者次数且区域在建", "想抢区域完工节奏"],
        advice=(
            "用特性确认建造者可贡献区域建设：先选好区域落位并用顾问比相邻，再把建造者放到区域所在格用其特殊能力完成剩余建造，"
            "省下的城市产能转去造单位或奇观。比较工人成本与省下的回合，别为赶一个低级区域让多个城市缺改良。"
        ),
        stop="当关键区域已完工或建造者次数要用在更重要的区域上时停止；不要为已快自然完工的区域浪费次数。",
        tools=["get_civ_heritage", "get_district_advisor", "get_unit_special_actions", "preview_play_action", "execute_play_action", "get_units", "get_builder_tasks"],
    ),
    _card(
        card_id="heritage-rome-leaders",
        title="罗马：先分领袖再决定新城排产",
        topic="heritage",
        signals=["当前为罗马", "新建城市的生产列表与预期不同", "想利用道路或商路优势连新城"],
        advice=(
            "先读传承面板确认本局罗马领袖：若为图拉真，新城的城中心建筑往往已自带，不要重复排产，"
            "直接补粮锤、工人与防御；若是凯撒，则按其军事与征服特性分配产能与前线。"
            "无论哪位，都利用罗马的道路与商路便利快速连接新城与前线。"
        ),
        stop="当新城已连入路网并补齐关键缺口就转入正常循环；别把罗马的便利当成可以跳过防御和宜居。",
        tools=["get_civ_heritage", "inspect_city", "get_city_production", "set_city_production", "get_trade_routes"],
    ),
    _card(
        card_id="heritage-japan-clusters",
        title="日本：区域相邻靠抱团，别分散摆",
        topic="heritage",
        signals=["当前为日本", "城市要规划多个区域", "区域候选格分散但可抱团"],
        advice=(
            "把区域尽量彼此相邻放置，让每个区域从相邻的其他区域获得加成；先放不依赖地形的区域打底，"
            "再把专业区域与政府广场围在周边。用区域顾问逐格验证集群布局；新城市也照此规划，别每格都孤立。"
        ),
        stop="当集群主要区域已落位且剩余地块加不上时停；若地形本身不支持集群，优先保粮食和住房别硬摆。",
        tools=["get_civ_heritage", "get_district_advisor", "get_map_area", "get_city_production"],
    ),
    _card(
        card_id="heritage-germany-districts",
        title="德国：多一个区域位要用来补功能短板",
        topic="heritage",
        signals=["当前为德国", "城市想铺的区域数量受人口限制", "工业或商业等区域规划未定"],
        advice=(
            "用传承确认德国的额外区域能力，然后把多出的区域位给能补帝国短板或强相邻的区域（如工业、商业或科技），"
            "别重复造已经过剩的类型。结合区域顾问找高相邻格，让额外槽位真正变成产出。"
        ),
        stop="当各城区域位已按分工排好且无人口或产能支撑更多区域时停；不要因槽位多就每城乱铺。",
        tools=["get_civ_heritage", "get_district_advisor", "inspect_city", "get_city_production"],
    ),
    _card(
        card_id="heritage-maya-ring",
        title="玛雅：城市围绕首都布局更吃满加成",
        topic="heritage",
        signals=["当前为玛雅", "计划在远离首都处建城", "核心城市产量需要提升"],
        advice=(
            "按玛雅特性尽量把核心城市放在首都附近的有效范围里，获得更高产出；"
            "在扩张前用定居顾问比较候选格相对首都的位置与产出，别只为了远处一点资源把城市放到低收益区。"
            "外围可留少量资源前哨，但别指望它们像核心城一样高产出。"
        ),
        stop="当附近好城位用完或远处关键资源必须拿时再向外扩；若某个远城长期产出低且守不住，考虑不再投入。",
        tools=["get_civ_heritage", "get_settle_advisor", "get_global_settle_advisor", "get_map_area", "inspect_city"],
    ),
    _card(
        card_id="heritage-babylon-eureka",
        title="巴比伦：用尤里卡直接解锁，研究围着触发条件排",
        topic="heritage",
        signals=["当前为巴比伦", "想靠常规科研等待科技解锁", "某项科技可用尤里卡条件直接获得"],
        advice=(
            "按巴比伦特性，关键科技优先看如何触发尤里卡并直接解锁，而不是干等科研值。"
            "用科技面板与解锁计划找可触发的条件（建造某改良或区域、击败某单位、改良某资源等），"
            "用现有单位与工人去完成；科研产出低时更要把每个尤里卡当捷径。"
        ),
        stop="当关键科技已解锁或某尤里卡条件短期做不到时停止折腾，改走其他科技或直接用产能补；不要为触发低价值尤里卡耗尽资源。",
        tools=["get_civ_heritage", "get_tech_civics", "get_research_choices", "get_builder_tasks", "get_unit_targets"],
    ),
    _card(
        card_id="heritage-korea-governor",
        title="韩国：总督与特色学院是科研主轴",
        topic="heritage",
        signals=["当前为韩国", "想扩大科技产出", "总督未派驻或特色学院未规划"],
        advice=(
            "确认韩国特性后，把总督及时派到核心城并配上特色学院，落位时比较相邻与能否避开其他区域对它的限制；"
            "政策与研究围绕科研主轴铺开。总督与学院都到位后，再把金币与产能投入到科技建筑与伟人。"
        ),
        stop="当核心城总督和特色学院已就位、科研进入稳定增长时停止过度堆叠；别为了学院落位牺牲关键粮仓与防御。",
        tools=["get_civ_heritage", "get_governors", "assign_governor", "get_district_advisor", "get_city_production"],
    ),
    _card(
        card_id="heritage-russia-tundra-trade",
        title="俄罗斯：冻土信仰与对外商路一起看",
        topic="heritage",
        signals=["当前为俄罗斯", "国土偏冷或冻土多而产出看似低", "商路走向不确定"],
        advice=(
            "按俄罗斯特性重估冻土与信仰产出价值：在冻土上安排可吃加成的改良与圣地或区域；"
            "对外商路优先连向科技文化更先进的文明，用商路反哺本国短板。"
            "别因为冻土单格产出低就放弃整片区域。"
        ),
        stop="当冻土核心地块已开发、商路已按收益排好即停；若战争阻断商路或冻土城无法自给粮食，先补粮食与安全别硬堆。",
        tools=["get_civ_heritage", "get_trade_destinations", "get_trade_routes", "get_builder_tasks", "inspect_city"],
    ),
]

CARDS_BY_ID: Final[dict[str, dict[str, Any]]] = {card["id"]: card for card in CARDS}

__all__ = ["CARDS", "CARDS_BY_ID", "TOPICS"]
