#!/usr/bin/env python3
"""
股票池每日更新脚本 V2
基于90天历史分析规律:
  - 成交额是核心指标
  - 三板成交额>首板5倍=危险
  - 二板缩量=主力控盘=二波预兆
  - 板块联动是关键催化剂

功能:
  1. 获取当日涨停数据
  2. 分析双二板及以上板块
  3. 追踪现有股票的二波信号
  4. 输出买入机会提醒
"""

import akshare as ak
import pandas as pd
import datetime
import os
import sys
import warnings
warnings.filterwarnings('ignore')

sys.path.insert(0, '/home/administrator/.hermes/hermes-agent/venv/lib/python3.11/site-packages')
import baostock as bs

# ========== 配置 ==========
SAVE_DIR = '/home/administrator/xiaoGua_knowledge/stock/april_zt_data'
POOL_FILE = '/home/administrator/xiaoGua_knowledge/stock/stock_pool.md'
POOL_DATA_FILE = '/home/administrator/xiaoGua_knowledge/stock/stock_pool_data.json'
REPORT_FILE = '/home/administrator/xiaoGua_knowledge/stock/每日复盘报告.md'

# ========== 涨停数据获取 ==========
def get_today_zt():
    """获取今日涨停数据"""
    today = datetime.datetime.now().strftime('%Y%m%d')
    try:
        df = ak.stock_zt_pool_em(date=today)
        return df
    except Exception as e:
        print(f"获取涨停数据失败: {e}")
        return None

def save_daily_data(df, date_str):
    """保存每日涨停数据到CSV"""
    if df is None or len(df) == 0:
        return
    
    os.makedirs(SAVE_DIR, exist_ok=True)
    csv_path = f"{SAVE_DIR}/{date_str}.csv"
    df.to_csv(csv_path, index=False, encoding='utf-8')
    print(f"  数据已保存: {csv_path}")

def load_history_data(days=90):
    """加载历史涨停数据"""
    all_data = []
    today = datetime.datetime.now()
    
    for i in range(days):
        date = today - datetime.timedelta(days=i)
        date_str = date.strftime('%Y%m%d')
        csv_path = f"{SAVE_DIR}/{date_str}.csv"
        
        if os.path.exists(csv_path):
            try:
                df = pd.read_csv(csv_path)
                df['日期'] = date_str
                all_data.append(df)
            except:
                pass
    
    if all_data:
        return pd.concat(all_data, ignore_index=True)
    return None

# ========== 股票池管理 ==========
def load_pool_data():
    """加载股票池数据"""
    if os.path.exists(POOL_DATA_FILE):
        import json
        with open(POOL_DATA_FILE, 'r', encoding='utf-8') as f:
            return json.load(f)
    return {}

def save_pool_data(pool_data):
    """保存股票池数据"""
    import json
    with open(POOL_DATA_FILE, 'w', encoding='utf-8') as f:
        json.dump(pool_data, f, ensure_ascii=False, indent=2)

def update_pool(df, today_str):
    """更新股票池"""
    pool = load_pool_data()
    
    if df is None or len(df) == 0:
        return pool, []
    
    new_stocks = []
    updated_stocks = []
    
    # 找双二板及以上
    df_2plus = df[df['连板数'] >= 2].copy()
    
    for _, row in df_2plus.iterrows():
        code = str(row.get('代码', ''))
        name = str(row.get('名称', '')).strip()
        sector = str(row.get('所属行业', ''))
        boards = int(row.get('连板数', 0))
        amount = float(row.get('成交额', 0))
        
        if not name or name == 'nan':
            continue
        
        key = code
        if key not in pool:
            # 新股加入
            pool[key] = {
                'name': name,
                'sector': sector,
                'first_board_date': today_str,
                'max_boards': boards,
                'current_boards': boards,
                'first_board_amount': amount,
                'last_update': today_str,
                'status': '追踪中',
                'wave2_triggered': False,
                'wave2_date': None,
                'notes': []
            }
            new_stocks.append(pool[key])
        else:
            # 更新连板数
            old_boards = pool[key]['current_boards']
            if boards > old_boards:
                pool[key]['current_boards'] = boards
                pool[key]['max_boards'] = max(pool[key]['max_boards'], boards)
                pool[key]['last_update'] = today_str
                updated_stocks.append(pool[key])
    
    save_pool_data(pool)
    return pool, new_stocks

# ========== 二波信号检测 (使用baostock) ==========
def check_wave2_signal(pool_data):
    """检测二波信号"""
    lg = bs.login()
    signals = []
    
    for code, info in pool_data.items():
        if info.get('wave2_triggered'):
            continue  # 已触发过
        
        try:
            # 转换代码格式
            bs_code = code_to_baostock(code)
            if not bs_code:
                continue
            
            # 获取近60日K线
            end_date = datetime.datetime.now().strftime('%Y-%m-%d')
            start_date = (datetime.datetime.now() - datetime.timedelta(days=90)).strftime('%Y-%m-%d')
            
            rs = bs.query_history_k_data_plus(
                bs_code,
                'date,open,high,low,close,volume,amount,pctChg',
                start_date=start_date,
                end_date=end_date,
                frequency='d',
                adjustflag='1'
            )
            
            data = []
            while rs.error_code == '0' and rs.next():
                data.append(rs.get_row_data())
            
            if len(data) < 10:
                continue
            
            df = pd.DataFrame(data, columns=rs.fields)
            for col in ['open','high','low','close','volume','amount','pctChg']:
                df[col] = pd.to_numeric(df[col], errors='coerce')
            
            df = df.sort_values('date').reset_index(drop=True)
            df['is_zt'] = (abs(df['close'] - df['high']) < 0.01) & (df['pctChg'] > 9.5)
            
            # 找最后一段连续涨停
            last_zt = None
            for i in range(len(df)-1, -1, -1):
                if df.iloc[i]['is_zt']:
                    last_zt = df.iloc[i]
                    break
            
            if last_zt is None:
                continue
            
            last_zt_date = pd.to_datetime(last_zt['date'])
            last_zt_close = last_zt['close']
            
            # 断板后分析
            post = df[pd.to_datetime(df['date']) > last_zt_date].head(30)
            if len(post) == 0:
                continue
            
            break_date = pd.to_datetime(post.iloc[0]['date'])
            break_close = post.iloc[0]['close']
            break_pct = post.iloc[0]['pctChg']
            
            # 检查是否在断板后3日内反抽
            if len(post) >= 2:
                post_zt = post[post['is_zt']]
                if len(post_zt) > 0:
                    wave2_first = pd.to_datetime(post_zt.iloc[0]['date'])
                    days_to_wave2 = (wave2_first - last_zt_date).days
                    
                    if days_to_wave2 <= 10:
                        info['wave2_triggered'] = True
                        info['wave2_date'] = str(wave2_first.date())
                        signals.append({
                            'name': info['name'],
                            'sector': info['sector'],
                            'code': code,
                            'last_board_date': str(last_zt_date.date()),
                            'wave2_date': str(wave2_first.date()),
                            'days_to_wave2': days_to_wave2,
                            'last_close': last_zt_close,
                            'wave2_close': post_zt.iloc[0]['close'],
                            'break_pct': break_pct
                        })
        except Exception as e:
            pass
    
    bs.logout()
    return signals

def code_to_baostock(code):
    """转换代码格式"""
    code = str(code).zfill(6)
    if code.startswith('6'):
        return f'sh.{code}'
    elif code.startswith('0') or code.startswith('3'):
        return f'sz.{code}'
    return None

# ========== 成交额分析 ==========
def analyze_amount_pattern(df_today, stock_info):
    """分析成交额规律"""
    if df_today is None:
        return None
    
    code = None
    for k in stock_info.keys():
        if stock_info[k]['name'] in df_today['名称'].values:
            row = df_today[df_today['名称'] == stock_info[k]['name']].iloc[0]
            current_amount = float(row.get('成交额', 0))
            current_boards = int(row.get('连板数', 0))
            first_amount = stock_info[k].get('first_board_amount', 0)
            
            if first_amount > 0:
                ratio = current_amount / first_amount if first_amount > 0 else 0
                
                # 危险信号: 三板成交额>首板5倍
                if current_boards >= 3 and ratio > 5:
                    return {
                        'signal': 'DANGER',
                        'reason': f'三板成交额{ratio:.1f}倍于首板，主力可能出货',
                        'name': stock_info[k]['name']
                    }
                
                # 正常信号: 二板缩量
                if current_boards == 2 and ratio < 0.7:
                    return {
                        'signal': 'POSITIVE', 
                        'reason': f'二板缩量({ratio:.0%})，主力控盘',
                        'name': stock_info[k]['name']
                    }
    
    return None

# ========== 生成报告 ==========
def generate_report(today_str, df, pool, new_stocks, updated_stocks, wave2_signals, amount_signals):
    """生成复盘报告"""
    lines = []
    lines.append(f"# 每日复盘 {today_str}")
    lines.append("")
    lines.append(f"## 今日涨停总数: {len(df) if df is not None else 0}")
    lines.append("")
    
    # 涨停数据分析
    if df is not None and len(df) > 0:
        # 成交额前10
        df_sorted = df.sort_values('成交额', ascending=False).head(10)
        lines.append("## 成交额TOP10")
        lines.append("")
        lines.append("| 股票 | 成交额 | 连板 | 行业 |")
        lines.append("|------|--------|------|------|")
        for _, r in df_sorted.iterrows():
            amount = float(r.get('成交额', 0)) / 1e8
            boards = r.get('连板数', 0)
            name = r.get('名称', '')
            sector = r.get('所属行业', '')
            lines.append(f"| {name} | {amount:.1f}亿 | {boards}板 | {sector} |")
        lines.append("")
        
        # 3板及以上
        df_3p = df[df['连板数'] >= 3].sort_values('连板数', ascending=False)
        if len(df_3p) > 0:
            lines.append(f"## 3板及以上 ({len(df_3p)}只)")
            lines.append("")
            for _, r in df_3p.iterrows():
                amount = float(r.get('成交额', 0)) / 1e8
                boards = r.get('连板数', 0)
                name = r.get('名称', '')
                sector = r.get('所属行业', '')
                time = r.get('首次封板时间', '')
                lines.append(f"- **{name}** {boards}板 | {sector} | {amount:.1f}亿 | 封板{time}")
            lines.append("")
        
        # 双二板板块
        df_2plus = df[df['连板数'] >= 2]
        if len(df_2plus) > 0:
            sector_stats = df_2plus.groupby('所属行业').agg({
                '名称': lambda x: list(x),
                '连板数': ['max', 'count']
            })
            sector_stats.columns = ['股票', '最高板', '数量']
            dual_sectors = sector_stats[sector_stats['数量'] >= 2].sort_values('最高板', ascending=False)
            
            if len(dual_sectors) > 0:
                lines.append(f"## 双二板板块 ({len(dual_sectors)}个)")
                lines.append("")
                for sector, row in dual_sectors.iterrows():
                    stocks = ', '.join(row['股票'][:5])
                    lines.append(f"- **{sector}**: {row['最高板']}板 × {row['数量']}只 ({stocks})")
                lines.append("")
    
    # 二波信号
    if wave2_signals:
        lines.append("## 🚨 二波信号检测")
        lines.append("")
        for sig in wave2_signals:
            lines.append(f"- **{sig['name']}**({sig['code']}): {sig['last_board_date']}断板后{sig['days_to_wave2']}天"
                        f"→{sig['wave2_date']}涨停二波!")
        lines.append("")
    
    # 成交额危险信号
    danger_signals = [s for s in amount_signals if s['signal'] == 'DANGER']
    if danger_signals:
        lines.append("## ⚠️ 危险信号 (三板成交额异常)")
        lines.append("")
        for sig in danger_signals:
            lines.append(f"- **{sig['name']}**: {sig['reason']}")
        lines.append("")
    
    # 新增股票
    if new_stocks:
        lines.append("## 📋 新增追踪股票")
        lines.append("")
        for s in new_stocks:
            lines.append(f"- **{s['name']}**({s['sector']}) {s['current_boards']}板起")
        lines.append("")
    
    # 追踪中的股票池
    lines.append(f"## 📊 股票池 (共{len(pool)}只)")
    lines.append("")
    lines.append("| 股票 | 板块 | 起板日 | 最高板 | 当前板 | 状态 |")
    lines.append("|------|------|--------|--------|--------|------|")
    for code, info in sorted(pool.items(), key=lambda x: -x[1].get('max_boards', 0)):
        lines.append(f"| {info['name']} | {info['sector']} | {info.get('first_board_date','')} | "
                    f"{info.get('max_boards',0)}板 | {info.get('current_boards',0)}板 | {info.get('status','')} |")
    
    report = '\n'.join(lines)
    
    # 保存报告
    with open(REPORT_FILE, 'w', encoding='utf-8') as f:
        f.write(report)
    
    return report

# ========== 主函数 ==========
def main():
    today_str = datetime.datetime.now().strftime('%Y-%m-%d')
    date_str = datetime.datetime.now().strftime('%Y%m%d')
    print(f"\n{'='*60}")
    print(f"股票池每日更新 V2 - {today_str}")
    print(f"{'='*60}\n")
    
    # 1. 获取今日数据
    print("1. 获取今日涨停数据...")
    df = get_today_zt()
    if df is not None:
        print(f"   今日涨停: {len(df)}只")
        save_daily_data(df, date_str)
    else:
        print("   获取失败，尝试加载历史数据...")
    
    # 2. 更新股票池
    print("\n2. 更新股票池...")
    pool, new_stocks = update_pool(df, date_str)
    print(f"   股票池共 {len(pool)} 只, 新增 {len(new_stocks)} 只")
    
    # 3. 检测二波信号
    print("\n3. 检测二波信号...")
    wave2_signals = check_wave2_signal(pool)
    if wave2_signals:
        print(f"   发现 {len(wave2_signals)} 个二波信号!")
        for sig in wave2_signals:
            print(f"   🚨 {sig['name']}: 断板{sig['days_to_wave2']}天后二波涨停")
    else:
        print("   未发现二波信号")
    
    # 4. 成交额分析
    print("\n4. 成交额规律分析...")
    amount_signals = []
    amount_result = analyze_amount_pattern(df, pool)
    if amount_result:
        amount_signals.append(amount_result)
        if amount_result['signal'] == 'DANGER':
            print(f"   ⚠️ {amount_result['name']}: {amount_result['reason']}")
    
    # 5. 生成报告
    print("\n5. 生成复盘报告...")
    report = generate_report(today_str, df, pool, new_stocks, [], wave2_signals, amount_signals)
    print(f"   报告已保存: {REPORT_FILE}")
    
    # 打印摘要
    print(f"\n{'='*60}")
    print("复盘摘要")
    print(f"{'='*60}")
    if new_stocks:
        print(f"\n📋 新增追踪:")
        for s in new_stocks[:5]:
            print(f"   {s['name']}({s['sector']}) {s['current_boards']}板")
    
    if wave2_signals:
        print(f"\n🚨 二波信号:")
        for sig in wave2_signals:
            print(f"   {sig['name']}: {sig['last_board_date']}→{sig['wave2_date']}")
    
    if df is not None:
        df_3p = df[df['连板数'] >= 3]
        if len(df_3p) > 0:
            print(f"\n📊 3板及以上: {len(df_3p)}只")
            for _, r in df_3p.head(5).iterrows():
                print(f"   {r['名称']} {r['连板数']}板 | {r['所属行业']}")
    
    print(f"\n报告路径: {REPORT_FILE}")
    print(f"数据目录: {SAVE_DIR}")

if __name__ == '__main__':
    main()
