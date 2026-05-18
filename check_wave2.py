import akshare as ak
import pandas as pd
import warnings
warnings.filterwarnings('ignore')

stocks = [
    ('002081', '金螳螂'),
    ('002297', '博云新材'),
    ('603318', '水发燃气'),
    ('603017', '中衡设计'),
    ('603773', '沃格光电'),
    ('603178', '圣龙股份'),
    ('600156', '华升股份'),
    ('600396', '华电辽能'),
    ('600726', '华电能源'),
    ('000062', '深圳华强'),
    ('603738', '泰晶科技'),
    ('002192', '融捷股份'),
]

for code, name in stocks:
    try:
        df = ak.stock_zh_a_hist(symbol=code, period='daily',
                                start_date='20260401', end_date='20260510', adjust='')
        df['日期'] = df['日期'].astype(str)
        df = df[(df['日期'] >= '2026-04-01') & (df['日期'] <= '2026-05-10')]
        zt = df[df['涨跌幅'] >= 9.9]
        zt_dates = zt['日期'].tolist()
        max_rise = df['涨跌幅'].max()
        print(f'{name}({code}): 区间最大涨幅+{max_rise:.0f}%, 涨停日:{zt_dates}')
    except Exception as e:
        print(f'{name}({code}): 错误 {str(e)[:60]}')