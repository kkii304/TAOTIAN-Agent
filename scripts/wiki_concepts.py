"""营销 LLM Wiki 概念词典：用于生成 50_concepts/concept-*.md 百科式概念页。

每条概念含：name / category / definition / aliases / keywords / pitfall。
说明：平台规则类概念以 L1 官方规则为准；专家经验类口径统一标注 L3 模拟经验。
"""
import re

CONCEPTS = [
    # 货品与交易
    dict(name="SKU", category="货品与交易", definition="Stock Keeping Unit，库存量单位，指具体到规格/颜色/尺码的最小存货单元，例如「连衣裙-黑色-M」。平台报名、库存、优惠核销与成本核算均以 SKU 为最小粒度。", aliases=["库存量单位", "单品"], keywords=["SKU", "单品", "规格"], pitfall="与 SPU 混用：SPU 是商品集合，SKU 才是定价与库存的操作对象。"),
    dict(name="SPU", category="货品与交易", definition="Standard Product Unit，标准化产品单元，指一组属性相同、可共享详情页的商品集合（如「某款连衣裙」），其下挂多个 SKU。", aliases=["标准化产品单元", "商品集合"], keywords=["SPU", "商品集合"], pitfall="统计商品数时常用 SPU，计算备货与优惠分摊时必须下钻到 SKU。"),
    dict(name="GMV", category="货品与交易", definition="Gross Merchandise Volume，成交总额，通常指一定周期内支付订单金额总和，未扣除退款、取消与异常单。", aliases=["成交总额", "支付金额"], keywords=["GMV", "成交总额", "支付金额"], pitfall="GMV 不等于净成交，也不等于收入；复盘利润必须以净成交口径核算。"),
    dict(name="净成交", category="货品与交易", definition="净成交 = 支付金额 − 退款金额 − 异常单金额，是核算真实毛利、投放费率与 ROI 的统一分母口径。", aliases=["净支付金额", "有效成交"], keywords=["净成交", "有效订单", "退款金额"], pitfall="大促退款滞后 7–15 天，活动当天用支付金额算 ROI 会系统性高估。"),
    dict(name="有效订单", category="货品与交易", definition="扣除取消、未支付、售后全额退款及风控异常后的真实成交订单，用于计算真实转化率、有效获客成本与保本单量。", aliases=["真实订单"], keywords=["有效订单", "异常单"], pitfall="不要用下单订单数替代有效订单数，否则低估退款损耗。"),
    dict(name="B2B", category="货品与交易", definition="Business-to-Business，企业对企业交易，如 1688 批发、供应链供货；决策链长、客单高、复购稳定，与 B2C 大促打法不同。", aliases=["企业对企业"], keywords=["B2B", "1688", "批发"], pitfall="B2B 常按合同价与账期结算，不能直接套用平台大促平行优惠计算逻辑。"),
    dict(name="B2C", category="货品与交易", definition="Business-to-Consumer，企业对消费者零售，是淘宝/天猫主流模式；重转化率、优惠感知与内容种草。", aliases=["企业对消费者"], keywords=["B2C", "零售"], pitfall="B2C 促销依赖平台券与满减叠加，需事前核算最坏叠加场景。"),
    dict(name="C2C", category="货品与交易", definition="Consumer-to-Consumer，个人对个人交易，如淘宝集市；定价灵活、价格力敏感，规则约束与天猫店不同。", aliases=["个人对个人"], keywords=["C2C", "集市"], pitfall="C2C 与天猫官方立减、最低价校验适用规则不同，回答须先确认店铺类型。"),
    dict(name="O2O", category="货品与交易", definition="Online-to-Offline，线上引流到线下履约或体验，如到店核销、同城配送；核心指标是核销率与履约时效。", aliases=["线上线下融合"], keywords=["O2O", "核销率", "同城"], pitfall="线上支付不等于履约完成，须以核销口径计收入。"),

    # 流量与转化
    dict(name="UV", category="流量与转化", definition="Unique Visitor，独立访客数，一定周期内去重后的访问人数，是流量规模与 UV 价值的分母。", aliases=["独立访客"], keywords=["UV", "访客"], pitfall="UV 按去重统计，不等于浏览量，跨平台/跨天口径不可直接相加。"),
    dict(name="PV", category="流量与转化", definition="Page View，页面浏览量，同一访客多次访问重复计数，用于衡量内容深度与页面粘性。", aliases=["浏览量"], keywords=["PV", "浏览量"], pitfall="PV/UV 比值反映访问深度，不能直接当转化率使用；PV 与 UV、VISIT、DAU 口径不同不可直接相加。"),
    dict(name="DAU", category="流量与转化", definition="Daily Active Users，日活跃用户数，按自然日去重后的活跃用户数，是店铺/App 级的日活指标；演示库对应 trf_traffic_daily.dau（店铺级日活，同店同日各 SKU 行同值）。", aliases=["日活跃用户数", "日活"], keywords=["DAU", "日活", "日活跃用户数"], pitfall="DAU 以单日去重，不等于任意周期的 UV，也不能把各 SKU 的 UV 相加当店铺 DAU；汇总多日应按日取 MAX 后再求日均，禁止同日多行 SUM 放大。"),
    dict(name="VISIT", category="流量与转化", definition="访问次数（Visit），按 30 分钟会话窗口切分的一次访问，对应 trf_traffic_daily.visit_count；访问深度 = PV ÷ VISIT。", aliases=["访问次数", "会话数"], keywords=["VISIT", "访问次数", "会话", "visit_count"], pitfall="同一访客一天可产生多次 VISIT，VISIT ≠ UV 也 ≠ PV，三者不可直接相加。"),
    dict(name="CTR", category="流量与转化", definition="Click-Through Rate，点击率 = 点击量 ÷ 曝光量，衡量素材/标题/价格吸引力与投放定向精度。", aliases=["点击率"], keywords=["CTR", "点击率"], pitfall="大促曝光放量期 CTR 会被拉低，需与 CVR 联合判断卡点。"),
    dict(name="CVR", category="流量与转化", definition="Conversion Rate，转化率 = 支付订单数 ÷ 访客数（或点击数，需标口径），是反推保本转化门槛的核心变量。", aliases=["转化率", "支付转化率"], keywords=["CVR", "转化率"], pitfall="必须区分「点击→进店」「进店→加购」「加购→支付」三段口径，不可混用。"),
    dict(name="UV价值", category="流量与转化", definition="UV 价值 = 净成交金额 ÷ UV，表示每个访客平均贡献的净销售额，用于评估流量质量与投放承接效率。", aliases=["uv价值"], keywords=["UV价值", "访客价值"], pitfall="用支付金额算 UV 价值会掩盖退款损耗，建议统一用净成交。"),
    dict(name="客单价", category="流量与转化", definition="客单价 = 净成交金额 ÷ 支付订单数，反映连带率与凑单/满减门槛设计效果。", aliases=["AOV"], keywords=["客单价", "AOV", "凑单"], pitfall="满减档位抬升客单价的同时会压低毛利率，需联立测算。"),
    dict(name="加购成本", category="流量与转化", definition="加购成本 = 推广花费 ÷ 加购人数（或加购件数），是蓄水期衡量拉新与蓄水效率的前置指标。", aliases=["加购单价"], keywords=["加购成本", "加购"], pitfall="加购成本低不代表会成交，需结合加购转化率与蓄水达标线判断。"),
    dict(name="跳失率", category="流量与转化", definition="跳失率 = 仅浏览一个页面即离开的访客数 ÷ 总访客数，反映落地页承接与流量匹配度。", aliases=[], keywords=["跳失率"], pitfall="跳失率高优先查流量来源与首屏价格/主图，而非直接加投放预算。"),

    # 利润与投放
    dict(name="毛利率", category="利润与投放", definition="毛利率 =（销售收入 − 商品成本）÷ 销售收入；在营销测算中应统一使用「叠加优惠后的到手价」作为分母口径。", aliases=["综合毛利率"], keywords=["毛利率", "真实毛利率"], pitfall="用标价算毛利率会严重高估利润空间；叠加优惠、平台费、履约与退货后才是真实毛利率。"),
    dict(name="真实毛利率", category="利润与投放", definition="真实毛利率 =（到手价 − 商品成本 − 平台服务费 − 履约损耗 − 退货损耗）÷ 到手价，是判断报名是否资损与计算保本 ROI 的唯一可靠基准。", aliases=["保本后毛利率", "可承受投放费率"], keywords=["真实毛利率", "可承受投放费率", "履约损耗"], pitfall="漏算运费险、退货损耗与平台服务费是商家「以为赚钱、实际亏损」的头号原因。"),
    dict(name="净利率", category="利润与投放", definition="净利率 = 净利润 ÷ 净成交金额，扣除商品、优惠、平台费、履约、退货与推广费用后的最终盈利水平。", aliases=[], keywords=["净利率", "净利润"], pitfall="目标净利率须由商家自定，不能由模型代填。"),
    dict(name="保本ROI", category="利润与投放", definition="保本 ROI = 1 ÷ 可承受投放费率；可承受投放费率 = 真实毛利率 − 目标净利率。广告 ROI 低于该值即吞噬利润。", aliases=["盈亏平衡ROI", "保本投产比"], keywords=["保本ROI", "保本", "ROI"], pitfall="照抄大卖「ROI<3 就砍」会误杀冷启动新品；不同毛利结构的保本 ROI 差异极大。"),
    dict(name="保本单量", category="利润与投放", definition="保本单量 = 活动固定投入 ÷ 单件净利，用于反推「要做到多少单才不亏」，替代不可靠的大盘销量预测。", aliases=["盈亏平衡单量"], keywords=["保本单量", "单件净利"], pitfall="不预测流量和转化率，而是给出保本门槛与三档情景区间，让商家自行判断风险。"),
    dict(name="投放费率", category="利润与投放", definition="投放费率 = 推广花费 ÷ 净成交金额，反映广告投入强度；建议上限 =（真实毛利率 − 目标净利率）× 0.8（L3 模拟专家经验）。", aliases=["广告费占比", "推广费占比"], keywords=["投放费率", "广告费", "推广预算"], pitfall="费率区间随类目毛利、商家规模与活动阶段变化，须与保本 ROI 联立校验。"),
    dict(name="ROI", category="利润与投放", definition="Return on Investment，投产比 = 成交金额 ÷ 推广花费；电商投放中须区分「支付 ROI」与「净成交 ROI」，后者才与利润一致。", aliases=["投产比"], keywords=["ROI", "投产比"], pitfall="各平台归因窗口不同，报表 ROI 常高于真实利润口径 ROI。"),
    dict(name="ROAS", category="利润与投放", definition="Return on Ad Spend，广告支出回报率，计算口径与 ROI 类似，但通常仅计广告直接归因成交，不含自然流量。", aliases=["广告支出回报率"], keywords=["ROAS"], pitfall="ROAS 不包含复购与搜索回流，不能单独用来评估种草价值。"),
    dict(name="CPC", category="利润与投放", definition="Cost Per Click，单次点击成本 = 推广花费 ÷ 点击量，直接影响保本 CVR 与出价上限。", aliases=["点击单价"], keywords=["CPC", "点击单价"], pitfall="CPC 上升时若 CVR 不变，保本客单价须同步上抬。"),
    dict(name="CPM", category="利润与投放", definition="Cost Per Mille，千次曝光成本 = 推广花费 ÷ 曝光量 × 1000，用于衡量拉取流量的买量成本。", aliases=["千次曝光成本"], keywords=["CPM"], pitfall="CPM 低不等于有效流量便宜，需联看 CTR 与 CVR。"),
    dict(name="PPC", category="利润与投放", definition="Pay Per Click，按点击付费的投放计费模式，如搜索竞价、直通车关键词投放。", aliases=["按点击付费"], keywords=["PPC"], pitfall="PPC 模式下需设置点击成本上限与无效点击过滤。"),
    dict(name="CPA", category="利润与投放", definition="Cost Per Action，按指定行为付费（如成交、加购、留资），行为定义必须在合同/计划中写明。", aliases=["按行为付费"], keywords=["CPA"], pitfall="「行为」口径不同会导致报价不可比，须先确认是点击、加购还是支付。"),
    dict(name="CPS", category="利润与投放", definition="Cost Per Sale，按销售成交分成计费，常见于达人带货与联盟推广，风险低于预付广告但需核实归因与退货扣佣。", aliases=["按成交付费"], keywords=["CPS", "佣金"], pitfall="退货订单通常不计佣或追回佣金，结算口径须与平台规则核对。"),
    dict(name="边际ROI", category="利润与投放", definition="追加最后一档预算带来的增量成交 ÷ 增量花费，用于判断预算是否越过止损拐点（L3 模拟专家经验）。", aliases=["边际投产比"], keywords=["边际ROI", "止损", "拐点"], pitfall="平均 ROI 仍为正但边际 ROI 已低于保本线时，继续加预算会开始亏钱。"),
    dict(name="平台服务费", category="利润与投放", definition="平台按成交额向商家收取的技术服务/软件服务类费用，与类目、店铺类型及活动相关，属于真实毛利率的必扣项。", aliases=["技术服务费", "软件服务费"], keywords=["平台服务费", "技术服务费"], pitfall="不同类目费率不同，测算前须从当期费率表确认，不可用经验值代替。"),
    dict(name="佣金", category="利润与投放", definition="按成交金额一定比例支付给平台、达人或分销方的分成费用，须与平台服务费、达人服务费分别列账。", aliases=["分成"], keywords=["佣金", "达人"], pitfall="达人佣金与平台服务费可能同时发生，漏算会虚增毛利。"),
    dict(name="履约成本", category="利润与投放", definition="商品从仓到消费者手中的快递、打包、仓配与装卸等成本，按单摊销后计入单件真实成本。", aliases=["物流成本"], keywords=["履约成本", "快递", "运费"], pitfall="大促包邮与运费险叠加会显著抬高单均履约成本，不能沿用平日均值。"),
    dict(name="退货损耗", category="利润与投放", definition="退货退款带来的往返运费、运费险、商品折损与二次销售损失，通常按「退货率 × 单均损耗」计入成本。", aliases=["退款损耗"], keywords=["退货损耗", "退货率", "运费险"], pitfall="高退货类目（如服饰）退货损耗常高于快递单价，是保本 ROI 被低估的主因。"),

    # 优惠与规则
    dict(name="平行优惠", category="优惠与规则", definition="各层级优惠基于单品价独立判断是否满足门槛，再逐层扣减的计惠机制；店铺券、官方立减、跨店满减各自独立判门槛，不因前一层降价而失去资格。", aliases=["平行式门槛"], keywords=["平行优惠", "平行式门槛", "叠加"], pitfall="商家常按「逐层降价后再判门槛」估算，导致预估让利 30%、实际到手让利超 40%。"),
    dict(name="官方立减", category="优惠与规则", definition="平台大促中由商家承担成本的按档位直降优惠，按店铺/类目维度生效（如 2026 双12 分 1%/5%/12% 三档，以当期招商规则为准）。", aliases=["立减"], keywords=["官方立减", "让利档位"], pitfall="官方立减成本由商家承担，不是平台补贴；须计入叠加让利总额。"),
    dict(name="超级立减", category="优惠与规则", definition="淘系单品长期报名型直降工具，商家直降 9 折（单品立减 ≥ 活动价 10% 且 < 50%），一次报入长期有效，不收额外佣金；设价受近 15 天最低标价与最低普惠券后价校验（以 RAW-L1-007 为准）。", aliases=["超立减"], keywords=["超级立减", "建议价", "近15天"], pitfall="校验期内曾设过的价格也算，不以有成交为前提；未覆盖周期的券仍可能在活动期内生效造成资损。"),
    dict(name="跨店满减", category="优惠与规则", definition="跨店铺共享门槛的满减优惠（如满 300 减 50），按各子订单金额比例分摊到商品，属于跨店级优惠，可与店铺级券平行叠加。", aliases=["跨店级优惠"], keywords=["跨店满减", "满减", "分摊"], pitfall="分摊金额需按子订单计算，不能用整单满减额直接扣单件。"),
    dict(name="店铺券", category="优惠与规则", definition="由店铺发放、仅在本店可用的优惠券；店铺级券之间不可叠加，可与跨店满减、品类券、消费券、单品宝叠加（以 RAW-L1-001 为准）。", aliases=["店铺级优惠券"], keywords=["店铺券", "店铺级优惠券"], pitfall="与商品券圈品重叠时只生效其一，按子订单维度取最优额度。"),
    dict(name="商品券", category="优惠与规则", definition="限定单个或一组商品使用的优惠券，与店铺券圈品重叠时互斥，一件 SKU 至多核销 1 张券。", aliases=["单品券"], keywords=["商品券", "核销"], pitfall="多张券圈同一商品时按子订单判最优额度，不可累加。"),
    dict(name="品类券", category="优惠与规则", definition="限定特定类目商品使用的平台级优惠券，通常可与店铺级券、跨店满减叠加。", aliases=[], keywords=["品类券"], pitfall="适用类目与门槛以当期券面规则为准，跨类目凑单不计入。"),
    dict(name="消费券", category="优惠与规则", definition="平台面向消费者发放的补贴型券，可与店铺级券、跨店级优惠叠加；是否被平台补贴须以当期活动说明为准。", aliases=["平台消费券"], keywords=["消费券", "补贴"], pitfall="不要默认消费券由平台全额承担，需核对其与商家让利的承担方。"),
    dict(name="店铺宝", category="优惠与规则", definition="店铺级多件优惠工具（如第二件半价、多件折扣），与店铺级优惠券互斥，可与跨店满减等叠加（以 RAW-L1-001 为准）。", aliases=["多件优惠"], keywords=["店铺宝", "多件优惠"], pitfall="配置店铺宝后同店铺券可能失效，需事前做冲突校验。"),
    dict(name="单品宝", category="优惠与规则", definition="单品级限时折扣/降价工具，可与店铺级券、跨店满减叠加，但与活动价叠加时通常活动价优先（以当期叠加互斥规则为准）。", aliases=["单品级优惠"], keywords=["单品宝"], pitfall="活动价优先于单品宝生效，重复设价可能不产生预期叠加。"),
    dict(name="最低标价", category="优惠与规则", definition="商品在校验期内设置过的最低页面标价；超级立减按近 15 天、双 12 等大促按近 30 天校验（以当期规则为准），曾设过的价格也算，不以成交为前提。", aliases=["近30天最低标价", "历史最低标价"], keywords=["最低标价", "最低价校验"], pitfall="先提价再报名被堵死；活动周期不同，校验窗口不同，不可混用。"),
    dict(name="普惠券后价", category="优惠与规则", definition="面向全体消费者可领取的普惠券抵扣后的价格，与最低标价构成最低价双线校验；仅完整覆盖活动周期的普惠优惠计入校验。", aliases=["最低普惠券后价"], keywords=["普惠券后价", "双线校验"], pitfall="未覆盖全周期的普惠券不计入校验，但活动期内仍可能生效造成资损。"),
    dict(name="最低价校验", category="优惠与规则", definition="报名或设价时校验活动价不高于历史最低标价、活动普惠券后价不高于历史最低普惠券后价的机制，用于防止先涨后降。", aliases=["价格校验"], keywords=["最低价校验", "价格防线"], pitfall="校验不通过时不能靠拍脑袋上调价格，需回到券配置或退出活动。"),
    dict(name="价保", category="优惠与规则", definition="活动结束后一定期限内若同商品降价，消费者可申请退还差价的机制；商家需预留价保成本与价格一致性管理。", aliases=["价保期", "退差"], keywords=["价保", "退差"], pitfall="连档大促中相邻活动价差容易触发价保退差，须把价保成本计入利润测算。"),
    dict(name="锁价", category="优惠与规则", definition="报名成功后活动价格被锁定、活动期内不可随意上调的机制；设错价通常无法直接补救，只能按规则退出或承担资损。", aliases=["价格锁定"], keywords=["锁价", "退出"], pitfall="提交报名前必须用最坏叠加场景试算，锁定后再改代价极高。"),
    dict(name="双报冲突", category="优惠与规则", definition="同一 SKU 同时报名两类互斥活动（如超级立减与双11预售/现货、聚划算/百亿补贴）导致报名失败或优惠异常的关系，以当期招商规则为准。", aliases=["活动互斥", "双报"], keywords=["双报冲突", "互斥"], pitfall="部分主题营销可与超级立减双报，不可一概而论，须查结构化双报冲突矩阵。"),
    dict(name="叠加互斥", category="优惠与规则", definition="不同优惠工具之间不可同时生效的关系，如店铺券与店铺宝、店铺券与商品券圈品重叠、单品宝与活动价等。", aliases=["互斥规则"], keywords=["叠加互斥", "互斥"], pitfall="以 L1 官方叠加互斥规则为准，结构化矩阵优先于文本解释。"),
    dict(name="核销", category="优惠与规则", definition="消费者下单时优惠券实际抵扣并生效的过程；按子订单（相同 SKU + 相同收货地址）金额与件数判门槛，一件商品至多核销 1 张券。演示口径下以下单锁定占用、支付成功为实际核销与商家券成本成立时点（SIM-RULE-028）。", aliases=["优惠核销"], keywords=["核销", "子订单"], pitfall="多件订单按子订单分别核销，不能按购物车总额判断券门槛；已下单未支付不计核销与券成本，关闭后券释放，领券未用亦不计成本（L3 演示口径）。"),
    dict(name="优惠分摊", category="优惠与规则", definition="将跨店满减、品类券等整单级优惠按子订单金额比例分摊到各商品，用于计算单件到手价、退款金额与真实毛利。", aliases=["分摊"], keywords=["优惠分摊", "分摊"], pitfall="退款按分摊后金额退回，不用分摊口径会算错退款后的真实收入。"),
    dict(name="0元单分摊", category="优惠与规则", definition="优惠叠加后部分子订单抵扣至 0 元时的特殊分摊与核销处理规则，以 L1 官方说明为准。", aliases=["0元订单"], keywords=["0元单分摊", "0元"], pitfall="0 元子订单仍影响券门槛与分摊比例，不能直接忽略。"),
    dict(name="资损", category="优惠与规则", definition="因优惠叠加、设价错误、券冲突或价保退差导致的实际收入低于预期甚至低于成本的经济损失。", aliases=["亏损", "价格资损"], keywords=["资损", "风险"], pitfall="资损不可逆，必须事前用最坏叠加场景试算并用营销健康中心交叉核验。"),
    dict(name="价格力", category="优惠与规则", definition="平台对商品到手价相对全网/同款竞争力的评估信号，影响自然流量分发与活动入选。", aliases=["价格竞争力"], keywords=["价格力"], pitfall="一味压价换价格力会击穿毛利底线，须与保本 ROI 联立决策。"),
    dict(name="营销健康中心", category="优惠与规则", definition="商家后台用于查看优惠监控、资损预警与价格风险的官方工具，可作为设价结果的交叉核验入口。", aliases=["优惠监控"], keywords=["营销健康中心", "优惠监控"], pitfall="Skill 算出的到手价应与平台预测最低到手价核对，不一致时以平台为准。"),
    dict(name="88VIP", category="优惠与规则", definition="阿里生态付费会员体系，会员可享专属折扣/券，叠加口径须以当期活动说明为准。", aliases=[], keywords=["88VIP", "会员券"], pitfall="会员券是否计入最低价校验与叠加顺序随活动变化，不可默认。"),
    dict(name="聚划算", category="优惠与规则", definition="淘系平台级团购/营销频道，与超级立减等活动存在双报互斥关系（以当期规则为准）。", aliases=[], keywords=["聚划算"], pitfall="报名前须查双报冲突矩阵，避免与已报活动互斥。"),
    dict(name="百亿补贴", category="优惠与规则", definition="平台补贴型频道，补贴承担方与最低价计入关系以当期官方矩阵为准，与超级立减通常互斥。", aliases=[], keywords=["百亿补贴"], pitfall="不要默认补贴全部由平台承担，需核对具体商品承担方。"),
    dict(name="国补", category="优惠与规则", definition="国家补贴类优惠政策，适用类目、地区与叠加规则以当期官方公告为准；与平台优惠的叠加顺序需单独核验。", aliases=["国家补贴"], keywords=["国补"], pitfall="国补叠加入口与承担方具有强时效性，规则未覆盖时必须停机追问，不得猜测。"),

    # 库存与履约
    dict(name="动销率", category="库存与履约", definition="动销率 = 有销售记录的 SKU 数 ÷ 在售 SKU 数，反映货盘活跃度与库存健康度。", aliases=[], keywords=["动销率", "动销"], pitfall="备货前须先剔除长期不动销 SKU，否则大促备货资金被滞销品占用。"),
    dict(name="售罄率", category="库存与履约", definition="售罄率 = 已售数量 ÷ 备货总量，用于大促中判断是否触发补货或清仓。", aliases=[], keywords=["售罄率", "断货"], pitfall="大促爆发期售罄率过高会损失排名与流量，须结合补货提前期设阈值。"),
    dict(name="安全库存", category="库存与履约", definition="为应对需求波动与补货提前期而保留的缓冲库存，通常按日均销量 ×（补货提前期 + 复核周期）× 波动系数估算（L3 模拟经验）。", aliases=[], keywords=["安全库存", "备货"], pitfall="不同规模商家波动系数不同，不能套用同一系数。"),
    dict(name="周转天数", category="库存与履约", definition="周转天数 = 平均库存 ÷ 日均销售成本，反映资金占用效率，与大促现金流压力直接相关。", aliases=["库存周转"], keywords=["周转天数", "现金流"], pitfall="连档大促会拉长备货与结算周期，须把现金流安全线纳入决策。"),
    dict(name="备货系数", category="库存与履约", definition="大促备货量相对平日销量的放大倍数，按商家规模与爆品程度分档（如小商家 1.3–1.6、中商家 1.5–2.0、大商家爆品 2.0–3.0，L3 模拟经验）。", aliases=[], keywords=["备货系数", "备货"], pitfall="不预测大盘流量，而是给出「按不同销售情景下的备货区间」与断货/积压双向风险。"),
    dict(name="补货触发点", category="库存与履约", definition="剩余库存降到该阈值时启动补货，公式：活动期日均销量 ×（补货提前期 + 复核周期）× 波动系数（L3 模拟经验）。", aliases=["补货点"], keywords=["补货触发点", "补货"], pitfall="大促期间入仓与揽收时效收紧，补货提前期须按当期平台要求上调。"),
    dict(name="退货率", category="库存与履约", definition="退货订单数 ÷ 支付订单数，直接决定退货损耗与备货回补量；类目差异极大（服饰高、食品低）。", aliases=[], keywords=["退货率", "退款率"], pitfall="大促冲动消费会抬高退货率，须使用活动期基线而非平日均值。"),
    dict(name="退款率", category="库存与履约", definition="退款金额 ÷ 支付金额，与退货率共同决定净成交口径；全额退款订单须从有效订单与 ROI 中剔除。", aliases=[], keywords=["退款率"], pitfall="退款存在滞后，活动当天 ROI 需标注「未扣退款」并给出扣退款后的区间。"),
    dict(name="运费险", category="库存与履约", definition="为买家退货提供运费补偿的保险产品，单均成本常为 3–4.5 元，高退货类目下可能高于快递单价。", aliases=["退货运费险"], keywords=["运费险"], pitfall="运费险单均成本必须计入履约损耗，否则保本 ROI 偏低。"),
    dict(name="退货宝", category="库存与履约", definition="平台提供的退货运费保障服务，与运费险的适用与计费口径以当期后台说明为准。", aliases=[], keywords=["退货宝"], pitfall="不要与运费险重复计费，须核对店铺实际开通的服务。"),
    dict(name="限购", category="库存与履约", definition="对单笔订单或单个买家可购数量/金额的约束，用于控制薅羊毛与库存分配。", aliases=[], keywords=["限购", "库存"], pitfall="限购过严会压低客单价，过松会被少量买家吃光活动库存。"),
    dict(name="发货时效", category="库存与履约", definition="平台对活动商品揽收与发货的时间要求（如超级立减 48h 揽收，以当期规则为准），违约将触发赔付与活动资格影响。", aliases=["揽收时效"], keywords=["发货时效", "揽收"], pitfall="连档大促与补货叠加时须按最严档位排产，避免超时违约。"),

    # 人群、工具与节奏
    dict(name="AIPL", category="人群与工具", definition="消费者人群资产分层模型：Awareness 认知 → Interest 兴趣 → Purchase 购买 → Loyalty 忠诚，用于衡量人群流转与蓄水效率。", aliases=["人群资产"], keywords=["AIPL"], pitfall="不同购买阶段不能用同一 ROI 考核，种草阶段应看加购/人群流入。"),
    dict(name="OAIPL", category="人群与工具", definition="在 AIPL 基础上细化 O（Opportunity 机会人群）的人群资产模型，用于达摩盘圈选与投放分层。", aliases=[], keywords=["OAIPL", "达摩盘"], pitfall="人群包规模与重合度会影响投放效率，需定期更新。"),
    dict(name="DMP", category="人群与工具", definition="Data Management Platform，数据管理平台，用于沉淀与圈选人群包；淘系对应工具为达摩盘。", aliases=["数据管理平台"], keywords=["DMP", "达摩盘"], pitfall="DMP 人群圈选须遵守数据合规与租户隔离，不得跨商家复用标签。"),
    dict(name="达摩盘", category="人群与工具", definition="阿里妈妈人群数据管理平台，支持按 AIPL/OAIPL、行为与成交特征圈选人群并推送到投放计划。", aliases=[], keywords=["达摩盘"], pitfall="圈选人群过窄会导致曝光不足，过宽会拉低 CVR。"),
    dict(name="生意参谋", category="人群与工具", definition="商家经营数据后台，提供流量、商品、交易、退款与竞品等经营指标，是取数 CLI 与假设基线的重要来源。", aliases=[], keywords=["生意参谋"], pitfall="生意参谋与千牛报表口径可能不同，回答须标注数据口径与取数日期。"),
    dict(name="千牛", category="人群与工具", definition="商家工作台客户端，活动报名、商品管理、营销中心与优惠监控等日常操作的主要入口。", aliases=["千牛工作台"], keywords=["千牛", "入口"], pitfall="操作指引必须先给入口路径再给点击顺序，避免商家找不到位置。"),
    dict(name="赛马机制", category="人群与工具", definition="平台按点击率、转化率、成交额与用户反馈等指标对同池商品/内容动态分配流量的机制，表现优者获得更多曝光。", aliases=[], keywords=["赛马", "流量分发"], pitfall="冷启动期数据不稳定，不应仅凭首日赛马结果决定退出。"),
    dict(name="万相台", category="人群与工具", definition="阿里妈妈一体化智能投放产品，覆盖上新、测款、拉新、爆发等经营场景，含万相智识/智品/智造/智投等能力。", aliases=["万相台无界"], keywords=["万相台", "直通车"], pitfall="不同投放目标的归因窗口不同，复盘须统一到净成交口径。"),
    dict(name="直通车", category="人群与工具", definition="搜索竞价投放工具，按关键词/人群竞价获取搜索流量，常用于测款、拉新与关键词卡位。", aliases=[], keywords=["直通车", "CPC"], pitfall="高点击低转化时先查价格力与详情页承接，而非单纯降价抢排名。"),
    dict(name="引力魔方", category="人群与工具", definition="阿里妈妈推荐场景投放工具，覆盖猜你喜欢等信息流与人群拉新，适合蓄水与兴趣人群触达。", aliases=[], keywords=["引力魔方"], pitfall="推荐流量转化链路长，需用加购成本与人群流入评估，不单看直接 ROI。"),
    dict(name="全站推广", category="人群与工具", definition="阿里妈妈按全站成交目标智能分配搜索与推荐流量的投放产品，以目标 ROI/成交额定向优化。", aliases=[], keywords=["全站推广"], pitfall="目标 ROI 设置须高于保本 ROI 并留安全边际，否则放量即放大亏损。"),
    dict(name="蓄水期", category="人群与工具", definition="大促正式开卖前的预热阶段，核心目标是加购、收藏与人群资产积累，而非直接成交。", aliases=["预热期"], keywords=["蓄水期", "加购"], pitfall="用爆发期 ROI 标准考核蓄水期会误判投放效果。"),
    dict(name="爆发期", category="人群与工具", definition="大促正式开卖、成交集中释放的阶段，核心目标是转化率、货量承接与保本 ROI 守线。", aliases=["开卖期"], keywords=["爆发期", "大促"], pitfall="爆发期需按最坏叠加场景盯毛利，同时监控断货与价保风险。"),
    dict(name="返场期", category="人群与工具", definition="大促正式结束后的余波阶段，核心目标是清理库存、承接未成交加购人群与复盘核算净成交利润。", aliases=[], keywords=["返场期", "复盘"], pitfall="返场期价格须与价保期规则一致，避免触发退差。"),

    # 无障碍与低门槛操作
    dict(name="无障碍模式", category="无障碍与低门槛操作", definition="千牛为视力受限或使用辅助软件的商家提供的页面无障碍支持，开启「页面讲述人模式」后可供读屏/辅助工具读取消息与页面元素；设置后需重启千牛生效。", aliases=["页面讲述人模式", "讲述人模式"], keywords=["无障碍", "讲述人", "读屏"], pitfall="官方提示开启后可能造成浏览器性能下降，非必要勿开启；设置后界面无可见变化，不自动朗读。"),
    dict(name="语音播报", category="无障碍与低门槛操作", definition="千牛按消息类型通过语音朗读提醒的能力，覆盖处罚通知、预警通知、买家已付款、新退款申请、库存卖空、待办通知、资金管理等，减少长时间盯屏。", aliases=["声音提醒"], keywords=["语音播报", "声音提醒", "语音提醒"], pitfall="部分能力处于灰测，需千牛手机端 9.8.285 以上；手机系统通知与静音/低电量/专注模式也会影响播报。"),
    dict(name="语音自动转文字", category="无障碍与低门槛操作", definition="手机千牛消息接待设置中的辅助能力，将买家语音消息自动转为文字，降低听力或逐字输入负担。", aliases=[], keywords=["语音自动转文字", "语音转文字"], pitfall="与「语音通话」不同：转文字处理消息内容，语音通话需买家同意后发起。"),
    dict(name="一键报名", category="无障碍与低门槛操作", definition="平台邀约制的批量报名简化入口（如淘宝秒杀），商家可按商品 ID 搜索后批量勾选、统一确认 SKU 与价格并提交，减少逐 SKU 手工填写。", aliases=["批量勾选"], keywords=["一键报名", "批量勾选", "手机端报名"], pitfall="一键报名为邀约制，仅对平台挑选的商品生效；关闭页面不影响已提交记录，可在批量报名记录中核对。"),
    dict(name="商品体验分", category="无障碍与低门槛操作", definition="PXI（Product Experience Index），衡量商品体验质量的平台指标；2026 天猫618 要求参与活动商品体验分 ≥ 60 分，可在 `myseller.taobao.com/home.htm/voc/pxi/` 查询。", aliases=["PXI"], keywords=["商品体验分", "PXI"], pitfall="与店铺 DSR、3分钟人工响应率属不同指标；天猫与淘宝店铺准入要求不同，须分别核对。"),

    # 真实数据与经营科学方法
    dict(name="DEEPLINK", category="人群与经营科学", definition="阿里妈妈人群资产七层模型：发现、种草、互动、行动、首购、复购、至爱，用于衡量人群流转效率与全域触点归因。", aliases=[], keywords=["DEEPLINK", "人群资产"], pitfall="与 AIPL 属不同框架，不同阶段不能用同一 ROI 考核；种草阶段应看人群流转与搜索回流。"),
    dict(name="PLTV", category="人群与经营科学", definition="货品生命周期价值模型，将货品分为新品测试、爬坡成长、成熟打爆、尾货清仓四阶段；与 DEEPLINK 构成乘法关系：长效 GMV = 人群流转效率 × 货品生命周期价值。", aliases=["货品生命周期"], keywords=["PLTV", "货品生命周期"], pitfall="尾货清仓阶段不可套用新品测款的投放费率与备货系数。"),
    dict(name="万相点睛", category="人群与经营科学", definition="阿里妈妈 2026 推出的 AI 定向能力，辅助供需两端语义匹配，在消费者决策链上游识别意图并匹配商品卖点。", aliases=[], keywords=["万相点睛", "AI定向"], pitfall="公开案例 ROI 属平台遴选头部样本，不可作为普通中小商家的预期基准。"),
    dict(name="货品全站推广", category="人群与经营科学", definition="阿里妈妈货品维度的全站智能投放产品，覆盖搜索与推荐流量；2026 阿里妈妈 618 披露其助力商家 ROI 同比提升 20%。", aliases=["货品全站推"], keywords=["货品全站推广", "货品全站推"], pitfall="淘宝秒杀等招商活动中逐步要求选择支持货品全站推；下团或清退不影响投放状态，需单独暂停。"),
    dict(name="联报", category="人群与经营科学", definition="多场活动联合招商机制（如 2026 年 618 与 510 周年庆、520 告白季联报）：商家在指定时间完成报名后，平台按报名时的商品、价格、优惠自动报入关联活动。", aliases=["联合招商"], keywords=["联报", "联合招商"], pitfall="联报会一次性锁定多场活动的价格与优惠，须事前按最坏叠加场景核算，避免多场叠加资损。"),
]


def concept_filename(name: str) -> str:
    safe = re.sub(r'[\\/:*?"<>|\s]+', "", name)
    return f"concept-{safe}"
