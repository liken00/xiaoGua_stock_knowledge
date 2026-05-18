# -*- coding: utf-8 -*-
"""
股票池监控脚本 V6（2026-05-18）
功能：
1. 开盘啦式板块资金流分析（主力净额+强度排名+封单金额）
2. 题材首板统计（第四步：连续两天首板≥5家）
3. 题材初选（主线确认双轨制：连续3天≥5家领先双2板至少3天）
4. MA13双层触发（第五步预警±5%，第六步确认0-3%）
5. MA10支撑分析（基于24个案例规律：缩量支撑/放量警惕）
6. 信号A分析 + 飞书通知阿瓜

MA10支撑强度判断（基于案例分析）：
- ✅ 缩量支撑（量比<0.7）：主力未出逃，反弹概率高
- ⚡ 正常量（0.7-1.2倍）：观望
- ⚠️ 偏高量（1.2-1.5倍）：注意抛压
- 🔴 放量警惕（>1.5倍）：警惕跌破MA10！
"""

import baostock as bs
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
import json
import subprocess
import sys
import importlib.util

# 动态加载股票池配置（唯一数据源）
_config_spec = importlib.util.spec_from_file_location(
    "stock_pool_config",
    "/home/administrator/xiaoGua_knowledge/stock/stock_pool_config.py"
)
_config_module = importlib.util.module_from_spec(_config_spec)
_config_spec.loader.exec_module(_config_module)

# 转换为stock_pool_monitor.py所需的tuple格式：(名称, 代码, [标签列表], 状态)
STOCKS = [
    (name, info['code'], info['themes'], "追踪中")
    for name, info in _config_module.STOCK_POOL_CONFIG.items()
]

# ===================== 全局参数 =====================
TRIGGER_CONFIRM_LOW = 0.0   # 信号A确认：MA13 + 0%
TRIGGER_CONFIRM_HIGH = 3.0  # 信号A确认：MA13 + 3%
TRIGGER_WARN_LOW = -5.0     # 信号A预警：MA13 - 5%
TRIGGER_WARN_HIGH = 5.0    # 信号A预警：MA13 + 5%
MA10_TRIGGER_LOW = -5.0     # MA10买点预警：MA10 - 5%
MA10_TRIGGER_HIGH = 5.0     # MA10买点预警：MA10 + 5%
MA10_BUY_CONFIRM_LOW = -3.0 # MA10买点确认：MA10 - 3%（从下方接近）
MA10_BUY_CONFIRM_HIGH = 5.0 # MA10买点确认：MA10 + 5%（允许从上方回落）
SECTOR_HOT_MIN = 5           # 题材热度：连续两天首板≥5家

# ===================== 多标签工具函数 =====================
def stock_matches_theme(stock_themes, sector_tag):
    """判断股票是否属于某个题材标签（模糊匹配）"""
    if not stock_themes:
        return False
    tag = sector_tag.lower()
    for st in stock_themes:
        if tag in st.lower() or st.lower() in tag:
            return True
    return False


# ===================== 市场状态识别模块 =====================
def get_market_state(market_env, today_zt_data=None):
    """
    根据市场指标打分，判断当前属于哪种市场风格
    返回: 'extreme'(极端2024风格), 'moderate'(温和2026风格), 'chaos'(混沌退潮)
    
    指标打分表：
    - 连板率 >40% → +1分（极端）
    - 连板率 20-40% → +1分（温和）
    - 连板率 <20% → -1分（混沌）
    - 上证在MA20上方且偏离>2% → +1分（极端）
    - 上证在MA20上方但偏离<2% → +1分（温和）
    - 上证在MA20下方 → -1分（混沌）
    - 最高连板≥7板 → +1分（极端）
    - 最高连板4-6板 → +1分（温和）
    - 最高连板≤3板 → -1分（混沌）
    - 昨日涨停溢价>3% → +1分（极端）
    - 昨日涨停溢价0-3% → +1分（温和）
    - 昨日涨停溢价<-1% → -1分（混沌）
    """
    score = 0
    
    # 1. 连板率打分
    board_rate = market_env.get('continue_board_rate', 0)
    if board_rate > 40:
        score += 1
        board_mode = "极端(连板率高)"
    elif board_rate >= 20:
        score += 1
        board_mode = "温和(连板率中)"
    else:
        score -= 1
        board_mode = "混沌(连板率低)"
    
    # 2. 上证vsMA20打分
    above_ma20 = market_env.get('index_above_ma20', True)
    index_pct = market_env.get('index_pct', 0)
    if above_ma20 and index_pct > 2:
        score += 1
        ma_mode = "极端(强势)"
    elif above_ma20:
        score += 1
        ma_mode = "温和(偏强)"
    else:
        score -= 1
        ma_mode = "混沌(弱势)"
    
    # 3. 最高连板高度（从今日涨停池获取）
    max_board = 0
    if today_zt_data is not None and not today_zt_data.empty:
        lianban_col = None
        for col in ['连板数', '连板']:
            if col in today_zt_data.columns:
                lianban_col = col
                break
        if lianban_col and lianban_col in today_zt_data.columns:
            max_board = int(today_zt_data[lianban_col].max())
    
    if max_board >= 7:
        score += 1
        board_height_mode = "极端(高连板)"
    elif max_board >= 4:
        score += 1
        board_height_mode = "温和(中断板)"
    else:
        score -= 1
        board_height_mode = "混沌(低连板)"
    
    # 4. 昨日涨停溢价（粗估：今日涨停股平均涨幅）
    # 如果大盘检查里已经有这个数据就用上
    premium_estimate = 2.0  # 默认温和
    zt_today_pct = 0
    if today_zt_data is not None and not today_zt_data.empty:
        pct_col = None
        for col in ['涨幅', '涨跌幅', 'pct']:
            if col in today_zt_data.columns:
                pct_col = col
                break
        if pct_col:
            zt_today_pct = today_zt_data[pct_col].mean() if pct_col in today_zt_data.columns else 2.0
    
    if zt_today_pct > 5:
        score += 1
        premium_mode = "极端(溢价高)"
    elif zt_today_pct > 0:
        score += 1
        premium_mode = "温和(溢价正)"
    else:
        score -= 1
        premium_mode = "混沌(溢价负)"
    
    # 综合判断
    if score >= 2:
        state = 'extreme'
        state_name = "🔥 极端抱团(2024风格)"
        state_desc = f"{board_mode} | {ma_mode} | {board_height_mode} | {premium_mode} | 总分={score}"
    elif score >= 0:
        state = 'moderate'
        state_name = "✅ 温和趋势(2026风格)"
        state_desc = f"{board_mode} | {ma_mode} | {board_height_mode} | {premium_mode} | 总分={score}"
    else:
        state = 'chaos'
        state_name = "⚠️ 混沌退潮"
        state_desc = f"{board_mode} | {ma_mode} | {board_height_mode} | {premium_mode} | 总分={score}"
    
    return state, state_name, state_desc, score


def get_strategy_params_by_state(state):
    """
    根据市场状态返回对应的策略参数
    对应「修哥交易策略」战法的仓位分层 + DeepSeek的2024/2026风格适配
    """
    if state == 'extreme':
        # 极端模式（2024风格）：只买主线，止损紧，快速止损
        return {
            'entry_ma': 10,      # 回调浅，等MA10即可买入
            'stop_loss': -8,     # -8%强制止损
            'position': {3: 0.25, 4: 0.35, 5: 0.5},  # 仓位分层
            'max_holdings': 2,   # 最多2只，集中持仓
            'take_profit': 'trailing',  # 移动止盈
            'trailing_pct': 10,   # 从高点回撤10%卖出
            'mode': '激进',
            'color': '🔴'
        }
    elif state == 'moderate':
        # 温和模式（2026风格）：等回调MA55，分批建仓
        return {
            'entry_ma': 55,      # 回调深，等MA55买入
            'stop_loss': -12,    # -12%止损，给趋势更多空间
            'position': {3: 0.25, 4: 0.35, 5: 0.5},
            'max_holdings': 3,   # 最多3只，分散持仓
            'take_profit': 'batch',  # 分批止盈
            'batch_levels': [10, 20, 30],  # 每涨10%卖1/3
            'mode': '稳健',
            'color': '🟢'
        }
    else:
        # 混沌模式：空仓休息
        return {
            'entry_ma': None,     # 不入场
            'stop_loss': -5,
            'position': {3: 0, 4: 0, 5: 0},
            'max_holdings': 0,
            'take_profit': None,
            'mode': '休息',
            'color': '⚪'
        }


# ===================== 环境指数（3板→5板股N天后走势分布）=====================
def get_environment_index(days_back=30, future_days=20):
    """
    统计过去N天内：从3板涨到5板的股票，在达到5板后N个交易日的走势分布
    三种走势分类：
    - A杀：N天后跌幅≥10%，或跌破5板当天最低价
    - 二波：N天后涨幅在0~20%之间（震荡向上）
    - 一波流：N天后涨幅>20%，期间回调<15%（强势）
    
    数据来源：baostock历史K线
    
    注意：由于baostock数据约滞后1-2天，future_days不宜设置过长
    默认20个交易日（约4周）可确保大部分历史5板股有足够数据
    """
    import baostock as bs
    import pandas as pd
    import numpy as np
    from datetime import datetime, timedelta
    from concurrent.futures import ThreadPoolExecutor, as_completed
    
    results = {'A杀': 0, '二波': 0, '一波流': 0, '样本': []}
    today = datetime.now()
    
    # 生成交易日列表
    trade_dates = []
    d = today - timedelta(days=1)
    while len(trade_dates) < 100:
        if d.weekday() < 5:
            trade_dates.append(d.strftime('%Y-%m-%d'))
        d -= timedelta(days=1)
    trade_dates.reverse()
    
    bs.login()
    
    # 第一步：收集过去days_back天内所有5板股票（确认走到5板的）
    board5_records = {}  # {(code, board5_date): {'name': str}}
    
    for i in range(min(days_back, len(trade_dates) - 5)):
        check_date = trade_dates[i]
        check_date_str = check_date.replace('-', '')
        
        try:
            import akshare as ak
            zt_df = ak.stock_zt_pool_em(date=check_date_str)
            if zt_df is None or zt_df.empty:
                continue
            
            lianban_col = None
            code_col = None
            name_col = None
            for col in ['连板数', '连板']:
                if col in zt_df.columns:
                    lianban_col = col
                    break
            for col in ['代码']:
                if col in zt_df.columns:
                    code_col = col
                    break
            for col in ['名称']:
                if col in zt_df.columns:
                    name_col = col
                    break
            if not lianban_col or not code_col or not name_col:
                continue
            
            # 找出5板股票
            board5_df = zt_df[zt_df[lianban_col] >= 5]
            
            for _, row in board5_df.iterrows():
                code_raw = row[code_col]
                name = row.get(name_col, '未知')
                
                if code_raw.startswith('00') or code_raw.startswith('30'):
                    code = 'sz.' + code_raw
                elif code_raw.startswith('60') or code_raw.startswith('68'):
                    code = 'sh.' + code_raw
                else:
                    continue
                
                board5_records[(code, check_date)] = {'name': name}
        except Exception:
            continue
    
    if not board5_records:
        bs.logout()
        return {'status': '不足数据', 'A杀': 0, '二波': 0, '一波流': 0, 'total': 0, '样本': []}
    
    # 第二步：批量处理每只5板股，追溯3板日期并计算后续走势
    def process_stock(code_date_pair):
        code, board5_date = code_date_pair
        name = board5_records[code_date_pair]['name']
        
        try:
            # 获取该股前后足够数据（往前60天，往后future_days+10天）
            start_d = (datetime.strptime(board5_date, '%Y-%m-%d') - timedelta(days=60)).strftime('%Y-%m-%d')
            end_d = (datetime.strptime(board5_date, '%Y-%m-%d') + timedelta(days=future_days + 15)).strftime('%Y-%m-%d')
            
            rs = bs.query_history_k_data_plus(
                code, "date,close,high,low,open,pctChg",
                start_date=start_d, end_date=end_d,
                frequency="d", adjustflag="3"
            )
            k_data = []
            while rs.error_code == '0' and rs.next():
                k_data.append(rs.get_row_data())
            
            if len(k_data) < 10:
                return None
            
            df = pd.DataFrame(k_data, columns=rs.fields)
            for col in ['close', 'high', 'low', 'open', 'pctChg']:
                df[col] = pd.to_numeric(df[col], errors='coerce')
            
            # 找到5板日期对应索引
            date_idx = None
            board5_date_str = board5_date.replace('-', '')
            for j, d_val in enumerate(df['date'].tolist()):
                if d_val == board5_date or d_val.replace('-', '') == board5_date_str:
                    date_idx = j
                    break
            if date_idx is None or date_idx >= len(df) - future_days:
                return None
            
            # 往回找3板：从5板日往前数，扣除周末最多找10天内
            board3_idx = None
            consecutive = 0
            search_start = max(0, date_idx - 10)
            for j in range(date_idx, search_start - 1, -1):
                pct = float(df['pctChg'].iloc[j]) if pd.notna(df['pctChg'].iloc[j]) else 0
                if pct >= 9.5:
                    consecutive += 1
                    if consecutive == 3:
                        board3_idx = j
                        break
                else:
                    consecutive = 0
            
            if board3_idx is None:
                return None
            
            board5_close = float(df['close'].iloc[date_idx])
            board5_low = float(df['low'].iloc[date_idx])
            
            # N个交易日后（dynamic based on future_days）
            dayN_idx = min(date_idx + future_days, len(df) - 1)
            dayN_close = float(df['close'].iloc[dayN_idx])
            dayN_date = df['date'].iloc[dayN_idx]
            
            # 期间最低点
            period_data = df.iloc[date_idx+1:dayN_idx+1]
            period_low = float(period_data['low'].min()) if len(period_data) > 0 else board5_close
            
            # 计算从5板到N天后的涨跌幅
            pct_chg = (dayN_close - board5_close) / board5_close * 100 if board5_close > 0 else 0
            
            # 分类（根据future_days动态调整阈值）
            if future_days >= 35:  # 40天版本
                drop_threshold = -15
                wave2_upper = 30
                one_wave_threshold = 30
            elif future_days >= 15:  # 20天版本
                drop_threshold = -10
                wave2_upper = 20
                one_wave_threshold = 20
            else:  # 10天版本
                drop_threshold = -8
                wave2_upper = 15
                one_wave_threshold = 15
            
            if pct_chg <= drop_threshold or dayN_close < board5_low:
                category = 'A杀'
                reason = f"{future_days}日后跌{pct_chg:.1f}%"
            elif pct_chg > one_wave_threshold and period_low > board5_close * 0.85:
                category = '一波流'
                reason = f"{future_days}日后涨{pct_chg:.1f}%，回调<15%"
            else:
                category = '二波'
                if pct_chg >= 0:
                    reason = f"{future_days}日后涨{pct_chg:.1f}%"
                else:
                    reason = f"{future_days}日后跌{pct_chg:.1f}%"
            
            return {
                'name': name, 'code': code,
                'board3_date': df['date'].iloc[board3_idx],
                'board5_date': df['date'].iloc[date_idx],
                'board5_close': board5_close,
                f'day{future_days}_close': dayN_close,
                'pct_chg': pct_chg, 'category': category, 'reason': reason
            }
        except Exception:
            return None
    
    # 并行处理所有5板股
    with ThreadPoolExecutor(max_workers=10) as executor:
        futures = {executor.submit(process_stock, item): item for item in board5_records.keys()}
        for future in as_completed(futures):
            result = future.result()
            if result:
                results[result['category']] += 1
                results['样本'].append(result)
    
    bs.logout()
    
    total = results['A杀'] + results['二波'] + results['一波流']
    if total == 0:
        return {'status': '不足数据', 'A杀': 0, '二波': 0, '一波流': 0, 'total': 0, '样本': []}
    
    a_ratio = results['A杀'] / total * 100
    wave2_ratio = results['二波'] / total * 100
    one_wave_ratio = results['一波流'] / total * 100
    
    if a_ratio > 50:
        env = "⚠️ 极端A杀市场（A杀主导）"
        env_level = "危险"
    elif wave2_ratio > 40:
        env = "✅ 二波市场（二波主导）"
        env_level = "正常"
    elif one_wave_ratio > 40:
        env = "🔥 一波流市场（连板强）"
        env_level = "强势"
    elif a_ratio > 30:
        env = "⚠️ 偏A杀市场（A杀偏多）"
        env_level = "偏弱"
    else:
        env = "📊 混合格市场（无主导走势）"
        env_level = "中性"
    
    return {
        'status': 'ok',
        'env': env,
        'env_level': env_level,
        'future_days': future_days,
        'A杀': results['A杀'],
        'A杀占比': f"{a_ratio:.1f}%",
        '二波': results['二波'],
        '二波占比': f"{wave2_ratio:.1f}%",
        '一波流': results['一波流'],
        '一波流占比': f"{one_wave_ratio:.1f}%",
        'total': total,
        '样本': results['样本'][-10:]
    }


# ===================== 大盘环境检查 =====================
def get_market_environment():
    """
    检查大盘环境（用于信号有效性过滤）
    返回: {
        'index_above_ma20': bool,    # 上证是否在MA20上方
        'index_pct': float,          # 上证偏离MA20百分比
        'continue_board_rate': float, # 昨日涨停股今日连板率
        'weak': bool,                 # 是否弱势市场
        'desc': str,                  # 描述文本
    }
    """
    result = {
        'index_above_ma20': True,
        'index_pct': 0.0,
        'continue_board_rate': 0.0,
        'weak': False,
        'desc': '正常',
    }

    try:
        # 1. 上证指数 vs MA20（使用subprocess调用系统Python，baostock在系统Python）
        import subprocess, sys
        script = '''
import baostock as bs
import pandas as pd
bs.login()
rs = bs.query_history_k_data_plus("sh.000001", "date,close",
    start_date="2026-03-01", end_date="2026-05-12",
    frequency="d", adjustflag="3")
df = rs.get_data()
df["close"] = df["close"].astype(float)
ma20 = df["close"].rolling(20).mean().iloc[-1]
current = df["close"].iloc[-1]
pct = (current - ma20) / ma20 * 100
bs.logout()
import sys
sys.stdout.write(f"{current:.2f},{ma20:.2f},{pct:.2f}")
'''
        code = subprocess.run(
            ['python3', '-c', script],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True
        )
        # baostock登录消息混在stdout，取最后一行才是真实数据
        lines = [l for l in code.stdout.strip().split('\n') if l]
        last = lines[-1] if lines else ''
        if last and ',' in last:
            parts = last.split(',')
            if len(parts) >= 3:
                current_price = float(parts[0])
                ma20_val = float(parts[1])
                pct_val = float(parts[2])
                result['index_above_ma20'] = current_price > ma20_val
                result['index_pct'] = pct_val
                print(f"   大盘检查: 上证={current_price:.2f} MA20={ma20_val:.2f} 偏离={pct_val:+.2f}%")
    except Exception as e:
        print(f"   ⚠️ 大盘环境检查失败: {e}")

    try:
        # 2. 昨日涨停股今日连板率
        import akshare as ak
        today = datetime.now().strftime('%Y%m%d')
        yesterday = (datetime.now() - timedelta(days=1)).strftime('%Y%m%d')
        if datetime.now().weekday() == 0:  # 周一往前推到周五
            yesterday = (datetime.now() - timedelta(days=3)).strftime('%Y%m%d')

        yzt = ak.stock_zt_pool_em(date=yesterday)
        tzt = ak.stock_zt_pool_em(date=today)
        if not yzt.empty and not tzt.empty:
            y_names = set(yzt['名称'].tolist())
            t_names = set(tzt['名称'].tolist())
            continue_board = y_names.intersection(t_names)
            rate = len(continue_board) / len(yzt) * 100 if len(yzt) > 0 else 0
            result['continue_board_rate'] = rate
            print(f"   大盘检查: 昨日涨停{yzt.shape[0]}只，今日连板{len(continue_board)}只，连板率={rate:.1f}%")
    except Exception as e:
        print(f"   ⚠️ 连板率检查失败: {e}")

    # 综合判断
    weak = (not result['index_above_ma20']) or (result['continue_board_rate'] < 20)
    result['weak'] = weak
    if weak:
        parts = []
        if not result['index_above_ma20']:
            parts.append(f"上证偏离MA20{result['index_pct']:+.1f}%")
        if result['continue_board_rate'] < 20:
            parts.append(f"连板率{result['continue_board_rate']:.0f}%<20%")
        result['desc'] = "⚠️ 弱势（" + "，".join(parts) + "）"
    else:
        result['desc'] = f"✅ 正常（上证偏离MA20{result['index_pct']:+.1f}%，连板率{result['continue_board_rate']:.0f}%）"

    return result

# ===================== 题材首板统计 =====================
def get_zt_pool_today():
    """获取今日涨停池，按题材统计首板数量（含连板股）"""
    try:
        import akshare as ak
        today = datetime.now().strftime('%Y%m%d')
        
        # 获取今日涨停数据
        zt_df = ak.stock_zt_pool_em(date=today)
        
        if zt_df is None or zt_df.empty:
            print(f"⚠️ 今日({today})涨停数据为空，可能是非交易日或数据未更新")
            return {}, {}
        
        # 按题材分组，统计涨停数量（含连板，不排除）
        # akshare返回"所属行业"字段
        sector_col = None
        possible_cols = ['所属行业', '行业', '板块', '板块名称']
        for col in possible_cols:
            if col in zt_df.columns:
                sector_col = col
                break
        
        if sector_col is None:
            print(f"⚠️ 涨停数据无题材字段，可用列: {list(zt_df.columns)}")
            return {}, {}
        
        # 统计每个题材的涨停数量
        sector_count = zt_df.groupby(sector_col).size().to_dict()
        
        # 同时获取每只股票详细信息（连板数+成交额+封板时间，用于一字板排序）
        stock_info = {}
        name_col = None
        for col in ['名称', '股票名称', 'name']:
            if col in zt_df.columns:
                name_col = col
                break

        lianban_col = None
        for col in ['连板数', '连板']:
            if col in zt_df.columns:
                lianban_col = col
                break

        amount_col = '成交额' if '成交额' in zt_df.columns else None
        time_col = '首次封板时间' if '首次封板时间' in zt_df.columns else None
        seal_fund_col = '封板资金' if '封板资金' in zt_df.columns else None

        for _, row in zt_df.iterrows():
            sector = row[sector_col]
            name = row.get(name_col, '未知')
            lianban = int(row[lianban_col]) if lianban_col and pd.notna(row.get(lianban_col)) else 0
            amount = float(row[amount_col]) if amount_col and pd.notna(row.get(amount_col)) else 0
            seal_time = str(row.get(time_col, '9999')) if time_col else '9999'
            seal_fund = float(row.get(seal_fund_col, 0)) if seal_fund_col else 0
            # 一字板评估：封板时间早(分钟) + (1 - 封板资金/成交额)作为稳定性分数
            # 时间越早越好，稳定性越高越好 → 分数越低越像一字板
            try:
                h, m = int(seal_time[:2]), int(seal_time[2:4])
                time_min = h * 60 + m
            except:
                time_min = 9999
            # 封板稳定性：封板资金/成交额越高=封板越稳=主力控盘=一字板概率高
            stability = (seal_fund / amount) if amount > 0 else 0
            # 一字板得分 = 封板时间(分钟) - 稳定性分数*1000，越低越前
            # 时间早(9:25=565分)且稳定性高(>0.9)=主力共识强=真一字板
            yiziban_score = time_min - stability * 1000

            if sector not in stock_info:
                stock_info[sector] = []
            stock_info[sector].append({
                'name': name,
                'lianban': lianban,
                'amount': amount,
                'seal_time': seal_time,
                'yiziban_score': yiziban_score
            })
        
        return sector_count, stock_info

    except Exception as e:
        print(f"⚠️ 获取今日涨停池失败: {e}")
        return {}, {}


# ===================== 开盘啦式板块资金流分析 =====================
def get_sector_fund_flow():
    """
    获取行业板块资金流数据（开盘啦式分析）
    返回：行业和概念板块的主力净额、涨跌幅、领涨股
    """
    try:
        import akshare as ak
        ind_df = ak.stock_fund_flow_industry()
        con_df = ak.stock_fund_flow_concept()
        return ind_df, con_df
    except Exception as e:
        print(f"⚠️ 获取板块资金流失败: {e}")
        return pd.DataFrame(), pd.DataFrame()


def analyze_sector_fund_flow(ind_df, con_df, today_zt_sectors):
    """
    开盘啦式板块分析：
    1. 找出主力净额为正的行业/概念
    2. 结合题材涨停数量，筛选主线候选
    3. 按主力净额排序，给出强度排名
    
    条件（参考开盘啦）：
    - 主力净额为正（+）
    - 题材内有涨停股
    - 有领涨股且涨幅较大
    """
    results = []
    
    # 分析行业板块
    for _, row in ind_df.iterrows():
        name = row['行业']
        net_flow = float(row['净额']) if pd.notna(row['净额']) else 0
        chg = float(row['行业-涨跌幅']) if pd.notna(row['行业-涨跌幅']) else 0
        inflow = float(row['流入资金']) if pd.notna(row['流入资金']) else 0
        outflow = float(row['流出资金']) if pd.notna(row['流出资金']) else 0
        leader = row['领涨股'] if pd.notna(row['领涨股']) else ''
        leader_chg = float(row['领涨股-涨跌幅']) if pd.notna(row['领涨股-涨跌幅']) else 0
        
        results.append({
            '板块': name,
            '类型': '行业',
            '涨跌幅': chg,
            '主力净额': net_flow,
            '净额亿': f"{net_flow:.1f}亿",
            '流入': inflow,
            '流出': outflow,
            '领涨股': leader,
            '领涨股涨幅': leader_chg,
            '今日涨停数': today_zt_sectors.get(name, 0)
        })
    
    # 分析概念板块
    for _, row in con_df.iterrows():
        name = row['行业']
        net_flow = float(row['净额']) if pd.notna(row['净额']) else 0
        chg = float(row['行业-涨跌幅']) if pd.notna(row['行业-涨跌幅']) else 0
        inflow = float(row['流入资金']) if pd.notna(row['流入资金']) else 0
        outflow = float(row['流出资金']) if pd.notna(row['流出资金']) else 0
        leader = row['领涨股'] if pd.notna(row['领涨股']) else ''
        leader_chg = float(row['领涨股-涨跌幅']) if pd.notna(row['领涨股-涨跌幅']) else 0
        
        results.append({
            '板块': name,
            '类型': '概念',
            '涨跌幅': chg,
            '主力净额': net_flow,
            '净额亿': f"{net_flow:.1f}亿",
            '流入': inflow,
            '流出': outflow,
            '领涨股': leader,
            '领涨股涨幅': leader_chg,
            '今日涨停数': today_zt_sectors.get(name, 0)
        })
    
    return pd.DataFrame(results)


def get_zt_pool_by_date(date_str):
    """获取指定日期涨停池（含连板数，用于判断双2板）"""
    try:
        import akshare as ak
        zt_df = ak.stock_zt_pool_em(date=date_str)

        if zt_df is None or zt_df.empty:
            return {}, set()

        sector_col = None
        for col in ['所属行业', '行业', '板块', '板块名称']:
            if col in zt_df.columns:
                sector_col = col
                break

        if sector_col is None:
            return {}, set()

        # 统计每个题材的涨停数量
        sector_count = zt_df.groupby(sector_col).size().to_dict()

        # 判断每个题材是否有双2板（≥2只同日2板=连板数=2）
        lianban_col = None
        for col in ['连板数', '连板']:
            if col in zt_df.columns:
                lianban_col = col
                break

        double_2_sectors = set()
        if lianban_col:
            for _, row in zt_df.iterrows():
                lianban = int(row[lianban_col]) if pd.notna(row.get(lianban_col)) else 0
                if lianban == 2:
                    double_2_sectors.add(row[sector_col])

        return sector_count, double_2_sectors

    except Exception as e:
        print(f"⚠️ 获取{date_str}涨停池失败: {e}")
        return {}, set()


def get_zt_pool_yesterday():
    """获取昨日涨停池（含连板数，用于判断双2板）"""
    yesterday = (datetime.now() - timedelta(days=1)).strftime('%Y%m%d')
    return get_zt_pool_by_date(yesterday)


def build_sector_table(today_counts, yesterday_counts, day3_counts, stock_info, double_2_sectors=None):
    """
    构建题材涨停汇总表
    排序规则：
      1. 题材内有一字板（成交额极小+封板时间极早）的股票排在最前
      2. 其他股票按连板数降序排列
      3. 整体题材：连续3天≥5家排前 > 昨日双2板 > 连续两天≥5家 > 今日涨停数降序
    """
    if double_2_sectors is None:
        double_2_sectors = set()

    all_sectors = set(today_counts.keys()) | set(yesterday_counts.keys()) | set(day3_counts.keys())

    rows = []
    for sector in all_sectors:
        today = today_counts.get(sector, 0)
        yesterday = yesterday_counts.get(sector, 0)
        day3 = day3_counts.get(sector, 0)
        change = today - yesterday

        stocks = stock_info.get(sector, [])
        stocks.sort(key=lambda x: x.get('yiziban_score', 99999))
        is_hot_2day = today >= SECTOR_HOT_MIN and yesterday >= SECTOR_HOT_MIN  # 连续两天≥5
        is_hot_3day = today >= SECTOR_HOT_MIN and yesterday >= SECTOR_HOT_MIN and day3 >= SECTOR_HOT_MIN  # 连续3天≥5
        has_double_2 = sector in double_2_sectors

        stock_strs = []
        for s in stocks[:6]:
            yiziban = '★' if s.get('yiziban_score', 99999) < 0 else ''
            stock_strs.append(f"{yiziban}{s['name']}({s['lianban']}板)")

        rows.append({
            '题材': sector,
            '今日涨停': today,
            '昨日涨停': yesterday,
            '3天前涨停': day3,
            '变化': change,
            '昨日双2板': '✅' if has_double_2 else '⚪',
            '连续两天≥5': '✅' if is_hot_2day else '⚪',
            '连续3天≥5': '✅' if is_hot_3day else '⚪',
            '涨停股票': ' | '.join(stock_strs)
        })

    df = pd.DataFrame(rows)
    df = df.sort_values(
        ['连续3天≥5', '昨日双2板', '连续两天≥5', '今日涨停'],
        ascending=[False, False, False, False]
    )
    return df


def check_sector_hot(sector, today_counts, yesterday_counts):
    """检查某题材是否满足连续两天首板≥5家"""
    today = today_counts.get(sector, 0)
    yesterday = yesterday_counts.get(sector, 0)
    return today >= SECTOR_HOT_MIN and yesterday >= SECTOR_HOT_MIN


# ===================== 新浪实时价格 =====================
import requests as _requests

def get_sina_realtime(codes):
    """
    批量获取新浪财经实时价格
    codes: ['sh601991', 'sz000925', ...]
    返回: {code: {'name': str, 'current': float, 'pctChg': float, 'high': float, 'low': float, 'open': float, 'prev_close': float, 'time': str}}
    """
    if not codes:
        return {}
    try:
        url = f"https://hq.sinajs.cn/list={','.join(codes)}"
        headers = {'Referer': 'https://finance.sina.com.cn', 'User-Agent': 'Mozilla/5.0'}
        resp = _requests.get(url, headers=headers, timeout=10)
        resp.encoding = 'gbk'
        results = {}
        for line in resp.text.strip().split('\n'):
            if 'hq_str_' not in line:
                continue
            code_part = line.split('hq_str_')[1].split('=')[0].strip()
            content = line.split('"')[1]
            fields = content.split(',')
            if len(fields) < 32:
                continue
            try:
                current = float(fields[3])
                prev_close = float(fields[2])
                open_p = float(fields[1])
                high = float(fields[4])
                low = float(fields[5])
                pctChg = (current - prev_close) / prev_close * 100 if prev_close else 0
                results[code_part] = {
                    'name': fields[0],
                    'current': current,
                    'pctChg': pctChg,
                    'open': open_p,
                    'high': high,
                    'low': low,
                    'prev_close': prev_close,
                    'time': f"{fields[30]} {fields[31]}" if len(fields) > 31 else ''
                }
            except (ValueError, IndexError):
                continue
        return results
    except Exception as e:
        print(f"⚠️ 新浪实时价格获取失败: {e}")
        return {}


# ===================== 股票MA13数据 =====================
def get_ma_data(code, days=70):
    """获取MA13/MA50数据（日K）"""
    end_date = datetime.now().strftime('%Y-%m-%d')
    start_date = (datetime.now() - timedelta(days=days)).strftime('%Y-%m-%d')

    rs = bs.query_history_k_data_plus(
        code,
        'date,open,high,low,close,volume,amount,pctChg',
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
    for col in ['open', 'high', 'low', 'close', 'volume', 'amount', 'pctChg']:
        df[col] = pd.to_numeric(df[col], errors='coerce')

    df['ma13'] = df['close'].rolling(13).mean()
    df['ma10'] = df['close'].rolling(10).mean()
    df['ma50'] = df['close'].rolling(50).mean()
    df['vol_ma5'] = df['volume'].rolling(5).mean()
    df['is_zt'] = (abs(df['close'] - df['high']) < 0.01) & (df['pctChg'] > 9.5)

    last = df.iloc[-1]
    ma13 = last['ma13'] if pd.notna(last['ma13']) else None
    ma10 = last['ma10'] if pd.notna(last['ma10']) else None
    ma50 = last['ma50'] if pd.notna(last['ma50']) else None
    close = last['close']
    vol_ratio = float(last['volume']) / float(last['vol_ma5']) if pd.notna(last['vol_ma5']) and last['vol_ma5'] > 0 else None

    # 最近一次涨停
    zt_days = df[df['is_zt']]
    last_zt = zt_days.iloc[-1] if len(zt_days) > 0 else None

    # 近20日最高成交额
    recent_20 = df.tail(20)
    max_amount = float(recent_20['amount'].max()) if len(recent_20) > 0 else None
    cur_amount = float(last['amount']) if pd.notna(last['amount']) else None
    shrink_ratio = (cur_amount / max_amount * 100) if max_amount and cur_amount else None

    # 最近5日数据
    recent5 = df.tail(5)

    # 计算历史最高收盘价（用于判断距高点）
    high_20 = float(recent_20['close'].max()) if len(recent_20) > 0 else None

    return {
        'close': close,
        'ma10': ma10,
        'ma13': ma13,
        'ma50': ma50,
        'date': str(last['date'])[:10],
        'vol_ratio': vol_ratio,
        'vol_ma5': float(last['vol_ma5']) if pd.notna(last['vol_ma5']) else None,
        'last_zt': str(last_zt['date'])[:10] if last_zt is not None else None,
        'max_amount_20d': max_amount,
        'cur_amount': cur_amount,
        'shrink_ratio': shrink_ratio,
        'high_20': high_20,
        'recent5': recent5[['date', 'close', 'pctChg', 'amount']].to_dict('records'),
    }


# ===================== 30分钟K线数据（盘中监控）=====================
def get_ma30_data(code, days=5):
    """获取30分钟K线数据，用于盘中实时监控MA50/MA55
    
    修哥战法：30分钟K线动态MA50是盘中买入参考，MA55是止损线
    由于是30分钟，一天有8个30分钟K线，所以5天=40个K线
    """
    end_date = datetime.now().strftime('%Y-%m-%d')
    start_date = (datetime.now() - timedelta(days=days)).strftime('%Y-%m-%d')
    
    rs = bs.query_history_k_data_plus(
        code,
        'date,time,open,high,low,close,volume,amount',
        start_date=start_date,
        end_date=end_date,
        frequency='30',
        adjustflag='3'
    )
    
    data = []
    while rs.error_code == '0' and rs.next():
        data.append(rs.get_row_data())
    
    if not data:
        return None
    
    df = pd.DataFrame(data, columns=rs.fields)
    for col in ['open', 'high', 'low', 'close', 'volume', 'amount']:
        df[col] = pd.to_numeric(df[col], errors='coerce')
    
    # 30分钟K线的MA50和MA55
    df['ma50'] = df['close'].rolling(50).mean()
    df['ma55'] = df['close'].rolling(55).mean()
    
    last = df.iloc[-1]
    ma50 = last['ma50']
    ma55 = last['ma55']
    close = last['close']
    
    # 计算30分钟成交量MA5（用于判断缩量）
    df['vol_ma5'] = df['volume'].rolling(5).mean()
    last_vol = last['volume']
    vol_ma5 = last['vol_ma5'] if 'vol_ma5' in last.index and pd.notna(last['vol_ma5']) else last_vol
    vol_ratio_30 = float(last_vol / vol_ma5) if vol_ma5 and vol_ma5 > 0 else 1.0
    
    # 距离MA50和MA55的偏离
    ma50_dev = (close - ma50) / ma50 * 100 if ma50 and ma50 > 0 else None
    ma55_dev = (close - ma55) / ma55 * 100 if ma55 and ma55 > 0 else None
    
    return {
        'close': close,
        'ma50': ma50,
        'ma55': ma55,
        'vol_ratio': vol_ratio_30,
        'ma50_dev': ma50_dev,  # 偏离MA50百分比
        'ma55_dev': ma55_dev,  # 偏离MA55百分比
        'date': str(last['date'])[:10],
        'time': str(last['time']),
    }


# ===================== 信号A分析 =====================
def analyze_signal_a(stock_name, code, sector, data, sector_hot=False, market_env=None):
    """生成信号A分析内容
    
    盘中实时监控逻辑：
    1. 获取30分钟K线数据（MA50=买入参考，MA55=止损线）
    2. 当30分钟价格接近MA50时触发盘中提醒
    3. 结合日线MA10支撑分析 + 30分钟MA50/MA55做决策
    """
    close = data.get('close')
    ma10 = data.get('ma10')
    ma13 = data.get('ma13')
    ma50 = data.get('ma50')
    pct_from_ma10 = (close - ma10) / ma10 * 100 if ma10 and close else None
    pct_from_ma13 = (close - ma13) / ma13 * 100 if ma13 and close else None
    pct_from_ma50 = (close - ma50) / ma50 * 100 if ma50 and close else None
    rt_pct = data.get('pct_chg_rt')
    rt_high = data.get('high_rt')
    rt_low = data.get('low_rt')

    # ========== 盘中30分钟K线实时监控 ==========
    # 修哥战法：30分钟MA50是盘中买入参考，MA55是止损线
    # 盘中股价可能瞬间踩到MA10又弹起来，日K看不到但30分钟能看到
    m30_data = get_ma30_data(code)
    m30_info = ""
    if m30_data and m30_data.get('ma50') and m30_data.get('ma55'):
        m30_close = m30_data['close']
        m30_ma50 = m30_data['ma50']
        m30_ma55 = m30_data['ma55']
        m30_dev = m30_data['ma50_dev']
        m30_vol = m30_data['vol_ratio']
        
        # 30分钟MA50偏离判断
        if m30_dev is not None:
            if abs(m30_dev) < 1.0:
                m30_status = "✅ 30分钟价格紧贴MA50（最强支撑）"
            elif m30_dev < 0:
                m30_status = f"🔔 30分钟价格偏离MA50 {m30_dev:.1f}%"
            else:
                m30_status = f"⏸️ 30分钟价格高于MA50 {m30_dev:.1f}%"
            
            # 30分钟量能判断
            if m30_vol < 0.7:
                m30_vol_info = "✅ 缩量（主力控盘）"
            elif m30_vol < 1.2:
                m30_vol_info = "⚡ 正常量"
            else:
                m30_vol_info = f"⚠️ 放量({m30_vol:.1f}x)"
            
            m30_time = m30_data.get('time', '')
            m30_info = f"**盘中30分钟K线**（{m30_time}）：\n- {m30_status}\n- 30分钟MA50={m30_ma50:.2f}，MA55={m30_ma55:.2f}\n- {m30_vol_info}\n\n"

    # ========== MA10支撑强度分析（基于24个案例规律）==========
    vol_ratio = data.get('vol_ratio')  # 当前成交量/5日均量
    vol_ma5 = data.get('vol_ma5')
    cur_volume = data.get('close')  # 用close代替volume做判断

    # MA10支撑强度判断
    # ✅ 缩量支撑（量比<0.8）：主力没跑，支撑强，反弹概率高
    # ⚠️ 正常量（0.8-1.5倍）：支撑中等，需结合题材
    # 🔴 放量警惕（量比>1.5）：抛压过大，MA10可能撑不住
    ma10_support = "无数据"
    ma10_support_detail = ""
    if vol_ratio is not None:
        if vol_ratio < 0.7:
            ma10_support = "✅ MA10缩量支撑强"
            ma10_support_detail = f"（量比{vol_ratio:.1f}x，主力未出逃）"
        elif vol_ratio < 1.2:
            ma10_support = "⚡ MA10正常量支撑"
            ma10_support_detail = f"（量比{vol_ratio:.1f}x，观望）"
        elif vol_ratio < 1.5:
            ma10_support = "⚠️ MA10偏高量"
            ma10_support_detail = f"（量比{vol_ratio:.1f}x，注意抛压）"
        else:
            ma10_support = "🔴 MA10放量警惕"
            ma10_support_detail = f"（量比{vol_ratio:.1f}x，警惕跌破！）"

    # 题材配合判断
    # 有题材异动 + 缩量 = 双重确认，反弹概率高
    # 有题材异动 + 放量 = 可能有板块轮动机会
    if sector_hot and vol_ratio is not None and vol_ratio < 1.2:
        ma10_confidence = "高"
        ma10_confidence_detail = "（题材热度+缩量，双重确认）"
    elif sector_hot and vol_ratio is not None and vol_ratio >= 1.5:
        ma10_confidence = "中"
        ma10_confidence_detail = "（题材热度满足，但量能偏大）"
    elif vol_ratio is not None and vol_ratio < 0.7:
        ma10_confidence = "高"
        ma10_confidence_detail = "（缩量，主力控盘）"
    elif vol_ratio is not None and vol_ratio >= 1.5:
        ma10_confidence = "低"
        ma10_confidence_detail = "（放量，可能跌破MA10）"
    else:
        ma10_confidence = "中"
        ma10_confidence_detail = "（需持续观察）"

    # 支撑位
    supports = []
    if ma10:
        supports.append(f"MA10={ma10:.2f}")
    if ma13:
        supports.append(f"MA13={ma13:.2f}")
    if ma50:
        supports.append(f"MA50={ma50:.2f}")
    last_zt = data.get('last_zt')
    if last_zt:
        supports.append(f"最近涨停={last_zt}")

    # 缩量判断
    shrink = data.get('shrink_ratio')
    vol_ok = bool(shrink and shrink < 60)

    # 判断当前处于哪个信号层
    if pct_from_ma13 is None:
        signal_level = "数据不足"
    elif pct_from_ma13 < TRIGGER_CONFIRM_LOW:
        signal_level = "⚠️ 跌破MA13下方"
    elif pct_from_ma13 <= TRIGGER_CONFIRM_HIGH:
        signal_level = "✅ 信号A确认区间(0-3%)"
    elif abs(pct_from_ma13) <= abs(TRIGGER_WARN_HIGH):
        signal_level = "🔔 信号A预警区间(±5%)"
    else:
        signal_level = "⏸️ 超出监控区间"

    # 买卖建议
    if pct_from_ma13 is None:
        suggestion = "❌ 数据不足"
        action = "未知"
    elif pct_from_ma13 < 0:
        suggestion = "⚠️ 已跌破MA13，不抄底，等站回MA13"
        action = "观望"
    elif pct_from_ma13 <= 2 and vol_ok and sector_hot:
        suggestion = "✅ 接近MA13 + 缩量 + 题材热度满足，建议关注买入机会"
        action = "强烈建议买入"
    elif pct_from_ma13 <= TRIGGER_CONFIRM_HIGH:
        suggestion = "✅ 进入MA13上方3%区间，题材热度满足时可买入"
        action = "建议买入"
    elif abs(pct_from_ma13) <= abs(TRIGGER_WARN_HIGH):
        suggestion = "🔔 进入MA13±5%预警区间，持续观察"
        action = "持续观察"
    else:
        suggestion = "⏸️ 距MA13超过5%，等待回调"
        action = "等待"

    # 组消息
    close_str = f"{close:.2f}" if close else "无数据"
    ma10_str = f"{ma10:.2f}" if ma10 else "无数据"
    pct_ma10_str = f"{pct_from_ma10:+.2f}%" if pct_from_ma10 is not None else "无数据"
    ma13_str = f"{ma13:.2f}" if ma13 else "无数据"
    pct_str = f"{pct_from_ma13:+.2f}%" if pct_from_ma13 is not None else "无数据"
    abs_pct_str = f"{abs(pct_from_ma13):.2f}%" if pct_from_ma13 is not None else "无数据"
    ma50_str = f"{ma50:.2f}" if ma50 else "无数据"
    pct_ma50_str = f"{pct_from_ma50:+.2f}%" if pct_from_ma50 is not None else "无数据"

    rt_pct_str = f"{rt_pct:+.2f}%" if rt_pct is not None else None
    rt_info_parts = []
    if rt_pct_str:
        rt_info_parts.append(f"今日涨幅={rt_pct_str}")
    if rt_high:
        rt_info_parts.append(f"今日最高={rt_high:.2f}")
    if rt_low:
        rt_info_parts.append(f"今日最低={rt_low:.2f}")
    rt_extra = " | ".join(rt_info_parts) if rt_info_parts else None

    msg = f"📊 **信号A分析 - {stock_name}({code})**\n\n**{signal_level}**\n"
    msg += m30_info

    if pct_from_ma50 is not None and ma50 is not None:
        base = f"""**基本数据：**
- 现价：{close_str}
- MA10：{ma10_str}（距MA10: {pct_ma10_str}）
- MA13：{ma13_str}（距MA13: {pct_str}，{abs_pct_str}）
- MA50：{ma50_str}（距MA50: {pct_ma50_str}）"""
    else:
        base = f"""**基本数据：**
- 现价：{close_str}
- MA10：{ma10_str}（距MA10: {pct_ma10_str}）
- MA13：{ma13_str}（距MA13: {pct_str}，{abs_pct_str}）"""
    if rt_extra:
        base += f"\n- {rt_extra}"
    msg += base + "\n"

    cur_amount = data.get('cur_amount')
    max_amount = data.get('max_amount_20d')
    cur_str = f"{cur_amount:.0f}万（{cur_amount/10000:.2f}亿）" if cur_amount else "无数据"
    max_str = f"{max_amount:.0f}万（{max_amount/10000:.2f}亿）" if max_amount else "无数据"
    shrink_str = f"{shrink:.1f}%" if shrink else "无数据"

    msg += f"""**题材：** {sector}
**题材热度：** {'✅ 连续两天首板≥5家' if sector_hot else '⚪ 不满足连续两天≥5家'}
**大盘环境：** {market_env['desc'] if market_env else '未知'}{' ← 信号有效性降低' if market_env and market_env.get('weak') else ''}
**最近涨停：** {last_zt or '无'}

**成交量分析：**
- 当前成交额：{cur_str}
- 近20日最高：{max_str}
- 缩量比例：{shrink_str} {'✅ 缩量' if vol_ok else '⚠️ 未明显缩量'}

**🎯 MA10支撑分析：**
- {ma10_support} {ma10_support_detail}
- 置信度：{ma10_confidence}级{ma10_confidence_detail}

**支撑位：** {' | '.join(supports) if supports else '无数据'}

**最近5日：**
"""
    for row in data.get('recent5', []):
        pct = row.get('pctChg')
        pct_str2 = f"{pct:+.2f}%" if pct else "0.00%"
        close_val = row.get('close')
        close_str2 = f"{close_val:.2f}" if close_val else "无数据"
        date_val = str(row.get('date', ''))[:10]
        msg += f"- {date_val}  收{close_str2}  {pct_str2}\n"

    ma50_final = f"{ma50:.2f}" if ma50 else "无数据"
    msg += f"""
**信号A判断：** {suggestion}
**操作建议：** {action}

**止损位：** {ma50_final}（跌破MA50无条件出）
"""
    return msg, action


# ===================== 主程序 =====================
def main():
    now = datetime.now()
    print(f"\n{'='*70}")
    print(f"【{now.strftime('%Y-%m-%d %H:%M')}】股票池监控 V5 开始")
    print(f"{'='*70}")
    
    # ---- 第零步：开盘啦式板块资金流分析 ----
    print(f"\n💰 开盘啦式板块资金流分析...")
    ind_df, con_df = get_sector_fund_flow()
    
    # 获取今日涨停池（仅用来做题材涨停数统计）
    today_counts, stock_info = get_zt_pool_today()
    
    if not ind_df.empty and today_counts:
        # 合并行业+概念，分析主力净额
        flow_df = analyze_sector_fund_flow(ind_df, con_df, today_counts)
        
        # 主力净额为正的板块（最强信号）
        positive_flow = flow_df[flow_df['主力净额'] > 0].sort_values('主力净额', ascending=False)
        # 有涨停的主流板块
        hot_sectors = positive_flow[positive_flow['今日涨停数'] > 0].sort_values('主力净额', ascending=False)
        
        print(f"\n{'='*70}")
        print(f"💰 开盘啦式板块资金流（主力净额为正 + 有涨停板）")
        print(f"{'='*70}")
        print(f"{'板块':<16} {'类型':>4} {'涨跌幅':>7} {'主力净额':>10} {'涨停数':>6} {'领涨股':>8}")
        print(f"{'-'*70}")
        for _, row in hot_sectors.head(15).iterrows():
            zt_mark = f"🔥" if row['今日涨停数'] >= 3 else "  "
            print(f"{row['板块']:<14} {row['类型']:>4} {row['涨跌幅']:>+6.2f}% {row['净额亿']:>10}   {row['今日涨停数']:>4}{zt_mark}  {row['领涨股']:>8}")
        
        # 主力净额前10（不限有没有涨停）
        print(f"\n{'='*70}")
        print(f"📊 主力净额排名前10（不限是否有涨停）")
        print(f"{'='*70}")
        print(f"{'板块':<16} {'类型':>4} {'涨跌幅':>7} {'主力净额':>10} {'涨停数':>6}")
        print(f"{'-'*70}")
        for _, row in positive_flow.head(10).iterrows():
            print(f"{row['板块']:<14} {row['类型']:>4} {row['涨跌幅']:>+6.2f}% {row['净额亿']:>10}   {row['今日涨停数']:>4}")
    else:
        print("⚠️ 板块资金流数据获取失败")
    
    # ---- 第一步：题材首板统计（带3天连续验证）----
    print(f"\n📊 题材首板统计（主线确认双轨制）...")
    yesterday_counts, double_2_sectors_y = get_zt_pool_yesterday()

    # 获取前天数据（用于连续3天判断）
    # 找最近的交易日：today - 2天（跳过周末）
    day_before_yesterday = (datetime.now() - timedelta(days=3)).strftime('%Y%m%d')
    day3_counts, _ = get_zt_pool_by_date(day_before_yesterday)
    # 如果前天没数据（周末），试day-4
    if not day3_counts:
        day_before_yesterday2 = (datetime.now() - timedelta(days=4)).strftime('%Y%m%d')
        day3_counts, _ = get_zt_pool_by_date(day_before_yesterday2)

    if today_counts:
        sector_df = build_sector_table(today_counts, yesterday_counts, day3_counts, stock_info, double_2_sectors_y)

        # ---- 题材初选检测（连续3天≥5家=主线确认）----
        new_main_themes = sector_df[
            (sector_df['连续3天≥5'] == '✅') &
            (sector_df['昨日双2板'] == '⚪')  # 双2板还没出现就已经连续3天5+
        ]['题材'].tolist()

        confirmed_themes = sector_df[
            (sector_df['连续3天≥5'] == '✅') &
            (sector_df['昨日双2板'] == '✅')  # 双2板确认+连续3天
        ]['题材'].tolist()

        print(f"\n{'='*70}")
        print(f"🚀 题材初选（新主线，连续3天首板≥5家，双2板尚未出现）")
        print(f"{'='*70}")
        if new_main_themes:
            for s in new_main_themes:
                row = sector_df[sector_df['题材']==s].iloc[0]
                print(f"   🆕 {s}: 今日{row['今日涨停']}个涨停 | 昨日{row['昨日涨停']}个 | {day_before_yesterday[4:]}/{day_before_yesterday2[4:]}也有5+")
                print(f"      → 这是连续3天5+！题材已确认，领先双2板至少3天！")
        else:
            print(f"   今日无新主线信号（连续3天5+但未出现双2板）")

        print(f"\n✅ 主线确认（连续3天5+ + 双2板双重验证）")
        for s in confirmed_themes:
            row = sector_df[sector_df['题材']==s].iloc[0]
            print(f"   🔥 {s}: 今日{row['今日涨停']}个 | 昨日双2板=✅ | 连续3天5+=✅")

        # 打印题材汇总表
        print(f"\n{'='*70}")
        print(f"📈 题材涨停汇总表（今日 {now.strftime('%Y-%m-%d')}）")
        print(f"{'='*70}")
        print(f"{'题材':<12} {'今涨停':>6} {'昨涨停':>6} {'3天前':>6} {'连续3天':>8} {'昨日双2':>8} {'涨停股票'}")
        print(f"{'-'*75}")

        for _, row in sector_df.head(15).iterrows():
            print(f"{row['题材']:<12} {row['今日涨停']:>6} {row['昨日涨停']:>6} {row.get('3天前涨停','-'):>6}   {row['连续3天≥5']:>6}   {row['昨日双2板']:>6}  {row['涨停股票']}")
        
        # 标记热门题材
        hot_sectors = set(sector_df[sector_df['连续两天≥5'] == '✅']['题材'].tolist())
        double_2_list = [s for s in hot_sectors if s in double_2_sectors_y]
        print(f"\n🔥 题材热度（连续两天首板≥{SECTOR_HOT_MIN}家）: {len(hot_sectors)}个")
        for s in hot_sectors:
            tag = '✅双2板' if s in double_2_sectors_y else ''
            print(f"   🔥 {s} {tag}")
    else:
        hot_sectors = set()
        print("⚠️ 今日涨停数据获取失败，跳过题材统计")

    # ---- 大盘环境检查 ----
    print(f"\n{'='*70}")
    print(f"🌏 大盘环境检查")
    print(f"{'='*70}")
    market_env = get_market_environment()
    print(f"大盘状态: {market_env['desc']}")
    if market_env['weak']:
        print("⚠️ 大盘弱势，信号A有效性降低，建议谨慎操作")
    else:
        print("✅ 大盘环境正常")

    # ---- 市场状态识别（DeepSeek风格）----
    print(f"\n{'='*70}")
    print(f"🧠 市场状态识别")
    print(f"{'='*70}")
    # 获取今日涨停池用于判断最高连板
    zt_today_df = None
    if today_counts:
        try:
            import akshare as ak
            zt_today_df = ak.stock_zt_pool_em(date=datetime.now().strftime('%Y%m%d'))
        except:
            pass
    state, state_name, state_desc, state_score = get_market_state(market_env, zt_today_df)
    params = get_strategy_params_by_state(state)
    max_holdings_str = '空仓' if params['max_holdings'] == 0 else f"最多{params['max_holdings']}只"
    print(f"📊 市场风格: {state_name}")
    print(f"   详细: {state_desc}")
    print(f"📌 策略参数: {params['mode']}模式 | 买点MA{params.get('entry_ma','无')} | 止损{params['stop_loss']}% | {max_holdings_str}")
    print(f"   仓位分层: 3板{params['position'].get(3,0)*100:.0f}% / 4板{params['position'].get(4,0)*100:.0f}% / 5板{params['position'].get(5,0)*100:.0f}%")
    if params.get('take_profit') == 'trailing':
        print(f"   止盈: 移动止盈(从高点回撤{params['trailing_pct']}%)")
    elif params.get('take_profit') == 'batch':
        print(f"   止盈: 分批止盈({params['batch_levels']})")
    else:
        print(f"   止盈: 不适用(空仓)")

    # ---- 环境指数（3板→5板股N天后走势分布）----
    print(f"\n{'='*70}")
    print(f"📈 环境指数（3板→5板后20日走势统计）")
    print(f"{'='*70}")
    env_index = get_environment_index(days_back=30, future_days=20)  # 20个交易日（约4周）
    if env_index['status'] == 'ok':
        print(f"🗓️ 统计样本: {env_index['total']}只3板→5板股票（过去30个交易日）")
        print(f"   A杀: {env_index['A杀']}只({env_index['A杀占比']}) | 二波: {env_index['二波']}只({env_index['二波占比']}) | 一波流: {env_index['一波流']}只({env_index['一波流占比']})")
        print(f"   → {env_index['env']}")
        if env_index['样本']:
            print(f"   最近样本:")
            for s in env_index['样本'][:5]:
                print(f"     {s['name']}: {s['reason']}")
    else:
        print(f"⚠️ 数据不足，无法计算环境指数")

    # ---- 第二步：股票池MA13/MA10监控 ----
    print(f"\n{'='*70}")
    print(f"📊 股票池监控（信号A + MA10买点）")
    print(f"{'='*70}")
    print(f"信号A预警层：MA13 ±{abs(TRIGGER_WARN_HIGH)}%")
    print(f"信号A确认层：MA13 {TRIGGER_CONFIRM_LOW}% ~ {TRIGGER_CONFIRM_HIGH}%")
    print(f"MA10买点层：日K动态MA10 ±{abs(MA10_TRIGGER_HIGH)}%（{MA10_BUY_CONFIRM_LOW}% ~ {MA10_BUY_CONFIRM_HIGH}%）\n")

    # 批量获取实时价格（注意：Sina需要sz000925格式，不是sz.000925）
    stock_codes_raw = [code for name, code, sector, status in STOCKS if status == "追踪中"]
    # 转换为新浪格式：sh.601991 -> sh601991
    stock_codes = [c.replace('.', '') for c in stock_codes_raw]
    code_map = dict(zip(stock_codes, stock_codes_raw))  # 新浪格式 -> 原始格式

    rt_prices_raw = get_sina_realtime(stock_codes)
    # 转换回原始格式的key
    rt_prices = {code_map.get(k, k): v for k, v in rt_prices_raw.items()}

    if rt_prices:
        print(f"📡 实时价格已获取（{len(rt_prices)}只）")
        for code, info in rt_prices.items():
            print(f"   {info['name']}({code}): {info['current']:.2f} {info['pctChg']:+.2f}%  [{info['time']}]")
        print()

    bs.login()
    triggered_confirm = []  # 第六步确认
    triggered_warn = []    # 第五步预警
    triggered_ma10_confirm = []  # MA10买点确认
    triggered_ma10_buy_zone = []  # MA10买点区间
    all_results = []

    for name, code, sector, status in STOCKS:
        if status != "追踪中":
            continue

        try:
            data = get_ma_data(code)
            if data['ma13'] is None or data['ma13'] == 0:
                print(f"⚠️ {name}: 数据不足")
                continue

            ma10 = data['ma10']
            ma13 = data['ma13']
            ma50 = data['ma50']

            # 优先使用实时价格，fallback到baostock收盘价
            rt = rt_prices.get(code)
            if rt:
                close = rt['current']
                pct = (close - ma13) / ma13 * 100 if ma13 else None
                pct_ma10 = (close - ma10) / ma10 * 100 if ma10 else None
                pct_ma50 = (close - ma50) / ma50 * 100 if ma50 else None
                price_source = "📡实时"
            else:
                close = data['close']
                pct = (close - ma13) / ma13 * 100 if ma13 else None
                pct_ma10 = (close - ma10) / ma10 * 100 if ma10 else None
                pct_ma50 = (close - ma50) / ma50 * 100 if ma50 else None
                price_source = "📊收盘"

            if pct is None:
                print(f"⚠️ {name}: 无法计算距MA13")
                continue

            # MA10买点判断（修哥交易策略核心：日K动态MA10±5%区间）
            ma10_in_buy_zone = pct_ma10 is not None and MA10_TRIGGER_LOW <= pct_ma10 <= MA10_TRIGGER_HIGH
            ma10_in_confirm = pct_ma10 is not None and MA10_BUY_CONFIRM_LOW <= pct_ma10 <= MA10_BUY_CONFIRM_HIGH

            # 判断触发层
            in_confirm = TRIGGER_CONFIRM_LOW <= pct <= TRIGGER_CONFIRM_HIGH
            in_warn = abs(pct) <= abs(TRIGGER_WARN_HIGH)

            # 题材热度检查（sector是themes列表，检查是否任一标签在热点板块中）
            sector_hot = any(st in hot_sectors for st in sector) if isinstance(sector, list) else sector in hot_sectors
            hot_flag = "🔥" if sector_hot else "  "

            # MA10买点标记
            ma10_flag = "🎯MA10买点区间" if ma10_in_buy_zone else ("✅MA10确认" if ma10_in_confirm else "")
            print(f"{hot_flag}{name}: {price_source}现价{close:.2f} MA13={ma13:.2f} 距MA13={pct:+.1f}% {'✅确认' if in_confirm else ('🔔预警' if in_warn else '')} | MA10={ma10:.2f} 距MA10={pct_ma10:+.1f}% {ma10_flag}")

            # 附加实时数据到data（用于信号A分析）
            data['close'] = close
            data['pct_chg_rt'] = rt['pctChg'] if rt else None
            data['high_rt'] = rt['high'] if rt else None
            data['low_rt'] = rt['low'] if rt else None

            all_results.append({
                'name': name, 'code': code, 'sector': sector,
                'close': close, 'ma10': ma10, 'ma13': ma13, 'ma50': ma50,
                'pct_ma10': pct_ma10, 'pct_ma13': pct, 'pct_ma50': pct_ma50,
                'ma10_in_buy_zone': ma10_in_buy_zone, 'ma10_in_confirm': ma10_in_confirm,
                'in_confirm': in_confirm, 'in_warn': in_warn,
                'sector_hot': sector_hot, 'data': data,
                'rt_info': rt
            })

            if in_confirm:
                msg, action = analyze_signal_a(name, code, sector, data, sector_hot, market_env)
                triggered_confirm.append({'name': name, 'code': code, 'msg': msg, 'action': action})
            elif in_warn:
                msg, action = analyze_signal_a(name, code, sector, data, sector_hot, market_env)
                triggered_warn.append({'name': name, 'code': code, 'msg': msg, 'action': action})

            # MA10买点触发（修哥交易策略：日K动态MA10±5%区间）
            if ma10_in_confirm:
                msg, action = analyze_signal_a(name, code, sector, data, sector_hot, market_env)
                triggered_ma10_confirm.append({'name': name, 'code': code, 'msg': msg, 'action': action, 'pct_ma10': pct_ma10, 'ma10': ma10})
            elif ma10_in_buy_zone:
                msg, action = analyze_signal_a(name, code, sector, data, sector_hot, market_env)
                triggered_ma10_buy_zone.append({'name': name, 'code': code, 'msg': msg, 'action': action, 'pct_ma10': pct_ma10, 'ma10': ma10})

        except Exception as e:
            print(f"❌ {name}: {e}")
            continue

    bs.logout()

    # ---- 第三步：汇总 ----
    print(f"\n{'='*70}")
    print(f"📊 监控汇总")
    print(f"{'='*70}")
    print(f"股票池：{len(all_results)}只")
    print(f"信号A确认（第六步，0-3%）：{len(triggered_confirm)}只")
    print(f"信号A预警（第五步，±5%）：{len(triggered_warn)}只")
    print(f"MA10买点确认（±5%区间）：{len(triggered_ma10_confirm)}只")
    print(f"MA10买点区间（±5%区间）：{len(triggered_ma10_buy_zone)}只")
    print(f"题材热度（连续两天≥{SECTOR_HOT_MIN}家）：{len(hot_sectors)}个")

    if triggered_confirm:
        print(f"\n✅ 进入信号A确认层（第六步）：")
        for t in triggered_confirm:
            print(f"   {t['name']} -> {t['action']}")

    if triggered_warn:
        print(f"\n🔔 进入信号A预警层（第五步）：")
        for t in triggered_warn:
            print(f"   {t['name']} -> {t['action']}")

    if triggered_ma10_confirm:
        print(f"\n🎯 进入MA10买点确认层：")
        for t in triggered_ma10_confirm:
            print(f"   {t['name']} -> 距MA10 {t['pct_ma10']:+.1f}% -> {t['action']}")

    if triggered_ma10_buy_zone:
        print(f"\n🔔 进入MA10买点区间：")
        for t in triggered_ma10_buy_zone:
            print(f"   {t['name']} -> 距MA10 {t['pct_ma10']:+.1f}% -> {t['action']}")

    if not triggered_confirm and not triggered_warn and not triggered_ma10_confirm and not triggered_ma10_buy_zone:
        print("\n今日无触发，继续观察。")

    # ---- 第四步：飞书通知 ----
    # 大盘环境+市场状态摘要（加在每条通知前面）
    state_color = params['color']
    market_header = (
        f"🌏 **大盘环境：** {market_env['desc']}{' ⚠️ 信号有效性降低' if market_env.get('weak') else ' ✅ 信号可执行'}\n"
        f"{state_color} **市场风格：** {params['mode']}模式 | 买点MA{params.get('entry_ma','无')} | 止损{params['stop_loss']}% | {'空仓' if params['max_holdings']==0 else '最多'+str(params['max_holdings'])+'只持仓'}"
    )
    
    # 发送飞书通知的函数
    def send_feishu(chat_id, message):
        """发送消息到飞书群"""
        import json, urllib.request, os
        # 获取token
        token_data = json.dumps({
            "app_id": os.environ.get("FEISHU_APP_ID", "cli_a9671601f4b81cc7"),
            "app_secret": os.environ.get("FEISHU_APP_SECRET", "buVdJbznz9tEEJ6B6Dnujcag7U4sZs6d")
        }).encode()
        req = urllib.request.Request(
            "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal",
            data=token_data,
            headers={"Content-Type": "application/json"}
        )
        resp = json.loads(urllib.request.urlopen(req).read())
        if resp.get("code") != 0:
            return False, f"Token error: {resp}"
        token = resp["tenant_access_token"]
        
        # 发送消息
        msg = {
            "receive_id": chat_id,
            "msg_type": "text",
            "content": json.dumps({"text": message})
        }
        data = json.dumps(msg).encode()
        req = urllib.request.Request(
            "https://open.feishu.cn/open-apis/im/v1/messages?receive_id_type=chat_id",
            data=data,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {token}"
            }
        )
        resp = json.loads(urllib.request.urlopen(req).read())
        return resp.get("code") == 0, resp
    
    # 飞书通知目标：阿瓜所在的VIP群
    # 注意：机器人只能发送消息到自己所在的群
    FEISHU_CHAT_ID = "oc_2797c170871869d5b658235191c6eeb9"
    
    if triggered_confirm:
        print(f"\n📤 发送信号A确认通知（{len(triggered_confirm)}只）...")
        for t in triggered_confirm:
            try:
                full_msg = market_header + "\n\n" + t['msg']
                success, result = send_feishu(FEISHU_CHAT_ID, full_msg)
                if success:
                    print(f"   ✅ {t['name']} 已通知")
                else:
                    print(f"   ⚠️ {t['name']} 发送失败: {result}")
            except Exception as e:
                print(f"   ⚠️ {t['name']} 异常: {e}")

    # MA10买点飞书通知（修哥交易策略）
    if triggered_ma10_confirm:
        print(f"\n📤 发送MA10买点确认通知（{len(triggered_ma10_confirm)}只）...")
        for t in triggered_ma10_confirm:
            try:
                ma10_alert_header = f"🎯 **MA10买点确认 - {t['name']}**（距MA10 {t['pct_ma10']:+.1f}%，MA10={t['ma10']:.2f}）\n\n"
                full_msg = market_header + "\n\n" + ma10_alert_header + t['msg']
                success, result = send_feishu(FEISHU_CHAT_ID, full_msg)
                if success:
                    print(f"   ✅ {t['name']} MA10买点已通知")
                else:
                    print(f"   ⚠️ {t['name']} 发送失败: {result}")
            except Exception as e:
                print(f"   ⚠️ {t['name']} 异常: {e}")

    if triggered_ma10_buy_zone:
        print(f"\n📤 发送MA10买点区间通知（{len(triggered_ma10_buy_zone)}只）...")
        for t in triggered_ma10_buy_zone:
            try:
                ma10_alert_header = f"🔔 **MA10买点区间 - {t['name']}**（距MA10 {t['pct_ma10']:+.1f}%，MA10={t['ma10']:.2f}）\n\n"
                full_msg = market_header + "\n\n" + ma10_alert_header + t['msg']
                success, result = send_feishu(FEISHU_CHAT_ID, full_msg)
                if success:
                    print(f"   ✅ {t['name']} MA10区间已通知")
                else:
                    print(f"   ⚠️ {t['name']} 发送失败: {result}")
            except Exception as e:
                print(f"   ⚠️ {t['name']} 异常: {e}")

    print(f"\n✅ 监控完成。信号A确认{len(triggered_confirm)}只，预警{len(triggered_warn)}只，MA10买点确认{len(triggered_ma10_confirm)}只，MA10区间{len(triggered_ma10_buy_zone)}只。")


if __name__ == '__main__':
    main()
