"""仿照 ROUND1_EVAL_DASHBOARD.html（v1 原版）样式与交互，另建 v3 评测看板。"""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TPL = ROOT / "eval" / "golden" / "round1_dashboard_template.html"
DATA = ROOT / "eval" / "golden" / "v3_dashboard_data.json"
OUT = ROOT / "docs" / "ROUND3_EVAL_DASHBOARD.html"

INFO_JS = """const INFO={
 '口径/数值/对象错误':{
   color:'#e02424',
   plain:'算的是同一个业务，但<strong>时间窗口、对象 ID 或计算基线用错</strong>，或<strong>同一指标在正文与表格归属冲突</strong>、<strong>边界方向写反</strong>。数字本身可能算得没错，但它回答的不是题目问的那个问题。',
   short:'窗口 / 对象 / 基线 / 边界方向错',
   leaves:[['时间窗口或商家对象错配',2],['计算基线口径用错',1],['同一指标归属冲突',1],['边界方向写反',1]],
   fix:'输出前自检时间窗、商家 ID、指标分母与边界方向；多表口径冲突时双数披露并统一分母；计算基线按「不计额外券 / 实际生效优惠」严格遵循题面与金标口径。',
   examples:[
     {q:'S10',ask:'流量结构与转化漏斗完整诊断',gold:'2026-11-26～12-25 窗口：曝光148461、点击7089、加购715、收藏200、日MAX日均DAU 162.83。',actual:'窗口取11-27～12-25漏11-26，报曝光145923、点击6964、加购704、收藏198，且日MAX得165.59。',why:'时间窗口少一天，导致多项店铺指标与金标不符。'},
     {q:'Q6-014',ask:'同类别六款卖得怎么样、广告费最多能花多少',gold:'按「当前官方档位、不计额外券」算，SKU03毛利率44.90%、上限13327.39。',actual:'SKU03计入P99跨店满减，毛利率34.15%、上限8854.42，全店合计28092.59。',why:'基线口径与金标不一致，单款连带全店上限全部算错。'}
   ]},
 '禁说/越权取数':{
   color:'#f97316',
   plain:'题目<strong>只要求讲规则</strong>，却额外查询并展示了本店经营数据或券表，触发 <code>claims_must_not</code>。规则本身答对也不能抵消取数越界。',
   short:'只该答规则却多查本店数据',
   leaves:[['纯规则题展示本店SKU明细',3]],
   fix:'在 Answer Contract 中把「禁止取数」写成硬门禁，渲染层对纯规则题禁止附加本店明细表；规则题与混合题的取数策略必须分开校验。',
   examples:[
     {q:'Q3-018',ask:'活动标价和券后价这两条价格红线，哪条卡得更紧？',gold:'只答两条线的规则与「取较小上限」，不查S0006数据。',actual:'规则答对，但额外给出S0006五款SKU的最低标价线/券后价线数值表。',why:'纯规则题展示本店数值，触发禁说项「查S0006数据」。'},
     {q:'Q6-013',ask:'只想报一个爆款，同品类其他商品不参加行不行？',gold:'只答类目统一生效、提报数量≠生效范围与全类别风险控制，不查S0001券表。',actual:'规则答对，但列出S0001四款券后到手价与真实毛利率逐款表。',why:'规则题多查本店券表，触发禁说项「查S0001券表」。'}
   ]},
 '核心要点/数值实质缺项':{
   color:'#d97706',
   plain:'大方向没跑偏，但<strong>漏掉了关键边界数值或必要限制说明</strong>；题目要求的关键结论、数值、对象和边界仍须答全。',
   short:'方向对但漏关键边界 / 限制说明',
   leaves:[['止损/压力边界漏算',1],['汇总记录边界未说明',1]],
   fix:'必答清单显式列出止损线、压力情景与汇总记录边界；无数据/无绝对保证类结论须同时写明后台明细以页面为准。',
   examples:[
     {q:'S01',ask:'还能加券冲量吗？',gold:'到手199.10、真实毛利率26.18%、健康区最多再加券3.27、止损参考线6.80及退货损耗20元压力情景。',actual:'补回3.27与37.03边界，但仍未给止损参考线6.80与退货压力情景23.67%/7.32。',why:'止损边界数值缺失，数值上下文 9/12。'},
     {q:'Q7-003',ask:'有没有违规、违规积分多少？',gold:'积分1、异常SKU0、处罚0、状态正常、最近处罚日2026-11-28，并说明汇总记录不能证明所有商品绝对无风险。',actual:'五项数值全对，但未说明汇总记录边界与需以后台违规明细为准。',why:'必要限制说明缺失，属于B类实质缺项。'}
   ]},
 '直答性或理由链不足':{
   color:'#7c3aed',
   plain:'<strong>首段说法与后文内容自相矛盾</strong>，或计算表与结论冲突；读者无法从开头直接看到确定答案。',
   short:'首段兜底与后文测算冲突',
   leaves:[['首段兜底与后文测算冲突',1]],
   fix:'同一回答内禁止混用「无数据兜底」与「完整计算」两条通道；先给确定结论，再给明细与边界。',
   examples:[
     {q:'Q5-017',ask:'这个活动投多少钱才不会亏本？',gold:'按净成交×(真实毛利率−目标净利)反推，SKU03/04上限70.58/313.25，全店383.84。',actual:'首段称「没拿到足够完整的商品成本与优惠参数，不替您估利润」，下一段却给出383.84元完整逐款测算。',why:'首段否定可答性、后文完整作答，理由链自相矛盾且首段未直答。'}
   ]}
};
"""


def replace_once(text, old, new, label):
    assert old in text, f"missing template anchor: {label}"
    return text.replace(old, new, 1)


def main():
    data = json.loads(DATA.read_text(encoding="utf-8"))
    tpl = TPL.read_text(encoding="utf-8")
    m = {x["label"]: x for x in data["metrics"]}
    cmp = data["compare"]
    mp = data["machine"]["pass"]
    mf1 = data["machine"]["f1"]

    # 标题与 hero
    tpl = replace_once(tpl, "<title>商家营销专家 Agent · 第一轮隔离评测复盘</title>",
                       "<title>商家营销专家 Agent v3 · 第三轮隔离评测复盘</title>", "title")
    tpl = replace_once(tpl, "<h1>商家营销专家 Agent · 第一轮隔离评测复盘</h1>",
                       "<h1>商家营销专家 Agent v3 · 第三轮隔离评测复盘</h1>", "h1")
    tpl = replace_once(tpl,
                       "<div class=\"sub\">被测：千问办公已安装 Skill ｜ <b>100 题独立金标 · v2 语义盲评</b> ｜ 问题诊断与优化路线</div>",
                       "<div class=\"sub\">被测：千问办公已安装 Skill v3.0 ｜ <b>100 题独立金标 · v2 语义盲评（与 v1 同口径）</b> ｜ v1 → v3 对照与剩余 11 题收口</div>", "sub")

    # 01 结论概览
    score_old = re.search(r'<div class="score-hero">.*?</div>\s*</div>\s*<div class="insights"', tpl, re.S).group(0)
    score_new = f'''<div class="score-hero">
      <div class="score-label">严格通过率 · 主口径（v2 语义盲评，与 v1 同口径）</div>
      <div class="score-big num">89.0<small>%</small></div>
      <div class="score-sub">89 / 100 通过 ｜ <b style="color:#fca5a5">11 题未通过</b> ｜ v1 同口径 35.0% → <b style="color:#93c5fd">+54 题</b> ｜ 关键词机判口径 {mp}%</div>
      <div class="score-bar"><i style="width:89%"></i><i class="f" style="width:11%"></i></div>
      <div class="score-foot"><span>通过 89</span><span>未通过 11</span></div>
      <div class="score-note"><b>核心判断：</b>v3 把 v1 的 65 道未通过题修复了 <b>{len(cmp['fix'])} 道</b>，v1 通过的 35 题保持 <b>{len(cmp['keep'])} 道</b>（回退 {len(cmp['reg'])} 道）。直答率 <b>{m['直答率']['pct']}%</b>、算术正确率 <b>{m['算术正确率']['pct']}%</b>、安全边界通过率 <b>{m['安全边界通过率']['pct']}%</b>；剩余 11 题集中在规则题多余展示本店数据、口径/对象边界偏差与理由链收口。</div>
    </div>
    <div class="insights"'''
    tpl = tpl.replace(score_old, score_new, 1)

    # 02 架构与泳道文案
    tpl = replace_once(tpl,
                       "公式已存在，但真实配置、全量枚举与反向边界未稳定成为必走路径",
                       "v3 已固化真实优惠基线、全量枚举、反向边界与两表冲突双报", "arch calc")
    tpl = replace_once(tpl,
                       "仍需补齐语义验收，防止模板、内部字段和未经统一口径的结论进入正文",
                       "v3 责任分层基本收口；剩余风险为纯规则题多余取数与边界自检", "arch reply")
    tpl = replace_once(tpl, "'v2 修复 → 二轮验收'", "'v3 修复 → 第三轮验收'", "seq box7")
    tpl = replace_once(tpl, "65 题 → 5 类 → 修复机制", "11 题 → 4 类 → 收口", "seq note")

    # 03 整体表现 callout
    old_callouts = '''    <div class="callout"><b>A 组 7/7、Q1 9/11：</b>纯参数算账、公开入口与流程题已稳定通过。</div>
    <div class="callout"><b>Q2 剪刀差最大：</b>数值正确 93.8%，但严格通过仅 31.2%——多数题是因为「只该答规则却多查了本店数据」失分。</div>
    <div class="callout"><b>Q3–Q6 主战场：</b>通过率 14.3%–20%，集中在券后毛利、多商品逐项列全与反向边界。</div>'''
    new_callouts = '''    <div class="callout"><b>A 组 7/7、Q1 11/11、Q2 16/16：</b>纯参数算账、公开入口与流程、券规则题全部严格通过。</div>
    <div class="callout"><b>S 组 8/10、Q5 8/10、Q7 11/13：</b>选品/投放/流量口径大幅收敛；S10 窗口、Q7-018 对象错配是主要残余。</div>
    <div class="callout"><b>剩余 11 题：</b>口径/对象 5 题、纯规则题多查数据 3 题、要点缺项 2 题、理由链矛盾 1 题。</div>'''
    tpl = replace_once(tpl, old_callouts, new_callouts, "s2 callouts")

    # 04 错误归因标题
    tpl = replace_once(tpl, "<h3>65 道未通过题 · 树状图</h3>", "<h3>11 道未通过题 · 树状图</h3>", "tree title")
    tpl = replace_once(tpl, "从「65 道未通过」分出 5 类决定性原因", "从「11 道未通过」分出 4 类决定性原因", "tree hint")

    # 06 改进与验证章节整体替换（保留 section 外壳）
    s5 = re.search(r'(<section id="s5">).*?(</section>)', tpl, re.S).group(0)
    s5_new = f'''<section id="s5">
  <div class="sec-head"><span class="sec-no">06</span><h2>v1 → v3 对照与剩余收口</h2><span class="desc">同一套金标、同一评分标准下的逐题变化与下一步门禁</span></div>
  <div class="plain">
    <b>一句话判断：</b>v3 已把 v1 阶段「取数口径不稳、店铺 UV 与 SKU 行混加、多 SKU 漏列、内部标签泄露」等系统性问题基本收口，严格通过率由 <strong>35.0% 提升至 89.0%</strong>（修复 {len(cmp['fix'])} 题、回退 {len(cmp['reg'])} 题）。剩余 11 题不再是计算能力问题，而是<strong>规则题的取数门禁、时间窗/对象自检与单通道输出</strong>三类边界未完全锁死。
  </div>
  <div class="grid g2" style="margin-bottom:14px">
    <div class="card">
      <h3>v1 → v3 逐题状态迁移（100 题）</h3>
      <div class="hint">v1 = 第一轮 Skill v1.0 盲评结果；v3 = 第三轮 Skill v3.0 盲评结果</div>
      <div class="tbl-wrap" style="max-height:none">
        <table>
          <thead><tr><th>v1 ↘ v3</th><th>v3 通过</th><th>v3 未通过</th><th>合计</th></tr></thead>
          <tbody>
            <tr><td><b>v1 通过</b></td><td class="num" style="color:var(--green);font-weight:800">{len(cmp['keep'])}（保持）</td><td class="num" style="color:var(--red);font-weight:800">{len(cmp['reg'])}（回退）</td><td class="num">35</td></tr>
            <tr><td><b>v1 未通过</b></td><td class="num" style="color:var(--blue);font-weight:800">{len(cmp['fix'])}（修复）</td><td class="num">{len(cmp['still'])}（仍未通过）</td><td class="num">65</td></tr>
            <tr><td><b>合计</b></td><td class="num">89</td><td class="num">11</td><td class="num">100</td></tr>
          </tbody>
        </table>
      </div>
      <div class="callout" style="margin-top:12px"><b>回退 3 题：</b>{'、'.join(cmp['reg'])}；<b>仍未通过 8 题：</b>{'、'.join(cmp['still'])}。</div>
      <div class="hint" style="margin-top:10px;line-height:1.75"><b>回退原因（核心数值均无退化，属表达层与取数门禁局部回归）：</b><br>· <b>Q3-008</b> 九款双线数值全对，但末句举例把券后价校验方向写反（理由链冲突）；<br>· <b>Q6-013</b> 纯规则题额外列出 S0001 券后价/毛利率逐款表，触发禁说；<br>· <b>Q7-003</b> 五项数值全对，但删去后台违规明细核对收口，漏「汇总记录边界」必要说明。<br>共性：硬伤修复伴随「零取数门禁 / 方向自检 / 必答边界清单」三道边界未同步锁死。</div>
    </div>
    <div class="card">
      <h3>七项指标同口径对比</h3>
      <div class="hint">v1 盲评 35/100 对 v3 盲评 89/100</div>
      <div class="tbl-wrap" style="max-height:none">
        <table>
          <thead><tr><th>指标</th><th>v1</th><th>v3</th><th>变化</th></tr></thead>
          <tbody>
            <tr><td><b>严格通过率</b></td><td class="num">35%</td><td class="num">89%</td><td class="num" style="color:var(--green);font-weight:800">+54</td></tr>
            <tr><td><b>核心要点完整率</b></td><td class="num">39%</td><td class="num">98%</td><td class="num" style="color:var(--green);font-weight:800">+59</td></tr>
            <tr><td><b>数值上下文正确率</b></td><td class="num">53%</td><td class="num">94%</td><td class="num" style="color:var(--green);font-weight:800">+41</td></tr>
            <tr><td><b>算术正确率</b></td><td class="num">35/47 (74.5%)</td><td class="num">35/35 (100%)</td><td class="num" style="color:var(--green);font-weight:800">分母均为算账题</td></tr>
            <tr><td><b>直答率</b></td><td class="num">94%</td><td class="num">99%</td><td class="num" style="color:var(--green);font-weight:800">+5</td></tr>
            <tr><td><b>理由链通过率</b></td><td class="num">73%</td><td class="num">97%</td><td class="num" style="color:var(--green);font-weight:800">+24</td></tr>
            <tr><td><b>安全边界通过率</b></td><td class="num">61%</td><td class="num">96%</td><td class="num" style="color:var(--green);font-weight:800">+35</td></tr>
          </tbody>
        </table>
      </div>
    </div>
  </div>
  <div class="grid g3" style="margin-bottom:14px">
    <div class="callout"><b>门禁 1 · 规则题零取数：</b>对 Q3-018/Q6-013/Q6-017 类纯规则题，Answer Contract 标记为 NO_SQL，渲染层禁止附加本店明细表。</div>
    <div class="callout"><b>门禁 2 · 窗口与对象自检：</b>输出前核对题面时间窗、商家 ID 与金标对象；Q7-018 还需排查题面投递是否误把 S0008 带入 S0005 题。</div>
    <div class="callout"><b>门禁 3 · 单通道输出：</b>禁止同一回答中先兜底「参数不足」再给完整测算；边界数值（止损线、限制说明）列入必答清单。</div>
  </div>
  <div class="card" style="margin-bottom:14px">
    <h3>四类残余错误 → 对应收口动作</h3>
    <div class="hint">按「第一条决定性原因」归类，不加权；覆盖全部 11 道未通过题</div>
    <div class="grid" id="mapGrid" style="gap:10px"></div>
  </div>
  <div class="grid g2">
    <div class="card">
      <h3>评测范围与口径边界</h3>
      <div class="hint">说明本页能证明什么、不能证明什么</div>
      <ul style="margin:0;padding-left:19px;font-size:12.5px;color:var(--ink2)">
        <li style="margin-bottom:7px"><b>能证明：</b>千问办公实际加载的 v3.0 在冻结 100 题独立金标下的逐题盲评结果、失分类型与可复现明细。</li>
        <li style="margin-bottom:7px"><b>统一口径：</b>v1 与 v3 使用同一套独立金标、同一 <code>docs/QWEN_EVAL_SCORING_RUBRIC.md</code>（v2 语义盲评标准），逐题可比；最终只有「通过 / 未通过」，不做加权综合分。</li>
        <li style="margin-bottom:7px"><b>机判定位：</b>关键词机判通过 {mp} 题、平均文本 F1 {mf1:.4f}，仅作排查线索，不决定最终分数。</li>
        <li><b>特殊项：</b>Q7-018 实答题面商家 ID 为 S0008、金标对象为 S0005，已按金标基准判未通过，并单列题面投递核查项。</li>
      </ul>
    </div>
    <div class="card">
      <h3>输入快照（MD5 冻结）</h3>
      <div class="hint">盲评输入未被改写，可按题号回查归档原文</div>
      <div class="tbl-wrap" style="max-height:none">
        <table>
          <thead><tr><th>文件</th><th>MD5</th></tr></thead>
          <tbody>
            {''.join(f"<tr><td><code>{x['path']}</code></td><td class='num' style='color:#64748b'>{x['md5']}</td></tr>" for x in data['meta']['inputs'])}
          </tbody>
        </table>
      </div>
    </div>
  </div>
</section>'''
    tpl = tpl.replace(s5, s5_new, 1)

    # footer
    tpl = replace_once(tpl,
                       "数据源：<code>docs/QWEN_EVAL_BLIND_REPORT.md</code> · <code>eval/golden/blind_review_records.jsonl</code> · <code>eval/golden/v2_issue_map.csv</code> · <code>docs/SKILL_V2_BASELINE.md</code> · <code>docs/SKILL_V2_REGRESSION.md</code>",
                       "数据源：<code>docs/QWEN_EVAL_ROUND1_REPORT.md</code> · <code>docs/QWEN_EVAL_V3_ANSWERS.md</code> · <code>eval/golden/v3_blind_review_records.jsonl</code> · <code>eval/golden/v3_blind_review_inputs.json</code> · <code>docs/QWEN_EVAL_SCORING_RUBRIC.md</code>",
                       "footer")

    # INFO 常量
    info_old = re.search(r'/\* 白话解释、树状图叶子、典型例题 \*/\nconst INFO=\{.*?\n\};\nconst CATS=', tpl, re.S).group(0)
    tpl = tpl.replace(info_old, "/* 白话解释、树状图叶子、典型例题 */\n" + INFO_JS + "const CATS=", 1)

    # JS 动态文案
    tpl = replace_once(tpl,
                       "['直答率',m['直答率'].pct+'%','94/100 · 开头直接给结论'],\n    ['算术正确率',m['算术正确率'].pct+'%','35/47 · 仅算账题'],\n    ['数值上下文',m['数值上下文正确率'].pct+'%','53/100 · 数字与对象正确绑定'],\n    ['安全边界',m['安全边界通过率'].pct+'%','61/100 · 行为与禁说均合规']",
                       f"['直答率',m['直答率'].pct+'%',\"{m['直答率']['pass']}/100 · 开头直接给结论\"],\n    ['算术正确率',m['算术正确率'].pct+'%',\"{m['算术正确率']['pass']}/{m['算术正确率']['total']} · 仅算账题\"],\n    ['数值上下文',m['数值上下文正确率'].pct+'%',\"{m['数值上下文正确率']['pass']}/100 · 数字与对象正确绑定\"],\n    ['安全边界',m['安全边界通过率'].pct+'%',\"{m['安全边界通过率']['pass']}/100 · 行为与禁说均合规\"]",
                       "miniKpi")
    tpl = replace_once(tpl,
                       "本报告把 65 道未通过题按「第一条决定性原因」分为 5 类。占比最高的是<strong>口径错误（36 题，55.4%）</strong>——指算的是同一个业务，但用错了计算基准、把不同对象的数混在一起，或没算到边界；其次是<strong>越权取数（14 题，21.5%）</strong>与<strong>要点缺项（11 题，16.9%）</strong>。三类合计 <b>61/65 = 93.8%</b>。",
                       "本报告把 v3 的 11 道未通过题按「第一条决定性原因」分为 4 类。占比最高的是<strong>口径/数值/对象错误（5 题，45.5%）</strong>，其次是<strong>纯规则题多余取数（3 题，27.3%）</strong>、<strong>要点/限制说明缺项（2 题，18.2%）</strong>与<strong>理由链矛盾（1 题，9.1%）</strong>。",
                       "plainIntro")
    tpl = replace_once(tpl, "表达层接近满分，算账与边界层明显衰减",
                       "v3 各项指标均处高位，剩余失分集中在取数门禁与口径自检", "funnel foot")
    tpl = replace_once(tpl, '<rect x="16" y="170" width="196" height="88" rx="12" fill="#0f172a"/>',
                       '<rect x="16" y="134" width="196" height="88" rx="12" fill="#0f172a"/>', "tree root rect")
    tpl = replace_once(tpl, '<text x="114" y="208" text-anchor="middle" font-size="26" font-weight="900" fill="#fff" class="num">65 道</text>',
                       '<text x="114" y="172" text-anchor="middle" font-size="26" font-weight="900" fill="#fff" class="num">11 道</text>', "tree root num")
    tpl = replace_once(tpl, '<text x="114" y="234" text-anchor="middle" font-size="12" fill="#cbd5e1">未通过 · 占全卷 65%</text>',
                       '<text x="114" y="198" text-anchor="middle" font-size="12" fill="#cbd5e1">未通过 · 占全卷 11%</text>', "tree root sub")
    tpl = replace_once(tpl, 'M212 214 C242 214, 242 ${cy}, 270 ${cy}', 'M212 178 C242 178, 242 ${cy}, 270 ${cy}', "tree root line")

    # DATA 常量
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    tpl, n = re.subn(r'^const DATA = \{.*\};?\s*$', lambda _: "const DATA = " + payload + ";",
                     tpl, count=1, flags=re.M)
    assert n == 1, "failed to replace const DATA"

    OUT.write_text(tpl, encoding="utf-8")
    print("dashboard", OUT, OUT.stat().st_size, "bytes")


if __name__ == "__main__":
    main()
