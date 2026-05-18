#!/usr/bin/env python3
"""
飞书文档 → Obsidian 记忆同步
定时从企业飞书拉取用户有权限的文档，存到本地 Obsidian 知识库

使用方法：
  python3 sync_memory.py              # 立即运行一次
  python3 sync_memory.py --watch       # 持续监控（每小时更新）

配置步骤：
  1. 在飞书开放平台创建应用，添加「云文档」权限
  2. 把 AppID 和 AppSecret 填到下面 CONFIG
  3. 确保应用对需要读取的文档有访问权限
"""

import os
import json
import time
import re
import urllib.request
import urllib.error
from datetime import datetime, timedelta
from pathlib import Path
import schedule

# ============== 配置区 ==============
FEISHU_APP_ID = "cli_xxxxxxxxxxxx"        # 飞书应用 AppID
FEISHU_APP_SECRET = "xxxxxxxxxxxxxxxx"   # 飞书应用 AppSecret
MEMORY_DIR = Path.home() / "obsidian-memory"  # Obsidian 记忆库路径
SYNC_INTERVAL_HOURS = 1                       # 同步频率（小时）
USER_INFO_FILE = MEMORY_DIR / "用户信息.md"

# 飞书 API 配置
BASE_URL = "https://open.feishu.cn/open-apis"
TOKEN_FILE = MEMORY_DIR / ".feishu_token.json"
# ===============================

# 确保目录存在
MEMORY_DIR.mkdir(parents=True, exist_ok=True)

# ============== Token 管理 ==============
def get_token():
    """获取或刷新 tenant_access_token"""
    token_file = TOKEN_FILE
    now = time.time()

    # 缓存检查
    if token_file.exists():
        try:
            cached = json.loads(token_file.read_text())
            if cached.get("expire", 0) > now + 60:
                return cached["token"]
        except Exception:
            pass

    # 获取新 token
    data = json.dumps({
        "app_id": FEISHU_APP_ID,
        "app_secret": FEISHU_APP_SECRET
    }).encode()
    req = urllib.request.Request(
        f"{BASE_URL}/auth/v3/tenant_access_token/internal",
        data=data,
        headers={"Content-Type": "application/json"}
    )
    resp = json.loads(urllib.request.urlopen(req).read())
    if resp.get("code") != 0:
        raise Exception(f"Token获取失败: {resp}")

    token = resp["tenant_access_token"]
    token_file.write_text(json.dumps({
        "token": token,
        "expire": now + resp.get("expire", 7200)
    }))
    return token

# ============== API 请求 ==============
def api_get(path, token=None):
    """GET 请求飞书 API"""
    if token is None:
        token = get_token()
    url = f"{BASE_URL}{path}"
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    try:
        resp = json.loads(urllib.request.urlopen(req, timeout=30).read())
        if resp.get("code") != 0:
            print(f"    API错误 {path}: {resp.get('code')} - {resp.get('msg')}")
            return None
        return resp.get("data")
    except Exception as e:
        print(f"    请求异常 {path}: {e}")
        return None

# ============== 文档内容获取 ==============
def get_doc_content(doc_token):
    """获取 DOCX 文档的纯文本内容"""
    data = api_get(f"/docx/v1/documents/{doc_token}/raw_content")
    if not data:
        return None
    try:
        # 提取纯文本
        content = data.get("raw_content", {}).get("content", [])
        text_parts = []
        for block in content:
            if isinstance(block, dict):
                block_type = block.get("block_type", 0)
                # 1=文本段落
                if block_type == 1:
                    elements = block.get("text_elements", [])
                    line = "".join(
                        e.get("text_run", {}).get("content", "")
                        for e in elements
                    ).strip()
                    if line:
                        text_parts.append(line)
                # 2=标题1, 3=标题2, 4=标题3
                elif block_type in (2, 3, 4):
                    elements = block.get("text_elements", [])
                    line = "".join(
                        e.get("text_run", {}).get("content", "")
                        for e in elements
                    ).strip()
                    if line:
                        level = "#" * (block_type - 1)
                        text_parts.append(f"{level} {line}")
                # 5=代码块
                elif block_type == 5:
                    code = block.get("text_elements", [{}])[0].get("text_run", {}).get("content", "")
                    lang = block.get("language", "")
                    text_parts.append(f"```{lang}\n{code}\n```")
        return "\n".join(text_parts)
    except Exception as e:
        print(f"    解析文档内容失败: {e}")
        return None

def get_bitable_content(app_token, table_id=None):
    """获取多维表格内容"""
    result = []
    # 获取所有表格
    if table_id:
        tables = [{"table_id": table_id, "name": "数据表"}]
    else:
        table_data = api_get(f"/bitable/v1/apps/{app_token}/tables")
        tables = table_data.get("items", []) if table_data else []

    for tbl in tables:
        tid = tbl["table_id"]
        tbl_name = tbl.get("name", "未命名表")
        records_data = api_get(f"/bitable/v1/apps/{app_token}/tables/{tid}/records?page_size=100")
        if not records_data:
            continue
        result.append(f"## {tbl_name}")
        for rec in records_data.get("items", []):
            fields = rec.get("fields", {})
            # 把字段转成文本
            lines = [f"### 记录"]
            for k, v in fields.items():
                if v is not None and v != "":
                    lines.append(f"- **{k}**: {v}")
            result.append("\n".join(lines))
        result.append("")
    return "\n".join(result)

# ============== 文件处理 ==============
def sanitize_filename(name):
    """清理文件名，移除非法字符"""
    name = re.sub(r'[<>:"/\\|?*]', '', name)
    name = name.strip()
    return name[:80] if name else "未命名"

def save_memory_file(filename, content, category="文档"):
    """保存记忆文件，带时间戳"""
    date_str = datetime.now().strftime("%Y%m%d")
    safe_name = sanitize_filename(filename)
    filepath = MEMORY_DIR / f"{category}_{date_str}_{safe_name}.md"

    # 文件头
    header = f"""---
synced: {datetime.now().isoformat()}
category: {category}
source: {filename}
---

"""
    # 如果文件已存在，追加而不是覆盖
    if filepath.exists():
        existing = filepath.read_text(encoding="utf-8")
        # 检查是否重复
        if content in existing:
            return None  # 内容已存在
        # 保留历史，新内容放前面
        content = f"{content}\n\n---\n\n## 历史记录 ({datetime.now().strftime('%H:%M:%S')})\n\n{existing[existing.index('---')+3:]}"

    filepath.write_text(header + content, encoding="utf-8")
    print(f"  ✅ 已保存: {filepath.name}")
    return filepath

# ============== 用户信息获取 ==============
def sync_user_info():
    """获取当前用户信息并保存"""
    data = api_get("/contact/v3/users/me")
    if not data:
        return
    user = data.get("user", {})
    name = user.get("name", "未知")
    en_name = user.get("en_name", "")
    email = user.get("email", "")
    city = user.get("city", "")
    department = user.get("department", [])

    dept_names = []
    for d in department:
        if isinstance(d, dict):
            dept_names.append(d.get("name", ""))
        else:
            dept_names.append(str(d))

    content = f"""---
synced: {datetime.now().isoformat()}
category: 用户信息
---

# 用户信息

- **姓名**: {name}
- **英文名**: {en_name or "无"}
- **邮箱**: {email}
- **城市**: {city}
- **部门**: {' > '.join(dept_names) if dept_names else '未设置'}

> 此文件由自动同步生成，请勿手动修改。
> 下次更新: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}（约1小时后）
"""
    USER_INFO_FILE.write_text(content, encoding="utf-8")
    print(f"  ✅ 用户信息已更新: {name}")

# ============== 飞书云空间文档同步 ==============
def sync_feishu_docs():
    """同步飞书云空间中有权限的文档"""
    print("\n📄 同步飞书云文档...")

    # 获取我的文档列表
    docs_data = api_get("/drive/v1/files?page_size=50&order_by=EditedTime&direction=DESC")
    if not docs_data:
        print("  ⚠️ 无法获取文档列表")
        return

    files = docs_data.get("files", [])
    print(f"  找到 {len(files)} 个文件")

    for f in files:
        token = f.get("token", "")
        name = f.get("name", "未命名")
        ftype = f.get("type", "unknown")

        if not token:
            continue

        print(f"\n  处理: {name} ({ftype})")

        # 根据类型获取内容
        content = None
        category = "飞书文件"

        if ftype == "doc":
            content = get_doc_content(token)
            category = "飞书文档"
        elif ftype == "sheet":
            print(f"    ⚠️ 电子表格暂不支持，绕过")
            continue
        elif ftype == "bitable":
            content = get_bitable_content(token)
            category = "飞书多维表格"
        elif ftype == "mindnote":
            print(f"    ⚠️ 思维笔记暂不支持，绕过")
            continue
        else:
            print(f"    ⚠️ 未知类型: {ftype}，跳过")
            continue

        if content and len(content) > 20:
            save_memory_file(name, content, category)
        elif content == "":
            print(f"    ⚠️ 文档为空，跳过")
        else:
            print(f"    ⚠️ 获取内容失败")

        time.sleep(0.5)  # 避免频率限制

# ============== 飞书消息同步（需要特殊权限） ==============
def sync_recent_messages(days=1):
    """获取最近消息（仅限bot被@的消息）"""
    print(f"\n💬 尝试同步最近消息...")

    # 这个功能需要 "读取消息" 权限，且用户需要授权
    # 暂时用 webhook 模式替代，更稳定
    print("  ⚠️ 消息同步需要额外权限，暂跳过")
    print("  💡 如需消息同步，可以用「飞书机器人+定时抓取」替代方案")

# ============== 主同步流程 ==============
def sync_all():
    """执行一次完整同步"""
    print(f"\n{'='*50}")
    print(f"飞书记忆同步  {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"{'='*50}")

    try:
        # 1. 同步用户信息
        print("\n👤 同步用户信息...")
        sync_user_info()

        # 2. 同步云文档
        sync_feishu_docs()

        # 3. 同步消息（可选）
        sync_recent_messages()

        print(f"\n✅ 同步完成！记忆库: {MEMORY_DIR}")
        print(f"   文件数: {len(list(MEMORY_DIR.glob('*.md')))}")

    except Exception as e:
        print(f"\n❌ 同步出错: {e}")
        import traceback
        traceback.print_exc()

# ============== 调度运行 ==============
def run_schedule():
    """持续运行，定时同步"""
    print(f"\n🚀 启动定时同步服务（每 {SYNC_INTERVAL_HOURS} 小时一次）")
    print(f"   记忆库路径: {MEMORY_DIR}")
    print(f"   按 Ctrl+C 停止\n")

    # 立即执行一次
    sync_all()

    # 定时任务
    schedule.every(SYNC_INTERVAL_HOURS).hours.do(sync_all)

    while True:
        schedule.run_pending()
        time.sleep(60)

# ============== 入口 ==============
if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="飞书 → Obsidian 记忆同步")
    parser.add_argument("--watch", action="store_true", help="持续监控模式（每小时同步）")
    args = parser.parse_args()

    if args.watch:
        run_schedule()
    else:
        sync_all()