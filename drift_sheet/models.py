"""领域模型：枚举、不可变值对象与数据集容器。"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from enum import Enum
from typing import Optional


class Direction(str, Enum):
    """误差方向：豁免按方向授权，LOW 与 HIGH 不可混用。"""

    LOW = "LOW"    # 偏低（低于下限）
    HIGH = "HIGH"  # 偏高（高于上限）

    @property
    def label_cn(self) -> str:
        return "负偏差·偏低" if self is Direction.LOW else "正偏差·偏高"


class ReadingKind(str, Enum):
    INITIAL = "INITIAL"  # 独立测量（新版本号下的首次读数）
    UPDATE = "UPDATE"    # 更新测量（同一测量项的新版本）
    REPEAT = "REPEAT"    # 重复读（引用原测量结果，不产生新测量）

    @property
    def label_cn(self) -> str:
        return {
            ReadingKind.INITIAL: "独立测量",
            ReadingKind.UPDATE: "更新测量",
            ReadingKind.REPEAT: "重复读",
        }[self]


class Verdict(str, Enum):
    """单条事件的最终结论。"""

    PASS = "PASS"                    # 测量在基线限内
    EXEMPT = "EXEMPT"                # 超限，但豁免有效
    FAIL_DIRECTION = "FAIL_DIRECTION"      # 豁免方向与实际误差方向不符
    FAIL_EXPIRED = "FAIL_EXPIRED"          # 豁免已过期（含过期后使用）
    FAIL_EXHAUSTED = "FAIL_EXHAUSTED"      # 豁免次数用尽
    FAIL_SCOPE = "FAIL_SCOPE"              # 节点/测量项不在豁免授权范围
    FAIL_STALE_VERSION = "FAIL_STALE_VERSION"  # 拿豁免放过更新版本的测量
    FAIL_NO_EXEMPTION = "FAIL_NO_EXEMPTION"    # 超限且未引用豁免
    FAIL_BASELINE = "FAIL_BASELINE"      # 基线自身缺陷（如上下限矛盾）
    REPEAT_LINK_BROKEN = "REPEAT_LINK_BROKEN"  # 重复读引用了不存在的原测量

    @property
    def label_cn(self) -> str:
        return {
            Verdict.PASS: "合格",
            Verdict.EXEMPT: "豁免通过",
            Verdict.FAIL_DIRECTION: "不合格·方向错误",
            Verdict.FAIL_EXPIRED: "不合格·豁免过期",
            Verdict.FAIL_EXHAUSTED: "不合格·次数用尽",
            Verdict.FAIL_SCOPE: "不合格·超授权范围",
            Verdict.FAIL_STALE_VERSION: "不合格·版本过期",
            Verdict.FAIL_NO_EXEMPTION: "不合格·无豁免",
            Verdict.FAIL_BASELINE: "不合格·基线缺陷",
            Verdict.REPEAT_LINK_BROKEN: "不合格·重复引用断裂",
        }[self]


# 判定结论分类：通过类 / 豁免类 / 失败类 / 结构错误
PASS_VERDICTS = frozenset({Verdict.PASS, Verdict.EXEMPT})
DIRECTION_FAILURES = frozenset({Verdict.FAIL_DIRECTION})
STALE_FAILURES = frozenset(
    {Verdict.FAIL_EXPIRED, Verdict.FAIL_STALE_VERSION}
)  # “过期”族，与“方向错误”严格区分
SCOPE_FAILURES = frozenset({Verdict.FAIL_SCOPE, Verdict.FAIL_NO_EXEMPTION})
QUOTA_FAILURES = frozenset({Verdict.FAIL_EXHAUSTED})


class Reason(str, Enum):
    """检查原因码，允许一条事件同时命中多个（检查器逐条独立核算）。"""

    IN_RANGE = "IN_RANGE"
    OUT_OF_RANGE = "OUT_OF_RANGE"
    BASELINE_LIMIT_CONFLICT = "BASELINE_LIMIT_CONFLICT"
    BASELINE_MISSING = "BASELINE_MISSING"
    EXEMPTION_NODE_MISMATCH = "EXEMPTION_NODE_MISMATCH"
    EXEMPTION_ITEM_MISMATCH = "EXEMPTION_ITEM_MISMATCH"
    EXEMPTION_DIRECTION_MISMATCH = "EXEMPTION_DIRECTION_MISMATCH"
    EXEMPTION_EXPIRED = "EXEMPTION_EXPIRED"
    EXEMPTION_EXHAUSTED = "EXEMPTION_EXHAUSTED"
    EXEMPTION_VERSION_STALE = "EXEMPTION_VERSION_STALE"
    EXEMPTION_UNQUOTED = "EXEMPTION_UNQUOTED"
    REPEAT_REFERENCED = "REPEAT_REFERENCED"
    REPEAT_LINK_BROKEN = "REPEAT_LINK_BROKEN"

    @property
    def label_cn(self) -> str:
        return {
            Reason.IN_RANGE: "测量在限内",
            Reason.OUT_OF_RANGE: "测量超出基线限",
            Reason.BASELINE_LIMIT_CONFLICT: "基线上限低于下限（上下限矛盾）",
            Reason.BASELINE_MISSING: "无适用基线",
            Reason.EXEMPTION_NODE_MISMATCH: "豁免授权节点与本节点不符",
            Reason.EXEMPTION_ITEM_MISMATCH: "豁免授权测量项与本项不符",
            Reason.EXEMPTION_DIRECTION_MISMATCH: "豁免授权方向与实际误差方向相反",
            Reason.EXEMPTION_EXPIRED: "豁免已过有效期",
            Reason.EXEMPTION_EXHAUSTED: "豁免剩余次数为零",
            Reason.EXEMPTION_VERSION_STALE: "豁免已用于更早版本，不得放过更新测量",
            Reason.EXEMPTION_UNQUOTED: "超限但未引用任何豁免",
            Reason.REPEAT_REFERENCED: "重复读，引用原测量结果",
            Reason.REPEAT_LINK_BROKEN: "重复读引用的原测量不存在",
        }[self]


@dataclass(frozen=True)
class BaselineVersion:
    """安全基线的一个版本（按测量项版本化）。"""

    item: str
    version: str
    effective_from: date
    lower_limit: Optional[float]
    upper_limit: Optional[float]
    mandatory: bool          # 是否强制修订（锁定批准期内仍须执行）
    note: str = ""

    @property
    def has_conflict(self) -> bool:
        """上下限矛盾：上限低于下限。"""
        if self.lower_limit is None or self.upper_limit is None:
            return False
        return self.upper_limit < self.lower_limit


@dataclass(frozen=True)
class NodeGroup:
    """节点组：组内节点共用同一套基线。"""

    group: str
    node: str


@dataclass(frozen=True)
class LockWindow:
    """锁定批准期：期内保留被钉住的基线版本，强制修订除外。"""

    node: str
    item: str
    pinned_version: str
    start: date
    end: date

    def covers(self, day: date) -> bool:
        return self.start <= day <= self.end


@dataclass(frozen=True)
class Exemption:
    """偏差豁免：仅限指定节点、指定测量项、指定误差方向，且有次数与有效期。"""

    code: str
    node: str
    item: str
    direction: Direction
    max_uses: int
    valid_from: date
    valid_to: date
    note: str = ""

    def in_effect_on(self, day: date) -> bool:
        return self.valid_from <= day <= self.valid_to


@dataclass(frozen=True)
class MeasurementEvent:
    """一条测量事件。

    referenced_event 仅对 REPEAT 有意义：重复读引用的原事件编号。
    """

    event_id: str
    node: str
    item: str
    version: str
    event_date: date
    reading_kind: ReadingKind
    value: Optional[float]
    exemption_code: Optional[str]
    referenced_event: Optional[str] = None
    note: str = ""


@dataclass
class DataSet:
    """一张完整样表（CSV 目录加载结果）。"""

    name: str
    baselines: list[BaselineVersion] = field(default_factory=list)
    groups: list[NodeGroup] = field(default_factory=list)
    locks: list[LockWindow] = field(default_factory=list)
    exemptions: list[Exemption] = field(default_factory=list)
    events: list[MeasurementEvent] = field(default_factory=list)

    def group_of(self, node: str) -> Optional[str]:
        for g in self.groups:
            if g.node == node:
                return g.group
        return None

    def nodes_in_group(self, group: str) -> list[str]:
        return [g.node for g in self.groups if g.group == group]

    def exemption(self, code: Optional[str]) -> Optional[Exemption]:
        if not code:
            return None
        for ex in self.exemptions:
            if ex.code == code:
                return ex
        return None

    def event(self, event_id: str) -> Optional[MeasurementEvent]:
        for ev in self.events:
            if ev.event_id == event_id:
                return ev
        return None
