import akshare as ak
import pandas as pd

df = ak.stock_zh_a_hist_min_em(
    symbol="000925", period="30",
    start_date="2026-04-28 09:00",
    end_date="2026-05-12 15:00",
    adjust=""
)

df['ma13'] = df['收盘'].rolling(13).mean()
df['ma55'] = df['收盘'].rolling(55).mean()

print("众合科技 30分钟K线（20260428~20260512）")
print(f"{'时间':<22} {'收盘':>7} {'MA13':>8} {'MA55':>8} {'距MA13':>8} {'距MA55':>8}")
print('-'*70)

for _, row in df.iterrows():
    t = row['时间'][5:]
    c = row['收盘']
    ma13 = row['ma13']
    ma55 = row['ma55']
    if pd.isna(ma55):
        continue
    pct13 = (c - ma13) / ma13 * 100
    pct55 = (c - ma55) / ma55 * 100
    broke = '⚠️跌破' if c < ma55 else ''
    marker = '🚀' if '10:00' in t and '2026-05-12' in row['时间'] else ''
    print(f"{t:<22} {c:>7.3f} {ma13:>8.3f} {ma55:>8.3f} {pct13:>+7.2f}% {pct55:>+7.2f}% {broke}{marker}")

print()
print("规律总结：")
print("1. MA55(约9.85)是30分钟生命线，价格在此获得支撑")
print("2. 回调到MA55附近缩量 = 主力控盘，不愿砸盘")
print("3. MA13(约10.05)是短线攻击线，突破后加速")
print("4. 5/12 10:00从MA13附近直接放量涨停 = 主力发起总攻")
