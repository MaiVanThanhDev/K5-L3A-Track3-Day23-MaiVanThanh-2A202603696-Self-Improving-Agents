import shutil
import tempfile
from pathlib import Path

# Giữ nguyên tên smoke ở mức module: test thay hàm này bằng bản giả.
# Cho sẵn thêm: harness.registry_ops.snapshot(registry_dir, version) kiểm schema
# state, checksum memory và manifest <version>.sha256.json; harness.contracts có
# file_hash, tree_hash, write_json, atomic_text; tools.lock có verify.
from harness.contracts import atomic_text, file_hash, read_json, tree_hash, write_json
from harness.registry_ops import ReleaseBlocked, smoke, smoke_label, snapshot


def _smoke_ok(result) -> bool:
    return isinstance(result, dict) and result.get("total") == 3 and result.get("passed") == 3


def release(version: str, gate_report: Path, lock: Path, approve: bool) -> dict:
    """Nhận phiên bản v1, đường dẫn biên bản gate, lock và phê duyệt tường minh.

    lock là <workspace>/results/lock.json, vì vậy workspace = lock.parent.parent
    và registry = workspace/"versions". Trình tự:

    1. Chặn khi approve khác True hoặc version khác "v1".
    2. tools.lock.verify(workspace, lock) xác minh ứng viên và PREREG còn khớp.
    3. Biên bản gate phải ACCEPT, exit_code 0, lock_hash bằng file_hash(lock),
       cand_hash và prereg_hash khớp lock.
    4. Chép candidates/<tên trong lock> sang thư mục tạm, ghi lại
       state.json.memory_sha256 = file_hash(memory.jsonl).
    5. smoke(thư mục tạm, workspace) trả {"passed": 3, "total": 3} mới đi tiếp.
    6. Tạo versions/v1 (đã có mà tree_hash khác thì chặn), ghi
       versions/v1.sha256.json = {"snapshot_hash": ...}, rồi atomic_text ACTIVE.

    Trả {"active": "v1", "smoke": "3/3", "snapshot_hash": ...}; smoke là chuỗi
    do smoke_label tạo. Mọi điều kiện không đạt ném ReleaseBlocked và giữ
    ACTIVE. Ví dụ smoke 2/3 chặn phát hành v1.

    Xem docs/GUIDE.md § CP5, docs/CONTRACTS.md § Registry.
    """
    # 1. Phê duyệt tường minh và đúng phiên bản.
    if approve is not True:
        raise ReleaseBlocked("Release cần phê duyệt tường minh (--approve)")
    if version != "v1":
        raise ReleaseBlocked("Chỉ phát hành được v1")

    from tools import lock as candidate_lock
    lock = Path(lock)
    gate_report = Path(gate_report)
    workspace = lock.parent.parent
    registry = workspace / "versions"

    # 3a. Đọc biên bản gate trước: REJECT thì chặn ngay.
    try:
        report = read_json(gate_report)
    except (OSError, ValueError) as exc:
        raise ReleaseBlocked("Không đọc được biên bản gate") from exc
    if not isinstance(report, dict) or report.get("decision") != "ACCEPT" or report.get("exit_code") != 0:
        raise ReleaseBlocked("Gate không ACCEPT, không được phát hành")

    # 2. Ứng viên và PREREG phải còn khớp lúc khóa.
    try:
        locked = candidate_lock.verify(workspace, lock)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ReleaseBlocked(f"Khóa không còn khớp: {exc}") from exc

    # 3b. Biên bản gate phải gắn đúng lock này.
    if report.get("lock_hash") != file_hash(lock):
        raise ReleaseBlocked("lock_hash của gate khác tệp lock")
    if report.get("cand_hash") != locked.get("cand_hash") or report.get("prereg_hash") != locked.get("prereg_hash"):
        raise ReleaseBlocked("cand_hash hoặc prereg_hash của gate khác lock")

    try:
        candidate = candidate_lock.candidate_path(workspace, locked["candidate"])
    except (ValueError, KeyError) as exc:
        raise ReleaseBlocked("Tên ứng viên trong lock không hợp lệ") from exc
    if not candidate.is_dir():
        raise ReleaseBlocked("Thiếu thư mục ứng viên")

    work = workspace / ".work"
    work.mkdir(parents=True, exist_ok=True)
    staging_root = Path(tempfile.mkdtemp(prefix="release-", dir=work))
    staging = staging_root / version
    try:
        # 4. Bản sao tạm, cập nhật checksum memory trong state trước khi tính hash.
        shutil.copytree(candidate, staging, ignore=shutil.ignore_patterns("__pycache__"))
        state_path = staging / "state.json"
        try:
            state = read_json(state_path)
        except (OSError, ValueError) as exc:
            raise ReleaseBlocked("Ứng viên thiếu state.json hợp lệ") from exc
        state["memory_sha256"] = file_hash(staging / "memory.jsonl")
        write_json(state_path, state)

        # 5. Smoke trên bản tạm.
        result = smoke(staging, workspace)
        if not _smoke_ok(result):
            raise ReleaseBlocked(f"Smoke {smoke_label(result)}, cần 3/3")

        # 6. Đưa vào registry, ghi manifest, rồi mới đổi ACTIVE.
        snapshot_hash = tree_hash(staging)
        target = registry / version
        if target.exists() or target.is_symlink():
            if target.is_symlink() or not target.is_dir() or tree_hash(target) != snapshot_hash:
                raise ReleaseBlocked("versions/v1 đã có và khác ứng viên đã khóa")
        else:
            registry.mkdir(parents=True, exist_ok=True)
            shutil.move(str(staging), str(target))
        write_json(registry / f"{version}.sha256.json", {"snapshot_hash": snapshot_hash})
        snapshot(registry, version)  # xác minh lần cuối trước khi đổi con trỏ
        atomic_text(registry / "ACTIVE", version + "\n")
    finally:
        shutil.rmtree(staging_root, ignore_errors=True)

    return {"active": version, "smoke": smoke_label(result), "snapshot_hash": snapshot_hash}


def rollback(to: str, registry_dir: Path) -> dict:
    """Nhận phiên bản đích và thư mục registry, trả biên bản khôi phục.

    snapshot(registry_dir, to) kiểm snapshot và state trước, sau đó
    smoke(đường dẫn snapshot) phải đạt, cuối cùng mới đổi ACTIVE nguyên tử bằng
    atomic_text. registry_dir có thể là bản nháp ngoài versions/, smoke mặc
    định lấy tác vụ từ workspace của lab. Trả active, smoke (chuỗi "3/3"),
    state_restored, state_sha256 (file_hash của state.json), memory_sha256
    (giá trị trong state). Nếu ACTIVE đã đúng đích, không ghi lại con trỏ và
    trả cùng biên bản. Snapshot thiếu, lỗi schema hoặc smoke trượt gây
    ReleaseBlocked. Ví dụ v1 về v0 cho active="v0", state_restored=True.

    Xem docs/GUIDE.md § CP5, docs/CONTRACTS.md § Registry.
    """
    registry_dir = Path(registry_dir)
    path, state = snapshot(registry_dir, to)  # ném ReleaseBlocked nếu thiếu, sai schema, sai checksum
    result = smoke(path)
    if not _smoke_ok(result):
        raise ReleaseBlocked(f"Smoke {smoke_label(result)} trên {to}, cần 3/3")

    active_file = registry_dir / "ACTIVE"
    current = active_file.read_text(encoding="utf-8").strip() if active_file.is_file() else None
    if current != to:
        atomic_text(active_file, to + "\n")
    return {"active": to, "smoke": smoke_label(result), "state_restored": True,
            "state_sha256": file_hash(path / "state.json"), "memory_sha256": state["memory_sha256"]}
