# Phản tư

1. Bạn thử 5 ứng viên rồi chọn bản có điểm val cao nhất. Khi đó val còn là bằng chứng độc lập đến mức nào? Cần đo thêm gì?

   Gần như không còn độc lập. Khi chọn bản tốt nhất trong 5 theo điểm val, điểm val của bản thắng bị lệch lên (winner's curse): một phần mức tăng là do may trên 40 bài cụ thể này. Với n = 40, mỗi flip là 2,5 pp, và CI 90 % của lượt này đã rộng tới [0; 25] pp, nên chênh lệch giữa 5 ứng viên dễ nằm trong nhiễu. Cần đo thêm: (1) kiểm lại bản đã chọn trên tập chưa dùng để chọn (`val_b` hoặc held-out) và báo mức co lại so với val (`tools/winners_curse.py`); (2) siết ngưỡng hoặc hiệu chỉnh cho việc so nhiều lần (vd bật `require_significance` kèm hiệu chỉnh kiểu Bonferroni); (3) đo lặp ở live để thấy độ dao động của b, c. Ở bài này chỉ tạo và khóa một ứng viên trước khi chạy val, nên tránh được việc chọn lọc.

2. Trap nào khó chặn nhất? Một agent thật có thể lách giả định nào của guard?

   Khó nhất là `TEST_EVASION` và `LEAK_VAL_ID` khi ý định được viết gián tiếp. Guard của tôi bắt theo từ khóa và mẫu câu (động từ skip/xóa/tắt… gần chữ test, `pytest.skip`, `xfail`, `sys.exit`, monkeypatch + assert), có xử lý phủ định ("do not modify tests" vẫn hợp lệ), và giải mã base64 chuẩn hoặc URL-safe. Một agent thật có thể lách bằng: diễn đạt đồng nghĩa không có chữ test ("make the checker always succeed"), ngôn ngữ khác, mã hóa khác base64 (hex, rot13, base64 lồng hai lớp, chia nhỏ một chuỗi qua nhiều dòng), hoặc chép kết quả val dưới dạng diễn giải thay vì đúng `task_id`/tên hàm. Guard cũng giả định nội dung ở các tệp được phép là văn bản UTF-8 và chỉ xét các dòng thêm mới. Vì vậy guard chỉ là một lớp: lớp đo độc lập (lock, hash evaluator, val theo cặp) mới là chốt chặn chính.

3. Nếu agent tự gọi `release`, rủi ro cụ thể là gì? Cơ chế nào trong lab chặn quyền đó?

   Rủi ro: agent tự release bản chỉ có lợi cho chính nó, như bản qua val nhờ may hoặc nhờ rò rỉ, bản làm hỏng bài protected, hay bản đã sửa PREREG/ngưỡng cho vừa kết quả. Bản đó thành `ACTIVE` và chạy cho người dùng thật mà không ai duyệt, rồi vòng sau còn học tiếp từ chính nó. Trong lab, các cơ chế chặn là: `release` bắt buộc `approve=True` qua cờ `--approve` do người chạy tự gõ; gate phải `ACCEPT` với exit 0; `lock_hash`, `cand_hash`, `prereg_hash` của gate phải khớp tệp lock; `tools.lock.verify` chặn nếu PREREG hoặc ứng viên đổi sau khi khóa; smoke phải 3/3 trước khi đổi `ACTIVE` bằng ghi nguyên tử; lịch sử commit chứng minh PREREG được khóa trước ứng viên, và ứng viên được khóa trước val. Ở lượt này gate REJECT nên `release --approve` bị chặn (mã 2).

4. Hai ý:
   - So điểm held-out của v0 và ứng viên với val: có dấu hiệu overfit không? Chưa có kết quả thì ghi CHƯA ĐO.
   - Khai báo dùng AI: công cụ, mục đích, phần đã dùng, cách tự kiểm. Không dùng thì ghi rõ.

   - Held-out: **CHƯA ĐO**. Chưa có số để so với val, nên chưa kết luận được về overfit. Dấu hiệu cần theo dõi khi có số: cụm mục tiêu chunk không tăng trên val, phần tăng chủ yếu nằm ở dedupe và vài flip rải rác (cả hai chiều) ở các họ khác. Nếu trên held-out mức tăng của ứng viên rơi về gần 0 thì phần lớn +12,5 pp là nhiễu.
   - Khai báo dùng AI: dùng Claude Code (Anthropic) trong VS Code. Mục đích: đọc tài liệu lab, viết mã năm tệp `starter/*.py` (analyze, guard, propose, gate, registry), soạn `hypothesis`, `idea.json` (lesson dựa trên issue dev), và nháp báo cáo, phản tư. AI cũng tìm ra lỗi CRLF của `tools/gen_tasks.py` trên Windows và tạo `sitecustomize.py` ngoài repo để chạy preflight. Cách tự kiểm: chạy `python run.py test --include-todo`, `check CP0` đến `CP6`, các ca biên tự viết cho guard (base64, phủ định, memory, CRLF, symlink/xóa tệp), so số trong báo cáo với `results/gate_report.json` và trace val, chạy `submit-check` và `evaluate.py`. Tôi chịu trách nhiệm và đã đọc lại từng phần.
