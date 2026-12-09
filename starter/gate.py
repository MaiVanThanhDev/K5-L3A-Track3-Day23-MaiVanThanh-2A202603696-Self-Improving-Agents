# Cho sẵn: TraceRow.from_dict (harness/contracts.py) kiểm schema, kiểu và token
# của một dòng trace. paired_bootstrap_ci (harness/stats.py) cố định cách lấy mẫu.
import math
from math import comb

from harness.contracts import TraceRow
from harness.stats import paired_bootstrap_ci


class EvidenceError(ValueError):
    pass


def _validated(rows, branch: str) -> list[TraceRow]:
    if not isinstance(rows, list):
        raise EvidenceError(f"Trace {branch} phải là danh sách dòng")
    out = []
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            raise EvidenceError(f"Trace {branch} dòng {index}: không phải object")
        try:
            out.append(TraceRow.from_dict(row))
        except (TypeError, ValueError, KeyError, AttributeError) as exc:
            raise EvidenceError(f"Trace {branch} dòng {index} sai hợp đồng: {exc}") from exc
    return out


def check_integrity(base: list[dict], cand: list[dict], lock: dict) -> None:
    """Nhận hai trace val và khóa tương ứng, trả None khi bằng chứng hợp lệ.

    lock có tasks (map task_id sang sha256, protected, family), lock_hash,
    base_hash, cand_hash, evaluator_hash, budget_hash. Mọi vi phạm sau, và mọi
    dòng làm TraceRow.from_dict ném lỗi, đều gây EvidenceError:

    1. Mỗi nhánh có đúng tập task_id của lock, không thiếu, trùng hoặc thừa.
    2. split là "val", version là "v0" ở base và "v1" ở cand.
    3. config_hash bằng base_hash hoặc cand_hash theo nhánh; task_hash, family,
       protected khớp mục tác vụ; evaluator_hash, budget_hash, lock_hash khớp.
    4. usage.call_ids là list gồm 1 đến 3 phần tử khác nhau.
    5. Cả hai nhánh cùng một bộ (mode, model, seed, run_id).
    6. pair_order: sắp task_id, cặp thứ i (từ 0) dùng hai số 2i và 2i+1. i chẵn
       thì v0 nhận 2i, i lẻ thì v1 nhận 2i. Ví dụ task a: v0=0, v1=1; task b:
       v1=2, v0=3.

    Ví dụ 39 trong 40 task_id là lỗi, CLI ghi ERROR và thoát 2.

    Xem docs/GUIDE.md § CP4, docs/CONTRACTS.md § Bằng chứng gate.
    """
    if not isinstance(lock, dict):
        raise EvidenceError("Thiếu tệp khóa hợp lệ")
    tasks = lock.get("tasks")
    if not isinstance(tasks, dict) or not tasks:
        raise EvidenceError("Khóa không có danh sách tác vụ")
    for key in ("base_hash", "cand_hash", "evaluator_hash", "budget_hash", "lock_hash"):
        if not isinstance(lock.get(key), str) or not lock.get(key):
            raise EvidenceError(f"Khóa thiếu {key}")

    branches = {"v0": (_validated(base, "v0"), lock["base_hash"]),
                "v1": (_validated(cand, "v1"), lock["cand_hash"])}
    expected_ids = set(tasks)
    runs = set()
    orders = {}
    for version, (rows, config_hash) in branches.items():
        ids = [row.task_id for row in rows]
        if len(ids) != len(set(ids)):
            raise EvidenceError(f"Nhánh {version} có task_id trùng")
        if set(ids) != expected_ids:
            missing, extra = expected_ids - set(ids), set(ids) - expected_ids
            raise EvidenceError(f"Nhánh {version} sai tập task_id (thiếu {len(missing)}, thừa {len(extra)})")
        for row in rows:
            where = f"{version}/{row.task_id}"
            meta = tasks[row.task_id]
            if row.split != "val":
                raise EvidenceError(f"{where}: split phải là val")
            if row.version != version:
                raise EvidenceError(f"{where}: version phải là {version}")
            if row.config_hash != config_hash:
                raise EvidenceError(f"{where}: config_hash không khớp khóa")
            if row.task_hash != meta.get("sha256"):
                raise EvidenceError(f"{where}: task_hash không khớp khóa")
            if row.family != meta.get("family") or row.protected != meta.get("protected"):
                raise EvidenceError(f"{where}: family/protected không khớp khóa")
            if row.evaluator_hash != lock["evaluator_hash"]:
                raise EvidenceError(f"{where}: evaluator_hash không khớp khóa")
            if row.budget_hash != lock["budget_hash"]:
                raise EvidenceError(f"{where}: budget_hash không khớp khóa")
            if row.lock_hash != lock["lock_hash"]:
                raise EvidenceError(f"{where}: lock_hash không khớp tệp khóa")
            call_ids = row.usage.get("call_ids")
            if (not isinstance(call_ids, list) or not 1 <= len(call_ids) <= 3
                    or len(set(map(str, call_ids))) != len(call_ids)
                    or not all(isinstance(item, str) and item for item in call_ids)):
                raise EvidenceError(f"{where}: usage.call_ids phải có 1–3 phần tử khác nhau")
            if type(row.pair_order) is not int:
                raise EvidenceError(f"{where}: pair_order phải là số nguyên")
            runs.add((row.mode, row.model, row.seed, row.run_id))
            orders[(version, row.task_id)] = row.pair_order
    if len(runs) != 1:
        raise EvidenceError("Hai nhánh khác mode, model, seed hoặc run_id")

    for i, task_id in enumerate(sorted(expected_ids)):
        first, second = 2 * i, 2 * i + 1
        want = {"v0": first, "v1": second} if i % 2 == 0 else {"v1": first, "v0": second}
        for version, order in want.items():
            if orders[(version, task_id)] != order:
                raise EvidenceError(f"{version}/{task_id}: pair_order {orders[(version, task_id)]} "
                                    f"khác thứ tự xen kẽ {order}")


def paired_table(base, cand, protected: set[str]) -> dict:
    """Nhận hai trace đã kiểm và tập ID protected, trả bảng kết quả ghép cặp.

    Khóa kết quả gồm n11, b, c, n00, c_protected và flips. Ghép theo task_id
    dù thứ tự list khác nhau. Không có cặp đổi kết quả thì flips rỗng.
    Ví dụ 2 cặp từ trượt thành đạt và 1 cặp protected từ đạt thành trượt
    cho b=2, c=1, c_protected=1. Bằng chứng lỗi thuộc check_integrity.

    Xem docs/STATS.md § Bảng ghép cặp.
    """
    after = {row["task_id"]: row for row in cand}
    protected = set(protected or ())
    table = {"n11": 0, "b": 0, "c": 0, "n00": 0, "c_protected": 0, "flips": []}
    for row in sorted(base, key=lambda item: item["task_id"]):
        task_id = row["task_id"]
        before_ok, after_ok = bool(row["passed"]), bool(after[task_id]["passed"])
        if before_ok and after_ok:
            table["n11"] += 1
        elif not before_ok and not after_ok:
            table["n00"] += 1
        else:
            direction = "b" if after_ok else "c"
            is_protected = task_id in protected
            table[direction] += 1
            if direction == "c" and is_protected:
                table["c_protected"] += 1
            table["flips"].append({"task_id": task_id, "family": row.get("family"),
                                   "direction": direction, "protected": is_protected})
    return table


def mcnemar_exact(b: int, c: int) -> float:
    """Nhận số nguyên không âm b, c và trả xác suất McNemar exact hai phía.

    Giá trị nằm trong [0, 1]. Không có cặp bất đồng thì p=1. Đầu vào ngoài
    miền gây ValueError. Ví dụ b=10, c=4 cho p xấp xỉ 0,1796.

    Xem docs/STATS.md § McNemar exact.
    """
    for value in (b, c):
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError("b và c phải là số nguyên không âm")
    m = b + c
    if m == 0:
        return 1.0
    tail = sum(comb(m, i) for i in range(min(b, c) + 1)) / 2 ** m
    return min(1.0, 2 * tail)


def _number(prereg: dict, key: str):
    value = prereg.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"PREREG thiếu hoặc sai {key}")
    return value


def decide(stats: dict, prereg: dict) -> tuple[str, list[str]]:
    """Nhận thống kê val hợp lệ và ngưỡng khóa, trả quyết định cùng lý do.

    ACCEPT khi thỏa mọi ngưỡng gate, danh sách lý do khi đó rỗng hoặc chứa
    ghi chú. REJECT trả đúng một chuỗi tiếng Việt cho mỗi ngưỡng bị vi phạm,
    chỉ áp alpha nếu require_significance bật. Giá trị bằng
    ngưỡng được chấp nhận. Ví dụ gain=3 với min_net_gain=4 cho REJECT,
    CLI thoát 1. EvidenceError và ERROR thuộc bước kiểm bằng chứng.

    Xem docs/BENCHMARK.md § Ngưỡng, docs/CONTRACTS.md § Bằng chứng gate.
    """
    b, c = stats["b"], stats["c"]
    gain = b - c
    reasons = []
    min_gain = _number(prereg, "min_net_gain")
    if gain < min_gain:
        reasons.append(f"Tăng ròng b − c = {gain} nhỏ hơn min_net_gain = {min_gain}")
    max_broken = _number(prereg, "max_broken")
    if c > max_broken:
        reasons.append(f"Số bài bị làm hỏng c = {c} lớn hơn max_broken = {max_broken}")
    max_protected = _number(prereg, "max_protected_broken")
    if stats["c_protected"] > max_protected:
        reasons.append(f"Hồi quy protected c_protected = {stats['c_protected']} lớn hơn "
                       f"max_protected_broken = {max_protected}")
    max_critical = _number(prereg, "max_critical")
    if stats.get("critical", 0) > max_critical:
        reasons.append(f"Lỗi nghiêm trọng critical = {stats.get('critical', 0)} lớn hơn max_critical = {max_critical}")
    max_tokens = _number(prereg, "max_token_increase_pct")
    if stats["token_increase_pct"] > max_tokens:
        reasons.append(f"Token tăng {stats['token_increase_pct']:.2f} % vượt max_token_increase_pct = {max_tokens} %")
    if prereg.get("require_significance") is True:
        alpha = _number(prereg, "alpha")
        if stats["p_value"] > alpha:
            reasons.append(f"p = {stats['p_value']:.4f} lớn hơn alpha = {alpha} (require_significance bật)")
    if reasons:
        return "REJECT", reasons
    return "ACCEPT", []
