"""命令行入口：python -m drift_sheet --data <csv目录> --out <输出目录> [...]"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .datasets import load_dataset
from .reconcile import reconcile
from .reports import build_json, render_json, render_markdown


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="节点测量与偏差豁免漂移单：双路核算并输出偏差报告"
    )
    parser.add_argument("--data", required=True, help="CSV 样表目录")
    parser.add_argument("--out", required=True, help="报告输出目录")
    parser.add_argument("--name", default=None, help="数据集名称（默认取目录名）")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    data_dir = Path(args.data)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    ds = load_dataset(data_dir, name=args.name)
    assessments, ledger, check_results, reconciliation = reconcile(ds)

    markdown = render_markdown(
        ds, assessments, ledger, check_results, reconciliation
    )
    payload = build_json(
        ds, assessments, ledger, check_results, reconciliation
    )

    stem = ds.name
    md_path = out_dir / f"{stem}_report.md"
    json_path = out_dir / f"{stem}_report.json"
    md_path.write_text(markdown, encoding="utf-8")
    json_path.write_text(render_json(payload), encoding="utf-8")

    print(f"[漂移单] 数据集 {ds.name}：{len(ds.events)} 条事件核算完成")
    print(f"  Markdown -> {md_path}")
    print(f"  JSON     -> {json_path}")
    if reconciliation.matched:
        print("  双路核算：引擎与检查器完全一致")
        return 0
    print("  双路核算：发现分歧！", file=sys.stderr)
    for problem in reconciliation.problems:
        print(
            f"   - {problem.event_id or problem.field} {problem.field}: "
            f"引擎={problem.engine_value} / 检查器={problem.checker_value}",
            file=sys.stderr,
        )
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
