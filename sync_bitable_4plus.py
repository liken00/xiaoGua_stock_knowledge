#!/usr/bin/env python3
"""
20交易日≥4板+破板收集器（一次性运行）
- 近20交易日，扫描 stock_zt_pool_previous_em
- 筛选：昨日连板数 >= 4（= 今天5板+）OR 今日破板
- 入库到飞书多维表格（去重）
"""

import json, urllib.request, urllib.error, os, time
from datetime import datetime, timedelta
import akshare as ak
import pandas as pd

# ============ 飞书配置 ============
FEISHU_APP_ID     = os.environ.get("FEISHU_APP_ID", "cli_a9671601f4b81cc7")
FEISHU_APP_SECRET = os.environ.get("FEISHU_APP_SECRET", "buVdJbznz9tEEJ6B6Dnujcag7U4sZs6d")
APP_TOKEN         = "FkP0biq7jaLzbVs5JXTcBxATnVh"
TABLE_ID          = "tblNOFdTgdo7Oico"

# 20个交易日的日期列表（跳过周末）
TRADE_DATES = []
d = datetime.now()
while len(TRADE_DATES) < 25:
    if d.weekday() < 5:
        TRADE_DATES.append(d.strftime('%Y%m%d'))
    d -= timedelta(days=1)

# ============ Token管理 ============
_token_cache = {"token": None, "expire": 0}

def get_token():
    now = time.time()
    if _token_cache["token"] and now < _token_cache["expire"] - 60:
        return _token_cache["token"]
    data = json.dumps({"app_id": FEISHU_APP_ID, "app_secret": FEISHU_APP_SECRET}).encode()
    req = urllib.request.Request(
        "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal",
        data=data, headers={"Content-Type": "application/json"}
    )
    resp = json.loads(urllib.request.urlopen(req).read())
    if resp.get("code") != 0:
        raise Exception(f"Token error: {resp}")
    _token_cache["token"] = resp["tenant_access_token"]
    _token_cache["expire"] = now + resp.get("expire", 7200)
    return _token_cache["token"]

def api_call(method, path, payload=None, params=None):
    token = get_token()
    url = f"https://open.feishu.cn/open-apis{path}"
    if params:
        url += "?" + "&".join(f"{k}={v}" for k, v in params.items())
    data = json.dumps(payload).encode() if payload else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json"
    })
    try:
        resp = json.loads(urllib.request.urlopen(req).read())
        if resp.get("code") != 0 and resp.get("code") != 99991672:
            print(f"    API error {resp.get('code')}: {resp.get('msg')}")
        return resp
    except urllib.error.HTTPError as e:
        body = e.read().decode()
        print(f"    HTTP {e.code}: {body[:300]}")
        return {"code": e.code, "msg": body[:200]}

# ============ 飞书记录读写 ============
def get_all_records():
    records = []
    page_token = None
    while True:
        params = {"page_size": 500}
        if page_token:
            params["page_token"] = page_token
        resp = api_call("GET",
            f"/bitable/v1/apps/{APP_TOKEN}/tables/{TABLE_ID}/records",
            params=params)
        if not resp or resp.get("code") != 0:
            break
        items = resp["data"].get("items", [])
        records.extend(items)
        page_token = resp["data"].get("page_token")
        if not page_token:
            break
    return records

def create_record(fields):
    return api_call("POST",
        f"/bitable/v1/apps/{APP_TOKEN}/tables/{TABLE_ID}/records",
        payload={"fields": fields})

# ============ 获取近20日≥4板数据 ============
def scan_20day_4plus():
    """
    扫描近20交易日，返回：
    {
        'sz000925': {
            'code': '000925', 'name': '众合科技',
            'boards': 5,         # 昨日连板数（最高）
            'zt_date': '20260512', # 在哪天走出4板+
            'broken': False,      # 是否破板
            'close': 10.76,       # 当日收盘价
            'industry': '算力'
        }
    }
    """
    results = {}  # code -> stock info

    for check_date in TRADE_DATES[:20]:
        print(f"\n  扫描 {check_date}...")
        try:
            df = ak.stock_zt_pool_previous_em(date=check_date)
            if df is None or df.empty:
                print(f"    无数据")
                continue
            if '昨日连板数' not in df.columns:
                print(f"    缺少'昨日连板数'列: {df.columns.tolist()}")
                continue

            # 找出昨日连板数 >= 4 的股票
            board4_plus = df[df['昨日连板数'] >= 4].copy()
            print(f"    昨日连板数≥4: {len(board4_plus)} 只")

            for _, row in board4_plus.iterrows():
                code_raw = str(row['代码']).strip()
                name = str(row['名称']).strip()
                boards = int(row['昨日连板数'])  # 昨日连板数
                industry = str(row.get('所属行业', '')).strip()

                # 判断是否破板：今日收盘涨幅<10% or 没涨停
                close_today = float(row.get('收盘价', 0))
                pct_chg = float(row.get('涨跌幅', 0))
                is_broken = (pct_chg < 9.5) or (close_today < 10.0)  # 没涨停

                # 股票链接
                if code_raw.startswith('6') or code_raw.startswith('8') or code_raw.startswith('9'):
                    url = f"https://quote.eastmoney.com/sh{code_raw}.html"
                    code_full = code_raw
                else:
                    url = f"https://quote.eastmoney.com/sz{code_raw}.html"
                    code_full = code_raw

                # 只保留code作为key，去重（同一股票多日出现，保留最高板数那次）
                if code_raw not in results or results[code_raw]['boards'] < boards:
                    results[code_raw] = {
                        'code': code_raw,
                        'name': name,
                        'boards': boards,       # 昨日连板数（入表时+1=实际连板数）
                        'zt_date': check_date,
                        'broken': is_broken,
                        'close': close_today,
                        'industry': industry,
                        'url': url,
                        'pct_chg': pct_chg,
                    }

                print(f"    {'⚠️破板' if is_broken else '✅涨停'} {name}({code_raw}) 昨日{boards}板 今日{pct_chg:.1f}%")

            time.sleep(0.3)
        except Exception as e:
            print(f"    异常: {e}")
            continue

    return results

# ============ 新浪日K（MA5/MA10） ============
def get_ma_price(code):
    c = code.strip()
    sc = f"sh{c}" if c.startswith("6") or c.startswith("8") or c.startswith("9") else f"sz{c}"
    url = (f"https://money.finance.sina.com.cn/quotes_service/api/json_v2.php"
           f"/CN_MarketData.getKLineData?symbol={sc}&scale=240&ma=5,10&datalen=45")
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0", "Referer": "https://finance.sina.com.cn"
    })
    try:
        resp = urllib.request.urlopen(req, timeout=8)
        rows = json.loads(resp.read().decode("utf-8"))
        if not rows:
            return None, None, None, None
        r = rows[-1]
        return (
            round(float(r["ma_price5"]), 2),
            round(float(r["ma_price10"]), 2),
            round(float(r["close"]), 2),
            r.get("day", "")
        )
    except Exception:
        return None, None, None, None

# ============ AI分析 ============
def generate_ai_analysis(name, boards, industry, close, ma5, ma10, hot_sectors):
    if not close or not ma5 or not ma10:
        return "⚠️ 数据获取失败，无法分析"

    parts = []
    matched = [s for s in hot_sectors if s in industry or industry in s]
    if matched:
        parts.append(f"✅ 热点：{matched[0]}")
    else:
        parts.append(f"📌 题材：{industry}")

    if close < ma5:
        pct = (ma5 - close) / ma5 * 100
        parts.append(f"📉 回调{pct:.1f}%，在MA5({ma5})下方")
    else:
        parts.append(f"📈 强势，在MA5({ma5})上方")

    # 实际连板数 = boards + 1
    actual = boards + 1
    prob = "强" if boards >= 5 else "中强" if boards >= 4 else "待观"
    parts.append(f"🔍 二波：{prob}（{actual}板）")

    if close > ma5:
        parts.append(f"✅ 持有，MA5上方安全")
    elif close > ma10:
        parts.append(f"⚠️ 持有，观察MA10({ma10})")
    else:
        parts.append(f"🚨 止损：跌破MA10({ma10})")

    tgt = round(close * 1.30, 2)
    parts.append(f"🎯 目标：{tgt}（{close}×130%）")

    text = " | ".join(parts)
    return text if len(text) <= 200 else text[:197] + "..."

# ============ 当日热点板块 ============
def get_hot_sectors():
    try:
        df = ak.stock_fund_flow_industry()
        df = df.sort_values("净额", ascending=False)
        return [str(row["行业"]).strip()
                for _, row in df.head(10).iterrows()
                if float(row.get("净额", 0)) > 0]
    except Exception:
        return []

# ============ 主流程 ============
def main():
    print(f"\n{'='*60}")
    print(f"20交易日≥4板+破板收集器  {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"{'='*60}\n")

    today = datetime.now()
    today_str = today.strftime("%Y%m%d")
    today_ts = int(today.timestamp() * 1000)

    # Step 1: 热点板块
    print("Step 1: 获取热点板块...")
    hot_sectors = get_hot_sectors()
    print(f"  {hot_sectors[:5]}")

    # Step 2: 扫描20日
    print("\nStep 2: 扫描近20交易日≥4板...")
    stock_map = scan_20day_4plus()
    print(f"\n  共找到 {len(stock_map)} 只≥4板（含破板）股票")

    # Step 3: 读取飞书现有记录（去重）
    print("\nStep 3: 读取飞书现有记录...")
    existing = get_all_records()
    existing_codes = set()
    for rec in existing:
        fields = rec.get("fields", {})
        code = str(fields.get("股票代码", "")).strip()
        if code:
            existing_codes.add(code)
    print(f"  现有 {len(existing_codes)} 只")

    # Step 4: 获取MA数据
    print("\nStep 4: 获取MA数据...")
    all_codes = list(stock_map.keys())
    ma_data = {}
    for code in all_codes:
        ma5, ma10, close, kdate = get_ma_price(code)
        ma_data[code] = {"ma5": ma5, "ma10": ma10, "close": close, "kdate": kdate}
        tag = "✓" if ma5 else "✗"
        print(f"  {tag} {code}: MA5={ma5} MA10={ma10} close={close}")
        time.sleep(0.12)

    # Step 5: 写入飞书
    print("\nStep 5: 写入飞书...")
    new_count = 0
    skip_count = 0

    for code, info in stock_map.items():
        if code in existing_codes:
            skip_count += 1
            print(f"  跳过 {info['name']}({code})，已在表中")
            continue

        # 实际连板数 = boards + 1（昨日连板数+1=今日连板）
        actual_boards = info['boards'] + 1
        tag_boards = f"{actual_boards}板✅" if not info['broken'] else f"{actual_boards}板⚠️破板"

        d = ma_data.get(code, {})
        ma5, ma10, close = d.get("ma5"), d.get("ma10"), d.get("close")
        hot_tags = ", ".join([s for s in hot_sectors if s in info['industry']])[:50]

        ai_text = generate_ai_analysis(
            info['name'], info['boards'],
            info['industry'], close, ma5, ma10, hot_sectors
        )

        # 把来源和破板信息注入AI分析
        ai_text_full = f"{ai_text} | 来源:{info['zt_date']} | {tag_boards}"

        fields = {
            "入表日期": today_ts,
            "股票名称": info['name'],
            "股票代码": code,
            "连板数": actual_boards,
            "板块题材": info['industry'],
            "入表后第N日": 0,
            "MA5均线": ma5,
            "MA10均线": ma10,
            "最新收盘价": close,
            "K线链接": {"link": info['url'], "text": info['name']},
            "AI分析建议": ai_text_full,
        }
        resp = create_record(fields)
        ok = resp and resp.get("code") == 0
        print(f"  {'✅' if ok else '✗'} {info['name']}({code}) {tag_boards} {info['zt_date']}")
        new_count += 1 if ok else 0
        time.sleep(0.3)

    print(f"\n  新增 {new_count} 只，跳过 {skip_count} 只（已存在）")
    print(f"\n✅ 完成！")

if __name__ == "__main__":
    main()