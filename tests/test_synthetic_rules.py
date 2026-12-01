"""合成数据的边界测试：重复读引用断裂、缺失基线、强制修订 vs 钉住。"""
import unittest
from datetime import date

import _bootstrap  # noqa: F401

from drift_sheet.models import (
    BaselineVersion,
    DataSet,
    Direction,
    Exemption,
    LockWindow,
    MeasurementEvent,
    NodeGroup,
    ReadingKind,
    Reason,
    Verdict,
)
from drift_sheet.engine import run_engine
from drift_sheet.checker import run_checker
from drift_sheet.baseline import resolve_baseline


def _base_dataset() -> DataSet:
    return DataSet(
        name="synthetic",
        baselines=[
            BaselineVersion("I1", "1", date(2026, 1, 1), 0.0, 10.0, False),
            BaselineVersion("I1", "2", date(2026, 3, 10), 2.0, 8.0, True),
        ],
        groups=[NodeGroup("G1", "N1"), NodeGroup("G1", "N2")],
        locks=[LockWindow("N1", "I1", "1", date(2026, 3, 1), date(2026, 3, 31))],
        exemptions=[
            Exemption(
                "EX-H", "N1", "I1", Direction.HIGH, 2,
                date(2026, 3, 1), date(2026, 5, 31),
            )
        ],
        events=[],
    )


class SyntheticRuleTests(unittest.TestCase):
    def test_broken_repeat_link(self):
        ds = _base_dataset()
        ds.events.append(
            MeasurementEvent(
                "S1", "N1", "I1", "1", date(2026, 3, 5),
                ReadingKind.REPEAT, 11.0, "EX-H", referenced_event="GHOST",
            )
        )
        results, ledger = run_engine(ds)
        self.assertIs(results[0].verdict, Verdict.REPEAT_LINK_BROKEN)
        self.assertIn(Reason.REPEAT_LINK_BROKEN, results[0].reasons)
        # 引用断裂不得消耗豁免。
        self.assertEqual(ledger["EX-H"].used_count, 0)
        checks, _ = run_checker(ds)
        self.assertIs(checks[0].verdict, Verdict.REPEAT_LINK_BROKEN)

    def test_missing_baseline(self):
        ds = _base_dataset()
        ds.events.append(
            MeasurementEvent(
                "S2", "N1", "I9", "1", date(2026, 3, 5),
                ReadingKind.INITIAL, 5.0, None,
            )
        )
        results, _ = run_engine(ds)
        self.assertIs(results[0].verdict, Verdict.FAIL_BASELINE)
        self.assertIn(Reason.BASELINE_MISSING, results[0].reasons)

    def test_mandatory_revision_inside_lock(self):
        ds = _base_dataset()
        decision = resolve_baseline(ds, "N1", "I1", date(2026, 3, 20))
        self.assertTrue(decision.locked)
        self.assertTrue(decision.mandatory_override)
        self.assertEqual(decision.version, "2")

    def test_pinned_without_mandatory_change(self):
        ds = _base_dataset()
        decision = resolve_baseline(ds, "N1", "I1", date(2026, 3, 5))
        self.assertTrue(decision.pinned)
        self.assertEqual(decision.version, "1")

    def test_rejected_exemption_never_consumes_quota(self):
        ds = _base_dataset()
        # 方向错误 + 随后合法使用：合法使用必须仍是第 1 次。
        ds.events.append(
            MeasurementEvent(
                "S3", "N1", "I1", "1", date(2026, 3, 6),
                ReadingKind.INITIAL, -1.0, "EX-H",
            )
        )
        ds.events.append(
            MeasurementEvent(
                "S4", "N1", "I1", "1", date(2026, 3, 7),
                ReadingKind.INITIAL, 10.5, "EX-H",
            )
        )
        results, ledger = run_engine(ds)
        self.assertIs(results[0].verdict, Verdict.FAIL_DIRECTION)
        self.assertIs(results[1].verdict, Verdict.EXEMPT)
        self.assertEqual(ledger["EX-H"].used_count, 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
