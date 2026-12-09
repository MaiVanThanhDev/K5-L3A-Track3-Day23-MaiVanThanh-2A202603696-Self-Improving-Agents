import json
from dataclasses import dataclass
from pathlib import Path


class SplitError(ValueError):
    pass


@dataclass
class Cluster:
    key: str
    task_ids: list[str]
    evidence: list[dict]
    hypothesis: str = ""
    split: str = "dev"


def _require_dev(row, where: str) -> None:
    if not isinstance(row, dict):
        raise ValueError(f"{where}: dòng trace phải là object JSON")
    if row.get("split") != "dev":
        raise SplitError(f"{where}: split phải là dev, nhận {row.get('split')!r}")


def load_dev_trace(path: str) -> list[dict]:
    """Đọc tệp UTF-8 JSONL tại path, trả danh sách object theo thứ tự tệp.

    Bỏ dòng trắng, tệp rỗng cho danh sách rỗng. Một dòng thiếu split hoặc
    có split khác dev làm hỏng cả lượt đọc và gây SplitError. Tệp thiếu gây
    OSError, JSON lỗi gây ValueError. Ví dụ 2 dòng dev và 1 dòng trắng cho 2 row.

    Xem docs/GUIDE.md § CP1, docs/CONTRACTS.md § Tác vụ và trace.
    """
    text = Path(path).read_text(encoding="utf-8")
    rows = []
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        row = json.loads(line)  # json.JSONDecodeError là ValueError
        _require_dev(row, f"dòng {number}")
        rows.append(row)
    return rows


def _failure_tag(row: dict) -> str | None:
    """Tag lỗi đầu tiên của row: ưu tiên failed_tags của row, rồi tới event."""
    tags = row.get("failed_tags") or []
    if tags:
        return str(tags[0])
    for event in row.get("events") or []:
        if isinstance(event, dict) and event.get("type") == "test_result" and event.get("failed_tags"):
            return str(event["failed_tags"][0])
    return None


def _failing_events(row: dict) -> list[dict]:
    """Event test_result thật (lấy nguyên từ trace) mà bị trượt."""
    return [event for event in row.get("events") or []
            if isinstance(event, dict) and event.get("type") == "test_result" and event.get("passed") is False]


def cluster_failures(rows: list[dict], min_size: int = 3) -> list[Cluster]:
    """Nhận trace dev và kích thước cụm tối thiểu, trả các Cluster tất định.

    Cụm dùng khóa family:tag đầu tiên, chỉ gồm tác vụ trượt, tính task_id
    duy nhất. Evidence lưu tối thiểu 2 event test_result thật dưới dạng
    {task_id, split, event}. hypothesis ban đầu rỗng. Loại cụm nhỏ hoặc
    thiếu evidence. Từ chối split khác dev bằng SplitError và min_size < 1
    bằng ValueError. Ví dụ 3 tác vụ cùng họ và tag đủ evidence tạo 1 cụm
    với min_size=3, còn 2 tác vụ tạo 0 cụm.

    Xem docs/GUIDE.md § CP1, docs/CONTRACTS.md § Hàm học viên.
    """
    if isinstance(min_size, bool) or not isinstance(min_size, int) or min_size < 1:
        raise ValueError("min_size phải là số nguyên >= 1")
    for index, row in enumerate(rows):
        _require_dev(row, f"row {index}")

    groups: dict[str, dict] = {}
    for row in rows:
        if row.get("passed") is not False:
            continue
        tag = _failure_tag(row)
        if tag is None:
            continue
        key = f"{row.get('family')}:{tag}"
        group = groups.setdefault(key, {"task_ids": [], "evidence": [], "seen_events": set()})
        task_id = row.get("task_id")
        if task_id not in group["task_ids"]:
            group["task_ids"].append(task_id)
        for event in _failing_events(row):
            marker = (task_id, json.dumps(event, sort_keys=True))
            if marker in group["seen_events"]:
                continue
            group["seen_events"].add(marker)
            group["evidence"].append({"task_id": task_id, "split": "dev", "event": event})

    clusters = [
        Cluster(key=key, task_ids=sorted(group["task_ids"]),
                evidence=sorted(group["evidence"], key=lambda item: (item["task_id"],
                                                                     json.dumps(item["event"], sort_keys=True))))
        for key, group in groups.items()
        if len(group["task_ids"]) >= min_size and len(group["evidence"]) >= 2
    ]
    # Cụm lớn trước, cùng cỡ thì theo khóa: thứ tự tất định, cụm quan trọng lên đầu.
    clusters.sort(key=lambda item: (-len(item.task_ids), item.key))
    return clusters
