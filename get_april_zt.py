"""
获取2026年4月全月涨停数据
"""
import akshare as ak
import pandas as pd
from datetime import datetime, timedelta
import warnings
import time
import os

warnings.filterwarnings('ignore')

# 2026年4月交易日（根据日历推断）
trading_days = [
    "20260401", "20260402", "20260403",
    "20260406", "20260407", "20260408", "20260409", "20260410",
    "20260413", "20260414", "20260415", "20260416", "20260417",
    "20260420", "20260421", "20260422", "20260423", "20260424",
    "20260427", "20260428", "20260429", "20260430",
]

output_dir = "/home/administrator/xiaoGua_knowledge/stock/april_zt_data"
os.makedirs(output_dir, exist_ok=True)

all_data = []
failed_days = []

print(f"开始获取4月份涨停数据，共{len(trading_days)}个交易日...\n")

for i, day in enumerate(trading_days):
    try:
        print(f"[{i+1}/{len(trading_days)}] 获取 {day} ...", end=" ", flush=True)
        df = ak.stock_zt_pool_em(date=day)
        print(f"✓ {len(df)}只涨停")
        
        # 添加日期列
        df['日期'] = day
        
        # 保存单个文件
        df.to_csv(f"{output_dir}/{day}.csv", index=False, encoding='utf-8-sig')
        
        # 汇总
        all_data.append(df)
        
        time.sleep(0.5)  # 避免请求过快
        
    except Exception as e:
        print(f"✗ 失败: {e}")
        failed_days.append(day)

# 合并所有数据
print(f"\n合并数据...")
combined = pd.concat(all_data, ignore_index=True)
combined['日期'] = combined['日期'].astype(str)

# 保存合并文件
combined.to_csv(f"{output_dir}/all_april_zt.csv", index=False, encoding='utf-8-sig')

print(f"\n{'='*60}")
print(f"4月份涨停数据汇总")
print(f"{'='*60}")
print(f"总交易日: {len(trading_days) - len(failed_days)}/{len(trading_days)}")
print(f"总涨停次数: {len(combined)}")
print(f"去重后涨停股票数: {combined['代码'].nunique()}")
print(f"失败日期: {failed_days if failed_days else '无'}")
print(f"\n数据保存位置: {output_dir}/")

# 按日期统计
daily_stats = combined.groupby('日期').agg({
    '代码': 'count',
    '成交额': 'sum'
}).rename(columns={'代码': '涨停数', '成交额': '总成交额'})

daily_stats['总成交额(亿)'] = daily_stats['总成交额'] / 100000000
print(f"\n按日统计:")
print(daily_stats[['涨停数', '总成交额(亿)']].to_string())

# 按行业统计
print(f"\n按行业统计(涨停数TOP15):")
sector_stats = combined.groupby('所属行业').agg({
    '代码': 'count',
    '成交额': 'sum'
}).rename(columns={'代码': '涨停数', '成交额': '总成交额'})
sector_stats = sector_stats.sort_values('涨停数', ascending=False)
sector_stats['总成交额(亿)'] = sector_stats['总成交额'] / 100000000
print(sector_stats[['涨停数', '总成交额(亿)']].head(15).to_string())
