import pandas as pd
import warnings
warnings.filterwarnings('ignore')

df = pd.read_csv('april_zt_data/all_april_zt.csv')
df['日期'] = df['日期'].astype(str)

all_trading_days = sorted(df['日期'].unique())
print(f"有涨停数据交易日: {all_trading_days}\n")

# ====== 第一步：找每天的2板股 ======
print('='*80)
print('第一步：每天的连板2股（连板数=2）')
print('='*80)

lb2_daily = df[df['连板数'] == 2].copy()
lb2_daily = lb2_daily.sort_values(['日期','成交额'], ascending=[True, False])

for day in all_trading_days:
    day_df = lb2_daily[lb2_daily['日期'] == day]
    if len(day_df) > 0:
        print(f"\n{day} 2板股({len(day_df)}只):")
        for _, r in day_df.iterrows():
            print(f"  {r['名称']}({r['代码']}) | 行业:{r['所属行业']} | 成交额{r['成交额']/1e8:.1f}亿 | 首次封板{r['首次封板时间']}")

# ====== 第二步：找同板块双2板（确认主线） ======
print('\n' + '='*80)
print('第二步：同板块双2板（确认主线题材）')
print('='*80)

sector_lb2 = lb2_daily.groupby(['日期','所属行业']).agg(
    count_2board=('代码','count'),
    names=('名称', lambda x: ' / '.join(x.tolist()))
).reset_index()

sector_lb2 = sector_lb2[sector_lb2['count_2board'] >= 2].sort_values(['日期','count_2board'], ascending=[True, False])

print('\n双2板确认主线日期:')
if len(sector_lb2) == 0:
    print('  （4月份无同板块双2板）')
for _, r in sector_lb2.iterrows():
    print(f"  {r['日期']} | {r['所属行业']} | {r['count_2board']}只2板 | {r['names']}")

# ====== 第三步：找每天的3板股 ======
print('\n' + '='*80)
print('第三步：每天3板股详情（三板PK）')
print('='*80)

lb3_daily = df[df['连板数'] >= 3].copy()
lb3_daily = lb3_daily.sort_values(['日期','成交额'], ascending=[True, False])

for day in all_trading_days:
    day_df = lb3_daily[lb3_daily['日期'] == day]
    if len(day_df) > 0:
        print(f"\n{day} 3板+股({len(day_df)}只):")
        for _, r in day_df.iterrows():
            print(f"  {r['名称']}({r['代码']}) | {int(r['连板数'])}板 | 行业:{r['所属行业']} | 成交额{r['成交额']/1e8:.1f}亿 | 首次封板{r['首次封板时间']}")

# ====== 第四步：板块梯队统计 ======
print('\n' + '='*80)
print('第四步：板块梯队（按涨停次数排序）')
print('='*80)

sector_stats = df.groupby('所属行业').agg(
    count=('代码','count'),
    stocks=('代码','nunique'),
    total_cje=('成交额','sum'),
    max_board=('连板数','max')
).reset_index().sort_values('count', ascending=False)

print(f"\n{'行业':<12} {'涨停':>5} {'股票':>5} {'最大板':>5} {'总成交额(亿)':>12}")
print('-'*45)
for _, r in sector_stats.iterrows():
    if r['count'] >= 3:
        print(f"{r['所属行业']:<12} {r['count']:>5} {r['stocks']:>5} {int(r['max_board']):>5} {r['total_cje']/1e8:>12.1f}")

# ====== 第五步：重点板块详细分析 ======
print('\n' + '='*80)
print('第五步：重点板块详细梯队')
print('='*80)

key_sectors = ['电力', '装修装饰', '航空装备', '燃气Ⅱ', '光学光电', '电池', '专用设备', '工程咨询', '消费电子']

for sector in key_sectors:
    sector_df = df[df['所属行业'] == sector].sort_values('日期')
    stocks_in_sector = sector_df['代码'].unique()
    
    if len(stocks_in_sector) == 0:
        continue
    
    print(f"\n{'='*60}")
    print(f"【{sector}】涨停股票: {len(stocks_in_sector)}只")
    print(f"{'='*60}")
    
    for code in stocks_in_sector:
        stock_df = sector_df[sector_df['代码'] == code].sort_values('日期')
        name = stock_df['名称'].iloc[0]
        max_board = int(stock_df['连板数'].max())
        
        dates = stock_df['日期'].tolist()
        boards = stock_df['连板数'].tolist()
        cjes = [f"{c/1e8:.1f}亿" for c in stock_df['成交额'].tolist()]
        
        board_strs = []
        for d, b, c in zip(dates, boards, cjes):
            b_mark = ' ←MAX' if int(b) == max_board else ''
            board_strs.append(f"{d}({int(b)}板/{c}){b_mark}")
        
        status = '✅' if max_board >= 3 else '  '
        print(f"  {status} {name}({code}): {' | '.join(board_strs)}")

# ====== 第六步：三板PK ======
print('\n' + '='*80)
print('第六步：三板PK分析')
print('='*80)

for day in all_trading_days:
    day_df = lb3_daily[lb3_daily['日期'] == day]
    if len(day_df) >= 2:
        print(f"\n{day} 三板PK（{len(day_df)}只同时3板+）:")
        day_df_sorted = day_df.sort_values('成交额', ascending=False)
        for i, (_, r) in enumerate(day_df_sorted.iterrows()):
            pk_mark = '🏆龙头' if i == 0 else '  跟风'
            print(f"  {pk_mark} {r['名称']}({r['代码']}) | {int(r['连板数'])}板 | 行业:{r['所属行业']} | 成交额{r['成交额']/1e8:.1f}亿 | 首次封板{r['首次封板时间']}")
        
        sectors = day_df_sorted['所属行业'].unique()
        if len(sectors) == 1:
            print(f"  → 同一板块({sectors[0]})双3板，确认主线地位！")
        else:
            print(f"  → 不同板块：{' / '.join(sectors)}")

print('\n')
