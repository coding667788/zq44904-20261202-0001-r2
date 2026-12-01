"""参考值解析。

规则（对应题目）：
1. 节点测量的参考值来自安全基线和节点组：先由节点所属节点组圈定可用基线，
   再按测量项与生效日期选版本。
2. 锁定批准期内保留被钉住的基线版本；但被钉住版本之后出现的“强制修订”
   仍然必须执行（强制修订优先于钉住）。
3. 若被选中的基线自身上下限矛盾（上限 < 下限），判定为基线缺陷，
   该节点-测量项在该日无法形成有效参考。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Optional

from .models import (
    BaselineVersion,
    DataSet,
    LockWindow,
    Reason,
)


@dataclass(frozen=True)
class BaselineDecision:
    """一次参考值解析的完整结果（报告需展示“实际使用的基线”）。"""

    available: bool
    baseline: Optional[BaselineVersion]
    reason: Reason
    detail: str
    locked: bool          # 当日是否处于锁定批准期
    pinned: bool          # 是否采用了被钉住的版本
    mandatory_override: bool  # 是否因强制修订覆盖了钉住版本

    @property
    def version(self) -> Optional[str]:
        return self.baseline.version if self.baseline else None

    @property
    def lower_limit(self) -> Optional[float]:
        return self.baseline.lower_limit if self.baseline else None

    @property
    def upper_limit(self) -> Optional[float]:
        return self.baseline.upper_limit if self.baseline else None

    def tag_cn(self) -> str:
        """报告中“实际使用基线”一栏的标注。"""
        if not self.available:
            return self.reason.label_cn
        parts = [f"{self.baseline.item}@{self.baseline.version}"]
        if self.mandatory_override:
            parts.append("强制修订覆盖钉住")
        elif self.pinned:
            parts.append("锁定批准期内钉住")
        if self.baseline.mandatory and not self.mandatory_override:
            parts.append("强制修订")
        return "（".join(parts) + ("）" if len(parts) > 1 else "")


def _active_lock(ds: DataSet, node: str, item: str, day: date) -> Optional[LockWindow]:
    for lock in ds.locks:
        if lock.node == node and lock.item == item and lock.covers(day):
            return lock
    return None


def _versions_for(ds: DataSet, node: str, item: str) -> list[BaselineVersion]:
    """节点组圈定可用基线：同组节点共用同一测量项的全部基线版本。"""
    group = ds.group_of(node)
    if group is None:
        return []
    siblings = set(ds.nodes_in_group(group))
    # 基线表本身按测量项维护、对同组节点生效，故按 item 取全部版本。
    if node not in siblings:
        return []
    return [b for b in ds.baselines if b.item == item]


def resolve_baseline(ds: DataSet, node: str, item: str, day: date) -> BaselineDecision:
    """解析某节点-测量项在某日实际应使用的基线版本。"""
    lock = _active_lock(ds, node, item, day)
    locked = lock is not None
    versions = _versions_for(ds, node, item)
    effective = [b for b in versions if b.effective_from <= day]
    if not effective:
        return BaselineDecision(
            available=False,
            baseline=None,
            reason=Reason.BASELINE_MISSING,
            detail=f"节点 {node} 所属组在 {day} 无测量项 {item} 的生效基线",
            locked=locked,
            pinned=False,
            mandatory_override=False,
        )

    effective.sort(key=lambda b: b.effective_from)
    latest = effective[-1]

    chosen = latest
    pinned = False
    mandatory_override = False

    if lock is not None:
        pinned_baselines = [
            b for b in effective if b.version == lock.pinned_version
        ]
        if not pinned_baselines:
            return BaselineDecision(
                available=False,
                baseline=None,
                reason=Reason.BASELINE_MISSING,
                detail=(
                    f"锁定批准期 {lock.start}~{lock.end} 钉住版本 "
                    f"{lock.pinned_version}，但该版本在基线表中缺失"
                ),
                locked=True,
                pinned=False,
                mandatory_override=False,
            )
        pinned_base = pinned_baselines[-1]
        # 钉住版本之后生效的强制修订仍须执行。
        forced = [
            b
            for b in effective
            if b.mandatory
            and b.effective_from > pinned_base.effective_from
        ]
        if forced:
            chosen = forced[-1]
            mandatory_override = True
        else:
            chosen = pinned_base
            pinned = True

    # 上下限矛盾：任何被选中的基线都不得用于放行/豁免判定。
    if chosen.has_conflict:
        return BaselineDecision(
            available=False,
            baseline=chosen,
            reason=Reason.BASELINE_LIMIT_CONFLICT,
            detail=(
                f"基线 {item}@{chosen.version} 上限 {chosen.upper_limit} "
                f"低于下限 {chosen.lower_limit}，上下限矛盾"
            ),
            locked=locked,
            pinned=pinned,
            mandatory_override=mandatory_override,
        )

    detail_parts = [f"采用 {item}@{chosen.version}"]
    if mandatory_override:
        detail_parts.append("强制修订优先于钉住基线")
    elif pinned:
        detail_parts.append(f"锁定批准期内保留钉住版本 {lock.pinned_version}")
    else:
        detail_parts.append("取当日最新生效版本")
    return BaselineDecision(
        available=True,
        baseline=chosen,
        reason=Reason.IN_RANGE,
        detail="；".join(detail_parts),
        locked=locked,
        pinned=pinned,
        mandatory_override=mandatory_override,
    )


def evaluate_value(
    decision: BaselineDecision, value: Optional[float]
) -> tuple[bool, Optional[Direction], Reason]:
    """对照实际使用的基线评估测量值。

    返回 (是否在限内, 超限时的误差方向, 原因码)。
    基线不可用时返回 (False, None, 基线缺陷原因)。
    """
    # 局部导入避免顶层循环。
    from .models import Direction  # noqa: WPS433

    if not decision.available:
        return False, None, decision.reason
    if value is None:
        return False, None, Reason.BASELINE_MISSING
    if decision.lower_limit is not None and value < decision.lower_limit:
        return False, Direction.LOW, Reason.OUT_OF_RANGE
    if decision.upper_limit is not None and value > decision.upper_limit:
        return False, Direction.HIGH, Reason.OUT_OF_RANGE
    return True, None, Reason.IN_RANGE
