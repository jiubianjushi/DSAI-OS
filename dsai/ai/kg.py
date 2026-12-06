#!/usr/bin/env python3
"""DSAI-OS 提炼层 — 实体抽取与关系图谱（v0.8.0 M7 / F8–F9）。

**为什么是规则，不是模型**

实体抽取可以用 0.5B 模型做，但那样会有两个代价：结果不可解释（用户看不出
「为什么这条算人名」）、不可复现（换个模型版本实体表整体漂移）。抽取结果
是要给人纠正的，所以这里用**确定性规则 + 明确边界**：

| 类别 | 抽什么 | 不抽什么（诚实边界） |
|---|---|---|
| ``org`` | 带机构后缀的连续中文/英文串（有限公司 / 集团 / 银行 / 大学 / 医院 / 研究院 / 事务所 / 协会 …） | 无后缀的简称（「腾讯」「阿里」）—— 不猜 |
| ``money`` | 带币种符号或单位（¥/￥/$/元/万元/亿元/美元） | 裸数字（无法与编号、数量区分） |
| ``date`` | 完整日期（2026-12-07 / 2026年12月7日）、年月、月日 | 相对时间（「上周」「三个月前」）—— 不猜基准日 |
| ``person`` | **姓名 + 职务/称谓** 的强模式（张伟总经理 / 李娜女士） | 散落人名（「张伟说…」）—— 中文人名无强模式时误报率极高，宁缺勿滥 |

**关系是派生的，不物化**

共现边 = 「两个实体在同一批条目里同时出现」，由 ``item_entities`` 自连接
聚合得出；显式边 = 正文里写下的 ``ref:<8+hex>``，由抽取时解析进 ``item_refs``。
两者都**不落「边表」**：边一旦物化，删条目、重抽、人工纠正都要同步维护，
漏一处就是幽灵关系。条目量级几千时聚合是毫秒级，不值得为速度换一致性。
"""

import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

KINDS = ("person", "org", "money", "date")
KIND_LABEL = {"person": "人", "org": "组织", "money": "金额", "date": "日期"}
LABEL_KIND = {v: k for k, v in KIND_LABEL.items()}

#: 问题里常见但与实体辨识无关的 2-gram。「公司」不去掉的话，问任何问题都会
#: 命中所有机构名，实体通道就直接退化成「全库」。
_PROBE_STOP = {
    "公司", "集团", "银行", "金额", "什么", "多少", "怎么", "如何", "哪些",
    "哪个", "是否", "我们", "你们", "他们", "日期", "时间", "现在", "最近",
    "哪些", "关于", "以及", "还有", "一下", "帮我", "请问",
}

# 单条正文最多读这么多字节做抽取。更大的文件读完也不会有更多实体，
# 但 AES-GCM 必须整文件解密，256KB 是「够用且不噎住」的折中。
MAX_TEXT = 256 * 1024

#: 文本类 mime 前缀 / 扩展名（二进制条目跳过抽取）
_TEXT_MIME_PREFIX = ("text/", "application/json", "application/xml",
                     "application/yaml", "application/x-yaml",
                     "application/javascript", "application/sql")

# ---------------------------------------------------------------- 组织

_ORG_TAIL = (r"(?:股份有限公司|有限责任公司|有限公司|集团|控股|银行|大学|学院"
             r"|医院|研究院|研究所|事务所|工作室|基金会|协会|公司)")
# 前缀贪婪：先尽量吃长，再靠分隔符切断。非贪婪会让「招商银行股份有限公司」
# 止步于「招商银行」——短的那个也是合法机构后缀，引擎不会替我们要长的。
_ORG_RE = re.compile(
    r"(?<![\u4e00-\u9fa5A-Za-z0-9])"
    r"([\u4e00-\u9fa5A-Za-z0-9()（）·&]{2,12}" + _ORG_TAIL + r")"
)

#: 机构名里不该出现的连接词/标点：在这些位置先把句子切开，再在片段内匹配。
#: 刻意不含「和」「及」「为」——它们是常见构词成分（和记黄埔、华为技术），
#: 切了就把机构名切残；错切比漏切更糟，漏切至少还能人工纠正。
_ORG_SPLIT = set("在与跟向对给把被由从的、，。：；:;")
# 先分段、段内再贪婪匹配：非贪婪会让「招商银行股份有限公司」止步于「招商银行」，
# 而贪婪若不分段又会把整句吃成一个机构名。两步都要。
_ORG_SEG_RE = re.compile(
    r"[^\s" + re.escape("".join(sorted(_ORG_SPLIT))) + r"]+"
)

#: 机构名开头可能粘连的单字介词（分段切不掉的，如句首「为华为技术有限公司」）。
#: 不含「和」「及」——它们是常见构词成分（和记黄埔、及第），剥了就切残。
_ORG_LEAD = set("在与跟向对给把被由从为于")

#: 纯后缀或泛称，不构成实体
_ORG_STOP = {
    "公司", "集团", "银行", "大学", "学院", "医院", "研究院", "研究所",
    "事务所", "工作室", "基金会", "协会", "本公司", "贵公司", "该公司",
    "这公司", "那公司", "有限公司", "股份有限公司", "有限责任公司",
    "控股", "集体公司", "我们公司", "你们公司", "他们公司", "她们公司",
    "咱们公司", "上述公司", "以下公司",
}

# ---------------------------------------------------------------- 金额

_MONEY_RE = re.compile(
    r"(?:[¥￥$]\s?\d[\d,]*(?:\.\d+)?"
    r"|\d[\d,]*(?:\.\d+)?\s?(?:亿元|万元|亿美元|万美元|亿|万|元|块|美元|美金))"
)
_MONEY_UNITS = (("亿美元", 1e8), ("万美元", 1e4), ("亿元", 1e8),
                ("万元", 1e4), ("美元", 1.0), ("美金", 1.0),
                ("亿", 1e8), ("万", 1e4), ("元", 1.0), ("块", 1.0))

# ---------------------------------------------------------------- 日期

_DATE_FULL = re.compile(r"(?<!\d)(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?!\d)")
_DATE_CN = re.compile(r"(?<!\d)(\d{4})年(\d{1,2})月(?:(\d{1,2})日)?(?!\d)")
_DATE_MD = re.compile(r"(?<!\d)(\d{1,2})月(\d{1,2})日(?!\d)")

# ---------------------------------------------------------------- 人名

_SURNAMES = set(
    "王李张刘陈杨黄赵吴周徐孙马朱胡郭何高林罗郑梁谢宋唐许韩冯邓曹彭曾肖田董"
    "袁潘于蒋蔡余杜叶程苏魏吕丁任沈姚卢姜崔钟谭陆汪范金石廖贾夏韦付方白邹孟"
    "熊秦邱江尹薛闫段雷侯龙史陶黎贺顾毛郝龚邵万钱严覃武戴莫孔向汤常温康施文"
    "牛樊葛邢安齐易乔伍庞颜倪庄聂章鲁岳翟殷詹申欧耿关兰焦俞左柳甘祝包宁尚符"
    "舒阮柯纪梅童凌毕单季裴霍涂成苗谷盛曲翁冉骆蓝路游辛靳管柴蒙鲍华喻祁蒲房"
    "滕屈饶解牟艾尤阳时穆农司卓古吉缪简车项连芦麦褚娄窦戚岑景党宫费卜冷晏席"
    "卫米柏宗瞿桂全佟应臧闵苟邬边卞姬师和仇栾隋商刁沙荣巫寇桑郎甄丛仲虞敖巩"
    "明佘池查麻苑迟邝官封谈匡鞠惠荆乐冀郁胥南班储栗燕楚鄢劳谌奚皮粟冼蔺楼闻"
    "厉伊仝郜阚权帅屠豆朴盖练廉禹井祖漆巴丰支卿狄晋缑覃党逯凡",
)

_TITLES = ("副总经理", "总经理", "总监", "董事长", "总裁", "副总裁", "主任",
           "教授", "老师", "医生", "律师", "工程师", "主管", "老板", "院长",
           "校长", "处长", "科长", "部长", "女士", "先生", "同学", "博士",
           "秘书", "助理")
_PERSON_RE = re.compile(
    r"(?<![\u4e00-\u9fa5A-Za-z0-9])([\u4e00-\u9fa5]{2,3})\s?(?:"
    + "|".join(sorted(_TITLES, key=len, reverse=True)) + r")"
)

# ---------------------------------------------------------------- 显式引用

#: 正文里的 ``ref:<8 位以上十六进制>``——只认这个前缀。裸 hex 串在文档里
#: 太常见（hash、长度、序列号），认了就是一堆假边。
_REF_RE = re.compile(r"ref[:：]\s*([0-9a-fA-F]{8,64})")


class EntityExtractor:
    """确定性实体抽取器：纯函数，输入文本、输出实体列表（已去重）。"""

    name = "rule"

    def extract(self, text: str) -> List[Dict[str, Any]]:
        if not text:
            return []
        found: Dict[Tuple[str, str], Dict[str, Any]] = {}
        for chunk in self._organizations(text):
            self._add(found, "org", chunk, chunk, 0.9)
        for raw in self._money(text):
            parsed = self._parse_money(raw)
            if parsed:
                currency, norm = parsed
                self._add(found, "money", raw, norm, 0.95)
        for raw, norm in self._dates(text):
            self._add(found, "date", raw, norm, 0.98)
        for raw in self._persons(text):
            self._add(found, "person", raw, raw, 0.6)
        return list(found.values())

    def refs(self, text: str) -> List[str]:
        """正文里显式写下的引用（小写化，去重保序）。"""
        out: List[str] = []
        seen = set()
        for m in _REF_RE.finditer(text or ""):
            v = m.group(1).lower()
            if v not in seen:
                seen.add(v)
                out.append(v)
        return out

    # ---- 内部：逐类抽取 ----

    @staticmethod
    def _add(found: dict, kind: str, name: str, norm: str,
             confidence: float) -> None:
        key = (kind, norm)
        if key in found:
            # 同一实体多次出现：留置信度最高的那条，名字留第一次见过的
            if confidence > found[key]["confidence"]:
                found[key]["confidence"] = confidence
            return
        found[key] = {"kind": kind, "name": name, "norm": norm,
                      "confidence": confidence}

    @staticmethod
    def _organizations(text: str) -> Iterable[str]:
        for seg in _ORG_SEG_RE.finditer(text):
            chunk = seg.group(0)
            for m in _ORG_RE.finditer(chunk):
                raw = m.group(1).strip()
                while len(raw) > 3 and raw[0] in _ORG_LEAD:
                    raw = raw[1:]
                if len(raw) < 3 or raw in _ORG_STOP:
                    continue
                if raw[0].isdigit():
                    continue
                yield raw

    @staticmethod
    def _money(text: str) -> Iterable[str]:
        for m in _MONEY_RE.finditer(text):
            raw = m.group(0).strip().replace(" ", "")
            if raw:
                yield raw

    def _parse_money(self, raw: str) -> Optional[Tuple[str, str]]:
        s = raw.replace(" ", "").replace(",", "")
        currency = "USD" if ("$" in s or "美元" in s or "美金" in s) else "CNY"
        for tok in ("¥", "￥", "$", "美元", "美金"):
            s = s.replace(tok, "")
        mult = 1.0
        for unit, factor in _MONEY_UNITS:
            if s.endswith(unit):
                mult = factor
                s = s[: -len(unit)]
                break
        try:
            value = float(s)
        except ValueError:
            return None
        total = value * mult
        shown = int(total) if abs(total - round(total)) < 1e-9 else round(total, 2)
        return currency, f"{currency}:{shown}"

    @staticmethod
    def _dates(text: str) -> Iterable[Tuple[str, str]]:
        covered: List[Tuple[int, int]] = []

        def _overlaps(start: int, end: int) -> bool:
            return any(s < end and start < e for s, e in covered)

        for m in _DATE_FULL.finditer(text):
            y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
            if 1 <= mo <= 12 and 1 <= d <= 31 and 1900 <= y <= 2999:
                covered.append((m.start(), m.end()))
                yield m.group(0), f"{y:04d}-{mo:02d}-{d:02d}"
        for m in _DATE_CN.finditer(text):
            y, mo = int(m.group(1)), int(m.group(2))
            d = int(m.group(3)) if m.group(3) else None
            if not (1 <= mo <= 12 and 1900 <= y <= 2999):
                continue
            if d is not None and not 1 <= d <= 31:
                continue
            if _overlaps(m.start(), m.end()):
                continue
            covered.append((m.start(), m.end()))
            norm = f"{y:04d}-{mo:02d}" + (f"-{d:02d}" if d else "")
            yield m.group(0), norm
        for m in _DATE_MD.finditer(text):
            mo, d = int(m.group(1)), int(m.group(2))
            if not (1 <= mo <= 12 and 1 <= d <= 31):
                continue
            # 「2026年12月7日」里的「12月7日」是同一天，不该再算一个实体
            if _overlaps(m.start(), m.end()):
                continue
            # 没有年份就不猜年份：``--12-07`` 明确表示「某年 12 月 7 日」
            yield m.group(0), f"--{mo:02d}-{d:02d}"

    @staticmethod
    def _persons(text: str) -> Iterable[str]:
        for m in _PERSON_RE.finditer(text):
            name = m.group(1)
            if len(name) < 2 or name[0] not in _SURNAMES:
                continue
            # 「王总」+「经理」这种回溯产物不是姓名，是称呼
            if name.endswith("总"):
                continue
            if name in _ORG_STOP:
                continue
            yield name


# --------------------------------------------------------------------------
# 知识库：抽取、纠正、查询
# --------------------------------------------------------------------------


def guess_kind(name: str) -> str:
    """给人手输入的名称猜类别（纠正命令里 ``名称`` 不写 ``:kind`` 时用）。"""
    name = (name or "").strip()
    if not name:
        return "person"
    if _ORG_RE.fullmatch(name) or any(name.endswith(t) for t in
                                      ("公司", "集团", "银行", "大学", "学院",
                                       "医院", "研究院", "事务所", "协会")):
        return "org"
    if _MONEY_RE.fullmatch(name):
        return "money"
    if _DATE_FULL.fullmatch(name) or _DATE_CN.fullmatch(name):
        return "date"
    return "person"


class KnowledgeBase:
    """实体层门面：抽取、纠正、查询都从这里进。

    ``vault`` 是 :class:`dsai.core.vault.DataVault` 实例。这一层不认识 CLI，
    也不认识 UI——命令层只负责排版，规则与存储都在下面。
    """

    def __init__(self, vault, extractor: EntityExtractor = None,
                 max_text: int = MAX_TEXT):
        self.vault = vault
        self.extractor = extractor or EntityExtractor()
        self.max_text = max_text

    # ---- 抽取 ----

    def _text_of(self, ref: str, meta: Optional[dict]) -> Optional[str]:
        """取可抽取文本：非文本类返回 ``None``（不是错误，是「本就没有」）。"""
        meta = meta or {}
        mime = (meta.get("mime") or "").lower()
        name = (meta.get("name") or "").lower()
        textual = any(mime.startswith(p) for p in _TEXT_MIME_PREFIX) or \
            mime == "" or name.endswith(
                (".txt", ".md", ".markdown", ".json", ".jsonl", ".csv", ".log",
                 ".yaml", ".yml", ".ini", ".conf", ".rst", ".py", ".js", ".html",
                 ".xml")
            )
        if not textual:
            return None
        raw = self.vault.get(ref)
        if raw is None:
            return None
        if len(raw) > self.max_text:
            raw = raw[: self.max_text]
        return raw.decode("utf-8", errors="ignore")

    def extract_ref(self, ref: str, text: Optional[str] = None,
                    dry_run: bool = False) -> Dict[str, Any]:
        """抽取单条：先清规则关系（保留人工的），再写新的，最后记足迹。"""
        meta = self.vault.get_meta(ref)
        if meta is None:
            return {"ref": ref, "ok": False, "reason": "not_found",
                    "entities": [], "refs": []}
        if text is None:
            text = self._text_of(ref, meta)
        if text is None:
            if not dry_run:
                self.vault.clear_rule_links(ref)
                self.vault.mark_extracted(ref, 0)
            return {"ref": ref, "ok": True, "reason": "not_textual",
                    "entities": [], "refs": []}

        entities = self.extractor.extract(text)
        explicit = self.extractor.refs(text)

        if dry_run:
            return {"ref": ref, "ok": True, "reason": "dry_run",
                    "entities": entities, "refs": explicit}

        excluded = self.vault.excluded_ids(ref)
        self.vault.clear_rule_links(ref)
        linked = 0
        for ent in entities:
            eid = self.vault.upsert_entity(ent["kind"], ent["name"], ent["norm"])
            if eid in excluded:
                continue
            self.vault.link_entity(ref, eid, source="rule",
                                   confidence=ent["confidence"])
            linked += 1

        # 显式引用：只保留确实存在的目标，避免写出一堆指向空气的边
        self.vault.clear_item_refs(ref)
        kept_refs = []
        dangling = 0
        for token in explicit:
            target = self._resolve_ref_prefix(token)
            if target and target != ref:
                self.vault.record_item_ref(ref, target)
                kept_refs.append(target)
            elif target is None:
                dangling += 1

        self.vault.mark_extracted(ref, linked)
        return {"ref": ref, "ok": True, "reason": "extracted",
                "entities": entities, "refs": kept_refs,
                "linked": linked, "dangling_refs": dangling}

    def _resolve_ref_prefix(self, token: str) -> Optional[str]:
        """把 ``ref:abcd1234`` 解析成完整 ref：唯一前缀才认，歧义算没有。"""
        return self.vault.find_ref_by_prefix(token)

    def extract_missing(self, limit: Optional[int] = None,
                        dry_run: bool = False,
                        prune: bool = True) -> Dict[str, Any]:
        """补齐尚未抽取的条目（含上次抽到 0 实体的——它已有足迹，不再重扫）。"""
        refs = self.vault.missing_extraction(limit=limit)
        results = [self.extract_ref(r, dry_run=dry_run) for r in refs]
        if not dry_run and prune:
            self.vault.prune_orphan_entities()
        return {
            "scanned": len(refs),
            "extracted": sum(1 for r in results if r.get("reason") == "extracted"),
            "skipped_non_text": sum(
                1 for r in results if r.get("reason") == "not_textual"
            ),
            "entities": sum(len(r.get("entities") or []) for r in results),
            "dry_run": dry_run,
            "details": results if dry_run else [],
        }

    # ---- 查询 ----

    def show(self, name: str, kind: str = None, limit: int = 50) -> Dict[str, Any]:
        """一个实体的全貌：提及它的条目、共现实体、显式引用（出/入）。"""
        hits = self.vault.resolve_entity(name, kind=kind)
        if not hits:
            return {"ok": False, "reason": "not_found", "query": name}
        if len(hits) > 1:
            return {"ok": False, "reason": "ambiguous", "query": name,
                    "candidates": hits}
        ent = hits[0]
        items = self.vault.entity_items(ent["id"], limit=limit)
        related = self.vault.entity_cooccurrence(ent["id"], limit=10)
        out_refs: List[dict] = []
        in_refs: List[dict] = []
        for it in items[:20]:
            for dst in self.vault.item_refs_out(it["ref"]):
                out_refs.append({"from": it["ref"], "from_name": it["name"],
                                 "to": dst})
            for src in self.vault.item_refs_in(it["ref"]):
                in_refs.append({"to": it["ref"], "to_name": it["name"],
                                "from": src})
        return {"ok": True, "entity": ent, "items": items,
                "related": related, "out_refs": out_refs,
                "in_refs": in_refs, "item_count": len(items)}

    def related(self, name: str, kind: str = None, limit: int = 10) -> Dict[str, Any]:
        hits = self.vault.resolve_entity(name, kind=kind)
        if not hits:
            return {"ok": False, "reason": "not_found", "query": name}
        if len(hits) > 1:
            return {"ok": False, "reason": "ambiguous", "query": name,
                    "candidates": hits}
        ent = hits[0]
        return {"ok": True, "entity": ent,
                "related": self.vault.entity_cooccurrence(ent["id"], limit=limit)}

    def graph(self, limit: int = 20, min_shared: int = 2) -> List[dict]:
        return self.vault.top_cooccurrence(min_shared=min_shared, limit=limit)

    def items_of(self, name: str, kind: str = None, limit: int = 200) -> List[dict]:
        hits = self.vault.resolve_entity(name, kind=kind)
        if not hits or len(hits) > 1:
            return []
        return self.vault.entity_items(hits[0]["id"], limit=limit)

    # ---- 人工纠正 ----

    def _parse_spec(self, spec: str) -> Tuple[str, str]:
        """``名称`` 或 ``名称:kind`` / ``名称:人|组织|金额|日期``。"""
        spec = (spec or "").strip()
        if not spec:
            return "", ""
        for sep in (":", "：", "/"):
            if sep in spec:
                head, _, tail = spec.rpartition(sep)
                tail = tail.strip().lower()
                kind = LABEL_KIND.get(tail, tail if tail in KINDS else "")
                if kind and head.strip():
                    return head.strip(), kind
        return spec, ""

    def correct(self, ref: str, add: Iterable[str] = (), remove: Iterable[str] = (),
                kind: str = None, note: str = "") -> Dict[str, Any]:
        """人工纠正：加/删实体关系，全部留痕。

        加：写 ``source='manual'``——比 ``rule`` 优先级高，重抽不会抹掉。
        删：不是只删关系，还要写 ``entity_exclusions``；否则下次重抽原样加回，
        「我改过了」变成「改了也白改」。
        """
        meta = self.vault.get_meta(ref)
        if meta is None:
            return {"ok": False, "reason": "not_found", "ref": ref}

        added, removed, errors = [], [], []
        for spec in add:
            name, k = self._parse_spec(spec)
            if not name:
                errors.append(f"无效实体: {spec!r}")
                continue
            k = k or kind or guess_kind(name)
            if k not in KINDS:
                errors.append(f"未知类别: {k}")
                continue
            norm = name if k in ("org", "person") else self._norm_of(k, name)
            eid = self.vault.upsert_entity(k, name, norm)
            self.vault.unexclude_entity(ref, eid)
            self.vault.link_entity(ref, eid, source="manual", confidence=1.0)
            self.vault.record_correction(ref, eid, "add",
                                        {"name": name, "kind": k, "note": note})
            added.append({"id": eid, "name": name, "kind": k})

        for spec in remove:
            name, k = self._parse_spec(spec)
            hits = self.vault.resolve_entity(name, kind=k or kind)
            if not hits:
                errors.append(f"未找到实体: {spec!r}")
                continue
            if len(hits) > 1:
                errors.append(
                    f"实体名有歧义，请加类别: {spec!r} → "
                    + " / ".join(f"{h['name']}:{KIND_LABEL[h['kind']]}" for h in hits)
                )
                continue
            ent = hits[0]
            self.vault.unlink_entity(ref, ent["id"])
            self.vault.exclude_entity(ref, ent["id"])
            self.vault.record_correction(ref, ent["id"], "remove",
                                        {"name": ent["name"], "kind": ent["kind"],
                                         "note": note})
            removed.append({"id": ent["id"], "name": ent["name"],
                            "kind": ent["kind"]})

        self.vault.mark_extracted(ref, len(self.vault.entity_items(ref)) or 0)
        return {"ok": True, "ref": ref, "added": added, "removed": removed,
                "errors": errors, "note": note}

    def _norm_of(self, kind: str, name: str) -> str:
        """人工输入的类别归一化：金额走数值口径，日期走 ISO 口径。"""
        if kind == "money":
            parsed = EntityExtractor()._parse_money(name)
            return parsed[1] if parsed else name
        if kind == "date":
            m = _DATE_FULL.fullmatch(name)
            if m:
                return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
            m = _DATE_CN.fullmatch(name)
            if m:
                d = int(m.group(3)) if m.group(3) else None
                return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}" + (
                    f"-{d:02d}" if d else "")
        return name

    # ---- 供问答层使用 ----

    def probe(self, question: str, limit: int = 8) -> List[dict]:
        """从问题里认出已知实体，返回 ``[{entity, items}]``。

        两条路：
        1. **反向包含**——问题里的 2-gram 出现在实体名里。用户问「腾讯的合同」
           时不会写全称「腾讯科技有限公司」，正向包含（实体名出现在问题里）
           永远是空集；反过来才匹配得上。
        2. 抽取器在问题里抽一遍（「2026年12月」这种库里已有、问题里新提的）。
        """
        out: List[dict] = []
        seen = set()

        def _push(ent: dict) -> None:
            if ent["id"] in seen:
                return
            seen.add(ent["id"])
            out.append({"entity": ent,
                        "items": self.vault.entity_items(ent["id"], limit=limit)})

        grams = set()
        for run in re.findall(r"[\u4e00-\u9fa5]+", question or ""):
            for i in range(len(run) - 1):
                grams.add(run[i:i + 2])
        for word in re.findall(r"[A-Za-z0-9_.-]{2,}", (question or "").lower()):
            grams.add(word)
        grams -= _PROBE_STOP

        for ent in self.vault.list_entities(limit=300, min_items=1):
            name = ent["name"] or ""
            if name and (name in question or any(g in name for g in grams)):
                _push({"id": ent["id"], "kind": ent["kind"], "name": name})

        for cand in self.extractor.extract(question or ""):
            ent = self.vault.find_entity(cand["kind"], cand["norm"])
            if ent:
                _push({"id": ent["id"], "kind": ent["kind"], "name": ent["name"]})
        return out[:4]
