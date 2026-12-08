#!/usr/bin/env python3
"""AI 会话（v3 P2）——会话即条目。

核心决定：**不把聊天记录放在内存或浏览器里**。

一条消息的完整生命周期是：正文写成临时文件 → 经命令层 `put` 变成加密条目
→ 才送给本地模型推理 → 回复同样落库。这样三件事同时成立：

- 会话可以 `rm` 即时销毁（走既有的三次覆写，不降级）
- 会话可以随库同步（它是普通条目，不是特殊数据）
- 会话在审计里看得见（`put` 本来就记 `CREATE`）

反过来，如果做成「内存里的消息数组 + 一堆松散附件」，这三样一个都拿不到。

推理全部在本机完成，``never`` 档条目也能安全参与对话——这是「只本地模型」
这个决策换来的直接收益，不是默认如此。
"""

import shutil
import tempfile
from datetime import datetime
from pathlib import Path

SESSION_ROOT = "/会话"

_ROLE_USER = "用户"
_ROLE_BOT = "助手"

_MAX_HISTORY = 6
_MAX_MSG_CHARS = 800


def _slug(title: str) -> str:
    """把标题变成安全的目录名：保留中英文数字，其余压成连字符。"""
    import re
    text = re.sub(r"[^\w\u4e00-\u9fff-]+", "-", (title or "").strip())
    text = re.sub(r"-{2,}", "-", text).strip("-_")
    return text[:40] or "会话"


def new_session(app, title: str = None) -> dict:
    """建一个会话目录，返回路径。重名自动加序号，不覆盖。"""
    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    label = (title or "").strip() or "新会话"
    base = f"{SESSION_ROOT}/{stamp}-{_slug(label)}"
    existing = {d.get("name") for d in list_sessions(app) if d.get("name")}
    path, n = base, 2
    while Path(path).name in existing:
        path = f"{base}-{n}"
        n += 1
    app._dispatch(["mkdir", path], capture=True)
    return {"path": path, "title": label, "name": Path(path).name}


def list_sessions(app) -> list:
    """列出会话目录（按名称倒序，新的在前）。

    ``ls`` 在目录不存在时可能抛错（也可能是空目录），两种都当作「没有会话」——
    首次打开会话页不该看到红色错误。
    """
    try:
        data = app._dispatch(["ls", SESSION_ROOT], capture=True) or {}
    except Exception:
        return []
    out = []
    for d in data.get("dirs") or []:
        name = d.get("name") or ""
        out.append({
            "path": d.get("path") or f"{SESSION_ROOT}/{name}",
            "name": name,
            "count": d.get("item_count", 0),
        })
    out.sort(key=lambda x: x["name"], reverse=True)
    return out


def _items(app, path: str) -> list:
    try:
        data = app._dispatch(["ls", path], capture=True) or {}
    except Exception:
        return []
    items = list(data.get("items") or [])
    items.sort(key=lambda i: (i.get("name") or ""))
    return items


def count(app, path: str) -> int:
    """会话里已有多少条消息（不解密，只数条目）。"""
    return len(_items(app, path))


def transcript(app, path: str, limit: int = 100) -> list:
    """读会话内容。每条消息都要单独解密，所以限制条数。"""
    out = []
    for it in _items(app, path)[:limit]:
        name = it.get("name") or ""
        if _ROLE_BOT in name:
            role = _ROLE_BOT
        elif _ROLE_USER in name:
            role = _ROLE_USER
        else:
            role = "附件"
        content = ""
        if role != "附件" and name.endswith(".txt"):
            try:
                pv = app._dispatch(["preview", it["ref"]], capture=True) or {}
                content = pv.get("text") or pv.get("content") or ""
            except Exception:
                content = ""
        out.append({
            "ref": it.get("ref"),
            "name": name,
            "role": role,
            "content": content,
            "created": it.get("created") or "",
            "size": it.get("size", 0),
        })
    return out


def append_message(app, path: str, role: str, text: str) -> dict:
    """把一条消息写成加密条目。经命令层，因此自带 `CREATE` 审计。"""
    seq = count(app, path) + 1
    name = f"{seq:04d}-{role}.txt"
    tmpdir = Path(tempfile.mkdtemp(prefix="dsai-sess-"))
    try:
        src = tmpdir / name
        src.write_text(text or "", encoding="utf-8")
        res = app._dispatch(
            ["put", str(src), "--name", name, "--path", path], capture=True
        ) or {}
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    return {"ref": res.get("ref"), "name": name, "role": role}


def _build_prompt(history: list, question: str) -> str:
    lines = []
    for msg in history[-_MAX_HISTORY:]:
        body = (msg.get("content") or "").strip()
        if body:
            lines.append(f"{msg['role']}：{body[:_MAX_MSG_CHARS]}")
    lines.append(f"{_ROLE_USER}：{question}")
    return (
        "你是运行在用户本机的私人助理，回答简洁准确。\n"
        "以下对话与资料都在用户本机，不会外传。\n\n"
        + "\n".join(lines)
        + f"\n{_ROLE_BOT}："
    )


def _rules_reply(tier: str) -> str:
    """规则模式下的诚实应答。

    这里**不生成**任何像答案的文本。模型没就绪就直说，比用摘要冒充回答强——
    用户会拿这个回复做判断，糊弄的代价比空手更高。
    """
    return (
        "当前是规则模式：本地神经网络模型尚未就绪，无法进行生成式回答。\n"
        f"（能力阶梯 {tier.upper()}；用 `dsai model list` 查看可下载模型，"
        "`dsai model pull` 安装后即可正常对话）\n\n"
        "你的消息已加密保存到本会话，装上模型后可以继续追问。"
    )


def infer(app, prompt: str, mode: str = "auto"):
    """返回 ``(回复文本, 模式)``；模式是 ``model`` 或 ``rules``。"""
    ai = getattr(app, "ai", None)
    tier = getattr(ai, "tier", "l0") if ai is not None else "l0"
    if ai is None or mode == "rules":
        return _rules_reply(tier), "rules"
    generate = getattr(ai, "generate", None)
    if generate is None:
        return _rules_reply(tier), "rules"
    try:
        text = generate(prompt, max_tokens=512)
    except Exception:
        text = None
    if text and text.strip():
        return text.strip(), "model"
    return _rules_reply(tier), "rules"


def chat(app, path: str, text: str, mode: str = "auto") -> dict:
    """走完一轮：读历史 → 用户消息落库 → 推理 → 回复落库。"""
    question = (text or "").strip()
    if not question:
        raise ValueError("消息不能为空")
    history = transcript(app, path)
    prompt = _build_prompt(history, question)
    user = append_message(app, path, _ROLE_USER, question)
    reply, used = infer(app, prompt, mode=mode)
    bot = append_message(app, path, _ROLE_BOT, reply)
    return {
        "session": path,
        "user": user,
        "reply": reply,
        "reply_ref": bot.get("ref"),
        "mode": used,
        "tier": getattr(getattr(app, "ai", None), "tier", "l0"),
        "backend": getattr(getattr(app, "ai", None), "backend_name", "rules"),
    }
