import baostock as bs
import pandas as pd

bs.login()
rs = bs.query_history_k_data_plus('sz.000925',
    'date,open,high,low,close,volume,amount,pctChg',
    start_date='2026-04-01', end_date='2026-05-12',
    frequency='d', adjustflag='1')
data = []
while rs.error_code == '0' and rs.next():
    data.append(rs.get_row_data())
df = pd.DataFrame(data, columns=rs.fields)
for c in ['open','high','low','close','volume','amount','pctChg']:
    df[c] = pd.to_numeric(df[c], errors='coerce')
df['ma13'] = df['close'].rolling(13).mean()
df['ma50'] = df['close'].rolling(50).mean()
df['ma5'] = df['close'].rolling(5).mean()
df['is_zt'] = (df['pctChg'] > 9.5) & (abs(df['close'] - df['high']) < 0.01)
print('众合科技 日K（20260401~20260512）')
for _, r in df.iterrows():
    zt = '🚀' if r['is_zt'] else ''
    ma13 = f"{r['ma13']:.2f}" if pd.notna(r['ma13']) else 'N/A'
    ma50 = f"{r['ma50']:.2f}" if pd.notna(r['ma50']) else 'N/A'
    pct13 = f"{((r['close']-r['ma13'])/r['ma13']*100):+.2f}%" if pd.notna(r['ma13']) else ''
    pct50 = f"{((r['close']-r['ma50'])/r['ma50']*100):+.2f}%" if pd.notna(r['ma50']) else ''
    print(f"{r['date']} 收:{r['close']:.3f} MA13:{ma13}({pct13}) MA50:{ma50}({pct50}) {zt}")
bs.logout()