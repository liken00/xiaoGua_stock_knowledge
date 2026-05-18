"""
竞价买入扫描脚本
每个交易日9:25运行 → 9:27前输出主线题材排序 + 首位题材的监控池标的

逻辑：
1. 获取昨日涨停池（T-1收盘数据）
2. 按题材分组，统计涨停数/封板率/一字板特征
3. 题材排序：连续两天≥5家涨停 > 一字板数 > 今日涨停数
4. 输出首位题材 + 监控池相关标的
"""

import akshare as ak
import pandas as pd
from datetime import datetime, timedelta
import sys
import importlib.util

# 动态加载股票池配置（唯一数据源）
_config_spec = importlib.util.spec_from_file_location(
    "stock_pool_config",
    "/home/administrator/xiaoGua_knowledge/stock/stock_pool_config.py"
)
_config_module = importlib.util.module_from_spec(_config_spec)
_config_spec.loader.exec_module(_config_module)
STOCK_POOL = _config_module.STOCK_POOL_CONFIG

# 题材关键词映射（akshare行业名 → 统一题材名）
THEME_MAP = {
    '电力': '电力',
    '电网设备': '电力',
    '风电设备': '电力',
    '燃气': '燃气',
    '水务': '公用',
    '元件': '元件',
    '通信设备': '通信设备',
    '通信服务': '通信服务',
    'IT服务Ⅱ': 'IT服务',
    '通用设备': '通用设备',
    '专用设备': '专用设备',
    '装修装饰': '装修装饰',
    '材料': '材料',
    '有色': '有色',
    '汽车零部': '汽车零部',
    '小家电': '家电',
    '家居用品': '家居',
    '化学制品': '化工',
    '公用事业': '公用',
}


def get_last_trading_day():
    """获取最近一个交易日（节假日自动往前找）"""
    today = datetime.now()
    for i in range(1, 8):
        check = today - timedelta(days=i)
        if check.weekday() < 5:  # 周一到周五
            return check.strftime('%Y%m%d')
    return today.strftime('%Y%m%d')


def get_current_prices_from_zt_pool(df, pool):
    """从涨停池数据中获取昨日收盘价（昨收 = 今日现价，因T日数据T-1收）"""
    prices = {}
    for _, row in df.iterrows():
        name = row.get('名称', '')
        close = row.get('最新价') or row.get('收盘价', 0)
        if name and close:
            # 匹配池中股票
            for pool_name, info in pool.items():
                if pool_name == name or name in pool_name or pool_name in name:
                    prices[pool_name] = float(close)
    return prices


def get_yesterday_zt_pool(date_str):
    """获取指定日期的涨停池（akshare T日数据 = T-1收盘数据）"""
    try:
        df = ak.stock_zt_pool_em(date=date_str)
        return df
    except Exception as e:
        print(f"获取涨停池失败 {date_str}: {e}")
        return pd.DataFrame()


def classify_theme(row):
    """将akshare行业名映射到统一题材名（支持多标签匹配）"""
    raw = str(row.get('所属行业', ''))
    name = str(row.get('名称', ''))

    # 手动标注的多标签股票（东方财富F10核心题材）
    MANUAL_TAGS = {
        '众合科技': ['算力概念', '机器人概念'],
        '大唐发电': ['电力', '绿电'],
        '泰晶科技': ['光通信模块', 'CPO概念', '5G'],
        '通鼎互联': ['光通信模块', '5G'],
        '大业股份': ['光伏概念'],
        '中闽能源': ['绿色电力', '光伏概念'],
        '博云新材': ['碳纤维', '新材料'],
        '宝光股份': ['储能概念', '氢能源'],
    }

    if name in MANUAL_TAGS:
        return MANUAL_TAGS[name]
    return [THEME_MAP.get(raw, raw)]


def analyze_themes(df):
    """按题材分组分析"""
    if df.empty:
        return {}

    df = df.copy()
    df['题材'] = df.apply(classify_theme, axis=1)
    # 取第一个标签作为分组键（字符串）
    df['_主题材'] = df['题材'].apply(lambda x: x[0] if isinstance(x, list) else x)

    # 计算一字板得分：封板时间早 + 封板资金/成交额比值高
    def one_word_score(row):
        try:
            ft = str(row.get('首次封板时间', '999999'))
            minutes = int(ft[:4]) if len(ft) >= 4 else 9999  # 转为分钟近似值
            amt = row.get('成交额', 0)
            seal = row.get('封板资金', 0)
            ratio = seal / amt if amt > 0 else 0
            # 得分 = 封板时间早（分钟数小）+ 封板率高
            # 时间范围09:25-09:59 = 925-959，约35分钟窗口
            time_score = max(0, 1000 - minutes)  # 925=75分, 959=41分
            return time_score + ratio * 100
        except:
            return 0

    df['一字板得分'] = df.apply(one_word_score, axis=1)

    # 按主题材分组统计
    theme_stats = {}
    for theme, group in df.groupby('_主题材'):
        total_zt = len(group)
        total_amt = group['成交额'].sum()
        avg_seal_ratio = (group['封板资金'].sum() / total_amt) if total_amt > 0 else 0
        # 一字板候选：封板时间09:xx 或 封板率>50%
        one_word = group[(group['首次封板时间'].astype(str).str.startswith('09')) |
                        ((group['封板资金'] / group['成交额']) > 0.5)]
        one_word_count = len(one_word)
        # 成交额>10亿的大票（主力参与度高）
        big_stock = group[group['成交额'] > 1e8]  # 1亿以上

        # 列出涨停股（名称+连板数+封板时间+成交额）
        stocks_detail = []
        for _, r in group.sort_values('一字板得分', ascending=False).iterrows():
            try:
                seal_r = r['封板资金'] / r['成交额'] if r['成交额'] > 0 else 0
                seal_t = str(r.get('首次封板时间', '000000'))
                stocks_detail.append({
                    'name': r['名称'],
                    'board': int(r.get('连板数', 1)),
                    'seal_time': seal_t,
                    'amount_M': r['成交额'] / 1e6,
                    'seal_ratio': f"{seal_r:.1%}",
                    'is_one_word': seal_r > 0.5 or seal_t.startswith('09'),
                })
            except:
                pass

        theme_stats[theme] = {
            'zt_count': total_zt,
            'total_amount_B': total_amt / 1e9,
            'avg_seal_ratio': avg_seal_ratio,
            'one_word_count': one_word_count,
            'big_stock_count': len(big_stock),
            'stocks': stocks_detail,
        }

    return theme_stats


def sort_themes(theme_stats, zt_df):
    """题材排序"""
    items = []
    for theme, stat in theme_stats.items():
        # 排序因子：
        # 1. 一字板数量（越多越强）
        # 2. 涨停数量
        # 3. 封板率
        # 4. 大票数量
        score = (
            stat['one_word_count'] * 100 +
            stat['zt_count'] * 10 +
            stat['avg_seal_ratio'] * 50 +
            stat['big_stock_count'] * 5
        )
        items.append((theme, stat, score))

    items.sort(key=lambda x: -x[2])
    return items


def get_pool_stocks_in_theme(pool_stocks, target_themes):
    """获取监控池中标的在目标题材内的股票（多标签匹配）"""
    # target_themes 可以是集合、列表或单个字符串
    if isinstance(target_themes, str):
        targets = {target_themes.lower()}
    elif isinstance(target_themes, (set, list, tuple)):
        targets = {t.lower() for t in target_themes}
    else:
        targets = {str(target_themes).lower()}

    result = []
    for name, info in pool_stocks.items():
        themes = info.get('themes', [])
        matched = [t for t in themes if any(tg in t.lower() or t.lower() in tg for tg in targets)]
        if matched:
            result.append((name, info['code'], matched[0]))
    return result


def build_report(date_str, theme_sorted, pool_stocks_in_theme, prices=None, filtered_pool=None):
    """生成报告"""
    today = datetime.now().strftime('%Y年%m月%d日')
    weekday = ['周一', '周二', '周三', '周四', '周五', '周六', '周日'][datetime.now().weekday()]

    lines = []
    lines.append(f"📊 **竞价扫描报告** — {today} {weekday}")
    lines.append(f"（数据来源：{date_str}日涨停池）")
    lines.append("")
    lines.append("━━━ 🏆 主线题材排序 ━━━")

    for i, (theme, stat, score) in enumerate(theme_sorted[:8]):
        # 找该题材下的一字板
        one_word_stocks = [s for s in stat['stocks'] if s['is_one_word']]
        tag = ' ★一字' if stat['one_word_count'] >= 2 else ''

        lines.append(f"")
        lines.append(f"**{i+1}. {theme}** （{stat['zt_count']}家涨停{tag}）")
        lines.append(f"   封板率均值: {stat['avg_seal_ratio']:.1%} | 大票: {stat['big_stock_count']}只 | 成交: {stat['total_amount_B']:.1f}B")

        # 显示前3只最强股票
        top3 = stat['stocks'][:3]
        for s in top3:
            board_str = '★' * s['board'] if s['board'] > 1 else ''
            lines.append(f"   · {s['name']} {board_str}{s['board']}板 封板{s['seal_time']} 成交{s['amount_M']:.0f}M {s['seal_ratio']}")

        # 检查监控池（多标签模糊匹配：theme in t OR t in theme）
        pool_hits = [(n, c) for n, c, t in pool_stocks_in_theme if (theme in t) or (t in theme)]
        if pool_hits:
            parts = []
            for n, _ in pool_hits:
                price_info = ""
                if prices and n in prices:
                    price_info = f" {prices[n]:.2f}元"
                parts.append(f"{n}{price_info}")
            lines.append(f"   🔔 **监控池相关: {' / '.join(parts)}**")

    # ===== 监控股票池列表（修哥可回复增删）=====
    if filtered_pool:
        lines.append("")
        lines.append("━━━ 📋 当前监控股票池 ━━━")
        lines.append(f"共 {len(filtered_pool)} 只（已排除红板科技89元>25元）")
        for i, (name, info) in enumerate(filtered_pool.items(), 1):
            tags = '/'.join(info['themes'][:3])
            price_info = ""
            if prices and name in prices:
                price_info = f" | {prices[name]:.2f}元"
            lines.append(f"  {i}. {name}{price_info}")
            lines.append(f"     └ {tags}...")
        lines.append("")
        lines.append("💡 回复示例：加[名称] / 删[名称] / 价格上限[名称][金额]")

    return '\n'.join(lines)


def main():
    # 判断今天是否交易日
    today = datetime.now()
    weekday = today.weekday()
    if weekday >= 5:
        print(f"今日是周末，不运行竞价扫描")
        sys.exit(0)

    # 获取昨日涨停池
    yesterday = get_last_trading_day()
    print(f"今日: {today.strftime('%Y%m%d')} ({['一','二','三','四','五'][weekday]})")
    print(f"获取涨停池: {yesterday}")

    df = get_yesterday_zt_pool(yesterday)
    if df.empty:
        print("涨停池为空，退出")
        sys.exit(1)

    print(f"涨停池共 {len(df)} 只")

    # 获取昨日收盘价（从涨停池数据，用于价格过滤）
    prices = get_current_prices_from_zt_pool(df, STOCK_POOL)
    print(f"从涨停池获取到 {len(prices)} 只股票价格")

    # 过滤超过25元的股票
    excluded = []
    filtered_pool = {}
    for name, info in STOCK_POOL.items():
        price_limit = info.get('price_limit', 0)
        if name in prices and prices[name] > price_limit and price_limit > 0:
            excluded.append(f"{name} {prices[name]:.2f}元(限价{price_limit}元)")
        else:
            filtered_pool[name] = info
    if excluded:
        print(f"⚠️ 以下股票因价格超限已排除: {', '.join(excluded)}")

    # 分析题材
    theme_stats = analyze_themes(df)
    theme_sorted = sort_themes(theme_stats, df)

    # 找出监控池中属于今日主线题材的股票（使用过滤后的池）
    top_themes = [t[0] for t in theme_sorted[:5]]
    pool_in_themes = get_pool_stocks_in_theme(filtered_pool, set(top_themes))

    # 生成报告
    report = build_report(yesterday, theme_sorted, pool_in_themes, prices, filtered_pool)
    print("\n" + "="*50)
    print(report)
    print("="*50)

    first_theme = theme_sorted[0] if theme_sorted else None
    return report, first_theme


if __name__ == '__main__':
    result = main()
    report, first_theme = result if result else (None, None)
    if report:
        print("\n[SCRIPT_OUTPUT_START]")
        print(report)
        print("[SCRIPT_OUTPUT_END]")
