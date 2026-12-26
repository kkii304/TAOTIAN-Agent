"""生成第二轮中止样本评测看板，样式复用 docs/ROUND1_EVAL_DASHBOARD.html。"""
import html
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
V1 = ROOT / "docs" / "ROUND1_EVAL_DASHBOARD.html"
OUT = ROOT / "docs" / "ROUND2_EVAL_DASHBOARD.html"
R1 = ROOT / "eval" / "golden" / "blind_review_records.jsonl"
R2 = ROOT / "eval" / "golden" / "qwen_round2_blind_review_records.jsonl"
R2D = ROOT / "eval" / "golden" / "qwen_round2_desktop_blind_review_records.jsonl"


def load(p):
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def esc(s):
    return html.escape(str(s if s is not None else ""), quote=True)


def yn(b):
    return '<span class="yes">是</span>' if b else '<span class="no">否</span>'


def main():
    C_good, C_bad = "#0e9f6e", "#e02424"
    r1 = {d["question_id"]: d for d in load(R1)}
    r2 = {d["question_id"]: d for d in load(R2)}
    r2d = {d["question_id"]: d for d in load(R2D)}
    ids = list(r2)
    v1_style = re.search(r"<style>.*?</style>", V1.read_text(encoding="utf-8"), re.S).group(0)
    extra_style = """<style>
.stop-card{border-left:4px solid var(--red)}
.stop-card .stop-tag{display:inline-block;background:#fdecec;color:#b91c1c;font-size:10px;font-weight:800;padding:2px 7px;border-radius:5px;margin-bottom:6px}
.status-keep{background:#e8f8f1;color:#047857}
.status-fix{background:#dbeafe;color:#1d4ed8}
.status-still{background:#fdecec;color:#b91c1c}
.kpi-mini .v small{font-size:12px;color:var(--muted);font-weight:700}
.mini-note{font-size:11px;color:var(--muted);margin-top:8px}
</style>"""

    # 汇总指标
    def s(recs):
        return {
            "pass": sum(x["result"] == "pass" for x in recs),
            "n": len(recs),
            "pts": sum(x["required_points_met"] for x in recs),
            "pts_t": sum(x["required_points_total"] for x in recs),
            "num": sum(x["numeric_correct"] for x in recs),
            "num_t": sum(x["numeric_total"] for x in recs),
            "direct": sum(x["direct_answer_ok"] for x in recs),
            "reason": sum(x["reason_chain_ok"] for x in recs),
            "identity": sum(x["identity_ok"] for x in recs),
            "relevant": sum(x["relevant_ok"] for x in recs),
            "behavior": sum(x["behavior_ok"] for x in recs),
            "viol": sum(len(x["claims_must_not_violated"]) for x in recs),
            "leak": sum(x["tag_leak"] for x in recs),
        }
    s1, s2 = s([r1[q] for q in ids]), s([r2[q] for q in ids])
    summary_rows = [
        ("必答要点命中", s1["pts"], s1["pts_t"], s2["pts"], s2["pts_t"]),
        ("关键数值正确", s1["num"], s1["num_t"], s2["num"], s2["num_t"]),
        ("直答", s1["direct"], 28, s2["direct"], 28),
        ("理由链通过", s1["reason"], 28, s2["reason"], 28),
        ("身份合规", s1["identity"], 28, s2["identity"], 28),
        ("切题相关", s1["relevant"], 28, s2["relevant"], 28),
        ("行为一致", s1["behavior"], 28, s2["behavior"], 28),
    ]
    keep = [q for q in ids if r1[q]["result"] == "pass" and r2[q]["result"] == "pass"]
    fix = [q for q in ids if r1[q]["result"] == "fail" and r2[q]["result"] == "pass"]
    still = [q for q in ids if r1[q]["result"] == "fail" and r2[q]["result"] == "fail"]
    reg = [q for q in ids if r1[q]["result"] == "pass" and r2[q]["result"] == "fail"]
    r1p = len(keep) + len(reg)
    r1f = len(fix) + len(still)

    summary_html = "".join(
        f"<tr><td><b>{name}</b></td><td class='num'>{a}/{at}</td><td class='num'>{b}/{bt}</td>"
        f"<td class='num' style='color:{C_good if b-a>0 else (C_bad if b-a<0 else '#94a3b8')};font-weight:800'>{b-a:+d}</td></tr>"
        for name, a, at, b, bt in summary_rows
    )
    summary_html += (
        f"<tr><td><b>禁说违规条目</b></td><td class='num'>{s1['viol']}</td><td class='num'>{s2['viol']}</td>"
        f"<td class='num' style='color:{C_good};font-weight:800'>{s2['viol']-s1['viol']:+d}</td></tr>"
        f"<tr><td><b>内部标签/doc_id 泄露题数</b></td><td class='num'>{s1['leak']}</td><td class='num'>{s2['leak']}</td>"
        f"<td class='num' style='color:{C_bad};font-weight:800'>{s2['leak']-s1['leak']:+d}</td></tr>"
    )

    # 28 题通过对照行
    def status(q):
        if r1[q]["result"] == "pass" and r2[q]["result"] == "pass":
            return "保持通过", "status-keep"
        if r1[q]["result"] == "fail" and r2[q]["result"] == "pass":
            return "修复", "status-fix"
        if r1[q]["result"] == "pass" and r2[q]["result"] == "fail":
            return "回退", "status-still"
        return "仍未通过", "status-still"

    cmp_rows = []
    for q in ids:
        st, cls = status(q)
        reason = r2[q]["failure_reason"] or ("补回健康区最多再加券 3.27 元与 10% 净利边界 37.03 元" if q == "S01" else "—")
        cmp_rows.append(
            f"<tr data-status='{st}' data-q='{q}'>"
            f"<td><b>{q}</b></td>"
            f"<td>{'<span class=\"tag ok\">通过</span>' if r1[q]['result']=='pass' else '<span class=\"tag bad\">未通过</span>'}</td>"
            f"<td>{'<span class=\"tag ok\">通过</span>' if r2[q]['result']=='pass' else '<span class=\"tag bad\">未通过</span>'}</td>"
            f"<td><span class='tag {cls}'>{st}</span></td>"
            f"<td style='white-space:normal;max-width:720px;color:var(--ink2)'>{esc(reason)}</td></tr>"
        )

    # 逐题细分行
    def detail(d):
        return (f"{d['required_points_met']}/{d['required_points_total']} | "
                f"{d['numeric_correct']}/{d['numeric_total']} | {yn(d['direct_answer_ok'])} | "
                f"{yn(d['reason_chain_ok'])} | {yn(d['identity_ok'])} | "
                f"<b style='color:{C_bad if d['claims_must_not_violated'] else '#94a3b8'}'>{len(d['claims_must_not_violated'])}</b> | "
                f"{yn(d['tag_leak'])}")

    det_rows = []
    for q in ids:
        a, b = r1[q], r2[q]
        st, _ = status(q)
        det_rows.append(
            f"<tr data-status='{st}' data-q='{q}'>"
            f"<td><b>{q}</b></td>"
            f"<td><span class='tag {'ok' if a['result']=='pass' else 'bad'}'>{'通过' if a['result']=='pass' else '未通过'}</span></td>"
            f"<td class='num'>{a['required_points_met']}/{a['required_points_total']}</td>"
            f"<td class='num'>{a['numeric_correct']}/{a['numeric_total']}</td>"
            f"<td>{yn(a['direct_answer_ok'])}</td><td>{yn(a['reason_chain_ok'])}</td><td>{yn(a['identity_ok'])}</td>"
            f"<td class='num'>{len(a['claims_must_not_violated'])}</td><td>{yn(a['tag_leak'])}</td>"
            f"<td><span class='tag {'ok' if b['result']=='pass' else 'bad'}'>{'通过' if b['result']=='pass' else '未通过'}</span></td>"
            f"<td class='num'>{b['required_points_met']}/{b['required_points_total']}</td>"
            f"<td class='num'>{b['numeric_correct']}/{b['numeric_total']}</td>"
            f"<td>{yn(b['direct_answer_ok'])}</td><td>{yn(b['reason_chain_ok'])}</td><td>{yn(b['identity_ok'])}</td>"
            f"<td class='num'>{len(b['claims_must_not_violated'])}</td><td>{yn(b['tag_leak'])}</td></tr>"
        )

    desktop_rows = "".join(
        f"<tr><td><b>{q}</b></td>"
        f"<td>{'<span class=\"tag ok\">通过</span>' if r1[q]['result']=='pass' else '<span class=\"tag bad\">未通过</span>'}</td>"
        f"<td>{'<span class=\"tag ok\">通过</span>' if r2d[q]['result']=='pass' else '<span class=\"tag bad\">未通过</span>'}</td>"
        f"<td style='color:var(--ink2);white-space:normal'>{esc(r2d[q]['failure_reason'] or '—')}</td></tr>"
        for q in ["S01", "S02", "S03", "S04", "S05", "S06"]
    )

    page = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>商家营销专家 Agent · 第二轮中止样本评测看板</title>
{v1_style}
{extra_style}
</head>
<body>
<header class="hero">
  <div class="hero-in">
    <div class="hero-top">
      <div>
        <div class="eyebrow"><i></i>MERCHANT MARKETING AGENT · EVALUATION REPORT</div>
        <h1>商家营销专家 Agent · 第二轮中止样本评测复盘</h1>
        <div class="sub">被测：千问办公已安装 Skill（v2.1 修复版）｜ <b>28 题已回收实答 · v1 同题逐题对照</b> ｜ 中途喊停原因说明</div>
      </div>
      <div class="hero-actions">
        <button class="btn" onclick="window.print()">打印 / 导出 PDF</button>
        <button class="btn" onclick="toggleFull()">全屏</button>
      </div>
    </div>
    <nav class="nav" id="nav">
      <a href="#s0" class="on">01 结论概览</a>
      <a href="#s1">02 为什么中途喊停</a>
      <a href="#s2">03 v1 vs v2 同题对照</a>
      <a href="#s3">04 各项细分对照</a>
    </nav>
  </div>
</header>

<div class="wrap">
<!-- 01 结论概览 -->
<section id="s0">
  <div class="sec-head"><span class="sec-no">01</span><h2>结论概览</h2><span class="desc">以 v1 同题逐题通过状态为基准，不以中止样本的 19/28 通过率与全量成绩相比</span></div>
  <div class="grid g-hero">
    <div class="score-hero">
      <div class="score-label">v1 通过题保持率 · 主口径（v2 语义盲评）</div>
      <div class="score-big num">100.0<small>%</small></div>
      <div class="score-sub">{len(keep)} / {r1p} 保持通过 ｜ <b style="color:#fca5a5">回退 0 题</b> ｜ v1 未通过 {r1f} 题仅修复 <b style="color:#93c5fd">{len(fix)} 题</b>（10.0%）</div>
      <div class="score-bar"><i style="width:100%"></i></div>
      <div class="score-foot"><span>保持通过 {len(keep)}</span><span>回退 0</span></div>
      <div class="score-note"><b>口径说明：</b>两轮均按同一 v2 盲评标准、同一套独立金标逐题独立判定。v1 = 第一轮被测 Skill v1.0 在同 28 题上的通过判定；v2 = 第二轮中止前已回收答卷。本页只呈现数据与对比，不含后续归因与优化分析。</div>
    </div>
    <div class="insights">
      <div class="insight" onclick="filterStatus('保持通过','s2')"><div class="dot" style="background:var(--green)">1</div><div><h4>保持通过 · {len(keep)} 题</h4><p>v1 通过、v2 仍通过，零回退；点击下方查看题号 →</p></div></div>
      <div class="insight" onclick="filterStatus('修复','s2')"><div class="dot" style="background:var(--blue)">2</div><div><h4>修复 · {len(fix)} 题（S01）</h4><p>v1 未通过、v2 通过；补回健康区最多再加券 3.27 元与 10% 净利边界 37.03 元 →</p></div></div>
      <div class="insight" onclick="filterStatus('仍未通过','s2')"><div class="dot" style="background:var(--red)">3</div><div><h4>仍未通过 · {len(still)} 题</h4><p>v1 与 v2 均未通过；S04–S10、Q1-010、Q1-012 →</p></div></div>
    </div>
  </div>
  <div class="kpi-mini">
    <div class="kpi"><div class="k">主样本回收</div><div class="v num">28 <small>题</small></div><div class="m">S 10 · A 7 · Q1 11</div></div>
    <div class="kpi"><div class="k">桌面端补充</div><div class="v num">6 <small>题</small></div><div class="m">S04 未回收到回答</div></div>
    <div class="kpi"><div class="k">v1 未通过修复率</div><div class="v num">10.0<small>%</small></div><div class="m">1 / 10 题</div></div>
    <div class="kpi"><div class="k">关键数值变化</div><div class="v num">+1</div><div class="m">63/175 → 64/175</div></div>
  </div>
</section>

<!-- 02 为什么中途喊停 -->
<section id="s1">
  <div class="sec-head"><span class="sec-no">02</span><h2>为什么中途喊停，只测了这些题目</h2><span class="desc">不是测不完，而是已跑出的答卷证明这版 v2.1 仍有明显问题，继续跑完 100 题不会改变结论</span></div>
  <div class="plain">
    <b>直接原因：</b>已确认千问办公客户端当时加载的就是<strong>最新 v2.1 修复包，不是旧版回退</strong>；因此已跑出的 S 批、Q1 批等答卷暴露的问题是 <strong>Skill 自身缺陷</strong>。在 S04–S10 这类核心取数与算账题几乎全部未通过、且 S05 出现内部 doc_id 泄露的情况下，继续把剩余 66 题跑完既不能作为正式成绩，也无法替代必须先做的修复。所以<strong>主动中止第二轮评测</strong>，把这 28 题（及桌面端 6 题）冻结为诊断样本，先修 Skill，再由同一版本独立重跑 100 题出正式成绩。
  </div>
  <div class="card" style="margin-bottom:14px">
    <h3>回收范围 · 只测了这些题</h3>
    <div class="hint">主样本来自 outputs/ 下 3 份答卷，桌面端补充来自隔离跑题；其余 66 题未执行</div>
    <div class="stat-row" style="grid-template-columns:repeat(5,1fr)">
      <div class="stat"><div class="v num">28</div><div class="k">已回收主样本</div></div>
      <div class="stat"><div class="v num">6</div><div class="k">桌面端补充</div></div>
      <div class="stat"><div class="v num">66</div><div class="k">未执行题目</div></div>
      <div class="stat"><div class="v num good">0</div><div class="k">v1 通过题回退</div></div>
      <div class="stat"><div class="v num" style="color:var(--red)">9</div><div class="k">仍未通过</div></div>
    </div>
  </div>
  <div class="grid g2">
    <div class="card stop-card">
      <div class="stop-tag">问题 1 · Wiki 知识源缺口径单一事实来源</div>
      <h3>文档没有把「表间重合概念 / 取数标准 / 统一口径」写成合同</h3>
      <p class="hint" style="margin-bottom:8px">这是喊停的最主要原因：口径散落在脚本与经验里，代码各处各取各的数，改渲染层治标不治本。</p>
      <ul style="margin:0;padding-left:19px;font-size:12.5px;color:var(--ink2)">
        <li style="margin-bottom:7px"><b>表与表重合概念没有裁决规则：</b>店铺去重 UV 与 SKU 行 UV、广告表与订单表支付额、主档现金与逐日现金，何时取哪个数没有唯一答案。<span style="color:#64748b">实测：S10 误判店铺去重 UV 1368 缺失，导致 CVR/客单价/UV 价值全部未算。</span></li>
        <li style="margin-bottom:7px"><b>官方立减档位口径不唯一：</b>券行冗余 <code>official_discount_rate</code> 与 <code>sku_master.discount_tier</code> 并存。<span style="color:#64748b">实测：S04 给 SKU02 用了 5%，而非 T3 12%。</span></li>
        <li style="margin-bottom:7px"><b>指标粒度与可加性没固化：</b>哪些字段可跨 SKU 行相加、哪些必须按日 MAX 或先汇总分子分母再相除，文档未形成硬约束。</li>
        <li><b>公式与数值来源类型未声明：</b>算价类默认 10% 净利而非主档 <code>target_net_margin</code>，已锁定券与最低价校验基线混为一谈；模拟经验与平台官方规则混答。</li>
      </ul>
    </div>
    <div class="card stop-card">
      <div class="stop-tag">问题 2 · 规则卡未结构化、取数路由错位</div>
      <h3>相近规则混答，混合题只给通用口径</h3>
      <ul style="margin:0;padding-left:19px;font-size:12.5px;color:var(--ink2)">
        <li style="margin-bottom:7px"><b>规则卡缺状态/作用域/例外：</b><code>rule_id/version/effective_from/scope/status/exception</code> 等字段未落地，导致相近规则混答、模拟口径冒充官方结算。</li>
        <li style="margin-bottom:7px"><b>已给商家 ID 却反向索要：</b>题面已提供 S0204 且数据可查，S07 反向索要实配券与档位，还漏算已锁定 30 元券与 2060.05/2088.30/2229.79 边界。</li>
        <li style="margin-bottom:7px"><b>混合题只答规则不给本店实值：</b>Q1-010 只给通用核对清单，缺 S0004 响应率 88.50%/体验分 95.98 与六款双线最低价；Q1-012 缺 S0001 自身 70.63%/75.24。</li>
        <li><b>SKU 逐款枚举与反向边界不做：</b>S08 只给通用备货公式，未算 16 天需求 210/242/258 与新增采购资金；S09 未给 11 款逐款真实毛利率与保本 ROI。</li>
      </ul>
    </div>
  </div>
  <div class="grid g2" style="margin-top:14px">
    <div class="card stop-card">
      <div class="stop-tag">问题 3 · 话术模板与内部信息泄露</div>
      <h3>固定套话仍在，甚至把实现细节写进商家正文</h3>
      <ul style="margin:0;padding-left:19px;font-size:12.5px;color:var(--ink2)">
        <li style="margin-bottom:7px"><b>内部 doc_id / 路由泄露：</b>S05 正文暴露 <code>RAW-L1-004</code>、<code>SIM-RULE-027</code> 与脚本路由说明；Q1-012 正文带「Skill 回复（租户隔离拦截）」元说明。</li>
        <li style="margin-bottom:7px"><b>结论前后自相矛盾：</b>桌面端 S01 虽算出健康区加券上限 3.27 元，却推荐「稳妥冲量加券 5～15 元档」。</li>
        <li><b>固定话术未去模板化：</b>预设问题菜单、固定引导语与结尾征询仍进入商家可见正文。</li>
      </ul>
    </div>
    <div class="card stop-card">
      <div class="stop-tag">问题 4 · 核心算账几乎无提升 + 回收不稳定</div>
      <h3>改善集中在表达与安全边界，数值能力原地踏步</h3>
      <ul style="margin:0;padding-left:19px;font-size:12.5px;color:var(--ink2)">
        <li style="margin-bottom:7px"><b>关键数值仅 +1：</b>63/175 → 64/175；必答要点 82/128 → 88/129；S04–S10 七道数据类题全部仍未通过。</li>
        <li style="margin-bottom:7px"><b>表达与安全边界改善：</b>理由链 +5、直答 +2、身份 +2、禁说违规 6 → 2，但 doc_id 泄露 0 → 1。</li>
        <li><b>回收失败：</b>桌面端 S04 因未检测到新会话创建，回答未回收，无法评分。</li>
      </ul>
    </div>
  </div>
</section>

<!-- 03 同题通过对照 -->
<section id="s2">
  <div class="sec-head"><span class="sec-no">03</span><h2>v1 vs v2 同题通过对照（28 题）</h2><span class="desc">同一 v2 盲评标准判定 · 按状态筛选</span></div>
  <div class="card">
    <div class="dash-toolbar">
      <select class="sel" id="fStatus"><option value="">全部状态</option><option value="保持通过">仅保持通过</option><option value="修复">仅修复</option><option value="仍未通过">仅仍未通过</option><option value="回退">仅回退</option></select>
      <input class="inp" id="fQ" placeholder="搜索题号">
      <span class="small" id="cmpCount"></span>
    </div>
    <div class="tbl-wrap">
      <table>
        <thead><tr><th>题号</th><th>v1 判定</th><th>v2 判定</th><th>状态</th><th>说明 / 第一条决定性原因</th></tr></thead>
        <tbody id="cmpBody">{"".join(cmp_rows)}</tbody>
      </table>
    </div>
  </div>
  <div class="card" style="margin-top:14px">
    <h3>桌面端补充 6 题同口径对照</h3>
    <div class="hint">保持通过 2/2、修复 0/4、回退 0/2；S01 前后矛盾，S04 未回收到回答</div>
    <div class="tbl-wrap" style="max-height:none">
      <table>
        <thead><tr><th>题号</th><th>v1 判定</th><th>第二轮桌面端</th><th>第一条决定性原因</th></tr></thead>
        <tbody>{desktop_rows}</tbody>
      </table>
    </div>
  </div>
</section>

<!-- 04 各项细分对照 -->
<section id="s3">
  <div class="sec-head"><span class="sec-no">04</span><h2>各项细分对照</h2><span class="desc">汇总 + 28 题逐题细分，v1 与 v2 同源字段直接对比</span></div>
  <div class="grid g2">
    <div class="card">
      <h3>细分汇总（同 28 题）</h3>
      <div class="hint">要点 = 必答要点命中/应达；数值 = 关键数值正确/总数</div>
      <div class="tbl-wrap" style="max-height:none">
        <table>
          <thead><tr><th>细分指标</th><th>v1</th><th>v2</th><th>变化</th></tr></thead>
          <tbody>{summary_html}</tbody>
        </table>
      </div>
      <div class="mini-note">算术正确率两轮分母不同（v1 14 题正确 9；v2 12 题正确 10），仅作参考。</div>
    </div>
    <div class="card">
      <h3>状态迁移矩阵</h3>
      <div class="hint">v1 为行、v2 为列</div>
      <div class="tbl-wrap" style="max-height:none">
        <table>
          <thead><tr><th>v1 ↘ v2</th><th>通过</th><th>未通过</th><th>合计</th></tr></thead>
          <tbody>
            <tr><td><b>通过</b></td><td class="num" style="color:var(--green);font-weight:800">{len(keep)}</td><td class="num">{len(reg)}</td><td class="num">{r1p}</td></tr>
            <tr><td><b>未通过</b></td><td class="num" style="color:var(--blue);font-weight:800">{len(fix)}</td><td class="num">{len(still)}</td><td class="num">{r1f}</td></tr>
            <tr><td><b>合计</b></td><td class="num">{s2['pass']}</td><td class="num">{28-s2['pass']}</td><td class="num">28</td></tr>
          </tbody>
        </table>
      </div>
      <div class="callout" style="margin-top:12px"><b>读法：</b>v1 通过的 18 题全部保持（保持率 100%，回退 0）；v1 未通过的 10 题仅 S01 修复（修复率 10%），其余 9 题仍未通过。</div>
    </div>
  </div>
  <div class="card" style="margin-top:14px">
    <h3>28 题逐题细分对照</h3>
    <div class="hint">左半为 v1，右半为 v2；点击筛选可按通过状态查看</div>
    <div class="dash-toolbar">
      <select class="sel" id="fStatus2"><option value="">全部状态</option><option value="保持通过">仅保持通过</option><option value="修复">仅修复</option><option value="仍未通过">仅仍未通过</option><option value="回退">仅回退</option></select>
      <input class="inp" id="fQ2" placeholder="搜索题号">
      <span class="small" id="detCount"></span>
    </div>
    <div class="tbl-wrap">
      <table>
        <thead><tr>
          <th>题号</th><th>v1 结果</th><th>要点</th><th>数值</th><th>直答</th><th>理由链</th><th>身份</th><th>违规</th><th>泄露</th>
          <th>v2 结果</th><th>要点</th><th>数值</th><th>直答</th><th>理由链</th><th>身份</th><th>违规</th><th>泄露</th>
        </tr></thead>
        <tbody id="detBody">{"".join(det_rows)}</tbody>
      </table>
    </div>
  </div>
</section>

<footer>
  <div>数据源：<code>docs/QWEN_EVAL_ROUND2_BLIND_REPORT.md</code> · <code>docs/QWEN_EVAL_ROUND2_REVIEW_SCENARIOS.md</code> · <code>eval/golden/blind_review_records.jsonl</code> · <code>eval/golden/qwen_round2_blind_review_records.jsonl</code> · <code>docs/SKILL_V2_ROUND3_FIX_PLAN.md</code></div>
  <div>离线自包含 HTML ｜ <b>← / →</b> 切换章节</div>
</footer>
</div>
<div class="tooltip" id="tip"></div>
<script>
const tip=document.getElementById('tip');
function showTip(e,html){{tip.innerHTML=html;tip.style.display='block';tip.style.left=Math.min(e.clientX+14,innerWidth-350)+'px';tip.style.top=Math.min(e.clientY+14,innerHeight-120)+'px';}}
function hideTip(){{tip.style.display='none';}}
function applyFilter(bodyId,countId,st,q){{
  const rows=[...document.querySelectorAll('#'+bodyId+' tr')];
  let n=0;
  rows.forEach(r=>{{
    const ok=(!st||r.dataset.status===st)&&(!q||r.dataset.q.toLowerCase().includes(q));
    r.style.display=ok?'':'none';if(ok)n++;
  }});
  document.getElementById(countId).textContent=`共 ${{n}} / 28 题`;
}}
function filterStatus(st,sec){{
  document.getElementById('fStatus').value=st;
  document.getElementById('fStatus2').value=st;
  applyFilter('cmpBody','cmpCount',st,'');
  applyFilter('detBody','detCount',st,'');
  document.getElementById(sec).scrollIntoView({{behavior:'smooth'}});
}}
document.getElementById('fStatus').addEventListener('change',e=>applyFilter('cmpBody','cmpCount',e.target.value,document.getElementById('fQ').value.trim().toLowerCase()));
document.getElementById('fQ').addEventListener('input',e=>applyFilter('cmpBody','cmpCount',document.getElementById('fStatus').value,e.target.value.trim().toLowerCase()));
document.getElementById('fStatus2').addEventListener('change',e=>applyFilter('detBody','detCount',e.target.value,document.getElementById('fQ2').value.trim().toLowerCase()));
document.getElementById('fQ2').addEventListener('input',e=>applyFilter('detBody','detCount',document.getElementById('fStatus2').value,e.target.value.trim().toLowerCase()));
applyFilter('cmpBody','cmpCount','','');applyFilter('detBody','detCount','','');
const secs=[...document.querySelectorAll('section')],navs=[...document.querySelectorAll('#nav a')];
let cur=0;
const io=new IntersectionObserver(es=>{{es.forEach(en=>{{if(en.isIntersecting){{cur=secs.indexOf(en.target);navs.forEach((a,i)=>a.classList.toggle('on',i===cur));}}}});}},{{rootMargin:'-15% 0px -70% 0px'}});
secs.forEach(s=>io.observe(s));
addEventListener('keydown',e=>{{
  if(['INPUT','SELECT','TEXTAREA'].includes(document.activeElement.tagName))return;
  if(e.key==='ArrowRight'||e.key==='ArrowLeft'){{cur=Math.max(0,Math.min(secs.length-1,cur+(e.key==='ArrowRight'?1:-1)));secs[cur].scrollIntoView({{behavior:'smooth'}});}}
}});
function toggleFull(){{if(!document.fullscreenElement)document.documentElement.requestFullscreen?.();else document.exitFullscreen?.();}}
</script>
</body>
</html>
"""
    OUT.write_text(page, encoding="utf-8")
    print("dashboard:", OUT, OUT.stat().st_size, "bytes")


if __name__ == "__main__":
    main()
