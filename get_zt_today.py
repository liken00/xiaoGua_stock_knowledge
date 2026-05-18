import akshare as ak
import pandas as pd
from datetime import datetime
import warnings
warnings.filterwarnings('ignore')

today = datetime.now().strftime('%Y%m%d')
print(f"日期: {today}")

try:
    df = ak.stock_zt_pool_em(date=today)
    print(f"涨停数量: {len(df)}")
    print("列名:", df.columns.tolist())
    print()
    print(df.to_string())
except Exception as e:
    print(f"Error: {e}")
