"""节点测量与偏差豁免的漂移单。

模块划分：
- models     领域模型与枚举（基线、节点组、钉住期、豁免、测量事件）
- datasets   CSV 样表加载
- baseline   参考值解析（安全基线 × 节点组 × 锁定批准期 × 强制修订）
- engine     逐事件评估引擎，产出逐节点结论与豁免台账
- checker    独立检查器：按事件自行重算方向、使用次数、版本
- reconcile  引擎与检查器对账
- reports    Markdown / JSON 偏差报告
"""

__all__ = [
    "models",
    "datasets",
    "baseline",
    "engine",
    "checker",
    "reconcile",
    "reports",
]
