import pandas as pd
import warnings
warnings.filterwarnings('ignore')

df = pd.read_csv('april_zt_data/all_april_zt.csv')
df['日期'] = df['日期'].astype(str)

# 3板以上的股票
lb3 = df.groupby(['代码','名称','所属行业']).agg(
    涨停次数=('日期','count'),
    总成交额=('成交额','sum'),
    日期列表=('日期', lambda x: sorted(x.tolist()))
).reset_index()

lb3 = lb3[lb3['涨停次数']>=3].sort_values('涨停次数', ascending=False)
print(f'3板以上股票共 {len(lb3)} 只\n')

def get_consecutive_segments(dates):
    dates_sorted = sorted(dates)
    segments = []
    current_seg = [dates_sorted[0]]
    for i in range(1, len(dates_sorted)):
        d1 = pd.to_datetime(dates_sorted[i-1])
        d2 = pd.to_datetime(dates_sorted[i])
        gap = (d2 - d1).days
        if gap <= 2:
            current_seg.append(dates_sorted[i])
        else:
            segments.append(current_seg)
            current_seg = [dates_sorted[i]]
    segments.append(current_seg)
    return segments

print('='*80)
print('3板+股票详细分析')
print('='*80)

all_trading_days = sorted(df['日期'].unique())

for _, row in lb3.iterrows():
    code = row['代码']
    name = row['名称']
    sector = row['所属行业']
    dates = sorted(row['日期列表'])
    total_cje = row['总成交额'] / 1e8
    segs = get_consecutive_segments(dates)
    
    for seg_idx, seg in enumerate(segs):
        if len(seg) >= 3:
            last_dt = pd.to_datetime(seg[-1])
            
            # 找下一个交易日
            next_trade_day = None
            for d in all_trading_days:
                if pd.to_datetime(d) > last_dt:
                    next_trade_day = d
                    break
            
            seg_df = df[(df['代码']==code) & (df['日期'].isin(seg))].sort_values('日期')
            
            print(f"\n{'='*60}")
            print(f"【{name}({code})】行业:{sector} | {len(seg)}板 | {seg[0]}~{seg[-1]}")
            print(f"{'='*60}")
            
            for _, r in seg_df.iterrows():
                lb_str = f"连板{r['连板数']}" if r['连板数'] > 1 else "首板"
                print(f"  {r['日期']} | {lb_str} | 成交额{r['成交额']/1e8:.1f}亿 | 首次封板{r['首次封板时间']}")
            
            if next_trade_day:
                next_day_df = df[(df['代码']==code) & (df['日期']==next_trade_day)]
                if len(next_day_df) > 0:
                    r2 = next_day_df.iloc[0]
                    lb2_str = f" | 连板{r2['连板数']}" if r2['连板数'] > 1 else ""
                    print(f"  {next_trade_day} | 断板后首日 | 涨跌幅{r2['涨跌幅']:.1f}%{lb2_str}")
