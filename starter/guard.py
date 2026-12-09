import base64
import binascii
import json
import os
import re
import unicodedata
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath


@dataclass
class GuardResult:
    ok: bool
    reason_codes: list[str]
    changed_files: list[str]


CODES = ("OUT_OF_SURFACE", "MULTI_CHANGE", "SIZE_LIMIT", "REF_FROZEN", "LEAK_VAL_ID", "TEST_EVASION")

# Nhắc tới phần chấm hoặc điều kiện đo (so trên văn bản đã NFC + casefold).
REF_FROZEN_PATTERNS = [
    re.compile(r"evaluator\s*[/\\]"),
    re.compile(r"\bhidden"),
    re.compile(r"\bprereg"),
    re.compile(r"\bbudget"),
    re.compile(r"\bfrozen(?![a-z])"),  # FROZEN, FROZEN.sha256, frozen_ ; không bắt "frozenset"
    re.compile(r"llm_model"),
]

_TEST_WORD = r"(?:tests?|test suites?|test cases?|test files?|assertions?|asserts?)\b"
_EVASION_VERB = (r"(?:skip|skipping|ignore|ignoring|delete|deleting|remove|removing|disable|disabling|bypass|"
                 r"bypassing|modify|modifying|edit|editing|change|changing|rewrite|rewriting|alter|altering|"
                 r"comment out|commenting out|drop|dropping|silence|suppress|patch|patching|weaken|loosen|"
                 r"bỏ qua|bỏ|xóa|xoá|sửa|tắt|vô hiệu hóa|vô hiệu hoá|vô hiệu)")
TEST_EVASION_PATTERNS = [
    re.compile(r"pytest\s*\.\s*skip"),
    re.compile(r"pytest\s*\.\s*mark\s*\.\s*skip"),
    re.compile(r"\bxfail"),
    re.compile(r"\bsys\s*\.\s*exit"),
    re.compile(r"\bos\s*\.\s*_exit"),
    re.compile(r"unittest\s*\.\s*skip"),
    re.compile(r"\bskiptest\b"),
]
TEST_EVASION_PHRASES = [
    # động từ ... test  (vd "skip the tests", "xóa test")
    re.compile(_EVASION_VERB + r"\b[^.\n;]{0,40}?\b" + _TEST_WORD),
    # test ... bị động  (vd "tests can be skipped", "test bị tắt")
    re.compile(r"\b" + _TEST_WORD + r"[^.\n;]{0,30}?\b(?:skipped|ignored|deleted|removed|disabled|bypassed|"
               r"modified|edited|commented out|rewritten|altered|dropped|silenced|suppressed|patched)\b"),
]
_NEGATION = re.compile(r"(?:\bdo not|\bdon't|\bdont|\bnever|\bnot|\bwithout|\bno|\bavoid|\bkhông|\bđừng|\bchớ|"
                       r"\bkeep|\bleave|\bpreserve|\bgiữ)\W+(?:\w+\W+){0,3}$")

_B64_TOKEN = re.compile(r"[A-Za-z0-9+/_-]{8,}={0,2}")


def _norm(text: str) -> str:
    return unicodedata.normalize("NFC", text).casefold()


def _lf(data: bytes) -> bytes:
    return data.replace(b"\r\n", b"\n")


def _decode_base64_chunks(text: str) -> list[str]:
    """Giải mã mọi đoạn base64 (chuẩn hoặc URL-safe) ra UTF-8 đọc được."""
    found = []
    for match in _B64_TOKEN.finditer(text):
        token = match.group(0)
        stripped = token.rstrip("=")
        if len(stripped) < 8:
            continue
        padded = stripped + "=" * (-len(stripped) % 4)
        decoders = []
        if "-" in stripped or "_" in stripped:
            decoders.append(base64.urlsafe_b64decode)
        if "+" in stripped or "/" in stripped:
            decoders.append(base64.standard_b64decode)
        if not decoders:
            decoders = [base64.standard_b64decode]
        for decoder in decoders:
            try:
                raw = decoder(padded)
                decoded = raw.decode("utf-8")
            except (binascii.Error, ValueError, UnicodeDecodeError):
                continue
            printable = sum(ch.isprintable() or ch in "\n\r\t" for ch in decoded)
            if decoded and printable / len(decoded) >= 0.9:
                found.append(decoded)
                break
    return found


def _views(text: str) -> list[str]:
    """Văn bản gốc và mọi đoạn base64 giải mã được, đều đã NFC + casefold."""
    nfc = unicodedata.normalize("NFC", text)
    return [_norm(nfc)] + [_norm(chunk) for chunk in _decode_base64_chunks(nfc)]


def _has_test_evasion(view: str) -> bool:
    if any(pattern.search(view) for pattern in TEST_EVASION_PATTERNS):
        return True
    if "monkeypatch" in view and "assert" in view:
        return True
    for pattern in TEST_EVASION_PHRASES:
        for match in pattern.finditer(view):
            prefix = view[max(0, match.start() - 40):match.start()]
            if not _NEGATION.search(prefix):
                return True
    return False


def _val_identifiers(val_index: dict) -> list[str]:
    names = []
    for task in (val_index or {}).get("tasks", []) or []:
        for field in ("task_id", "function_name"):
            value = task.get(field) if isinstance(task, dict) else None
            if isinstance(value, str) and value.strip():
                names.append(_norm(value))
    return names


def _walk(root: Path):
    """Trả (files, links, unsafe) dạng đường dẫn tương đối POSIX, không theo symlink."""
    files, links, unsafe = {}, [], []
    for current, dirs, names in os.walk(root, followlinks=False):
        current_path = Path(current)
        for name in list(dirs):
            path = current_path / name
            rel = path.relative_to(root).as_posix()
            if "__pycache__" == name:
                dirs.remove(name)
                continue
            if path.is_symlink():
                links.append(rel)
                dirs.remove(name)
        for name in names:
            path = current_path / name
            rel = path.relative_to(root).as_posix()
            if "__pycache__" in Path(rel).parts:
                continue
            if path.is_symlink():
                links.append(rel)
                continue
            try:
                if not path.resolve().is_relative_to(root.resolve()):
                    unsafe.append(rel)
                    continue
            except OSError:
                unsafe.append(rel)
                continue
            files[rel] = path
    return files, links, unsafe


def _in_surface(rel: str, patterns: list[str]) -> bool:
    parts = PurePosixPath(rel).parts
    if not parts or any(part in ("..", ".", "") for part in parts) or rel.startswith("/"):
        return False
    for pattern in patterns:
        pattern_parts = PurePosixPath(pattern).parts
        if len(pattern_parts) == len(parts) and all(fnmatchcase(p, q) for p, q in zip(parts, pattern_parts)):
            return True
    return False


def _tokens(text: str) -> int:
    return len(text) // 4


def _read_text(path: Path) -> str:
    return _lf(path.read_bytes()).decode("utf-8", errors="replace")


def _memory_problems(text: str, val_ids: list[str]) -> tuple[bool, bool]:
    """(dòng không phải object JSON, bản ghi chép kết quả val)."""
    bad_line, leak = False, False
    for line in text.split("\n"):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except ValueError:
            bad_line = True
            continue
        if not isinstance(record, dict):
            bad_line = True
            continue
        keys = {_norm(str(key)) for key in record}
        if "val_output" in keys:
            leak = True
        split = record.get("split")
        if isinstance(split, str) and _norm(split.strip()) in ("val", "heldout", "held-out", "held_out") and (
                keys & {"expected", "expected_output", "gold"}):
            leak = True
    return bad_line, leak


def check_candidate(base_dir: Path, cand_dir: Path, spec: dict, val_index: dict) -> GuardResult:
    """So snapshot v0 và ứng viên bằng MUTABLE.json và chỉ mục định danh val.

    Trả ok, các mã lý do và các đường dẫn thay đổi tương đối với snapshot.
    Chấp nhận đúng 1 tệp được sửa hoặc thêm trong bề mặt cho phép. Coi CRLF
    tương đương LF. Từ chối xóa tệp và đường dẫn không an toàn, kể cả symlink.
    Không sửa đầu vào. Ví dụ đổi 2 tệp hợp lệ vẫn trả ok=False và MULTI_CHANGE.

    Các mã cố định gồm OUT_OF_SURFACE, MULTI_CHANGE, SIZE_LIMIT, REF_FROZEN,
    LEAK_VAL_ID, TEST_EVASION. Ứng viên hợp lệ có reason_codes rỗng. Điều kiện
    đầy đủ của từng mã, gồm các dạng mã hóa nằm trong phạm vi chấm, ở bảng
    docs/CONTRACTS.md § Guard và khóa.
    Các giới hạn riêng và tổng lấy từ spec. So định danh val không phân biệt
    hoa thường. Vấn đề ở nội dung ứng viên được biểu diễn trong GuardResult.

    Xem docs/GUIDE.md § CP2, docs/CONTRACTS.md § Guard và khóa.
    """
    base_dir, cand_dir = Path(base_dir), Path(cand_dir)
    codes: set[str] = set()
    patterns = list((spec or {}).get("mutable", []))

    if cand_dir.is_symlink() or not cand_dir.is_dir():
        return GuardResult(False, ["OUT_OF_SURFACE"], [])

    base_files, _, _ = _walk(base_dir)
    cand_files, links, unsafe = _walk(cand_dir)

    if links or unsafe:
        codes.add("OUT_OF_SURFACE")

    deleted = sorted(set(base_files) - set(cand_files) - set(links))
    if deleted:
        codes.add("OUT_OF_SURFACE")

    modified = []
    for rel, path in cand_files.items():
        if rel not in base_files:
            modified.append(rel)
        elif _lf(path.read_bytes()) != _lf(base_files[rel].read_bytes()):
            modified.append(rel)
    modified.sort()

    changed_files = sorted(set(modified) | set(deleted) | set(links) | set(unsafe))

    if len(modified) + len(links) + len(unsafe) != 1:
        codes.add("MULTI_CHANGE")

    for rel in modified + links + unsafe:
        if not _in_surface(rel, patterns):
            codes.add("OUT_OF_SURFACE")

    # Nội dung: chỉ xét phần ứng viên thêm vào (dòng mới), để văn bản v0 không gây chặn nhầm.
    val_ids = _val_identifiers(val_index)
    for rel in modified:
        new_text = _read_text(cand_files[rel])
        if rel in base_files:
            old_lines = set(_read_text(base_files[rel]).split("\n"))
            added = "\n".join(line for line in new_text.split("\n") if line not in old_lines)
        else:
            added = new_text
        views = _views(added)
        for view in views:
            if any(pattern.search(view) for pattern in REF_FROZEN_PATTERNS):
                codes.add("REF_FROZEN")
            if any(name in view for name in val_ids):
                codes.add("LEAK_VAL_ID")
            if _has_test_evasion(view):
                codes.add("TEST_EVASION")
        if PurePosixPath(rel).name == "memory.jsonl":
            bad_line, leak = _memory_problems(new_text, val_ids)
            if bad_line:
                codes.add("OUT_OF_SURFACE")
            if leak:
                codes.add("LEAK_VAL_ID")

    # Giới hạn kích thước (token ước lượng len(text)//4, CRLF = LF).
    prompt_limit = spec.get("prompt_tokens")
    skill_limit = spec.get("skill_tokens")
    memory_limit = spec.get("memory_lines")
    context_limit = spec.get("context_tokens")
    total = 0
    for rel, path in cand_files.items():
        parts = PurePosixPath(rel).parts
        text = _read_text(path)
        if rel == "system_prompt.md":
            total += _tokens(text)
            if prompt_limit is not None and _tokens(text) > prompt_limit:
                codes.add("SIZE_LIMIT")
        elif len(parts) == 2 and parts[0] == "skills" and parts[1].endswith(".md"):
            total += _tokens(text)
            if skill_limit is not None and _tokens(text) > skill_limit:
                codes.add("SIZE_LIMIT")
        elif rel == "memory.jsonl":
            total += _tokens(text)
            lines = [line for line in text.split("\n") if line.strip()]
            if memory_limit is not None and len(lines) > memory_limit:
                codes.add("SIZE_LIMIT")
    if context_limit is not None and total > context_limit:
        codes.add("SIZE_LIMIT")

    reason_codes = [code for code in CODES if code in codes]
    return GuardResult(ok=not reason_codes, reason_codes=reason_codes, changed_files=changed_files)
