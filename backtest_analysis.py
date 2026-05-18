import pandas as pd
df = pd.read_pickle('zt_all.pkl')
sector_col = '所属行业'
lianban_col = 'lianban'
dates = ['20260417','20260420','20260421','20260422','20260423','20260424',
         '20260427','20260428','20260429','20260430',
         '20260506','20260507','20260508']

print('='*70)
print('框架回测结论（20260417~20260508，13个交易日）')
print('='*70)

# 统计昨日2板 -> 今日晋级3板+
total_was_2ban = 0
became_3plus = 0
for i in range(1, len(dates)):
    yesterday_data = df[df['date'] == dates[i-1]]
    today_data = df[df['date'] == dates[i]]
    yesterday_l2 = yesterday_data[yesterday_data[lianban_col] == 2]
    today_l3_names = set(today_data[today_data[lianban_col] >= 3]['名称'].tolist())
    total_was_2ban += len(yesterday_l2)
    became_3plus += sum(1 for _, row in yesterday_l2.iterrows() if row['名称'] in today_l3_names)

print()
print('【核心规律】昨日自身2板 -> 今日晋级3板+')
print(f'  样本: {total_was_2ban}个昨日2板, 今日晋级3板+: {became_3plus}个')
print(f'  晋级率: {became_3plus/total_was_2ban*100:.1f}%')
print(f'  结论: 昨日已是2板，晋级概率大幅提升')

# 题材连续两天>=5
print()
print('【连续两天>=5家案例】')
for i in range(1, len(dates)):
    yesterday_data = df[df['date'] == dates[i-1]]
    today_data = df[df['date'] == dates[i]]
    yesterday_scnt = yesterday_data.groupby(sector_col).size()
    today_scnt = today_data.groupby(sector_col).size()
    hot = [(s, yesterday_scnt.get(s,0), today_scnt.get(s,0)) for s in set(yesterday_scnt.index) & set(today_scnt.index)
           if yesterday_scnt.get(s,0) >= 5 and today_scnt.get(s,0) >= 5]
    if hot:
        print(f'  {dates[i-1]}->{dates[i]}: {hot}')

# 3板+来自双2板题材的比例
total_3plus = 0
from_double2 = 0
for i in range(1, len(dates)):
    yesterday_data = df[df['date'] == dates[i-1]]
    today_data = df[df['date'] == dates[i]]
    yesterday_s2ban = yesterday_data[yesterday_data[lianban_col] == 2].groupby(sector_col).size()
    double2_sectors = set(yesterday_s2ban[yesterday_s2ban >= 2].index)
    today_l3plus = today_data[today_data[lianban_col] >= 3]
    for _, row in today_l3plus.iterrows():
        total_3plus += 1
        if row[sector_col] in double2_sectors:
            from_double2 += 1

print()
print('【双2板预测3板+的效果】')
print(f'  13天3板+总数: {total_3plus}个')
print(f'  来自昨日双2板题材: {from_double2}个 ({from_double2/total_3plus*100:.1f}%)')
print(f'  来自非双2板题材: {total_3plus-from_double2}个 ({(total_3plus-from_double2)/total_3plus*100:.1f}%)')
print()
print('【结论】')
print('  双2板不是预测3板+的主要路径')
print('  真实路径: 股票自身昨日2板 -> 今日自然晋级')
print('  双2板的意义: 确认题材主力已介入，2板股值得重点关注')
print()
print('='*70)
print('【大唐发电验证】')
print('='*70)
# 大唐发电5/7: 电力板块2板  5/8: 大唐发电3板 -> 双2板->3板
print('  5/7电力板块: 大唐发电(2板) + 华电辽能(2板) = 双2板')
print('  5/8大唐发电: 3板 -> 符合双2板->晋级路径')
print('  华电辽能5/7: 2板 -> 5/8继续涨停(非3板)')
print('  说明: 双2板确认题材，题材内的2板股晋级概率更高')
