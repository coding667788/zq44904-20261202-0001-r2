"""从 CSV 目录加载样表。

目录内需包含：
baselines.csv / node_groups.csv / lock_windows.csv /
exemptions.csv / events.csv
"""
from __future__ import annotations

import csv
from datetime import date, datetime
from pathlib import Path
from typing import Optional

from .models import (
    BaselineVersion,
    DataSet,
    Direction,
    Exemption,
    LockWindow,
    MeasurementEvent,
    NodeGroup,
    ReadingKind,
)

BASELINES = "baselines.csv"
GROUPS = "node_groups.csv"
LOCKS = "lock_windows.csv"
EXEMPTIONS = "exemptions.csv"
EVENTS = "events.csv"


def _parse_date(text: str) -> date:
    text = text.strip()
    return datetime.strptime(text, "%Y-%m-%d").date()


def _parse_float(text: str) -> Optional[float]:
    text = text.strip()
    if text == "":
        return None
    return float(text)


def _parse_str(text: str) -> Optional[str]:
    text = text.strip()
    return text or None


def _rows(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def load_dataset(directory: str | Path, name: Optional[str] = None) -> DataSet:
    root = Path(directory)
    ds = DataSet(name=name or root.name)

    for row in _rows(root / BASELINES):
        ds.baselines.append(
            BaselineVersion(
                item=row["item"].strip(),
                version=row["version"].strip(),
                effective_from=_parse_date(row["effective_from"]),
                lower_limit=_parse_float(row["lower_limit"]),
                upper_limit=_parse_float(row["upper_limit"]),
                mandatory=row["mandatory"].strip().upper() in {"1", "TRUE", "Y", "YES"},
                note=row.get("note", "").strip(),
            )
        )

    for row in _rows(root / GROUPS):
        ds.groups.append(
            NodeGroup(group=row["group"].strip(), node=row["node"].strip())
        )

    for row in _rows(root / LOCKS):
        ds.locks.append(
            LockWindow(
                node=row["node"].strip(),
                item=row["item"].strip(),
                pinned_version=row["pinned_version"].strip(),
                start=_parse_date(row["start"]),
                end=_parse_date(row["end"]),
            )
        )

    for row in _rows(root / EXEMPTIONS):
        ds.exemptions.append(
            Exemption(
                code=row["code"].strip(),
                node=row["node"].strip(),
                item=row["item"].strip(),
                direction=Direction(row["direction"].strip()),
                max_uses=int(row["max_uses"]),
                valid_from=_parse_date(row["valid_from"]),
                valid_to=_parse_date(row["valid_to"]),
                note=row.get("note", "").strip(),
            )
        )

    for row in _rows(root / EVENTS):
        ds.events.append(
            MeasurementEvent(
                event_id=row["event_id"].strip(),
                node=row["node"].strip(),
                item=row["item"].strip(),
                version=row["version"].strip(),
                event_date=_parse_date(row["event_date"]),
                reading_kind=ReadingKind(row["reading_kind"].strip()),
                value=_parse_float(row["value"]),
                exemption_code=_parse_str(row.get("exemption_code", "")),
                referenced_event=_parse_str(row.get("referenced_event", "")),
                note=row.get("note", "").strip(),
            )
        )

    ds.events.sort(key=lambda e: (e.event_date, e.event_id))
    return ds
