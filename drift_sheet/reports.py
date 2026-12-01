"""逐节点结论与偏差报告（Markdown + JSON）。

报告必含题目要求的三项附件信息：
- 最后有效测量：每个节点-测量项按时间取最后一条测量事件，标注结论，
  重复读注明其引用的原测量；
- 实际使用的基线：事件级基线标注（钉住 / 强制修订覆盖 / 最新版本）；
- 豁免编号：实际引用并记账的豁免代码。
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import date
from typing import Optional

from .checker import CheckResult
from .engine import EventAssessment, ExemptionUsage
from .models import (
    DataSet,
    Direction,
    Reason,
    ReadingKind,
    Verdict,
)
from .reconcile import Reconciliation


@dataclass
class ItemRow:
    item: str
    last_event_id: str
    last_date: str
    kind: ReadingKind
    version: str
    value: Optional[float]
    verdict: Verdict
    accepted: bool
    direction: Optional[Direction]
    baseline_tag: str
    exemption_code: Optional[str]
    referenced_event: Optional[str]


@dataclass
class NodeReport:
    node: str
    group: Optional[str]
    conclusion: str          # PASS / EXEMPT / FAIL
    conclusion_cn: str
    items: list[ItemRow]


def _md_escape(text: object) -> str:
    return str(text).replace("|", "\\|")


def aggregate_nodes(
    ds: DataSet, assessments: list[EventAssessment]
) -> list[NodeReport]:
    """按节点聚合，节点-测量项只保留时间序最后一条事件。"""
    latest: dict[tuple[str, str], EventAssessment] = {}
    for assessment in assessments:
        latest[(assessment.node, assessment.item)] = assessment

    nodes = sorted({g.node for g in ds.groups})
    reports: list[NodeReport] = []
    for node in nodes:
        rows: list[ItemRow] = []
        for (row_node, item), assessment in sorted(latest.items()):
            if row_node != node:
                continue
            rows.append(
                ItemRow(
                    item=item,
                    last_event_id=assessment.event_id,
                    last_date=assessment.event_date,
                    kind=assessment.reading_kind,
                    version=assessment.version,
                    value=assessment.value,
                    verdict=assessment.verdict,
                    accepted=assessment.accepted,
                    direction=assessment.deviation_direction,
                    baseline_tag=assessment.baseline_tag,
                    exemption_code=assessment.exemption_code,
                    referenced_event=assessment.referenced_event,
                )
            )
        if any(not row.accepted for row in rows):
            conclusion, conclusion_cn = "FAIL", "节点不通过（存在失效测量）"
        elif any(row.verdict is Verdict.EXEMPT for row in rows):
            conclusion, conclusion_cn = "EXEMPT", "节点受控通过（含豁免）"
        elif rows:
            conclusion, conclusion_cn = "PASS", "节点通过"
        else:
            conclusion, conclusion_cn = "PASS", "节点通过（无测量事件）"
        reports.append(
            NodeReport(
                node=node,
                group=ds.group_of(node),
                conclusion=conclusion,
                conclusion_cn=conclusion_cn,
                items=rows,
            )
        )
    return reports


# ----------------------------------------------------------------------
def render_markdown(
    ds: DataSet,
    assessments: list[EventAssessment],
    ledger: dict[str, ExemptionUsage],
    check_results: list[CheckResult],
    reconciliation: Reconciliation,
) -> str:
    node_reports = aggregate_nodes(ds, assessments)
    lines: list[str] = []
    lines.append(f"# 漂移单：节点测量与偏差豁免报告 — {ds.name}")
    lines.append("")
    lines.append(
        f"- 节点数：{len({g.node for g in ds.groups})}，"
        f"测量项（基线）：{len({b.item for b in ds.baselines})}，"
        f"事件数：{len(ds.events)}，豁免数：{len(ds.exemptions)}"
    )
    lines.append(
        f"- 双路核算对账：{'一致通过' if reconciliation.matched else '存在分歧（见末节）'}"
    )
    lines.append("")

    # 1. 逐节点结论
    lines.append("## 1. 逐节点结论")
    lines.append("")
    for report in node_reports:
        lines.append(
            f"### 节点 {report.node}（节点组 {report.group or '-'}）— {report.conclusion_cn}"
        )
        lines.append("")
        lines.append(
            "| 测量项 | 最后有效测量（事件/日期/类型/版本/值） | 结论 | 误差方向 | 实际使用的基线 | 豁免编号 |"
        )
        lines.append("|---|---|---|---|---|---|")
        for row in report.items:
            kind = row.kind.label_cn
            ref = f"，引用 {row.referenced_event}" if row.referenced_event else ""
            measurement = (
                f"{row.last_event_id} / {row.last_date} / {kind}{ref} / "
                f"v{row.version} / {row.value}"
            )
            lines.append(
                "| {item} | {meas} | {verdict} | {direction} | {baseline} | {ex} |".format(
                    item=_md_escape(row.item),
                    meas=_md_escape(measurement),
                    verdict=_md_escape(row.verdict.label_cn),
                    direction=row.direction.label_cn if row.direction else "-",
                    baseline=_md_escape(row.baseline_tag),
                    ex=row.exemption_code or "-",
                )
            )
        lines.append("")

    # 2. 事件级偏差明细
    lines.append("## 2. 事件级偏差明细（引擎核算）")
    lines.append("")
    lines.append(
        "| 事件 | 节点 | 测量项 | 版本 | 日期 | 类型 | 测量值 | 方向 | 实际基线 | 豁免 | 结论 | 原因码 |"
    )
    lines.append("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for a in assessments:
        lines.append(
            "| {eid} | {node} | {item} | v{ver} | {day} | {kind} | {val} | {dirn} | {base} | {ex} | {verdict} | {reasons} |".format(
                eid=a.event_id,
                node=a.node,
                item=_md_escape(a.item),
                ver=a.version,
                day=a.event_date,
                kind=a.reading_kind.label_cn,
                val=a.value if a.value is not None else "-",
                dirn=a.deviation_direction.label_cn if a.deviation_direction else "-",
                base=_md_escape(a.baseline_tag),
                ex=a.exemption_code or "-",
                verdict=_md_escape(a.verdict.label_cn),
                reasons=_md_escape("、".join(r.label_cn for r in a.reasons)),
            )
        )
    lines.append("")
    lines.append("> 判定说明：")
    lines.append(">")
    lines.append(
        ">. 重复读只引用原测量结果，沿用原结论且不重复占用豁免；引用断裂直接判 `REPEAT_LINK_BROKEN`。"
    )
    lines.append(
        ">. “方向错误”（FAIL_DIRECTION）与“过期”（FAIL_EXPIRED 有效期过期 / FAIL_STALE_VERSION 版本过期）分列，不合并。"
    )
    lines.append(
        ">. 基线上下限矛盾时判 FAIL_BASELINE，任何豁免均不成立。"
    )
    lines.append("")

    # 3. 豁免台账
    lines.append("## 3. 豁免台账（使用次数与覆盖版本）")
    lines.append("")
    lines.append(
        "| 豁免编号 | 授权节点 | 授权测量项 | 授权方向 | 有效期 | 次数上限 | 已用 | 已放过的节点/项/版本 | 关联事件 |"
    )
    lines.append("|---|---|---|---|---|---|---|---|---|")
    for ex in ds.exemptions:
        usage = ledger[ex.code]
        covered = "；".join(
            f"{n}/{i}/v{v}" for (n, i, v) in sorted(usage.covered)
        ) or "-"
        lines.append(
            "| {code} | {node} | {item} | {dirn} | {start}~{end} | {mx} | {used} | {covered} | {events} |".format(
                code=ex.code,
                node=ex.node,
                item=_md_escape(ex.item),
                dirn=ex.direction.label_cn,
                start=ex.valid_from,
                end=ex.valid_to,
                mx=ex.max_uses,
                used=usage.used_count,
                covered=_md_escape(covered),
                events=", ".join(usage.used_by_events) or "-",
            )
        )
    lines.append("")

    # 4. 参考值解析依据
    lines.append("## 4. 参考值依据：安全基线与锁定批准期")
    lines.append("")
    lines.append("| 测量项 | 版本 | 生效日 | 下限 | 上限 | 强制修订 | 备注 |")
    lines.append("|---|---|---|---|---|---|---|")
    for b in sorted(ds.baselines, key=lambda x: (x.item, x.effective_from)):
        lines.append(
            f"| {_md_escape(b.item)} | v{b.version} | {b.effective_from} | "
            f"{b.lower_limit if b.lower_limit is not None else '-'} | "
            f"{b.upper_limit if b.upper_limit is not None else '-'} | "
            f"{'是' if b.mandatory else '否'} | {_md_escape(b.note)} |"
        )
    lines.append("")
    lines.append("| 节点 | 测量项 | 钉住版本 | 批准期起 | 批准期止 |")
    lines.append("|---|---|---|---|---|")
    for lock in ds.locks:
        lines.append(
            f"| {lock.node} | {_md_escape(lock.item)} | v{lock.pinned_version} | "
            f"{lock.start} | {lock.end} |"
        )
    lines.append("")

    # 5. 检查器独立核算结果
    lines.append("## 5. 检查器独立核算（方向 / 使用次数 / 版本）")
    lines.append("")
    lines.append("| 事件 | 结论 | 方向 | 基线版本 | 豁免编号 | 原因码 |")
    lines.append("|---|---|---|---|---|---|")
    for c in check_results:
        lines.append(
            "| {eid} | {verdict} | {dirn} | v{base} | {ex} | {reasons} |".format(
                eid=c.event_id,
                verdict=_md_escape(c.verdict.label_cn),
                dirn=c.direction.label_cn if c.direction else "-",
                base=c.baseline_version or "-",
                ex=c.exemption_code or "-",
                reasons=_md_escape("、".join(r.label_cn for r in c.reasons)),
            )
        )
    lines.append("")

    # 6. 对账
    lines.append("## 6. 双路核算对账")
    lines.append("")
    if reconciliation.matched:
        lines.append(
            f"- {reconciliation.event_count} 条事件的结论、方向、基线版本、豁免编号、"
            "原因码，以及全部豁免的使用次数与覆盖版本，引擎与检查器**完全一致**。"
        )
    else:
        lines.append("- 对账发现分歧：")
        for problem in reconciliation.problems:
            lines.append(
                f"  - {problem.event_id or problem.field}：{problem.field} "
                f"引擎={problem.engine_value} / 检查器={problem.checker_value}"
            )
    lines.append("")
    return "\n".join(lines)


# ----------------------------------------------------------------------
def build_json(
    ds: DataSet,
    assessments: list[EventAssessment],
    ledger: dict[str, ExemptionUsage],
    check_results: list[CheckResult],
    reconciliation: Reconciliation,
) -> dict:
    node_reports = aggregate_nodes(ds, assessments)

    def event_payload(a: EventAssessment) -> dict:
        return {
            "event_id": a.event_id,
            "node": a.node,
            "item": a.item,
            "version": a.version,
            "event_date": a.event_date,
            "reading_kind": a.reading_kind.value,
            "value": a.value,
            "verdict": a.verdict.value,
            "verdict_cn": a.verdict.label_cn,
            "reasons": [r.value for r in a.reasons],
            "reasons_cn": [r.label_cn for r in a.reasons],
            "deviation_direction": (
                a.deviation_direction.value if a.deviation_direction else None
            ),
            "used_baseline_version": a.used_baseline_version,
            "baseline_tag": a.baseline_tag,
            "exemption_code": a.exemption_code,
            "referenced_event": a.referenced_event,
            "detail": a.detail,
        }

    return {
        "dataset": ds.name,
        "generated_on": date.today().isoformat(),
        "reconciliation": {
            "matched": reconciliation.matched,
            "event_count": reconciliation.event_count,
            "mismatches": [asdict(m) for m in reconciliation.problems],
        },
        "nodes": [
            {
                "node": r.node,
                "group": r.group,
                "conclusion": r.conclusion,
                "conclusion_cn": r.conclusion_cn,
                "items": [
                    {
                        "item": row.item,
                        "last_event_id": row.last_event_id,
                        "last_date": row.last_date,
                        "reading_kind": row.kind.value,
                        "version": row.version,
                        "value": row.value,
                        "verdict": row.verdict.value,
                        "accepted": row.accepted,
                        "deviation_direction": (
                            row.direction.value if row.direction else None
                        ),
                        "baseline_tag": row.baseline_tag,
                        "exemption_code": row.exemption_code,
                        "referenced_event": row.referenced_event,
                    }
                    for row in r.items
                ],
            }
            for r in node_reports
        ],
        "events": [event_payload(a) for a in assessments],
        "exemption_ledger": [
            {
                "code": ex.code,
                "scope": {"node": ex.node, "item": ex.item},
                "direction": ex.direction.value,
                "valid_from": ex.valid_from.isoformat(),
                "valid_to": ex.valid_to.isoformat(),
                "max_uses": ex.max_uses,
                "used_count": ledger[ex.code].used_count,
                "covered": [
                    {"node": n, "item": i, "version": v}
                    for (n, i, v) in sorted(ledger[ex.code].covered)
                ],
                "used_by_events": ledger[ex.code].used_by_events,
            }
            for ex in ds.exemptions
        ],
        "checker_events": [
            {
                "event_id": c.event_id,
                "verdict": c.verdict.value,
                "reasons": [r.value for r in c.reasons],
                "direction": c.direction.value if c.direction else None,
                "baseline_version": c.baseline_version,
                "exemption_code": c.exemption_code,
                "detail": c.detail,
            }
            for c in check_results
        ],
    }


def render_json(payload: dict) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2)
