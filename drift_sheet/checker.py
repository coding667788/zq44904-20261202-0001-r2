"""独立检查器。

检查器不读取引擎的任何中间状态或台账，只从原始数据集出发，按事件时间顺序
独立重算三件事：
1. 方向：对照自行解析出的基线，重新判断超限与否及 LOW/HIGH；
2. 使用次数：自行累计每个豁免的有效使用次数，拒绝不计数；
3. 版本：自行登记每个豁免放过的 (节点, 测量项, 版本)，识别更新测量。

基线解析在此模块内重新实现一遍（与 baseline.py 同规则、独立代码路径），
以便引擎与检查器形成真正的双路核算。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Optional

from .models import (
    BaselineVersion,
    DataSet,
    Direction,
    Exemption,
    LockWindow,
    MeasurementEvent,
    Reason,
    ReadingKind,
    Verdict,
)


@dataclass
class CheckResult:
    event_id: str
    verdict: Verdict
    reasons: list[Reason]
    direction: Optional[Direction]
    baseline_version: Optional[str]
    exemption_code: Optional[str]
    detail: str


@dataclass
class _LedgerEntry:
    used: int = 0
    covered: set[tuple[str, str, str]] = field(default_factory=set)


class Checker:
    def __init__(self, ds: DataSet) -> None:
        self.ds = ds
        self._ledger: dict[str, _LedgerEntry] = {
            ex.code: _LedgerEntry() for ex in ds.exemptions
        }
        self._results: dict[str, CheckResult] = {}

    # ------------------------------------------------------------------
    def run(self) -> list[CheckResult]:
        for event in self.ds.events:
            self._results[event.event_id] = self._check_event(event)
        return [self._results[e.event_id] for e in self.ds.events]

    # ------------------------------------------------------------------
    def _group_of(self, node: str) -> Optional[str]:
        for grp in self.ds.groups:
            if grp.node == node:
                return grp.group
        return None

    def _lock_for(self, node: str, item: str, day: date) -> Optional[LockWindow]:
        for lock in self.ds.locks:
            if lock.node == node and lock.item == item and lock.covers(day):
                return lock
        return None

    def _resolve_baseline(
        self, node: str, item: str, day: date
    ) -> tuple[Optional[BaselineVersion], Reason, str, bool, bool]:
        """检查器自带的基线解析，返回 (基线, 原因, 说明, 钉住, 强制覆盖)。"""
        group = self._group_of(node)
        if group is None:
            return None, Reason.BASELINE_MISSING, f"节点 {node} 不属于任何节点组", False, False
        candidates = sorted(
            (b for b in self.ds.baselines if b.item == item and b.effective_from <= day),
            key=lambda b: b.effective_from,
        )
        if not candidates:
            return None, Reason.BASELINE_MISSING, f"{day} 无 {item} 的生效基线", False, False

        lock = self._lock_for(node, item, day)
        chosen = candidates[-1]
        pinned = False
        forced = False
        if lock is not None:
            pinned_matches = [b for b in candidates if b.version == lock.pinned_version]
            if not pinned_matches:
                return (
                    None,
                    Reason.BASELINE_MISSING,
                    f"钉住版本 {lock.pinned_version} 缺失",
                    False,
                    False,
                )
            pinned_base = pinned_matches[-1]
            mandatory_newer = [
                b
                for b in candidates
                if b.mandatory and b.effective_from > pinned_base.effective_from
            ]
            if mandatory_newer:
                chosen = mandatory_newer[-1]
                forced = True
            else:
                chosen = pinned_base
                pinned = True

        if chosen.has_conflict:
            return (
                chosen,
                Reason.BASELINE_LIMIT_CONFLICT,
                f"基线 {item}@{chosen.version} 上下限矛盾",
                pinned,
                forced,
            )
        return chosen, Reason.IN_RANGE, "ok", pinned, forced

    # ------------------------------------------------------------------
    def _check_event(self, event: MeasurementEvent) -> CheckResult:
        baseline, base_reason, base_detail, pinned, forced = self._resolve_baseline(
            event.node, event.item, event.event_date
        )

        if event.reading_kind is ReadingKind.REPEAT:
            return self._check_repeat(event, baseline, base_reason)

        if base_reason in {
            Reason.BASELINE_LIMIT_CONFLICT,
            Reason.BASELINE_MISSING,
        }:
            reasons = [base_reason]
            return CheckResult(
                event.event_id,
                Verdict.FAIL_BASELINE,
                reasons,
                None,
                baseline.version if baseline else None,
                event.exemption_code,
                f"基线缺陷：{base_detail}",
            )

        in_range, direction, range_reason = self._value_check(baseline, event.value)
        if in_range:
            return CheckResult(
                event.event_id,
                Verdict.PASS,
                [Reason.IN_RANGE],
                None,
                baseline.version,
                event.exemption_code,
                "独立核算：测量在限内",
            )

        exemption = self.ds.exemption(event.exemption_code)
        if exemption is None:
            return CheckResult(
                event.event_id,
                Verdict.FAIL_NO_EXEMPTION,
                [range_reason, Reason.EXEMPTION_UNQUOTED],
                direction,
                baseline.version,
                None,
                "独立核算：超限且无豁免引用",
            )

        verdict, reasons, detail = self._vet_exemption(
            event, exemption, direction, range_reason
        )
        if verdict is Verdict.EXEMPT:
            entry = self._ledger[exemption.code]
            entry.used += 1
            entry.covered.add((event.node, event.item, event.version))
        return CheckResult(
            event.event_id,
            verdict,
            reasons,
            direction,
            baseline.version,
            exemption.code,
            detail,
        )

    # ------------------------------------------------------------------
    def _check_repeat(
        self,
        event: MeasurementEvent,
        baseline: Optional[BaselineVersion],
        base_reason: Reason,
    ) -> CheckResult:
        original = (
            self.ds.event(event.referenced_event)
            if event.referenced_event
            else None
        )
        prior = (
            self._results.get(event.referenced_event)
            if event.referenced_event
            else None
        )
        if original is None or prior is None or (
            (original.node, original.item) != (event.node, event.item)
        ):
            reasons = [Reason.REPEAT_LINK_BROKEN]
            if baseline is not None and not baseline.has_conflict:
                _, _, range_reason = self._value_check(baseline, event.value)
                reasons.append(range_reason)
            else:
                reasons.append(base_reason)
            return CheckResult(
                event.event_id,
                Verdict.REPEAT_LINK_BROKEN,
                reasons,
                prior.direction if prior else None,
                baseline.version if baseline else None,
                event.exemption_code,
                f"重复读引用 {event.referenced_event} 无效",
            )

        return CheckResult(
            event.event_id,
            prior.verdict,
            [Reason.REPEAT_REFERENCED, *prior.reasons],
            prior.direction,
            baseline.version if baseline else prior.baseline_version,
            prior.exemption_code,
            f"独立核算：重复读沿用 {event.referenced_event}，豁免不重复计数",
        )

    # ------------------------------------------------------------------
    @staticmethod
    def _value_check(
        baseline: BaselineVersion, value: Optional[float]
    ) -> tuple[bool, Optional[Direction], Reason]:
        if value is None:
            return False, None, Reason.BASELINE_MISSING
        if baseline.lower_limit is not None and value < baseline.lower_limit:
            return False, Direction.LOW, Reason.OUT_OF_RANGE
        if baseline.upper_limit is not None and value > baseline.upper_limit:
            return False, Direction.HIGH, Reason.OUT_OF_RANGE
        return True, None, Reason.IN_RANGE

    # ------------------------------------------------------------------
    def _vet_exemption(
        self,
        event: MeasurementEvent,
        exemption: Exemption,
        direction: Direction,
        range_reason: Reason,
    ) -> tuple[Verdict, list[Reason], str]:
        """检查器独立的豁免五关，顺序与原因码须与报告口径一致。"""
        reasons = [range_reason]

        if exemption.node != event.node:
            reasons.append(Reason.EXEMPTION_NODE_MISMATCH)
            return Verdict.FAIL_SCOPE, reasons, "独立核算：豁免节点不符"
        if exemption.item != event.item:
            reasons.append(Reason.EXEMPTION_ITEM_MISMATCH)
            return Verdict.FAIL_SCOPE, reasons, "独立核算：豁免测量项不符"

        if exemption.direction != direction:
            reasons.append(Reason.EXEMPTION_DIRECTION_MISMATCH)
            return (
                Verdict.FAIL_DIRECTION,
                reasons,
                (
                    f"独立核算：授权 {exemption.direction.value} 方向，"
                    f"实测 {direction.value} 方向，方向错误"
                ),
            )

        if not exemption.in_effect_on(event.event_date):
            reasons.append(Reason.EXEMPTION_EXPIRED)
            return Verdict.FAIL_EXPIRED, reasons, "独立核算：豁免有效期已过"

        entry = self._ledger[exemption.code]
        if event.reading_kind is ReadingKind.UPDATE:
            prior = [
                ver
                for (node, item, ver) in entry.covered
                if (node, item) == (event.node, event.item)
            ]
            if prior:
                reasons.append(Reason.EXEMPTION_VERSION_STALE)
                return (
                    Verdict.FAIL_STALE_VERSION,
                    reasons,
                    (
                        f"独立核算：豁免已覆盖版本 {','.join(sorted(prior))}，"
                        f"更新版本 {event.version} 不得再用"
                    ),
                )

        if entry.used >= exemption.max_uses:
            reasons.append(Reason.EXEMPTION_EXHAUSTED)
            return (
                Verdict.FAIL_EXHAUSTED,
                reasons,
                f"独立核算：豁免 {exemption.code} 次数已用尽",
            )

        return (
            Verdict.EXEMPT,
            [range_reason],
            f"独立核算：豁免有效，累计第 {entry.used + 1} 次",
        )

    def ledger_snapshot(self) -> dict[str, _LedgerEntry]:
        return self._ledger


def run_checker(ds: DataSet) -> tuple[list[CheckResult], dict[str, _LedgerEntry]]:
    checker = Checker(ds)
    return checker.run(), checker.ledger_snapshot()
