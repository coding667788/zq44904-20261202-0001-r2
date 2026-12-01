"""逐事件评估引擎。

引擎按事件时间顺序处理，维护两份台账：
- 每个豁免的使用次数 / 已放过的 (节点, 测量项, 版本)；
- 每个节点-测量项的各版本测量历史，供重复读引用与版本过期判断。

关键纪律：
- 重复读（REPEAT）只引用原事件结论，不重新核算、不占用豁免次数；
- 同一豁免放过某版本后，再拿来放过同一节点-测量项的更新版本 → 版本过期；
- 豁免被拒绝（方向/过期/次数/范围/版本）时不消耗次数。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from .baseline import BaselineDecision, evaluate_value, resolve_baseline
from .models import (
    DataSet,
    Direction,
    Exemption,
    MeasurementEvent,
    Reason,
    ReadingKind,
    Verdict,
)


@dataclass
class ExemptionUsage:
    """单个豁免的累计使用台账。"""

    code: str
    used_count: int = 0
    covered: set[tuple[str, str, str]] = field(default_factory=set)
    used_by_events: list[str] = field(default_factory=list)

    def already_covers(self, node: str, item: str, version: str) -> bool:
        return (node, item, version) in self.covered


@dataclass
class EventAssessment:
    """一条事件的完整评估结论。"""

    event_id: str
    node: str
    item: str
    version: str
    event_date: str
    reading_kind: ReadingKind
    value: Optional[float]
    verdict: Verdict
    reasons: list[Reason]
    deviation_direction: Optional[Direction]
    used_baseline_version: Optional[str]
    baseline_tag: str
    exemption_code: Optional[str]
    referenced_event: Optional[str]
    note: str
    detail: str

    @property
    def accepted(self) -> bool:
        return self.verdict in {Verdict.PASS, Verdict.EXEMPT}


class Engine:
    def __init__(self, ds: DataSet) -> None:
        self.ds = ds
        self.ledger: dict[str, ExemptionUsage] = {
            ex.code: ExemptionUsage(ex.code) for ex in ds.exemptions
        }
        self.assessments: dict[str, EventAssessment] = {}
        # (node, item, version) -> 首个事件 id，用于版本过期与重复读校验。
        self.version_origin: dict[tuple[str, str, str], str] = {}
        # (node, item) -> {version: event_id}
        self.item_history: dict[tuple[str, str], dict[str, str]] = {}

    # ------------------------------------------------------------------
    def run(self) -> list[EventAssessment]:
        for event in self.ds.events:
            assessment = self._assess(event)
            self.assessments[event.event_id] = assessment
        return [self.assessments[e.event_id] for e in self.ds.events]

    # ------------------------------------------------------------------
    def _assess(self, event: MeasurementEvent) -> EventAssessment:
        decision = resolve_baseline(
            self.ds, event.node, event.item, event.event_date
        )

        if event.reading_kind is ReadingKind.REPEAT:
            return self._assess_repeat(event, decision)
        return self._assess_fresh(event, decision)

    # ------------------------------------------------------------------
    def _assess_repeat(
        self, event: MeasurementEvent, decision: BaselineDecision
    ) -> EventAssessment:
        original = (
            self.ds.event(event.referenced_event)
            if event.referenced_event
            else None
        )
        original_assessment = (
            self.assessments.get(event.referenced_event)
            if event.referenced_event
            else None
        )
        reasons = [Reason.REPEAT_REFERENCED]

        if original is None or original_assessment is None:
            reasons[0] = Reason.REPEAT_LINK_BROKEN
            # 引用断裂时仍按当前基线核对数值，但不允许走豁免。
            in_range, direction, range_reason = evaluate_value(decision, event.value)
            if range_reason not in reasons:
                reasons.append(range_reason)
            return self._build(
                event,
                Verdict.REPEAT_LINK_BROKEN,
                reasons,
                direction,
                decision,
                detail=(
                    f"重复读引用的原测量 {event.referenced_event} 不存在，"
                    "不得借用任何豁免"
                ),
            )

        # 引用必须落在同一节点-测量项上。
        if (original.node, original.item) != (event.node, event.item):
            reasons[0] = Reason.REPEAT_LINK_BROKEN
            return self._build(
                event,
                Verdict.REPEAT_LINK_BROKEN,
                reasons,
                original_assessment.deviation_direction,
                decision,
                detail=(
                    f"重复读引用 {event.referenced_event} 属于其他节点/测量项，"
                    "引用无效"
                ),
            )

        # 合法重复读：直接沿用原结果，原豁免编号一并带出，不新增使用次数。
        reasons.extend(original_assessment.reasons)
        return self._build(
            event,
            original_assessment.verdict,
            reasons,
            original_assessment.deviation_direction,
            decision,
            exemption_code=original_assessment.exemption_code,
            detail=(
                f"重复读沿用原测量 {event.referenced_event} 的结论"
                f"（{original_assessment.verdict.label_cn}），不重复占用豁免"
            ),
        )

    # ------------------------------------------------------------------
    def _assess_fresh(
        self, event: MeasurementEvent, decision: BaselineDecision
    ) -> EventAssessment:
        key = (event.node, event.item)
        self.item_history.setdefault(key, {})
        origin_event = self.version_origin.get((*key, event.version))

        # 基线缺陷优先：没有可用参考，任何豁免都不能成立。
        if not decision.available:
            verdict = Verdict.FAIL_BASELINE
            reasons = [decision.reason]
            if event.exemption_code:
                reasons.append(Reason.OUT_OF_RANGE)
            return self._build(
                event,
                verdict,
                reasons,
                None,
                decision,
                detail=decision.detail,
            )

        in_range, direction, range_reason = evaluate_value(decision, event.value)

        if in_range:
            self._register_version(event, origin_event)
            return self._build(
                event,
                Verdict.PASS,
                [Reason.IN_RANGE],
                None,
                decision,
                detail=f"测量值 {event.value} 在基线限内",
            )

        # 超限：无豁免引用直接失败。
        exemption = self.ds.exemption(event.exemption_code)
        if exemption is None:
            self._register_version(event, origin_event)
            return self._build(
                event,
                Verdict.FAIL_NO_EXEMPTION,
                [range_reason, Reason.EXEMPTION_UNQUOTED],
                direction,
                decision,
                detail=f"测量值 {event.value} 超限且未引用豁免",
            )

        verdict, reasons, detail = self._check_exemption(
            event, exemption, direction, range_reason
        )
        if verdict is Verdict.EXEMPT:
            usage = self.ledger[exemption.code]
            usage.used_count += 1
            usage.covered.add((event.node, event.item, event.version))
            usage.used_by_events.append(event.event_id)

        self._register_version(event, origin_event)
        return self._build(
            event, verdict, reasons, direction, decision, detail=detail
        )

    # ------------------------------------------------------------------
    def _check_exemption(
        self,
        event: MeasurementEvent,
        exemption: Exemption,
        direction: Direction,
        range_reason: Reason,
    ) -> tuple[Verdict, list[Reason], str]:
        """豁免五关：范围（节点/项）→ 方向 → 有效期 → 版本 → 次数。

        方向错误与过期（有效期过期、版本过期）在结论上严格区分；
        一次事件可同时携带多个原因码，主结论按最先失守的关卡给出。
        """
        reasons = [range_reason]

        if exemption.node != event.node:
            reasons.append(Reason.EXEMPTION_NODE_MISMATCH)
            return (
                Verdict.FAIL_SCOPE,
                reasons,
                f"豁免 {exemption.code} 仅授权节点 {exemption.node}",
            )
        if exemption.item != event.item:
            reasons.append(Reason.EXEMPTION_ITEM_MISMATCH)
            return (
                Verdict.FAIL_SCOPE,
                reasons,
                f"豁免 {exemption.code} 仅授权测量项 {exemption.item}",
            )

        if exemption.direction != direction:
            reasons.append(Reason.EXEMPTION_DIRECTION_MISMATCH)
            return (
                Verdict.FAIL_DIRECTION,
                reasons,
                (
                    f"豁免 {exemption.code} 授权 {exemption.direction.label_cn}，"
                    f"本次实际为 {direction.label_cn}，方向错误"
                ),
            )

        if not exemption.in_effect_on(event.event_date):
            reasons.append(Reason.EXEMPTION_EXPIRED)
            return (
                Verdict.FAIL_EXPIRED,
                reasons,
                (
                    f"豁免 {exemption.code} 有效期 "
                    f"{exemption.valid_from}~{exemption.valid_to}，"
                    f"{event.event_date} 已过期"
                ),
            )

        # 版本关：同一豁免已放过该节点-测量项的更早版本，
        # 不得借它放过更新的测量（UPDATE）。
        usage = self.ledger[exemption.code]
        if event.reading_kind is ReadingKind.UPDATE:
            prior_versions = [
                ver
                for (node, item, ver) in usage.covered
                if (node, item) == (event.node, event.item)
            ]
            if prior_versions:
                reasons.append(Reason.EXEMPTION_VERSION_STALE)
                return (
                    Verdict.FAIL_STALE_VERSION,
                    reasons,
                    (
                        f"豁免 {exemption.code} 已用于版本 "
                        f"{','.join(sorted(prior_versions))}，"
                        f"不得再放过更新版本 {event.version}"
                    ),
                )

        if usage.used_count >= exemption.max_uses:
            reasons.append(Reason.EXEMPTION_EXHAUSTED)
            return (
                Verdict.FAIL_EXHAUSTED,
                reasons,
                (
                    f"豁免 {exemption.code} 次数上限 {exemption.max_uses}，"
                    f"已使用 {usage.used_count} 次"
                ),
            )

        reasons.clear()
        reasons.append(range_reason)
        return (
            Verdict.EXEMPT,
            reasons,
            (
                f"豁免 {exemption.code} 有效：节点/测量项/方向均匹配，"
                f"有效期内，第 {usage.used_count + 1}/{exemption.max_uses} 次使用"
            ),
        )

    # ------------------------------------------------------------------
    def _register_version(
        self, event: MeasurementEvent, origin_event: Optional[str]
    ) -> None:
        key = (event.node, event.item, event.version)
        if origin_event is None:
            self.version_origin[key] = event.event_id
        self.item_history.setdefault((event.node, event.item), {})
        self.item_history[(event.node, event.item)].setdefault(
            event.version, event.event_id
        )

    def _build(
        self,
        event: MeasurementEvent,
        verdict: Verdict,
        reasons: list[Reason],
        direction: Optional[Direction],
        decision: BaselineDecision,
        detail: str,
        exemption_code: Optional[str] = None,
    ) -> EventAssessment:
        return EventAssessment(
            event_id=event.event_id,
            node=event.node,
            item=event.item,
            version=event.version,
            event_date=event.event_date.isoformat(),
            reading_kind=event.reading_kind,
            value=event.value,
            verdict=verdict,
            reasons=list(reasons),
            deviation_direction=direction,
            used_baseline_version=decision.version,
            baseline_tag=decision.tag_cn(),
            exemption_code=exemption_code or event.exemption_code,
            referenced_event=event.referenced_event,
            note=event.note,
            detail=detail,
        )


def run_engine(ds: DataSet) -> tuple[list[EventAssessment], dict[str, ExemptionUsage]]:
    engine = Engine(ds)
    results = engine.run()
    return results, engine.ledger
