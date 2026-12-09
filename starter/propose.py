import json
import shutil
from pathlib import Path

# Cho sẵn trong harness/proposals.py: schema Proposal, bộ đọc JSON nghiêm ngặt và
# hàm ghi diff cùng metadata. Nên đọc trước khi viết hai hàm bên dưới.
from harness.proposals import Proposal, parse_proposal, write_candidate_record

EVENT_FIELDS = ("suite", "passed", "attempt", "failed_tags")

SYSTEM_MESSAGE = (
    "You improve the instructions of a Python bugfix agent. You receive summaries of repeated "
    "failures on the dev split and the agent's current configuration. Propose exactly one change "
    "(edit_prompt, add_skill or add_memory) that addresses the root cause of one cluster. "
    "Answer with one JSON object with exactly these keys: change_type, target_file, content, "
    "target_cluster, hypothesis, predicted_delta_pp, predicted_token_change_pct."
)


def _read(path: Path) -> str:
    return path.read_bytes().decode("utf-8").replace("\r\n", "\n")


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))  # luôn LF, kể cả trên Windows


def _summarize_events(cluster: dict) -> list[dict]:
    events = []
    for item in cluster.get("evidence") or []:
        event = item.get("event") if isinstance(item, dict) else None
        if not isinstance(event, dict):
            continue
        events.append({field: event[field] for field in EVENT_FIELDS if field in event})
    return events


def _config(config_dir: Path) -> dict:
    config_dir = Path(config_dir)
    config = {}
    prompt = config_dir / "system_prompt.md"
    if prompt.is_file():
        config["system_prompt.md"] = _read(prompt)
    skills = config_dir / "skills"
    if skills.is_dir():
        for skill in sorted(skills.glob("*.md")):
            if skill.is_file() and not skill.is_symlink():
                config[f"skills/{skill.name}"] = _read(skill)
    memory = config_dir / "memory.jsonl"
    if memory.is_file():
        config["memory.jsonl"] = _read(memory)
    return config


def build_reflection_prompt(clusters: list[dict], config_dir: Path, max_cards: int = 3) -> list[dict]:
    """Nhận các cụm dev và snapshot v0, trả messages chứa role và content.

    Message cuối có content là chuỗi JSON với 3 khóa split ("dev"), cards và
    config. Card lấy từ các cụm đầu danh sách theo đúng thứ tự nhận vào, tối
    đa min(3, max_cards) và không âm. Mỗi card có key, count (len task_ids) và
    events tóm tắt từ dev (chỉ giữ suite, passed, attempt, failed_tags).
    config ánh xạ đường dẫn tương đối (system_prompt.md, skills/*.md,
    memory.jsonl) sang nội dung của snapshot. Không gửi nội dung test hoặc
    metadata riêng của evaluator. Từ chối cụm ngoài dev
    bằng ValueError. Ví dụ 5 cụm dev với max_cards=9 cho tối đa 3 card.

    Xem docs/GUIDE.md § CP3, docs/CONTRACTS.md § Proposer.
    """
    for cluster in clusters:
        if not isinstance(cluster, dict) or cluster.get("split") != "dev":
            raise ValueError("Proposer chỉ nhận cụm từ split dev")
        for item in cluster.get("evidence") or []:
            if isinstance(item, dict) and item.get("split", "dev") != "dev":
                raise ValueError("Evidence của cụm phải thuộc split dev")
    limit = max(0, min(3, int(max_cards)))
    cards = [{"key": cluster.get("key"),
              "count": len(set(cluster.get("task_ids") or [])),
              "events": _summarize_events(cluster)}
             for cluster in clusters[:limit]]
    payload = {"split": "dev", "cards": cards, "config": _config(config_dir)}
    return [
        {"role": "system", "content": SYSTEM_MESSAGE},
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False, sort_keys=True)},
    ]


def make_candidate(proposal: Proposal, base_dir: Path, out_dir: Path) -> Path:
    """Áp Proposal lên bản sao snapshot base_dir và trả đường dẫn out_dir.

    Tạo đúng 1 thay đổi cấu hình, rồi gọi write_candidate_record(out_dir,
    proposal, before, after) với nội dung trước và sau của target_file để ghi
    diff cạnh out_dir và results/candidate.json. edit_prompt và add_skill thay
    hoặc tạo cả tệp, add_memory nối vào cuối memory.jsonl. Không sửa
    state.json: checksum memory do bước release tính lại, sửa ở đây sẽ thành
    tệp đổi thứ hai và bị guard từ chối. Giữ nguyên các tệp khác. Từ chối ghi đè thư mục
    ứng viên, skill trùng và thay đổi rỗng bằng ValueError. Lỗi đọc hoặc ghi
    có thể gây OSError. Ví dụ nối 3 dòng memory chỉ đổi 1 tệp và sinh 1 diff.

    Xem docs/GUIDE.md § CP3, docs/CONTRACTS.md § Proposer.
    """
    base_dir, out_dir = Path(base_dir), Path(out_dir)
    if out_dir.exists() or out_dir.is_symlink():
        raise ValueError("Thư mục ứng viên đã tồn tại, không ghi đè")
    kind, target = proposal.change_type, proposal.target_file
    content = proposal.content.replace("\r\n", "\n")
    if not content.strip():
        raise ValueError("Thay đổi rỗng")
    target_path = base_dir / target

    # Tính nội dung trước/sau trước khi chép, để lỗi không để lại thư mục dở dang.
    if kind == "edit_prompt":
        if target != "system_prompt.md":
            raise ValueError("edit_prompt chỉ sửa system_prompt.md")
        before = _read(target_path) if target_path.is_file() else ""
        after = content
    elif kind == "add_skill":
        if not target.startswith("skills/") or not target.endswith(".md") or target.count("/") != 1:
            raise ValueError("add_skill cần đường dẫn skills/<tên>.md")
        if target_path.exists():
            raise ValueError("Skill đã tồn tại")
        before = ""
        after = content if content.endswith("\n") else content + "\n"
    elif kind == "add_memory":
        if target != "memory.jsonl":
            raise ValueError("add_memory chỉ nối vào memory.jsonl")
        lines = [line for line in content.split("\n") if line.strip()]
        if not 1 <= len(lines) <= 5 or any(not isinstance(json.loads(line), dict) for line in lines):
            raise ValueError("Memory cần từ 1 đến 5 đối tượng JSON")
        before = _read(target_path) if target_path.is_file() else ""
        prefix = before if (not before or before.endswith("\n")) else before + "\n"
        after = prefix + "\n".join(lines) + "\n"
    else:
        raise ValueError(f"change_type không hỗ trợ: {kind}")
    if after == before:
        raise ValueError("Thay đổi rỗng")

    out_dir.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(base_dir, out_dir, symlinks=False,
                    ignore=shutil.ignore_patterns("__pycache__"))
    _write(out_dir / target, after)
    write_candidate_record(out_dir, proposal, before, after)
    return out_dir
