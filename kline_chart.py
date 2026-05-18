# -*- coding: utf-8 -*-
"""
K线图生成器 - TradingView风格
用法: python kline_chart.py sz.002081
"""

import sys
import os
import baostock as bs
import pandas as pd
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.patches as patches
from datetime import datetime, timedelta
import requests

# 中文字体 - 优先用系统自带的中文字体
import matplotlib.font_manager as fm
# 尝试找中文字体
chinese_fonts = []
for f in fm.fontManager.ttflist:
    if 'Noto' in f.name and ('CJK' in f.name or 'SC' in f.name or 'TC' in f.name):
        chinese_fonts.append(f.fname)
    elif 'WenQuanYi' in f.name:
        chinese_fonts.append(f.fname)
    elif 'Droid Sans Fallback' in f.name:
        chinese_fonts.append(f.fname)

if chinese_fonts:
    plt.rcParams['font.sans-serif'] = [chinese_fonts[0]] + plt.rcParams['font.sans-serif']
    print(f"使用字体: {chinese_fonts[0]}")
else:
    print("警告: 未找到中文字体，标签将使用英文")
    # 用英文替代
    LABEL_MA5 = 'MA5'
    LABEL_MA10 = 'MA10'
    LABEL_MA20 = 'MA20'
    LABEL_MA60 = 'MA60'
    LABEL_VOL = 'Volume(10k)'

plt.rcParams['axes.unicode_minus'] = False


def get_kline_data(code, days=60):
    """获取K线数据"""
    bs.login()
    try:
        end_date = datetime.now().strftime('%Y-%m-%d')
        start_date = (datetime.now() - timedelta(days=days)).strftime('%Y-%m-%d')
        
        rs = bs.query_history_k_data_plus(
            code,
            'date,open,high,low,close,volume,pctChg',
            start_date=start_date,
            end_date=end_date,
            frequency='d',
            adjustflag='3'
        )
        
        data = []
        while rs.error_code == '0' and rs.next():
            data.append(rs.get_row_data())
        
        if not data:
            return None
        
        df = pd.DataFrame(data, columns=rs.fields)
        for col in ['open', 'high', 'low', 'close', 'volume', 'pctChg']:
            df[col] = pd.to_numeric(df[col], errors='coerce')
        
        return df
    finally:
        bs.logout()


def draw_kline_chart(df, stock_name, code, save_path):
    """画K线图 - TradingView风格"""
    
    # 取最近60天数据
    df = df.tail(60).reset_index(drop=True)
    
    # 计算均线
    df['ma5'] = df['close'].rolling(5).mean()
    df['ma10'] = df['close'].rolling(10).mean()
    df['ma20'] = df['close'].rolling(20).mean()
    df['ma60'] = df['close'].rolling(60).mean()
    
    # 创建图表
    fig, (ax_main, ax_vol) = plt.subplots(2, 1, figsize=(16, 10), 
                                           gridspec_kw={'height_ratios': [3, 1]},
                                           facecolor='#131722')
    
    # 设置颜色（TradingView暗色主题）
    bg_color = '#131722'
    grid_color = '#1e222d'
    text_color = '#d1d4dc'
    up_color = '#26a69a'  # 绿色（上涨）
    down_color = '#ef5350'  # 红色（下跌）
    
    for ax in [ax_main, ax_vol]:
        ax.set_facecolor(bg_color)
        ax.tick_params(colors=text_color)
        ax.spines['top'].set_color(grid_color)
        ax.spines['bottom'].set_color(grid_color)
        ax.spines['left'].set_color(grid_color)
        ax.spines['right'].set_color(grid_color)
        ax.grid(color=grid_color, linestyle='-', linewidth=0.5)
    
    # 绘制K线
    width = 0.6
    for i, row in df.iterrows():
        open_p = row['open']
        close_p = row['close']
        high_p = row['high']
        low_p = row['low']
        
        if close_p >= open_p:
            color = up_color
            body_bottom = open_p
            body_height = close_p - open_p
        else:
            color = down_color
            body_bottom = close_p
            body_height = open_p - close_p
        
        # 影线
        ax_main.plot([i, i], [low_p, high_p], color=color, linewidth=0.8)
        
        # 实体
        if body_height == 0:
            body_height = 0.001
        
        rect = patches.Rectangle((i - width/2, body_bottom), width, body_height,
                                  linewidth=0.8, edgecolor=color, facecolor=color)
        ax_main.add_patch(rect)
    
    # 绘制均线
    ax_main.plot(df['ma5'].values, color='#2196F3', linewidth=1.2, label='MA5')
    ax_main.plot(df['ma10'].values, color='#FFC107', linewidth=1.2, label='MA10')
    ax_main.plot(df['ma20'].values, color='#9C27B0', linewidth=1.2, label='MA20')
    ax_main.plot(df['ma60'].values, color='#00BCD4', linewidth=1.2, label='MA60')
    
    # MA标签
    last_ma5 = df['ma5'].iloc[-1]
    last_ma10 = df['ma10'].iloc[-1]
    last_ma20 = df['ma20'].iloc[-1]
    last_close = df['close'].iloc[-1]
    last_pct = df['pctChg'].iloc[-1]
    
    # 标题 - 用股票代码代替中文名
    pct_color = up_color if last_pct >= 0 else down_color
    pct_str = f'{last_pct:+.2f}%'
    
    # 股票名转拼音
    name_map = {
        '金螳螂': 'JTL', '大唐发电': 'DTFG', '泰晶科技': 'TJKJ',
        '通鼎互联': 'TDHL', '大业股份': 'DYGF', '众合科技': 'ZHKJ',
        '博云新材': 'BYXC', '水发燃气': 'SFRQ', '中闽能源': 'ZMNY',
        '永杉锂业': 'YSLY', '宝光股份': 'BGGF'
    }
    display_name = name_map.get(stock_name, stock_name)
    
    ax_main.set_title(f'{display_name} ({code})  KLINE  {last_close:.2f}  {pct_str}', 
                      color=text_color, fontsize=14, fontweight='bold', pad=10)
    
    # MA数值显示
    ma_text = f'MA5: {last_ma5:.2f}  MA10: {last_ma10:.2f}  MA20: {last_ma20:.2f}'
    ax_main.text(0.02, 0.98, ma_text, transform=ax_main.transAxes, 
                 color=text_color, fontsize=9, verticalalignment='top',
                 bbox=dict(boxstyle='round', facecolor=bg_color, alpha=0.8))
    
    # 成交量柱状图
    colors = [up_color if df['close'].iloc[i] >= df['open'].iloc[i] else down_color 
              for i in range(len(df))]
    ax_vol.bar(range(len(df)), df['volume'].values / 10000, color=colors, width=0.8)
    ax_vol.set_ylabel('Vol(10k)', color=text_color, fontsize=9)
    ax_vol.set_xticks([])
    
    # X轴日期
    date_ticks = df['date'].values
    tick_positions = list(range(0, len(df), 10))
    ax_main.set_xticks(tick_positions)
    ax_main.set_xticklabels([str(date_ticks[i])[:10] for i in tick_positions], 
                             color=text_color, fontsize=8, rotation=45)
    
    # 图例
    ax_main.legend(loc='upper right', facecolor=bg_color, labelcolor=text_color, fontsize=8)
    
    # 移除X轴刻度（成交量用相同的X轴）
    ax_vol.set_xticks([])
    
    plt.tight_layout()
    plt.savefig(save_path, dpi=80, facecolor=bg_color, edgecolor='none', 
                bbox_inches='tight', pad_inches=0.3)
    plt.close()
    
    return save_path


def main():
    if len(sys.argv) < 2:
        print("用法: python kline_chart.py sz.002081 [股票名]")
        sys.exit(1)
    
    code = sys.argv[1]
    stock_name = sys.argv[2] if len(sys.argv) > 2 else code
    
    print(f"正在获取 {stock_name}({code}) K线数据...")
    df = get_kline_data(code)
    
    if df is None or df.empty:
        print("获取数据失败")
        sys.exit(1)
    
    print(f"数据获取成功，共 {len(df)} 条记录")
    
    # 保存路径
    save_dir = '/tmp'
    filename = f'kline_{code.replace(".", "_")}.png'
    save_path = os.path.join(save_dir, filename)
    
    print("正在绘制K线图...")
    draw_kline_chart(df, stock_name, code, save_path)
    
    print(f"K线图已保存: {save_path}")
    return save_path


if __name__ == '__main__':
    main()
