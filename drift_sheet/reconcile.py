"""引擎与检查器对账。

两条独立代码路径对同一批事件应给出一致结论；任何分歧都意味着实现缺陷，
CLI 因此返回非零退出码。除事件结论外，豁免使用次数与覆盖版本也逐一对账。
"""
from __future__ import annotations

from dataclasses import dataclass

from .checker import CheckResult, run_checker
from .engine import EventAssessment, ExemptionUsage, run_engine
from .models import DataSet


@dataclass
class Mismatch:
    event_id: str
    field: str
    engine_value: str
    checker_value: str


@dataclass
class Reconciliation:
    matched: bool
    event_count: int
    mismatches: list[Mismatch]
    ledger_mismatches: list[Mismatch]

    @property
    def problems(self) -> list[Mismatch]:
        return [*self.mismatches, *self.ledger_mismatches]


def reconcile(ds: DataSet) -> tuple[
    list[EventAssessment],
    dict[str, ExemptionUsage],
    list[CheckResult],
    Reconciliation,
]:
    assessments, engine_ledger = run_engine(ds)
    check_results, checker_ledger = run_checker(ds)
    checker_by_id = {r.event_id: r for r in check_results}

    mismatches: list[Mismatch] = []
    for assessment in assessments:
        checked = checker_by_id.get(assessment.event_id)
        if checked is None:
            mismatches.append(
                Mismatch(assessment.event_id, "存在性", "引擎已评估", "检查器缺失")
            )
            continue
        if assessment.verdict is not checked.verdict:
            mismatches.append(
                Mismatch(
                    assessment.event_id,
                    "结论",
                    assessment.verdict.value,
                    checked.verdict.value,
                )
            )
        engine_direction = (
            assessment.deviation_direction.value
            if assessment.deviation_direction
            else "-"
        )
        checker_direction = (
            checked.direction.value if checked.direction else "-"
        )
        if engine_direction != checker_direction:
            mismatches.append(
                Mismatch(
                    assessment.event_id, "方向", engine_direction, checker_direction
                )
            )
        if assessment.used_baseline_version != checked.baseline_version:
            mismatches.append(
                Mismatch(
                    assessment.event_id,
                    "实际使用基线",
                    assessment.used_baseline_version or "-",
                    checked.baseline_version or "-",
                )
            )
        if (assessment.exemption_code or "-") != (checked.exemption_code or "-"):
            mismatches.append(
                Mismatch(
                    assessment.event_id,
                    "豁免编号",
                    assessment.exemption_code or "-",
                    checked.exemption_code or "-",
                )
            )
        if {r.value for r in assessment.reasons} != {
            r.value for r in checked.reasons
        }:
            mismatches.append(
                Mismatch(
                    assessment.event_id,
                    "原因码集合",
                    ",".join(r.value for r in assessment.reasons),
                    ",".join(r.value for r in checked.reasons),
                )
            )

    ledger_mismatches: list[Mismatch] = []
    for code, engine_entry in engine_ledger.items():
        checker_entry = checker_ledger.get(code)
        if checker_entry is None:
            ledger_mismatches.append(
                Mismatch(code, "豁免台账", "引擎有记录", "检查器缺失")
            )
            continue
        if engine_entry.used_count != checker_entry.used:
            ledger_mismatches.append(
                Mismatch(
                    code,
                    "使用次数",
                    str(engine_entry.used_count),
                    str(checker_entry.used),
                )
            )
        if engine_entry.covered != checker_entry.covered:
            ledger_mismatches.append(
                Mismatch(
                    code,
                    "覆盖版本",
                    str(sorted(engine_entry.covered)),
                    str(sorted(checker_entry.covered)),
                )
            )

    result = Reconciliation(
        matched=not mismatches and not ledger_mismatches,
        event_count=len(assessments),
        mismatches=mismatches,
        ledger_mismatches=ledger_mismatches,
    )
    return assessments, engine_ledger, check_results, result
