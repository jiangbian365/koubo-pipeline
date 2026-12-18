"""口癖清理：语气词、口头禅、重复卡壳。

三档策略，越往下越激进：

- pure  只处理「整段全是语气词」的语段（嗯、呃、那个那个），直接标删除
- safe  在 pure 基础上，把句首孤立的「嗯 / 那个 / 就是说」按 token 时间戳精确切掉
- 重复   与上一句高度相似的语段标「疑似重复」，只提示不自动删（口误重说，删哪句该由人定）

全部基于识别文本 + 词库规则，不依赖额外模型。
"""
from __future__ import annotations

import difflib
import re

from .audio import Segment

# 标点与空白，判断「有效字符」时跳过
_PUNCT = set("，,。.、；;：:！!？?…—~～()（）【】[]\"'“”‘’《》<> ")
_SPACE_RE = re.compile(r"[\s\u3000]+")

# 单字语气词：只用来判「整段纯口癖」，不做句首切割（太容易误伤）
_SINGLE = ("嗯", "呃", "额", "啊", "哦", "噢", "唔", "哎", "唉", "诶", "欸", "呀", "哈",
           "对", "好", "是", "喔", "噢")

# 多字口头禅：可以安全地从句首切掉。
# 只收「几乎没有实义」的词——像 然后/就是/其实/这个 这些正常语句里也常用，切了会改语义，不收。
_LEAD = ("就是说", "然后呢", "那什么", "怎么说呢", "你知道吧", "那个啥", "这个嘛",
         "那个", "嗯", "呃", "额", "啊", "唉", "诶", "欸")

# 整段判定用的词库，按长度降序保证贪婪匹配正确
_PURE_WORDS = tuple(sorted(set(_SINGLE) | set(_LEAD), key=len, reverse=True))
_LEAD_WORDS = tuple(sorted(set(_LEAD), key=len, reverse=True))

MIN_REST = 4        # 切完句首口癖后至少还剩这么多有效字，不足就整句保留
REPEAT_RATIO = 0.92  # 整句相似度阈值，紧一点避免「第一个/第二个功能」这种列举被误标
REPEAT_COVER = 0.95  # 短句几乎完整出现在长句里（重说时多说了后半句）
REPEAT_WINDOW = 2    # 和前面几句比，中间夹了个「嗯」也能对上
MIN_REPEAT_LEN = 5   # 少于这么多有效字不判重复，避免短句互撞


def _valid(text: str) -> str:
    """只留实字符，去掉标点空白。"""
    return "".join(ch for ch in text if ch not in _PUNCT and not ch.isspace())


def _valid_len(text: str) -> int:
    return sum(1 for ch in text if ch not in _PUNCT and not ch.isspace())


def _clean_tok(tok: str) -> str:
    """清洗单个 token：SenseVoice 可能带 ▁ 前缀或 <|...|> 特殊标记。"""
    tok = str(tok).replace("▁", " ")
    tok = re.sub(r"<\|.*?\|>", "", tok)
    return "".join(ch for ch in tok if not ch.isspace())


def is_pure_filler(text: str) -> bool:
    """整段是否只由语气词/口头禅构成。"""
    s = _valid(text)
    if not s:
        return False
    i = 0
    while i < len(s):
        hit = next((w for w in _PURE_WORDS if s.startswith(w, i)), None)
        if not hit:
            return False
        i += len(hit)
    return True


def _char_time(seg: Segment, k: int) -> float:
    """text 中前 k 个字符结束时的时间点（用 token 时间戳，缺了按比例估）。"""
    text = seg.text or ""
    tokens = seg.tokens or []
    target = _valid_len(text[:k])  # 用有效字符数去对齐 token，避开标点干扰

    norm = [(_clean_tok(t), float(ts)) for t, ts in tokens]
    norm = [(t, ts) for t, ts in norm if t]
    if norm:
        acc = 0
        for tok, ts in norm:
            if acc + len(tok) > target:
                return ts
            acc += len(tok)
        return seg.end
    ratio = k / max(1, len(text))
    return seg.start + (seg.end - seg.start) * ratio


def _trim_tokens(tokens: list, k: int) -> list:
    """扔掉前 k 个字符对应的 token。"""
    if not tokens:
        return []
    target = k
    out: list = []
    acc = 0
    for item in tokens:
        tok = _clean_tok(item[0])
        if acc + len(tok) <= target:
            acc += len(tok)
            continue
        out.append(item)
        acc += len(tok)
    return out


def _strip_lead(seg: Segment) -> bool:
    """切掉句首连续的口头禅，成功返回 True。"""
    text = seg.text or ""
    cut = 0
    while True:
        rest = text[cut:].lstrip("".join(_PUNCT))
        cut += len(text[cut:]) - len(rest)
        hit = next((w for w in _LEAD_WORDS if rest.startswith(w)), None)
        if not hit:
            break
        after = rest[len(hit):].lstrip("".join(_PUNCT))
        if _valid_len(after) < MIN_REST:   # 切完没剩几个字，别把整句搞没
            break
        cut += len(hit)

    if cut <= 0:
        return False

    new_text = text[cut:].strip("".join(_PUNCT) + " \u3000")
    if not new_text:
        return False
    new_start = round(min(_char_time(seg, cut), seg.end - 0.12), 3)
    if new_start <= seg.start + 0.02:
        return False

    seg.start = new_start
    seg.text = new_text
    seg.tokens = _trim_tokens(seg.tokens or [], cut)
    return True


def _similar(a: str, b: str) -> bool:
    """a、b 是否算同一句的重说。"""
    if len(a) < MIN_REPEAT_LEN or len(b) < MIN_REPEAT_LEN:
        return False
    sm = difflib.SequenceMatcher(None, a, b)
    if sm.ratio() >= REPEAT_RATIO:
        return True
    # 重说时常多说了后半句：短句的绝大部分都能在长句里对上
    matched = sum(m.size for m in sm.get_matching_blocks())
    return matched / min(len(a), len(b)) >= REPEAT_COVER


def mark_repeats(segments: list[Segment]) -> int:
    """和前面几句高度相似 → 标「疑似重复」。只标记，不删。"""
    recent: list[str] = []
    count = 0
    for seg in segments:
        if seg.kind != "speech" or seg.deleted:
            continue
        cur = _valid(seg.text or "")
        if any(_similar(t, cur) for t in recent):
            seg.flag = "repeat"
            count += 1
        recent.append(cur)
        if len(recent) > REPEAT_WINDOW:
            recent.pop(0)
    return count


def clean(segments: list[Segment], level: str = "safe", repeat: bool = True) -> dict:
    """就地把口癖标记/切掉，返回各类处理数量。"""
    stats = {"pure": 0, "head": 0, "repeat": 0}

    for seg in segments:
        if seg.kind != "speech" or seg.deleted:
            continue
        text = (seg.text or "").strip()
        if not text:
            continue

        if is_pure_filler(text):
            seg.deleted = True
            seg.flag = "filler"
            stats["pure"] += 1
            continue

        if level == "safe" and _strip_lead(seg):
            seg.flag = "filler"
            stats["head"] += 1

    if repeat:
        stats["repeat"] = mark_repeats(segments)
    return stats
