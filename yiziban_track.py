#!/usr/bin/env python3
"""
一字板追踪分析 v3 — 用Sina K线获取后续涨幅
数据：akshare涨停池（约4月中旬以来）
一字板定义：首次封板时间 <= 09:24
"""

import pandas as pd
import numpy as np
import akshare as ak
import urllib.request
import json
from datetime import datetime, timedelta
import sys

# ===================== 获取一字板数据 =====================
print("加载涨停池数据...")
today = datetime(2026, 5, 12)

trading_dates = []
for days_back in range(1, 60):
    d = today - timedelta(days=days_back)
    if d.weekday() < 5:
        date_str = d.strftime('%Y%m%d')
        if date_str >= '20260401' and date_str <= '20260511':
            trading_dates.append(date_str)

trading_dates.reverse()  # 从早到晚排序

all_yzb = []
for date_str in trading_dates:
    try:
        df = ak.stock_zt_pool_em(date=date_str)
        if df.empty:
            print(f"  {date_str}: 无数据")
            continue

        count = 0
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
                all_yzb.append({
                    'date': date_str,
                    'code': row['代码'],
                    'name': row['名称'],
                    'board': int(row.get('连板数', 1) or 1),
                    'industry': row.get('所属行业', ''),
                    'amount_M': float(row.get('成交额', 0) or 0) / 1e6,  # 万元
                    'close_t0': float(row.get('最新价', 0)),
                    'pct_t0': float(row.get('涨跌幅', 0)),
                })
                count += 1
        print(f"  ✅ {date_str}: {len(df)}涨停, {count}只一字板")
    except Exception as e:
        print(f"  ❌ {date_str}: {e}")

print(f"\n总计: {len(trading_dates)}个有数据交易日, {len(all_yzb)}只一字板")
yzb_df = pd.DataFrame(all_yzb)

if yzb_df.empty:
    print("无数据，退出")
    sys.exit(0)

# ===================== 用Sina K线获取后续涨幅 =====================
print("\n正在通过Sina获取后续K线...")

def get_sina_kline(code, count=10):
    """
    用新浪接口获取单只股票K线（不复权）
    code: 6位股票代码，如 000001
    返回: list of {date, close, pctChg}
    """
    try:
        symbol = f"sh{code}" if code.startswith('6') or code.startswith('9') else f"sz{code}"
        url = f"http://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData?symbol={symbol}&scale=240&ma=no&datalen={count}"
        req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode('gbk'))
            if isinstance(data, list):
                return data
    except Exception:
        pass
    return []

# 收集T+1~T+5涨幅
def get_future_pcts(code, zt_date_str, max_days=6):
    """
    获取涨停后1~5天的涨幅
    zt_date_str: YYYYMMDD格式
    """
    kline = get_sina_kline(code, count=max_days+5)
    if not kline:
        return {f'T+{i}': (None, None) for i in range(1, 6)}

    # 找涨停日
    zt_date_norm = f"{zt_date_str[:4]}-{zt_date_str[4:6]}-{zt_date_str[6:8]}"
    zt_idx = None
    for i, day in enumerate(kline):
        day_date = day.get('day', '')[:10]
        if day_date == zt_date_norm:
            zt_idx = i
            break

    results = {}
    if zt_idx is not None:
        for d in range(1, 6):
            if zt_idx + d < len(kline):
                next_day = kline[zt_idx + d]
                close = float(next_day.get('close', 0))
                open_ = float(next_day.get('open', 0))
                prev_close = float(kline[zt_idx + d - 1].get('close', 0)) if zt_idx + d - 1 >= 0 else prev_close
                # 用次日开盘价vs前日收盘价算涨幅
                if prev_close > 0:
                    pct = (close - prev_close) / prev_close * 100
                    results[f'T+{d}'] = (pct, next_day.get('day', '')[:10])

    # 补None
    for d in range(1, 6):
        if f'T+{d}' not in results:
            results[f'T+{d}'] = (None, None)
    return results

# 批量获取
total = len(yzb_df)
pcts = {}
for idx, (_, row) in enumerate(yzb_df.iterrows()):
    code = row['code']
    date = row['date']
    future = get_future_pcts(code, date)
    pcts[(date, code)] = future
    if (idx + 1) % 20 == 0:
        print(f"  进度: {idx+1}/{total}")

print(f"  K线获取完成: {total}/{total}")

# ===================== 合并结果 =====================
for d in range(1, 6):
    col_pct = []
    col_date = []
    for _, row in yzb_df.iterrows():
        key = (row['date'], row['code'])
        val = pcts.get(key, {}).get(f'T+{d}', (None, None))
        col_pct.append(val[0])
        col_date.append(val[1])
    yzb_df[f'T+{d}_pct'] = col_pct
    yzb_df[f'T+{d}_date'] = col_date

# ===================== 统计分析 =====================
print("\n" + "="*70)
print("📊 一字板后各天走势统计（总体）")
print("="*70)

print(f"\n【总体统计】样本: {len(yzb_df)}只一字板")
print(f"{'周期':<6} {'有效样本':>6} {'平均涨幅':>10} {'上涨胜率':>10} {'继续涨停率':>10}")
print("-" * 50)

periods = ['T+1', 'T+2', 'T+3', 'T+4', 'T+5']
for p in periods:
    col = f'{p}_pct'
    arr = yzb_df[col].dropna()
    if len(arr) == 0:
        continue
    avg = arr.mean()
    win_rate = (arr > 0).sum() / len(arr) * 100
    zt_rate = (arr >= 9.5).sum() / len(yzb_df) * 100
    print(f"  {p:<6} {len(arr):>6} {avg:>+10.2f}% {win_rate:>10.1f}% {zt_rate:>10.1f}%")

# 按连板数分组
print(f"\n{'='*70}")
print("📊 按连板数分组")
print("="*70)
for board_count in sorted(yzb_df['board'].unique()):
    subset = yzb_df[yzb_df['board'] == board_count]
    if len(subset) < 2:
        continue
    print(f"\n— {board_count}板: {len(subset)}只样本")
    for p in periods:
        col = f'{p}_pct'
        arr = subset[col].dropna()
        if len(arr) == 0:
            continue
        avg = arr.mean()
        win = (arr > 0).sum() / len(arr) * 100
        zt = (arr >= 9.5).sum() / len(subset) * 100
        print(f"    {p}: 均{avg:+6.2f}% 胜率{win:5.1f}% 续板{zt:5.1f}%")

# 按题材分组
print(f"\n{'='*70}")
print("📊 按行业/题材分组（样本≥3）")
print("="*70)
industry_stats = {}
for _, row in yzb_df.iterrows():
    ind = row['industry'] if row['industry'] else '未知'
    if ind not in industry_stats:
        industry_stats[ind] = []
    t1 = row['T+1_pct']
    if t1 is not None and not np.isnan(t1):
        industry_stats[ind].append(t1)

industry_avg = [(ind, len(vals), np.mean(vals)) for ind, vals in industry_stats.items() if len(vals) >= 3]
industry_avg.sort(key=lambda x: -x[2])

for ind, count, avg_t1 in industry_avg[:12]:
    print(f"  {ind:<12} {count:>3}只  T+1均{avg_t1:+6.2f}%")

# ===================== 每日明细 =====================
print(f"\n{'='*70}")
print("📋 每日一字板明细（倒序）")
print("="*70)

for date in sorted(yzb_df['date'].unique(), reverse=True):
    sub = yzb_df[yzb_df['date'] == date]
    t1_arr = sub['T+1_pct'].dropna()
    t1_avg = t1_arr.mean() if not t1_arr.empty else 0
    t1_zt = (t1_arr >= 9.5).sum() if not t1_arr.empty else 0
    print(f"\n📅 {date} ({len(sub)}只一字板 | T+1均{t1_avg:+.2f}% | {t1_zt}只续板)")
    for _, r in sub.iterrows():
        def fmt(p):
            if p is None or (isinstance(p, float) and np.isnan(p)): return '  N/A  '
            return f"{p:+6.2f}%"
        boards = '★' * r['board']
        t1s = '📮' if (r['T+1_pct'] is not None and not np.isnan(r['T+1_pct']) and r['T+1_pct'] >= 9.5) else ''
        print(f"  {r['name']:<8} {boards}{r['board']}板[{r['industry'][:4]}] "
              f"T+1={fmt(r['T+1_pct'])}{t1s} "
              f"T+2={fmt(r['T+2_pct'])} "
              f"T+3={fmt(r['T+3_pct'])} "
              f"T+4={fmt(r['T+4_pct'])} "
              f"T+5={fmt(r['T+5_pct'])}")

# ===================== 核心规律总结 =====================
print(f"\n{'='*70}")
print("🔍 核心规律总结")
print("="*70)

# 1. 一字板次日溢价
t1_arr = yzb_df['T+1_pct'].dropna()
print(f"\n1. 一字板次日（T+1）平均涨幅: {t1_arr.mean():+.2f}%")
print(f"   上涨概率: {(t1_arr > 0).mean()*100:.1f}%")
print(f"   继续涨停概率: {(t1_arr >= 9.5).mean()*100:.1f}%")

# 2. 连板 vs 首板
one_board = yzb_df[yzb_df['board'] == 1]['T+1_pct'].dropna()
multi_board = yzb_df[yzb_df['board'] >= 2]['T+1_pct'].dropna()
if len(one_board) > 0 and len(multi_board) > 0:
    print(f"\n2. 一字板次日溢价对比:")
    print(f"   首板（1板）: {one_board.mean():+.2f}% (n={len(one_board)})")
    print(f"   连板（2板+）: {multi_board.mean():+.2f}% (n={len(multi_board)})")
    print(f"   结论: {'连板一字板次日溢价更高' if multi_board.mean() > one_board.mean() else '首板一字板次日溢价更高'}")

# 3. 后续各天胜率衰减
print(f"\n3. 后续各天继续上涨概率（从T+1到T+5）:")
for p in periods:
    col = f'{p}_pct'
    arr = yzb_df[col].dropna()
    if len(arr) > 0:
        win = (arr > 0).mean() * 100
        zt = (arr >= 9.5).mean() * 100
        print(f"   {p}: 上涨{(win):.1f}% | 涨停{(zt):.1f}%")

# 4. 哪些题材T+1表现最好
print(f"\n4. T+1表现最好的题材（样本≥3）:")
for ind, count, avg_t1 in industry_avg[:5]:
    print(f"   {ind}: {count}只, 均{avg_t1:+.2f}%")

# 保存结果
yzb_df.to_csv('/home/administrator/xiaoGua_knowledge/stock/yiziban_detail.csv', index=False, encoding='utf-8-sig')
print(f"\n✅ 明细已保存到 yiziban_detail.csv")
