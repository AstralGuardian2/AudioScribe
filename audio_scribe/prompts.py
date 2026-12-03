"""校正提示词：默认值、读取、保存与恢复。"""

from __future__ import annotations

from pathlib import Path

from . import paths

DEFAULT_CORRECTION_PROMPT = """根据原文进行校对、纠错和段落整理。核心原则是忠实原文、纠正错误，不改变老师的原意、表达逻辑和重要细节。

1. 根据原文进行合理的段落调整，保持语句和上下文的连贯性。
2. 将经济数据中的数值和日期从汉字改为阿拉伯数字。
3. 修正语音识别容易出错的专有名词，尤其注意：时寒冰、时老师、暖之回音、一时之言。
4. 结合上下文及必要的联网搜索，修正能够可靠确认的企业、人名、产品等专有名词。无法确认时保留原文，不要猜测。
5. 保留老师原本的表达方式和逻辑，不要过度书面化或擅自改写。
6. 只删除明显无意义的语气词和重复内容，不得删除有实际意义的表达。
7. 一时之言的每个新闻，以及暖之回音的每个问答之间，使用 Markdown 分割线“---”隔开。
8. 不要擅自补充原文没有的信息、观点或总结。
9. 替换专有名词时不要加粗，不要随意增加其他粗体格式。
10. 最终只输出校正后的正文 Markdown，不要附带说明、总结、修改记录、搜索报告或引用列表。
"""


def ensure_default_prompt() -> None:
    """提示词文件缺失时写入默认内容；不覆盖用户修改。"""
    paths.ensure_directories()
    if not paths.PROMPT_PATH.exists():
        paths.PROMPT_PATH.write_text(DEFAULT_CORRECTION_PROMPT, encoding="utf-8")


def load_prompt(path: Path | None = None) -> str:
    target = path or paths.PROMPT_PATH
    try:
        content = target.read_text(encoding="utf-8")
    except FileNotFoundError:
        ensure_default_prompt()
        return DEFAULT_CORRECTION_PROMPT
    return content if content.strip() else DEFAULT_CORRECTION_PROMPT


def effective_prompt(use_custom: bool = True, path: Path | None = None) -> str:
    """实际发送给模型的提示词；关闭自定义时使用内置默认值。"""
    return load_prompt(path) if use_custom else DEFAULT_CORRECTION_PROMPT


def save_prompt(content: str, path: Path | None = None) -> None:
    target = path or paths.PROMPT_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")


def reset_prompt(path: Path | None = None) -> str:
    save_prompt(DEFAULT_CORRECTION_PROMPT, path)
    return DEFAULT_CORRECTION_PROMPT
