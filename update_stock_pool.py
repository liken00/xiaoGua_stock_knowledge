#!/usr/bin/env python3
"""
每日股票池更新脚本
运行时间：收盘后（15:00之后）
功能：
  1. 获取当日涨停数据
  2. 分析双二板及以上板块
  3. 更新股票池文件
  4. 输出复盘报告
"""

import akshare as ak
import pandas as pd
import datetime
import os
from datetime import timedelta

# 路径配置
SAVE_DIR = '/home/administrator/xiaoGua_knowledge/stock/april_zt_data'
POOL_FILE = '/home/administrator/xiaoGua_knowledge/stock/stock_pool.md'

def get_today_zt():
    """获取今日涨停数据"""
    today = datetime.datetime.now().strftime('%Y%m%d')
    try:
        df = ak.stock_zt_pool_em(date=today)
        return df
    except Exception as e:
        print(f"获取涨停数据失败: {e}")
        return None

def find_dual_2board(df):
    """找出双二板及以上板块"""
    if df is None or len(df) == 0:
        return []
    
    # 筛选连板数>=2的股票
    df_2plus = df[df['连板数'] >= 2].copy()
    
    # 按行业统计
    sector_stats = df_2plus.groupby('所属行业').agg({
        '名称': lambda x: list(x),
        '连板数': ['max', 'count'],
        '成交额': 'max'
    }).reset_index()
    
    sector_stats.columns = ['板块', '股票列表', '最高板', '数量', '最大成交额']
    
    # 筛选双二板（同一板块有2只以上2板+）
    dual_2board = sector_stats[sector_stats['数量'] >= 2].sort_values('最高板', ascending=False)
    
    return dual_2board

def format_report(date_str, df, dual_sectors):
    """生成复盘报告"""
    report = []
    report.append(f"# 每日复盘 {date_str}")
    report.append("")
    report.append(f"## 今日涨停总数: {len(df)}")
    report.append("")
    
    if len(dual_sectors) > 0:
        report.append("## 双二板及以上板块")
        report.append("")
        for _, row in dual_sectors.iterrows():
            stocks = ', '.join(row['股票列表'])
            amount = row['最大成交额'] / 1e8  # 转为亿
            report.append(f"- **{row['板块']}** ({row['数量']}只, 最高{row['最高板']}板, 最大成交额{amount:.1f}亿)")
            report.append(f"  股票: {stocks}")
        report.append("")
    
    # 3板以上股票
    df_3plus = df[df['连板数'] >= 3].sort_values('连板数', ascending=False)
    if len(df_3plus) > 0:
        report.append("## 3板以上股票")
        report.append("")
        for _, row in df_3plus.iterrows():
            amount = row['成交额'] / 1e8
            report.append(f"- {row['名称']} {row['连板数']}板 | {row['所属行业']} | {amount:.1f}亿")
        report.append("")
    
    return '\n'.join(report)

def update_pool(df, dual_sectors):
    """更新股票池"""
    # 读取现有股票池
    existing_stocks = {}
    if os.path.exists(POOL_FILE):
        with open(POOL_FILE, 'r', encoding='utf-8') as f:
            content = f.read()
            # 简单解析现有股票（跳过标题和空行）
            for line in content.split('\n'):
                if '|' in line and not line.startswith('#'):
                    parts = [p.strip() for p in line.split('|')]
                    if len(parts) >= 4:
                        stock_name = parts[0].strip()
                        sector = parts[1].strip()
                        current_board = parts[3].strip()
                        existing_stocks[stock_name] = {
                            'sector': sector,
                            'board': current_board,
                            'status': parts[4].strip() if len(parts) > 4 else '追踪中'
                        }
    
    # 添加新发现的双二板板块股票
    new_stocks = []
    for _, row in dual_sectors.iterrows():
        for stock in row['股票列表']:
            if stock not in existing_stocks:
                new_stocks.append({
                    'name': stock,
                    'sector': row['板块'],
                    'board': f"{row['最高板']}板",
                    'status': '追踪中'
                })
    
    # 检查今日涨停中是否有更高板数的股票
    for _, row in df.iterrows():
        name = row['名称']
        if name in existing_stocks:
            # 更新连板数
            existing_stocks[name]['board'] = f"{row['连板数']}板"
    
    return existing_stocks, new_stocks

def save_pool(stocks_dict, new_stocks):
    """保存股票池"""
    lines = []
    lines.append("# 股票池 - 双二板及以上追踪")
    lines.append(f"# 更新时间: {datetime.datetime.now().strftime('%Y-%m-%d %H:%M')}")
    lines.append("# 格式：股票名 | 板块 | 首板日期 | 当前连板数 | 状态 | 备注")
    lines.append("")
    
    # 按板块分组
    by_sector = {}
    for name, info in stocks_dict.items():
        sector = info['sector']
        if sector not in by_sector:
            by_sector[sector] = []
        by_sector[sector].append((name, info))
    
    for sector in sorted(by_sector.keys()):
        lines.append(f"# ===== {sector} =====")
        for name, info in by_sector[sector]:
            lines.append(f"{name} | {info['sector']} | | {info['board']} | {info['status']} |")
        lines.append("")
    
    with open(POOL_FILE, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines))

def main():
    print(f"=== 每日股票池更新 {datetime.datetime.now().strftime('%Y-%m-%d %H:%M')} ===\n")
    
    # 获取今日数据
    df = get_today_zt()
    if df is None:
        print("无法获取数据，退出")
        return
    
    print(f"今日涨停: {len(df)}只")
    
    # 分析双二板板块
    dual_sectors = find_dual_2board(df)
    print(f"双二板板块: {len(dual_sectors)}个")
    
    for _, row in dual_sectors.iterrows():
        print(f"  - {row['板块']}: {row['股票列表']}")
    
    # 生成报告
    date_str = datetime.datetime.now().strftime('%Y-%m-%d')
    report = format_report(date_str, df, dual_sectors)
    print("\n" + report)
    
    # 更新股票池
    existing, new = update_pool(df, dual_sectors)
    print(f"\n股票池更新: 现有{len(existing)}只, 新增{len(new)}只")
    
    if new:
        print("新增股票:")
        for s in new:
            print(f"  + {s['name']} ({s['sector']})")
    
    save_pool(existing, new)
    print(f"\n股票池已保存到: {POOL_FILE}")
    
    # 保存今日数据
    today_str = datetime.datetime.now().strftime('%Y%m%d')
    csv_path = f"{SAVE_DIR}/{today_str}.csv"
    df.to_csv(csv_path, index=False)
    print(f"今日数据已保存到: {csv_path}")

if __name__ == '__main__':
    main()