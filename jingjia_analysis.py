#!/usr/bin/env python3
"""
竞价题材分析脚本
功能：每日9:25竞价结束时，统计全市场一字板，按题材分组排序
     找出当日资金主攻方向，结合监控池判断哪些股票值得关注
数据来源：akshare涨停池（约4月中旬以来）
一字板定义：首次封板时间 <= 09:24
"""

import akshare as ak
import pandas as pd
from datetime import datetime, timedelta

# 加载监控池（从config）
import sys
sys.path.insert(0, '/home/administrator/xiaoGua_knowledge/stock')
from stock_pool_config import STOCK_POOL_CONFIG

# 构建监控池的股票→题材映射
monitor_names = set()
monitor_themes = set()
for name, info in STOCK_POOL_CONFIG.items():
    monitor_names.add(name)
    for t in info.get('themes', []):
        monitor_themes.add(t)

print(f"监控池: {len(STOCK_POOL_CONFIG)}只, 题材: {monitor_themes}")
print(f"监控股票: {list(STOCK_POOL_CONFIG.keys())}")

# 获取4月中旬以来所有交易日
today = datetime(2026, 5, 12)
trading_dates = []
for days_back in range(1, 60):
    d = today - timedelta(days=days_back)
    if d.weekday() < 5:
        date_str = d.strftime('%Y%m%d')
        if date_str >= '20260401' and date_str <= '20260511':
            trading_dates.append(date_str)

trading_dates.reverse()  # 从早到晚

# 每日结果收集
daily_results = {}  # date -> {theme: [stocks]}

for date_str in trading_dates:
    try:
        df = ak.stock_zt_pool_em(date=date_str)
        if df.empty:
            continue

        # 筛选竞价一字板（首次封板时间 <= 09:24）
        yzb = []
        for _, row in df.iterrows():
            seal_time = str(row.get('首次封板时间', '000000'))
            try:
                hour = int(seal_time[:2])
                minute = int(seal_time[2:4])
                total_min = hour * 60 + minute
                is_early = total_min <= 924
            except:
                is_early = False
            if is_early:
                yzb.append({
                    'name': row['名称'],
                    'code': row['代码'],
                    'board': int(row.get('连板数', 1) or 1),
                    'industry': row.get('所属行业', ''),
                    'amount_M': float(row.get('成交额', 0) or 0) / 1e6,
                })

        # 按题材分组
        theme_stocks = {}
        for s in yzb:
            t = s['industry'] if s['industry'] else '其他'
            if t not in theme_stocks:
                theme_stocks[t] = []
            theme_stocks[t].append(s)

        # 排序：题材内按连板数降序
        for t in theme_stocks:
            theme_stocks[t].sort(key=lambda x: -x['board'])

        daily_results[date_str] = {
            'total_yzb': len(yzb),
            'theme_stocks': theme_stocks,
            'yzb_list': yzb,
        }

    except Exception as e:
        print(f"  ❌ {date_str}: {e}")

print(f"\n共分析 {len(daily_results)} 个交易日")

# ===================== 核心分析：竞价题材 vs 监控池联动 =====================
print("\n" + "="*80)
print("📊 竞价题材与监控池联动分析")
print("="*80)

for date_str in sorted(daily_results.keys(), reverse=True):
    data = daily_results[date_str]
    theme_stocks = data['theme_stocks']

    # 找监控池中当日的涨停一字板
    monitor_yzb = [s for s in data['yzb_list'] if s['name'].replace(' ', '') in monitor_names]

    # 按题材统计竞价一字板数
    theme_yzb_count = {t: len(stocks) for t, stocks in theme_stocks.items()}
    sorted_themes = sorted(theme_yzb_count.items(), key=lambda x: -x[1])

    # 找与监控池同题材的非监控一字板（板块联动信号）
    related_yzb = []
    for t, stocks in theme_stocks.items():
        if t in monitor_themes:
            for s in stocks:
                if s['name'].replace(' ', '') not in monitor_names:
                    related_yzb.append({**s, 'theme': t})

    print(f"\n{'='*80}")
    print(f"📅 {date_str} 竞价题材分析")
    print(f"   总一字板: {data['total_yzb']}只 | 监控池涨停: {len(monitor_yzb)}只")
    print(f"{'='*80}")

    # 题材排序（竞价一字板最多的题材排前）
    print(f"\n【竞价题材排序】（按当日一字板数量）")
    for t, count in sorted_themes[:10]:
        if count < 2:
            continue
        # 该题材一字板明细
        top_stocks = theme_stocks[t][:5]
        boards = '/'.join([f"{s['name'][:4]}{s['board']}板" for s in top_stocks])
        marker = "🔥" if t in monitor_themes else "  "
        print(f"  {marker} {t:<10} {count:>2}只  {boards}")

    # 监控池股票当日表现
    if monitor_yzb:
        print(f"\n【监控池当日涨停】")
        for s in sorted(monitor_yzb, key=lambda x: -x['board']):
            board_star = '★' * s['board']
            theme_mark = f"[{s['industry'][:4]}]" if s['industry'] else ""
            print(f"  {board_star}{s['board']}板  {s['name']:<6} {theme_mark}")
    else:
        print(f"\n【监控池当日涨停】无")

    # 题材联动（非监控但同题材）
    if related_yzb:
        print(f"\n【题材联动】（监控池同题材的非监控股涨停）")
        # 按题材分组
        rel_by_theme = {}
        for s in related_yzb:
            t = s['theme']
            if t not in rel_by_theme:
                rel_by_theme[t] = []
            rel_by_theme[t].append(s)
        for t, stocks in sorted(rel_by_theme.items(), key=lambda x: -len(x[1])):
            boards = '/'.join([f"{s['name'][:4]}{s['board']}板" for s in stocks[:5]])
            print(f"  {t}: {boards}")

# ===================== 统计：题材出现次数 vs 后续涨幅 =====================
print("\n" + "="*80)
print("📈 题材量化统计：题材一字板数量 → 监控池股票后续涨幅")
print("="*80)

# 统计每个题材有多少个"活跃日"（当日竞价一字板>=3只）
theme_active_days = {}  # theme -> [date_str, ...]
for date_str in sorted(daily_results.keys()):
    data = daily_results[date_str]
    for t, stocks in data['theme_stocks'].items():
        if len(stocks) >= 3:
            if t not in theme_active_days:
                theme_active_days[t] = []
            theme_active_days[t].append(date_str)

# 按活跃天数排序
sorted_themes = sorted(theme_active_days.items(), key=lambda x: -len(x[1]))

print(f"\n【题材活跃度排行】（4/17以来，竞价一字板>=3只的天数）")
for t, days in sorted_themes[:20]:
    day_list = ','.join([d[-4:] for d in days[:8]])  # 只显示月日
    print(f"  {t:<12} {len(days):>2}天活跃  日期: {day_list}")

# ===================== 核心结论：题材连续活跃 =====================
print("\n" + "="*80)
print("🔍 核心结论：哪些题材有连续2天以上竞价一字板>=3只？")
print("="*80)

# 找题材连续活跃
for t, days in sorted_themes:
    if len(days) < 2:
        continue
    # 检查是否有连续两天都>=3只
    sorted_days = sorted(days)
    consecutive = []
    for i, d in enumerate(sorted_days):
        if i == 0:
            consecutive = [d]
        else:
            prev = datetime.strptime(sorted_days[i-1], '%Y%m%d')
            curr = datetime.strptime(d, '%Y%m%d')
            if (curr - prev).days <= 5:  # 5天内算连续
                consecutive.append(d)

    if len(consecutive) >= 2:
        day_list = ' → '.join([d[-4:] for d in consecutive])
        print(f"\n  {t}")
        print(f"    连续活跃: {day_list}")
        # 显示这几天一字板明细
        for d in consecutive:
            stocks = daily_results[d]['theme_stocks'].get(t, [])
            names = '/'.join([f"{s['name'][:4]}{s['board']}板" for s in stocks[:5]])
            print(f"    {d}: {len(stocks)}只 → {names}")
