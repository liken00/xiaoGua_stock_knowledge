#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
每日复盘脚本 - 按XG交易体系分析当日涨停板
输出：今日主线候选 + 龙头候选，发飞书通知修哥确认
"""
import akshare as ak
import pandas as pd
from datetime import datetime

def get_yesterday_zt_data():
    """获取昨日涨停板数据（判断双二板主线）"""
    from datetime import datetime, timedelta
    today = datetime.now()
    yesterday = today - timedelta(days=1)
    # 跳过周末
    while yesterday.weekday() >= 5:
        yesterday -= timedelta(days=1)
    ydate = yesterday.strftime("%Y%m%d")
    try:
        df = ak.stock_zt_pool_em(date=ydate)
        df.columns = [c.strip() for c in df.columns]
        return df, ydate
    except Exception as e:
        print(f"获取昨日涨停数据失败: {e}")
        return None, None

def analyze_mainline_from_yesterday(df_yesterday):
    """从昨日涨停数据中找出双二板主线"""
    if df_yesterday is None:
        return {}
    df_2ban = df_yesterday[df_yesterday["连板数"] == 2]
    mainlines = {}
    for _, row in df_2ban.iterrows():
        industry = row["所属行业"]
        if industry not in mainlines:
            mainlines[industry] = []
        mainlines[industry].append({
            "name": row["名称"],
            "code": row["代码"],
            "first_seal": row["首次封板时间"]
        })
    # 只保留同板块≥2只2板的主线
    return {k: v for k, v in mainlines.items() if len(v) >= 2}

def get_today_zt_data():
    """获取今日涨停板数据"""
    today = datetime.now().strftime("%Y%m%d")
    try:
        df = ak.stock_zt_pool_em(date=today)
        df.columns = [c.strip() for c in df.columns]
        return df, today
    except Exception as e:
        print(f"获取涨停数据失败: {e}")
        return None, None

def analyze_mainline(df):
    """分析主线候选（同板块≥2只同日2板）——已废弃，改用昨日数据"""
    return []  # 用 analyze_mainline_from_yesterday 替代

def filter_by_mainline(df, mainlines):
    """过滤出属于主线的涨停股"""
    if not mainlines:
        return pd.DataFrame()
    industries = list(mainlines.keys())
    return df[df["所属行业"].isin(industries)]

def analyze_4plus(df):
    """分析4板及以上（XG核心：≥4板破板回调MA10），仅限主线板块"""
    if df.empty:
        return []
    df_4plus = df[df["连板数"] >= 4].copy()
    result = []
    for _, row in df_4plus.iterrows():
        result.append({
            "name": row["名称"],
            "code": row["代码"],
            "boards": int(row["连板数"]),
            "industry": row["所属行业"],
            "first_seal": row["首次封板时间"],
            "amount": row["成交额"] / 1e8
        })
    return result

def analyze_3ban(df):
    """分析3板（龙头候选，按封板时间排序），仅限主线板块"""
    if df.empty:
        return []
    df_3ban = df[df["连板数"] == 3].copy()
    result = []
    for _, row in df_3ban.iterrows():
        result.append({
            "name": row["名称"],
            "code": row["代码"],
            "industry": row["所属行业"],
            "first_seal": row["首次封板时间"],
            "amount": row["成交额"] / 1e8
        })
    result.sort(key=lambda x: x["first_seal"])
    return result

def send_feishu(message):
    """发送飞书通知"""
    import urllib.request
    import json
    url = "https://open.feishu.cn/open-apis/bot/v2/hook/cd483209-6288-4ab5-8257-55b0f6574bb0"
    data = {"msg_type": "text", "content": {"text": message}}
    req = urllib.request.Request(url, data=json.dumps(data).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode())
    except Exception as e:
        return {"error": str(e)}

def build_feishu_report(today, total, mainlines, three_ban, four_plus, ydate):
    """构建飞书消息"""
    lines = [f"📊 **{today} XG每日复盘**\n"]
    lines.append(f"总涨停: {total}只 | 主线判定依据: {ydate}双二板\n\n")

    # 主线候选（来自昨日双二板）
    if mainlines:
        lines.append("🔵 **主线板块（昨日双二板确认）**\n")
        for industry, stocks in mainlines.items():
            stocks_str = " / ".join([f"{s['name']}({s['code'][-4:]})" for s in stocks])
            lines.append(f"• **{industry}** ({len(stocks)}只)\n  {stocks_str}\n")
    else:
        lines.append("🔵 **主线板块**: 无（昨日无双二板）\n")

    # 3板龙头候选（仅限主线板块）
    if three_ban:
        lines.append("\n🐉 **3板龙头候选（仅限主线板块）**\n")
        for i, s in enumerate(three_ban, 1):
            lines.append(f"{i}. {s['name']}({s['code'][-4:]}) | {s['industry']} | 首封{s['first_seal']} | {s['amount']:.1f}亿\n")
    else:
        lines.append("\n🐉 **3板龙头候选**: 无\n")

    # 4板及以上（XG核心关注，仅限主线板块）
    if four_plus:
        lines.append("\n🔥 **XG重点关注（4板+，仅限主线板块）**\n")
        for s in four_plus:
            lines.append(f"• {s['name']}({s['code'][-4:]}) {s['boards']}板 | {s['industry']} | 首封{s['first_seal']} | {s['amount']:.1f}亿\n")
    else:
        lines.append("\n🔥 **XG重点关注**: 无主线支撑\n")

    lines.append("\n---\n")
    lines.append("> 非主线板块的3板/4板仅供参考，不纳入XG跟踪\n")
    lines.append("> 回复「加入跟踪」+股票名，我将其加入XG监控池\n")

    return "".join(lines)

def main():
    # Step1: 获取昨日涨停数据，找双二板主线
    df_yesterday, ydate = get_yesterday_zt_data()
    mainlines = analyze_mainline_from_yesterday(df_yesterday)

    # Step2: 获取今日涨停数据
    df, today = get_today_zt_data()
    if df is None:
        print("获取数据失败")
        return

    total = len(df)

    # Step3: 只在主线板块里找3板和4板
    df_mainline = filter_by_mainline(df, mainlines)
    three_ban = analyze_3ban(df_mainline)
    four_plus = analyze_4plus(df_mainline)

    report = build_feishu_report(today, total, mainlines, three_ban, four_plus, ydate)
    print(report)

    # 发送飞书通知
    result = send_feishu(report)
    if result.get("StatusCode") == 0:
        print("\n✅ 飞书通知已发送")
    else:
        print(f"\n⚠️ 飞书通知失败: {result}")

    # 保存到文件，供后续使用
    with open(f"/tmp/daily_review_{today}.txt", "w", encoding="utf-8") as f:
        f.write(report)
    print(f"已保存到 /tmp/daily_review_{today}.txt")

if __name__ == "__main__":
    main()
