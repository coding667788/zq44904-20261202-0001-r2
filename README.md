# 节点测量与偏差豁免的漂移单

对节点测量进行逐事件核算：参考值来自**安全基线**与**节点组**，锁定批准期内
保留被钉住的基线（强制修订除外）；偏差豁免仅在**指定节点 + 指定测量项 +
指定误差方向 + 有效期内 + 次数未用尽**时成立，且**不得借同一豁免放过更新
版本的测量**。引擎与检查器双路独立核算并自动对账。

## 规则与实现映射

| 题目规则 | 实现位置 |
|---|---|
| 参考值来自安全基线和节点组 | `baseline.resolve_baseline`：先按节点所属节点组圈定基线，再按测量项/生效日选版本 |
| 锁定批准期内保留被钉住的基线 | `lock_windows.csv` + `resolve_baseline` 的钉住分支（报告标注“锁定批准期内钉住”） |
| 适用的强制修订仍要执行 | 钉住版本之后生效的 `mandatory=TRUE` 基线覆盖钉住（报告标注“强制修订覆盖钉住”） |
| 豁免仅限指定节点/测量项/方向 | `engine._check_exemption` 五关的前两关 + 方向关 |
| 方向错误与过期区分 | 结论枚举分列：`FAIL_DIRECTION`（方向错误）与 `FAIL_EXPIRED`（有效期过期）、`FAIL_STALE_VERSION`（版本过期） |
| 重复读可引用原结果 | `REPEAT` 事件沿用原事件结论与豁免编号，**不重新核算、不占用次数** |
| 不能借同一豁免放过更新测量 | 豁免台账记录已覆盖的 `(节点, 测量项, 版本)`；`UPDATE` 命中旧版本即 `FAIL_STALE_VERSION` |
| 检查器按事件独立核算方向、次数、版本 | `checker.py` 自带基线解析副本与独立台账，不读取引擎任何中间状态 |
| 附最后有效测量、实际使用基线、豁免编号 | `reports.py` 逐节点表与事件明细表 |

### 豁免五关（顺序即主判优先级，原因码可同时命中多个）

1. **范围关**：节点、测量项必须与豁免授权一致 → 否则 `FAIL_SCOPE`
2. **方向关**：授权方向须等于实际误差方向（LOW/HIGH）→ 否则 `FAIL_DIRECTION`
3. **有效期关**：事件日期须落在 `valid_from ~ valid_to` → 否则 `FAIL_EXPIRED`
4. **版本关**：`UPDATE` 测量若该豁免已放过同节点-测量项的更早版本 → `FAIL_STALE_VERSION`
5. **次数关**：有效使用次数须 `< max_uses` → 否则 `FAIL_EXHAUSTED`

被拒绝的豁免不消耗次数；重复读不消耗次数。基线上下限矛盾
（上限 < 下限）判 `FAIL_BASELINE`，任何豁免都不成立。

## 目录结构

```
drift_sheet/            包：models / datasets / baseline / engine / checker / reconcile / reports
data/sample_full/       完整样表：4 节点、7 测量项、16 事件、6 豁免
data/sample_minimal/    最小对照：2 节点、3 测量项、6 事件、1 豁免
tests/                  25 个单元测试（完整样表 + 最小对照 + 合成边界）
output/                 运行后生成的 Markdown / JSON 报告
run.py                  CLI 启动脚本（兼容 python -I）
run_tests.py            测试启动脚本
```

### 完整样表覆盖的判定

豁免通过（含重复读不计数）、版本过期、方向错误、次数用尽、有效期过期、
跨节点超范围、强制修订覆盖钉住、钉住期结束切换最新基线。

### 最小对照覆盖的三个指定场景

- **上下限矛盾**：M01 使用上限 10 < 下限 12 的缺陷基线 → `FAIL_BASELINE`；M02 修复版生效后合格
- **钉住期结束**：M03 钉住 v1 合格 → M04（04-05，批准期 03-31 结束）改用 v2，29.0 超新上限 28
- **两节点引用同一豁免**：M05（N-A）用 MX-1 通过，M06（N-B）引用同一豁免 → `FAIL_SCOPE`，台账只计 1 次

## 使用方法

```powershell
# 核算并输出报告（隔离模式，UTF-8）
$env:PYTHONIOENCODING='utf-8'
python -I -B run.py --data data/sample_full    --out output
python -I -B run.py --data data/sample_minimal --out output

# 测试
python -I -B run_tests.py
```

每个数据集产出 `<名称>_report.md` 与 `<名称>_report.json`。双路核算出现
任何分歧时 CLI 退出码为 2，并在报告第 6 节与 stderr 列出分歧明细。

## CSV 表说明

- `baselines.csv`：按测量项版本化的安全基线（生效日、上下限、是否强制修订）
- `node_groups.csv`：节点 → 节点组，同组共用基线
- `lock_windows.csv`：节点-测量项的锁定批准期与钉住版本
- `exemptions.csv`：豁免编号、授权节点/测量项/方向、次数上限、有效期
- `events.csv`：测量事件；`reading_kind` 为 INITIAL/UPDATE/REPEAT，
  REPEAT 通过 `referenced_event` 引用原测量
