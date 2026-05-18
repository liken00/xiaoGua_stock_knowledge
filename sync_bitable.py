#!/usr/bin/env python3
"""
3板+股票监控 - 每日自动同步脚本
每天收盘后（15:30）运行：
1. 获取当天≥3板涨停股 → 写入飞书
2. 对表格内所有股票 → 更新MA5/MA10/收盘价 → 生成AI分析+热点题材
3. 删除超过40个交易日的记录
"""

import json, urllib.request, urllib.error, os, time
from datetime import datetime, timedelta
import akshare as ak
import pandas as pd

# ============ 飞书配置（啊瓜机器人） ============
FEISHU_APP_ID     = os.environ.get("FEISHU_APP_ID", "cli_a9671601f4b81cc7")
FEISHU_APP_SECRET = os.environ.get("FEISHU_APP_SECRET", "buVdJbznz9tEEJ6B6Dnujcag7U4sZs6d")
APP_TOKEN         = "FkP0biq7jaLzbVs5JXTcBxATnVh"
TABLE_ID          = "tblNOFdTgdo7Oico"

# ============ Token管理（避免并发冲突） ============
_token_cache = {"token": None, "expire": 0}

def get_token():
    """缓存token，5分钟内复用"""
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

# ============ 飞书 API（单token，避免并发冲突） ============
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

def get_all_records():
    """获取所有记录（含fields）"""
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
    """新增记录（用字段名字符串，不用field_id）"""
    return api_call("POST",
        f"/bitable/v1/apps/{APP_TOKEN}/tables/{TABLE_ID}/records",
        payload={"fields": fields})

def update_record(record_id, fields):
    """更新单条记录"""
    return api_call("PUT",
        f"/bitable/v1/apps/{APP_TOKEN}/tables/{TABLE_ID}/records/{record_id}",
        payload={"fields": fields})

def delete_record(record_id):
    return api_call("DELETE",
        f"/bitable/v1/apps/{APP_TOKEN}/tables/{TABLE_ID}/records/{record_id}")

# ============ 新浪日K（MA5/MA10/收盘价） ============
def get_sina_kline(code, datalen=45):
    """返回日K线列表，code如sz000925/sh600000"""
    c = code.strip()
    sc = f"sh{c}" if c.startswith("6") else f"sz{c}"
    url = (f"https://money.finance.sina.com.cn/quotes_service/api/json_v2.php"
           f"/CN_MarketData.getKLineData?symbol={sc}&scale=240&ma=5,10&datalen={datalen}")
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0", "Referer": "https://finance.sina.com.cn"
    })
    try:
        resp = urllib.request.urlopen(req, timeout=8)
        return json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        return []

def get_ma_price(code):
    """返回 (ma5, ma10, close, kline_date)"""
    rows = get_sina_kline(code, datalen=45)
    if not rows:
        return None, None, None, None
    r = rows[-1]
    return (
        round(float(r["ma_price5"]), 2),
        round(float(r["ma_price10"]), 2),
        round(float(r["close"]), 2),
        r.get("day", "")
    )

# ============ 当日热点板块 ============
def get_hot_sectors():
    try:
        df = ak.stock_fund_flow_industry()
        df = df.sort_values("净额", ascending=False)
        return [str(row["行业"]).strip()
                for _, row in df.head(10).iterrows()
                if float(row.get("净额", 0)) > 0]
    except Exception as e:
        print(f"  热点板块获取失败: {e}")
        return []

# ============ 涨停股获取（今日+近20日历史） ============
def get_zt_pool(date_str):
    """获取指定日期涨停股池（含连板数）"""
    try:
        df = ak.stock_zt_pool_em(date=date_str)
        if df is None or df.empty or len(df.columns) == 0:
            return []
        df["连板数"] = pd.to_numeric(df["连板数"], errors="coerce")
        return df
    except Exception as e:
        print(f"  ZT pool error {date_str}: {e}")
        return []

def get_zt_stocks(date_str):
    """今日涨停股中≥3板"""
    df = get_zt_pool(date_str)
    if df.empty:
        return []
    df = df[df["连板数"] >= 3].copy()
    results = []
    for _, row in df.iterrows():
        code = str(row.get("代码", "")).strip()
        name = str(row.get("名称", "")).strip()
        industry = str(row.get("所属行业", "")).strip()
        count = int(row.get("连板数", 0))
        if code and name:
            url = (f"https://quote.eastmoney.com/sz{code}.html"
                   if not code.startswith("6")
                   else f"https://quote.eastmoney.com/sh{code}.html")
            results.append({
                "code": code, "name": name,
                "boards": count, "industry": industry,
                "url": url
            })
    return results

def get_hist_4plus_stocks(trade_dates):
    """
    近20个交易日内出现过≥4板或4板破板的股票
    - ≥4板：当日连板数>=4
    - 4板破板：昨日连板数=4，今日不再是涨停（或不再是4板）
    """
    stocks_4plus = {}  # {code: {name, industry, first_date, max_boards}}

    for check_date in trade_dates:
        df = get_zt_pool(check_date)
        if not isinstance(df, pd.DataFrame) or df.empty:
            continue

        # --- ≥4板：今日连板数>=4 ---
        mask4 = df["连板数"] >= 4
        for _, row in df[mask4].iterrows():
            code = str(row["代码"]).strip()
            name = str(row["名称"]).strip()
            industry = str(row.get("所属行业", "")).strip()
            boards = int(row["连板数"])
            if code not in stocks_4plus:
                url = (f"https://quote.eastmoney.com/sz{code}.html"
                       if not code.startswith("6")
                       else f"https://quote.eastmoney.com/sh{code}.html")
                stocks_4plus[code] = {
                    "name": name, "industry": industry,
                    "first_date": check_date, "max_boards": boards,
                    "url": url
                }
            else:
                stocks_4plus[code]["max_boards"] = max(stocks_4plus[code]["max_boards"], boards)

        # --- 4板破板：昨日连板数=4，今日不再是≥4板 ---
        try:
            df_prev = ak.stock_zt_pool_previous_em(date=check_date)
            if df_prev is not None and not df_prev.empty and "昨日连板数" in df_prev.columns:
                df_prev["昨日连板数"] = pd.to_numeric(df_prev["昨日连板数"], errors="coerce")
                broke4 = df_prev[df_prev["昨日连板数"] == 4]
                still_4plus_codes = set(df[df["连板数"] >= 4]["代码"].astype(str).str.strip())
                for _, row in broke4.iterrows():
                    code = str(row["代码"]).strip()
                    if code in still_4plus_codes:
                        continue  # 今日仍是4板+不算破板
                    if code not in stocks_4plus:
                        name = str(row["名称"]).strip()
                        url = (f"https://quote.eastmoney.com/sz{code}.html"
                               if not code.startswith("6")
                               else f"https://quote.eastmoney.com/sh{code}.html")
                        stocks_4plus[code] = {
                            "name": name, "industry": str(row.get("所属行业", "")).strip(),
                            "first_date": check_date, "max_boards": 4,
                            "url": url, "broken": True
                        }
        except Exception:
            pass

    return stocks_4plus

# ============ 环境指数计算 =============
def get_env_index_snapshot(days_back=20):
    """
    统计近N天内走到5板的股票当前走势分布
    作为市场环境快照：⚠️A杀XX% / ✅二波XX% / 🔥一波流XX%
    """
    import time
    from datetime import datetime, timedelta
    
    # 1. 收集近days_back个交易日中有5板数据的日期
    trade_dates = []
    d = datetime.now()
    while len(trade_dates) < days_back + 5:
        if d.weekday() < 5:
            trade_dates.append(d.strftime('%Y%m%d'))
        d -= timedelta(days=1)
    
    board5_stocks = []  # [(code_raw, name, board5_date)]
    
    for check_date in trade_dates[:days_back]:
        try:
            df = ak.stock_zt_pool_previous_em(date=check_date)
            if df is None or df.empty or len(df.columns) == 0:
                continue
            if '昨日连板数' not in df.columns:
                continue
            
            # 昨日连板数=4 → 今天是5板
            board5 = df[df['昨日连板数'] >= 4]
            for _, row in board5.iterrows():
                code_raw = str(row['代码']).strip()
                name = str(row['名称']).strip()
                board5_date = datetime.strptime(check_date, '%Y%m%d').strftime('%Y-%m-%d')
                board5_stocks.append((code_raw, name, board5_date))
        except Exception:
            continue
    
    if not board5_stocks:
        return "⚠️ 数据不足，无法计算"
    
    # 2. 获取每只股票当前状态
    results = {'A杀': 0, '二波': 0, '一波流': 0}
    
    for code_raw, name, board5_date in board5_stocks:
        if code_raw.startswith('00') or code_raw.startswith('30'):
            symbol = f"sz{code_raw}"
        elif code_raw.startswith('60') or code_raw.startswith('68'):
            symbol = f"sh{code_raw}"
        else:
            continue
        
        url = (f"https://money.finance.sina.com.cn/quotes_service/api/json_v2.php"
               f"/CN_MarketData.getKLineData?symbol={symbol}&scale=240&ma=5,10&datalen=50")
        
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
            with urllib.request.urlopen(req, timeout=8) as resp:
                data = json.loads(resp.read().decode('utf-8'))
            
            if not data or len(data) < 3:
                continue
            
            # 找5板那天的收盘价
            board5_close = None
            for bar in reversed(data):
                if bar['day'][:10] == board5_date[:10]:
                    board5_close = float(bar['close'])
                    break
            
            if board5_close is None:
                board5_close = float(data[-1]['close'])
            
            latest_close = float(data[-1]['close'])
            pct_chg = (latest_close - board5_close) / board5_close * 100
            
            # 期间最低点（近20天）
            period_low = min(float(b['low']) for b in data[-20:] if float(b['low']) > 0)
            
            if pct_chg <= -10 or latest_close < board5_close * 0.9:
                cat = 'A杀'
            elif pct_chg >= 20 and period_low > board5_close * 0.85:
                cat = '一波流'
            else:
                cat = '二波'
            
            results[cat] += 1
            time.sleep(0.1)
        except Exception:
            continue
    
    total = results['A杀'] + results['二波'] + results['一波流']
    if total == 0:
        return "⚠️ 数据不足，无法计算"
    
    a_pct = results['A杀'] / total * 100
    w2_pct = results['二波'] / total * 100
    ow_pct = results['一波流'] / total * 100
    
    return f"⚠️A杀{a_pct:.0f}% / ✅二波{w2_pct:.0f}% / 🔥一波流{ow_pct:.0f}% ({total}样本)"


# ============ AI分析生成 ============
def generate_ai_analysis(name, boards, industry, close, ma5, ma10, hot_sectors, day_n):
    """生成简洁的AI分析建议（200字以内）"""
    if not close or not ma5 or not ma10:
        return "⚠️ 数据获取失败，无法分析"

    parts = []

    # 热点匹配
    matched = [s for s in hot_sectors if s in industry or industry in s]
    if matched:
        parts.append(f"✅ 热点：{matched[0]}")
    else:
        parts.append(f"📌 题材：{industry}")

    # 均线位置
    if close < ma5:
        pct = (ma5 - close) / ma5 * 100
        parts.append(f"📉 回调{(pct):.1f}%，在MA5({ma5})下方")
    else:
        parts.append(f"📈 强势，在MA5({ma5})上方")

    # 二波概率
    prob = "强" if boards >= 5 else "中强" if boards >= 4 else "待观"
    parts.append(f"🔍 二波：{prob}")

    # 操作建议
    if day_n == 0:
        parts.append(f"🎯 买入：MA5附近({ma5})±3%")
        parts.append(f"🛡️ 止损：MA10({ma10})")
        parts.append(f"📊 仓位：{'0.5成' if boards>=5 else '0.35成' if boards>=4 else '0.25成'}")
    else:
        if close > ma5:
            parts.append(f"✅ 持有，MA5上方安全")
        elif close > ma10:
            parts.append(f"⚠️ 持有，观察MA10({ma10})")
        else:
            parts.append(f"🚨 止损：跌破MA10({ma10})")

    # 目标
    tgt = round(close * 1.30, 2)
    parts.append(f"🎯 目标：{tgt}（{close}×130%）")

    text = " | ".join(parts)
    return text if len(text) <= 200 else text[:197] + "..."

# ============ 主流程 ============
def main():
    print(f"\n{'='*60}")
    print(f"3板+股票监控  {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"{'='*60}\n")

    # ── Step 0: 近20个交易日列表 ──
    print("Step 0: 计算近20个交易日...")
    trade_dates = []
    d = datetime.now()
    while len(trade_dates) < 25:
        if d.weekday() < 5:
            trade_dates.append(d.strftime("%Y%m%d"))
        d -= timedelta(days=1)
    print(f"  共 {len(trade_dates)} 个交易日")

    # ── Step 1: 获取当日热点板块 ──
    print("\nStep 1: 获取当日热点板块...")
    hot_sectors = get_hot_sectors()
    print(f"  Top热点: {hot_sectors[:5]}")

    # ── Step 1b: 环境指数计算 ──
    print("\nStep 1b: 计算环境指数...")
    env_index = get_env_index_snapshot(days_back=20)
    print(f"  {env_index}")

    # ── Step 2: 读取现有记录 ──
    print("\nStep 2: 读取现有记录...")
    records = get_all_records()
    code_to_rec = {}
    for rec in records:
        fields = rec.get("fields", {})
        code = str(fields.get("股票代码", "")).strip()
        if code:
            code_to_rec[code] = rec
    print(f"  现有 {len(code_to_rec)} 只股票")

    # ── Step 2b: 找市场环境系统记录 ──
    system_rec_id = None
    for rec in records:
        fields = rec.get("fields", {})
        if fields.get("股票代码") == "000000" or "市场环境" in str(fields.get("股票名称", "")):
            system_rec_id = rec["record_id"]
            break

    # ── Step 3: 近20日≥4板/破板股票 ──
    print(f"\nStep 3: 近20日≥4板/破板股票...")
    hist_4plus = get_hist_4plus_stocks(trade_dates[:20])
    print(f"  共发现 {len(hist_4plus)} 只")
    for code, info in list(hist_4plus.items())[:10]:
        broken_tag = " [破板]" if info.get("broken") else ""
        print(f"    {info['name']}({code}) 最高{int(info['max_boards'])}板{broken_tag} | {info['industry']}")
    if len(hist_4plus) > 10:
        print(f"    ... 还有 {len(hist_4plus)-10} 只")

    # ── Step 4: 获取今天涨停股 ──
    today = datetime.now()
    today_str = today.strftime("%Y%m%d")
    today_ts = int(today.timestamp() * 1000)

    print(f"\nStep 4: 获取今天≥3板涨停股 ({today_str})...")
    new_stocks = get_zt_stocks(today_str)
    print(f"  找到 {len(new_stocks)} 只")
    for s in new_stocks:
        print(f"    {s['name']}({s['code']}) {s['boards']}板 | {s['industry']}")

    # ── Step 5: 合并所有需要处理的股票 ──
    all_codes = list(set(
        [s["code"] for s in new_stocks] +
        list(code_to_rec.keys()) +
        list(hist_4plus.keys())
    ))
    print(f"\nStep 5: 合并股票池，共 {len(all_codes)} 只")

    # ── Step 6: 获取MA数据 ──
    print(f"\nStep 6: 获取MA数据（{len(all_codes)} 只）...")
    ma_data = {}
    for code in all_codes:
        ma5, ma10, close, kline_date = get_ma_price(code)
        ma_data[code] = {"ma5": ma5, "ma10": ma10, "close": close, "kdate": kline_date}
        tag = "✓" if ma5 else "✗"
        print(f"  {tag} {code}: close={close} MA5={ma5} MA10={ma10} ({kline_date})")
        time.sleep(0.12)

    # ── Step 7: 新增近20日≥4板/破板股票（去重） ──
    print(f"\nStep 7: 新增近20日≥4板/破板股票...")
    added_hist = 0
    for code, info in hist_4plus.items():
        if code in code_to_rec:
            continue  # 已存在
        d = ma_data.get(code, {})
        ma5, ma10, close = d.get("ma5"), d.get("ma10"), d.get("close")
        hot_tags = ", ".join([s for s in hot_sectors if s in info["industry"]])[:50]
        ai_text = generate_ai_analysis(
            info["name"], info["max_boards"],
            info["industry"], close, ma5, ma10, hot_sectors, day_n=0
        )
        fields = {
            "入表日期": today_ts,
            "股票名称": info["name"],
            "股票代码": code,
            "连板数": info["max_boards"],
            "板块题材": info["industry"],
            "入表后第N日": 0,
            "MA5均线": ma5,
            "MA10均线": ma10,
            "最新收盘价": close,
            "K线链接": {"link": info["url"], "text": info["name"]},
            "AI分析建议": ai_text,
            "热点题材": hot_tags,
        }
        resp = create_record(fields)
        tag = "✓" if resp and resp.get("code") == 0 else f"✗ {resp and resp.get('code','?')}"
        print(f"  {info['name']}({code}) {info['max_boards']}板{'[破板]' if info.get('broken') else ''}: {tag}")
        added_hist += 1
        time.sleep(0.3)
    print(f"  新增 {added_hist} 只")

    # ── Step 8: 新增今天涨停股 ──
    print(f"\nStep 8: 新增今天涨停股...")
    for stock in new_stocks:
        code = stock["code"]
        if code in code_to_rec:
            print(f"    {code} 已存在，跳过")
            continue

        d = ma_data.get(code, {})
        ma5, ma10, close = d.get("ma5"), d.get("ma10"), d.get("close")

        # 热点题材匹配
        hot_tags = ", ".join([s for s in hot_sectors if s in stock["industry"]])[:50]

        # AI分析
        ai_text = generate_ai_analysis(
            stock["name"], stock["boards"],
            stock["industry"], close, ma5, ma10, hot_sectors, day_n=0
        )

        fields = {
            "入表日期": today_ts,
            "股票名称": stock["name"],
            "股票代码": code,
            "连板数": stock["boards"],
            "板块题材": stock["industry"],
            "入表后第N日": 0,
            "MA5均线": ma5,
            "MA10均线": ma10,
            "最新收盘价": close,
            "K线链接": {"link": stock["url"], "text": stock["name"]},
            "AI分析建议": ai_text,
            "热点题材": hot_tags,
        }
        resp = create_record(fields)
        tag = "✓" if resp and resp.get("code") == 0 else f"✗ {resp and resp.get('code','?')}"
        print(f"  {stock['name']}({code}): {tag}")
        time.sleep(0.3)

    # ── Step 9: 更新存量股票 ──
    print(f"\nStep 9: 更新存量股票...")

    # 重新读取（含新增）
    records = get_all_records()
    code_to_rec = {}
    for rec in records:
        fields = rec.get("fields", {})
        code = str(fields.get("股票代码", "")).strip()
        if code:
            code_to_rec[code] = rec

    updated = 0
    for code, rec in code_to_rec.items():
        rec_id = rec["record_id"]
        fields = rec.get("fields", {})
        name = fields.get("股票名称", code)
        boards = int(fields.get("连板数") or 3)
        industry = str(fields.get("板块题材") or "")
        day_n_raw = fields.get("入表后第N日")
        day_n = int(day_n_raw) if day_n_raw is not None else 0

        d = ma_data.get(code, {})
        ma5, ma10, close = d.get("ma5"), d.get("ma10"), d.get("close")

        # 热点匹配
        hot_tags = ", ".join([s for s in hot_sectors if s in industry])[:50]

        # AI分析
        ai_text = generate_ai_analysis(
            name, boards, industry, close, ma5, ma10, hot_sectors, day_n + 1
        )

        update_fields = {
            "入表后第N日": day_n + 1,
            "MA5均线": ma5,
            "MA10均线": ma10,
            "最新收盘价": close,
            "AI分析建议": ai_text,
            "环境指数": env_index,
            "热点题材": hot_tags,
        }
        resp = update_record(rec_id, update_fields)
        tag = "✓" if resp and resp.get("code") == 0 else f"✗ {resp and resp.get('code','?')}"
        print(f"  {name}({code}) N={day_n+1}: {tag}")
        updated += 1
        time.sleep(0.3)

    print(f"  共更新 {updated} 只")

    # ── Step 10: 清理超40日 ──
    print(f"\nStep 10: 清理超40个交易日记录...")
    records = get_all_records()
    deleted = 0
    for rec in records:
        rec_id = rec["record_id"]
        fields = rec.get("fields", {})
        n = fields.get("入表后第N日", 0) or 0
        if int(n) > 40:
            name = fields.get("股票名称", rec_id[:8])
            resp = delete_record(rec_id)
            tag = "✓" if resp and resp.get("code") == 0 else f"✗ {resp and resp.get('code','?')}"
            print(f"  删除 {name}: {tag}")
            deleted += 1

    print(f"  共删除 {deleted} 条")

    # ── Step 11: 更新市场环境系统记录 ──
    if system_rec_id:
        resp = update_record(system_rec_id, {"环境指数": env_index})
        tag = "✓" if resp and resp.get("code") == 0 else f"✗ {resp and resp.get('code','?')}"
        print(f"\nStep 11: 更新市场环境 → {env_index} {tag}")

    print(f"\n✓ 完成！")

if __name__ == "__main__":
    main()