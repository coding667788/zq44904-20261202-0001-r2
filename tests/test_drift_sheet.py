import unittest

import _bootstrap  # noqa: F401

from drift_sheet.datasets import load_dataset
from drift_sheet.engine import run_engine
from drift_sheet.checker import run_checker
from drift_sheet.reconcile import reconcile
from drift_sheet.models import Verdict, Reason
from drift_sheet.baseline import resolve_baseline
from datetime import date

DATA_FULL = _bootstrap.os.path.join(
    _bootstrap.ROOT, "data", "sample_full"
)
DATA_MINI = _bootstrap.os.path.join(
    _bootstrap.ROOT, "data", "sample_minimal"
)


class FullSampleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ds = load_dataset(DATA_FULL, name="sample_full")
        cls.results, cls.ledger = run_engine(cls.ds)
        cls.by_id = {a.event_id: a for a in cls.results}
        cls.checks, cls.check_ledger = run_checker(cls.ds)

    def test_dataset_scale_within_limits(self):
        """4 节点 / 7 测量项 / 16 事件 / 6 豁免。"""
        self.assertEqual(len({g.node for g in self.ds.groups}), 4)
        self.assertEqual(len({b.item for b in self.ds.baselines}), 7)
        self.assertEqual(len(self.ds.events), 16)
        self.assertLessEqual(len(self.ds.exemptions), 6)

    # --- 豁免五关 ----------------------------------------------------
    def test_exemption_happy_path_and_repeat(self):
        e01 = self.by_id["E01"]
        self.assertIs(e01.verdict, Verdict.EXEMPT)
        self.assertEqual(e01.exemption_code, "EX-01")
        e02 = self.by_id["E02"]
        self.assertIs(e02.verdict, Verdict.EXEMPT)
        self.assertIn(Reason.REPEAT_REFERENCED, e02.reasons)
        # 重复读不增加使用次数：E01 后 EX-01 仅计 1 次。
        self.assertEqual(self.ledger["EX-01"].used_count, 2)  # E01 + E06

    def test_repeat_does_not_consume_quota(self):
        # 若 E02 错误计数，E06 将成为第 3 次而失败。
        self.assertIs(self.by_id["E06"].verdict, Verdict.EXEMPT)
        self.assertEqual(self.ledger["EX-01"].used_by_events, ["E01", "E06"])

    def test_stale_update_version_rejected(self):
        e03 = self.by_id["E03"]
        self.assertIs(e03.verdict, Verdict.FAIL_STALE_VERSION)
        self.assertIn(Reason.EXEMPTION_VERSION_STALE, e03.reasons)
        # 拒绝不计数。
        self.assertNotIn("E03", self.ledger["EX-01"].used_by_events)

    def test_direction_mismatch_is_distinct_from_stale(self):
        e04 = self.by_id["E04"]
        self.assertIs(e04.verdict, Verdict.FAIL_DIRECTION)
        self.assertIn(Reason.EXEMPTION_DIRECTION_MISMATCH, e04.reasons)
        self.assertNotIn(Reason.EXEMPTION_VERSION_STALE, e04.reasons)
        self.assertNotIn(Reason.EXEMPTION_EXPIRED, e04.reasons)

    def test_correct_low_direction_exempt(self):
        self.assertIs(self.by_id["E05"].verdict, Verdict.EXEMPT)
        self.assertEqual(self.ledger["EX-02"].used_count, 1)

    def test_exhaustion(self):
        self.assertIs(self.by_id["E07"].verdict, Verdict.FAIL_EXHAUSTED)
        self.assertIn(Reason.EXEMPTION_EXHAUSTED, self.by_id["E07"].reasons)

    def test_expired_validity_window(self):
        e11 = self.by_id["E11"]
        self.assertIs(e11.verdict, Verdict.FAIL_EXPIRED)
        self.assertIn(Reason.EXEMPTION_EXPIRED, e11.reasons)
        self.assertEqual(self.ledger["EX-03"].used_count, 1)  # 仅 E10 计数

    def test_scope_rejection_cross_node(self):
        e15 = self.by_id["E15"]
        self.assertIs(e15.verdict, Verdict.FAIL_SCOPE)
        self.assertIn(Reason.EXEMPTION_NODE_MISMATCH, e15.reasons)
        self.assertEqual(self.ledger["EX-06"].used_count, 0)

    def test_update_stale_on_ex04(self):
        self.assertIs(self.by_id["E14"].verdict, Verdict.FAIL_STALE_VERSION)
        self.assertEqual(self.ledger["EX-04"].used_by_events, ["E08", "E12"])

    # --- 基线规则 ----------------------------------------------------
    def test_mandatory_revision_overrides_pinned_baseline(self):
        # E08 在钉住期内，但强制修订 v2 必须执行。
        e08 = self.by_id["E08"]
        self.assertEqual(e08.used_baseline_version, "2")
        self.assertIn("强制修订", e08.baseline_tag)
        self.assertIs(e08.verdict, Verdict.EXEMPT)

    def test_pinned_baseline_retained_during_lock(self):
        decision = resolve_baseline(self.ds, "N-01", "压力P1", date(2026, 3, 10))
        self.assertTrue(decision.pinned)
        self.assertEqual(decision.version, "1")

    def test_latest_baseline_after_lock_ends(self):
        # N-04 振动 V4：钉住期结束（03-31）后取 v2。
        e09 = self.by_id["E09"]
        self.assertEqual(e09.used_baseline_version, "2")
        self.assertIs(e09.verdict, Verdict.PASS)

    # --- 双路核算 ----------------------------------------------------
    def test_checker_matches_engine(self):
        _, _, _, reconciliation = reconcile(self.ds)
        self.assertTrue(
            reconciliation.matched,
            msg=[str(m) for m in reconciliation.problems],
        )

    def test_checker_independent_ledger_counts(self):
        self.assertEqual(self.check_ledger["EX-01"].used, 2)
        self.assertEqual(self.check_ledger["EX-04"].used, 2)
        self.assertEqual(self.check_ledger["EX-05"].used, 1)
        self.assertEqual(self.check_ledger["EX-06"].used, 0)


class MinimalControlTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ds = load_dataset(DATA_MINI, name="sample_minimal")
        cls.results, cls.ledger = run_engine(cls.ds)
        cls.by_id = {a.event_id: a for a in cls.results}

    def test_scale(self):
        self.assertEqual(len({g.node for g in self.ds.groups}), 2)
        self.assertEqual(len({b.item for b in self.ds.baselines}), 3)
        self.assertEqual(len(self.ds.events), 6)

    def test_upper_lower_conflict_baseline_failure(self):
        m01 = self.by_id["M01"]
        self.assertIs(m01.verdict, Verdict.FAIL_BASELINE)
        self.assertIn(Reason.BASELINE_LIMIT_CONFLICT, m01.reasons)
        # 修复版本后恢复正常。
        self.assertIs(self.by_id["M02"].verdict, Verdict.PASS)

    def test_lock_window_end_switches_baseline(self):
        m03 = self.by_id["M03"]
        self.assertEqual(m03.used_baseline_version, "1")
        self.assertIn("钉住", m03.baseline_tag)
        m04 = self.by_id["M04"]
        self.assertEqual(m04.used_baseline_version, "2")
        self.assertIs(m04.verdict, Verdict.FAIL_NO_EXEMPTION)

    def test_two_nodes_quote_same_exemption(self):
        m05 = self.by_id["M05"]
        m06 = self.by_id["M06"]
        self.assertIs(m05.verdict, Verdict.EXEMPT)
        self.assertIs(m06.verdict, Verdict.FAIL_SCOPE)
        self.assertIn(Reason.EXEMPTION_NODE_MISMATCH, m06.reasons)
        self.assertEqual(self.ledger["MX-1"].used_count, 1)

    def test_node_conclusions_and_reconciliation(self):
        from drift_sheet.reports import aggregate_nodes

        _, _, _, reconciliation = reconcile(self.ds)
        self.assertTrue(reconciliation.matched)
        node_reports = {r.node: r for r in aggregate_nodes(self.ds, self.results)}
        self.assertEqual(node_reports["N-A"].conclusion, "FAIL")  # M04 超限
        self.assertEqual(node_reports["N-B"].conclusion, "FAIL")  # M06 超范围


if __name__ == "__main__":
    unittest.main(verbosity=2)
