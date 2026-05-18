# -*- coding: utf-8 -*-
"""
MA10实时预警监控脚本 - 龙头精选池
监控股票池中所有股票，当价格触及MA10时发送飞书预警

【龙头精选池来源 - 修哥确认，2026-05-18】
从每日复盘中筛选，通过以下情况确认为龙头后加入：
  情况A: 双二板差距大（>10分钟）→ D1封板早的 = 龙头
  情况B: 双二板差距小（<5分钟）→ D2三板封板早的 = 龙头
  情况C: 双三板 → D2四板封板早的 = 龙头
  情况D: 双二板 + 题材内已有3/4板股票 → D2封板最快 = 龙头
  情况E: 四板PK胜出 ≠ 最终龙头（需市场验证后确认）

【龙头池维护规则】
1. 加入条件：三/四板PK胜出后加入监控池
2. 剔除条件：
   - 三波走完（涨幅>80% + 高位震荡或跌停）
   - 主力撤退（跌破MA50）
   - 题材证伪（板块热度下降）
3. 买入信号：回调到MA10 ±3%时提示分析

运行方式（交易时间段）：
  python monitor_ma10_realtime.py --once          # 单次执行
  python monitor_ma10_realtime.py --monitor       # 持续监控（每5分钟）

逻辑：
  1. 从stock_pool_config获取龙头精选池
  2. 用baostock获取MA10（收盘价均线）
  3. 用新浪API获取实时价格
  4. 当价格触及MA10（±3%容差）时发送初步预警
  5. 当价格触及MA10（±1%容差）时发送确认买入提示
"""

import requests
import baostock as bs
import pandas as pd
from datetime import datetime, timedelta
import time
import json
import os
import sys
import argparse

# ========== 飞书通知配置 ==========
FEISHU_WEBHOOK = os.environ.get('FEISHU_WEBHOOK', 'https://open.feishu.cn/open-apis/bot/v2/hook/cd483209-6288-4ab5-8257-55b0f6574bb0')
# 修哥飞书ID
FEISHU_USER_ID = 'ou_df547d0f5ddd3a5d5d43d92ec3b7dc1b'

# ========== 股票池 ==========
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from stock_pool_config import STOCK_POOL_CONFIG


# ========== 工具函数 ==========
def get_sina_codes(pool):
    """生成新浪格式的股票代码列表"""
    codes = []
    for name, info in pool.items():
        code = info['code']  # sh.601991 或 sz.000925
        # 转换为sina格式: sh601991
        sina_code = code.replace('.', '')
        codes.append(sina_code)
    return codes


def get_realtime_prices(codes):
    """从新浪API获取实时价格
    
    codes格式: ['sh601991', 'sz000925']
    返回: {code: {'price': float, 'pct_chg': float, 'volume': int, 'high': float, 'low': float}}
    """
    if not codes:
        return {}
    
    # 新浪API每次最多200只
    result = {}
    batch_size = 180
    for i in range(0, len(codes), batch_size):
        batch = codes[i:i+batch_size]
        codes_str = ','.join(batch)
        url = f'http://hq.sinajs.cn/list={codes_str}'
        headers = {
            'Referer': 'http://finance.sina.com.cn',
            'User-Agent': 'Mozilla/5.0'
        }
        try:
            r = requests.get(url, headers=headers, timeout=10)
            r.encoding = 'gbk'
            lines = r.text.strip().split('\n')
            for line in lines:
                if '=' not in line:
                    continue
                # var hq_str_sh601991="33,33,32.80,32.80,32.60,32.52,32.60,0,32.60,3000,..."
                # 格式: 名称,今开,昨收,今收,最高,最低,...
                try:
                    parts = line.split('"')[1].split(',')
                    if len(parts) > 10:
                        code_raw = line.split('hq_str_')[1].split('=')[0].strip()
                        name = parts[0]
                        open_price = float(parts[1]) if parts[1] else 0
                        prev_close = float(parts[2]) if parts[2] else 0
                        price = float(parts[3]) if parts[3] else 0
                        high = float(parts[4]) if parts[4] else 0
                        low = float(parts[5]) if parts[5] else 0
                        volume = int(parts[8]) if parts[8] else 0
                        amount = float(parts[9]) if parts[9] else 0
                        
                        pct_chg = (price - prev_close) / prev_close * 100 if prev_close > 0 else 0
                        
                        result[code_raw] = {
                            'name': name,
                            'price': price,
                            'prev_close': prev_close,
                            'pct_chg': pct_chg,
                            'high': high,
                            'low': low,
                            'volume': volume,
                            'amount': amount
                        }
                except (IndexError, ValueError):
                    continue
        except Exception as e:
            print(f'获取实时价格失败: {e}')
    
    return result


def get_ma_data_baostock(code):
    """用baostock获取MA5和MA10数据"""
    bs.login()
    try:
        end_date = datetime.now().strftime('%Y-%m-%d')
        start_date = (datetime.now() - timedelta(days=60)).strftime('%Y-%m-%d')
        
        rs = bs.query_history_k_data_plus(
            code,
            'date,open,high,low,close,volume',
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
        for col in ['open', 'high', 'low', 'close', 'volume']:
            df[col] = pd.to_numeric(df[col], errors='coerce')
        
        df['ma5'] = df['close'].rolling(5).mean()
        df['ma10'] = df['close'].rolling(10).mean()
        df['ma20'] = df['close'].rolling(20).mean()
        
        last = df.iloc[-1]
        return {
            'ma5': float(last['ma5']) if pd.notna(last['ma5']) else None,
            'ma10': float(last['ma10']) if pd.notna(last['ma10']) else None,
            'ma20': float(last['ma20']) if pd.notna(last['ma20']) else None,
            'close': float(last['close']),
            'date': str(last['date'])[:10]
        }
    finally:
        bs.logout()


def send_feishu_alert(title, content, at_user_id=None):
    """发送飞书消息"""
    if not FEISHU_WEBHOOK:
        print(f'⚠️ 未配置飞书WEBHOOK，跳过通知')
        print(f'【{title}】\n{content}')
        return False
    
    url = FEISHU_WEBHOOK
    headers = {'Content-Type': 'application/json'}
    
    # 构建消息内容
    msg_type = 'text'
    msg_content = f"【{title}】\n\n{content}"
    
    payload = {
        'msg_type': msg_type,
        'content': {'text': msg_content}
    }
    
    # 如果指定了用户，添加at
    if at_user_id:
        payload['at'] = {'at_user_ids': [at_user_id]}
    
    try:
        r = requests.post(url, json=payload, headers=headers, timeout=10)
        result = r.json()
        if result.get('code') == 0 or result.get('StatusCode') == 0:
            return True
        else:
            print(f'飞书发送失败: {result}')
            return False
    except Exception as e:
        print(f'飞书发送异常: {e}')
        return False


# ========== 核心监控逻辑 ==========
class MA10Monitor:
    def __init__(self):
        self.pool = STOCK_POOL_CONFIG
        self.last_alert_file = '/tmp/ma10_last_alerts.json'
        self.last_alerts = self._load_last_alerts()
    
    def _load_last_alerts(self):
        """加载上次预警记录，避免重复预警"""
        try:
            if os.path.exists(self.last_alert_file):
                with open(self.last_alert_file, 'r') as f:
                    return json.load(f)
        except:
            pass
        return {}
    
    def _save_last_alert(self, code, price, ma10):
        """保存预警记录"""
        self.last_alerts[code] = {
            'price': price,
            'ma10': ma10,
            'time': datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        }
        try:
            with open(self.last_alert_file, 'w') as f:
                json.dump(self.last_alerts, f, ensure_ascii=False, indent=2)
        except:
            pass
    
    def _should_alert(self, code, price, ma10):
        """判断是否需要预警（避免同一价位重复预警）
        
        触发条件：
        1. 价格在MA10±1%范围内（触及MA10）
        2. 距离上次预警超过30分钟
        """
        if code not in self.last_alerts:
            return True
        
        last = self.last_alerts[code]
        last_price = last['price']
        last_time = datetime.strptime(last['time'], '%Y-%m-%d %H:%M:%S')
        last_ma10 = last['ma10']
        
        # MA10偏差超过0.5元，重新预警
        if abs(ma10 - last_ma10) > 0.5:
            return True
        
        # 30分钟内同一价位不重复预警
        minutes_since = (datetime.now() - last_time).total_seconds() / 60
        if minutes_since < 30 and abs(price - last_price) < 0.05:
            return False
        
        return True
    
    def check_all_stocks(self):
        """检查所有股票是否触及MA10"""
        # 完全静默模式：没有任何输出
        # 只有在有预警时才输出（由调用方控制）
        
        # 1. 获取实时价格
        sina_codes = get_sina_codes(self.pool)
        realtime_data = get_realtime_prices(sina_codes)
        
        # 2. 检查每只股票
        alerts = []
        no_data = []
        
        for name, info in self.pool.items():
            code = info['code']  # sh.601991
            sina_code = code.replace('.', '')  # sh601991
            
            # 获取实时价格
            rt = realtime_data.get(sina_code)
            if not rt or rt['price'] == 0:
                no_data.append(name)
                continue
            
            price = rt['price']
            
            # 获取MA数据
            ma_data = get_ma_data_baostock(code)
            if not ma_data or not ma_data.get('ma10'):
                continue
            
            ma5 = ma_data['ma5']
            ma10 = ma_data['ma10']
            ma20 = ma_data['ma20']
            
            # 两级预警：
            # 1. 初步预警：价格接近MA10（±3%范围）
            # 2. 确认买入：价格触及MA10（±1%容差）
            near_ma10 = abs(price - ma10) / ma10 * 100 < 3.0 if ma10 else False
            touch_ma10 = abs(price - ma10) / ma10 * 100 < 1.0 if ma10 else False

            # ========== 风险检查：放量下跌/跌停 ==========
            pct_chg = rt['pct_chg']
            amount = rt['amount']  # 成交额（万元）
            prev_close = rt['prev_close']
            
            # 计算跌停价（主板10%，创业板20%）
            limit_down_price = prev_close * 0.9 if prev_close else 0
            is_limit_down = price > 0 and price <= limit_down_price * 1.01  # 触及跌停（±1%容差）
            
            # 风险条件：跌幅>7% 或者 触及跌停
            is_risk = pct_chg < -7.0 or is_limit_down
            
            if is_risk:
                ma20_str = f'{ma20:.2f}' if ma20 else 'N/A'
                risk_text = (
                    f"🔴 **风险提示 - {name}**\n\n"
                    f"股票：{name}（{code}）\n"
                    f"现价：{price:.2f}元\n"
                    f"上一交易日收盘：{prev_close:.2f}元\n"
                    f"今日跌幅：{pct_chg:+.2f}%\n"
                    f"成交额：{amount/10000:.2f}亿\n"
                    f"今日最高：{rt['high']:.2f} | 最低：{rt['low']:.2f}\n\n"
                    f"【风险分析】\n"
                    f"{'放量封跌停，主力出逃' if is_limit_down else '放量下跌，注意风险'}\n"
                    f"题材：{','.join(info['themes'][:3])}\n\n"
                    f"【操作建议】\n"
                    f"随时观望，不要抄底\n\n"
                    f"⏰ {datetime.now().strftime('%H:%M:%S')}"
                )
                alerts.append({
                    'name': name,
                    'code': code,
                    'price': price,
                    'ma10': ma10,
                    'text': risk_text,
                    'type': 'risk'
                })
                self._save_last_alert(sina_code, price, ma10)

            # 触及MA10时预警（确认买入机会）
            elif touch_ma10 and self._should_alert(sina_code, price, ma10):
                pct_from_ma10 = (price - ma10) / ma10 * 100
                ma20_str = f'{ma20:.2f}' if ma20 else 'N/A'
                alert_text = (
                    f"🟢 **【买入机会】价格触及MA10！**\n\n"
                    f"股票：{name}（{code}）\n"
                    f"现价：{price:.2f}（距MA10: {pct_from_ma10:+.2f}%）\n"
                    f"MA5：{ma5:.2f} | MA10：{ma10:.2f} | MA20：{ma20_str}\n"
                    f"今日涨跌：{rt['pct_chg']:+.2f}%\n"
                    f"今日最高：{rt['high']:.2f} | 最低：{rt['low']:.2f}\n"
                    f"题材：{','.join(info['themes'][:3])}\n\n"
                    f"【操作建议】\n"
                    f"回调到MA10支撑位，可考虑分批买入\n"
                    f"止损位：跌破MA10 2%无条件出\n\n"
                    f"⏰ {datetime.now().strftime('%H:%M:%S')}"
                )

                alerts.append({
                    'name': name,
                    'code': code,
                    'price': price,
                    'ma10': ma10,
                    'text': alert_text,
                    'type': 'ma10'
                })

                self._save_last_alert(sina_code, price, ma10)

            # 接近MA10时预警（初步关注）
            elif near_ma10 and self._should_alert(sina_code, price, ma10):
                pct_from_ma10 = (price - ma10) / ma10 * 100
                ma20_str = f'{ma20:.2f}' if ma20 else 'N/A'
                alert_text = (
                    f"🟡 **【初步关注】价格接近MA10**\n\n"
                    f"股票：{name}（{code}）\n"
                    f"现价：{price:.2f}（距MA10: {pct_from_ma10:+.2f}%）\n"
                    f"MA5：{ma5:.2f} | MA10：{ma10:.2f} | MA20：{ma20_str}\n"
                    f"今日涨跌：{rt['pct_chg']:+.2f}%\n"
                    f"题材：{','.join(info['themes'][:3])}\n\n"
                    f"【操作建议】\n"
                    f"接近MA10支撑位，密切关注等待确认买入信号\n\n"
                    f"⏰ {datetime.now().strftime('%H:%M:%S')}"
                )

                alerts.append({
                    'name': name,
                    'code': code,
                    'price': price,
                    'ma10': ma10,
                    'text': alert_text,
                    'type': 'ma10_near'
                })

                self._save_last_alert(sina_code, price, ma10)
        
        # 3. 发送预警
        risk_alerts = [a for a in alerts if a.get('type') == 'risk']
        ma10_alerts = [a for a in alerts if a.get('type') == 'ma10']
        ma10_near_alerts = [a for a in alerts if a.get('type') == 'ma10_near']
        
        if risk_alerts:
            print(f'\n[{datetime.now().strftime("%H:%M:%S")}] 🔴 风险提示：')
            for a in risk_alerts:
                print(a['text'])
                send_feishu_alert('风险提示', a['text'], FEISHU_USER_ID)
        
        if ma10_alerts:
            print(f'\n[{datetime.now().strftime("%H:%M:%S")}] 🟢 买入机会（触及MA10）：')
            for a in ma10_alerts:
                print(a['text'])
                send_feishu_alert('【买入机会】价格触及MA10', a['text'], FEISHU_USER_ID)
        
        if ma10_near_alerts:
            print(f'\n[{datetime.now().strftime("%H:%M:%S")}] 🟡 初步关注（接近MA10）：')
            for a in ma10_near_alerts:
                print(a['text'])
                send_feishu_alert('【初步关注】价格接近MA10', a['text'], FEISHU_USER_ID)
        
        # 没有预警时完全静默，不输出任何内容
        # Cron任务只有在有输出时才会推送消息
        
        return alerts


def main():
    parser = argparse.ArgumentParser(description='MA10实时预警监控')
    parser.add_argument('--once', action='store_true', help='单次执行')
    parser.add_argument('--monitor', action='store_true', help='持续监控（每5分钟）')
    parser.add_argument('--interval', type=int, default=300, help='监控间隔秒数（默认300秒）')
    args = parser.parse_args()
    
    monitor = MA10Monitor()
    
    if args.monitor or (not args.once and not args.monitor):
        # 默认持续监控
        print('=' * 50)
        print('🔔 MA10实时预警监控系统启动')
        print(f'监控股票: {len(STOCK_POOL_CONFIG)}只')
        print(f'监控间隔: {args.interval}秒')
        print('按Ctrl+C停止')
        print('=' * 50)
        
        try:
            while True:
                monitor.check_all_stocks()
                time.sleep(args.interval)
        except KeyboardInterrupt:
            print('\n监控已停止')
    else:
        # 单次执行
        monitor.check_all_stocks()


if __name__ == '__main__':
    main()
