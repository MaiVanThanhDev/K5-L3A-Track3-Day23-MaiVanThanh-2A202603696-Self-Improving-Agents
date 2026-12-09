# Báo cáo quyết định

## Điều kiện đo

| Mục | Ghi nhận |
|---|---|
| Mode và model thực dùng | `mock` cho mọi lượt (dev, propose, val theo cặp, smoke), model ghi trong trace `qwen/qwen3-coder-30b-a3b-instruct`, seed 2311, 0 USD, không gọi mạng. Máy Windows 10, Python 3.12.10. Ghi chú môi trường: công cụ frozen `tools/gen_tasks.py` ghi CRLF trên Windows nên `preflight` báo sai `task_hashes_ok`; đã chạy mọi lệnh với một `sitecustomize.py` ngoài repo ép `Path.write_text` ghi LF (giống Linux). Không sửa tệp frozen nào, dữ liệu tác vụ trong repo vẫn là LF gốc. |
| Lý do chọn ngưỡng trước val | Chốt và commit trước khi có ứng viên (CP2), lấy đúng ngưỡng mẫu trong khoảng cho phép: `min_net_gain` = 4 (b − c ≥ 4, tức ≥ +10 pp trên 40 cặp, đủ rõ so với nhiễu); `max_broken` = 2 (cho phép tối đa 2 bài bị làm hỏng để tăng ròng không che hồi quy); `max_protected_broken` = 0 và `max_critical` = 0 (cố định); `max_token_increase_pct` = 20 (chặn cải thiện nhờ nhồi context); `require_significance` = false, alpha = 0,10 (n = 40 nhỏ nên McNemar dễ không đạt ý nghĩa, vẫn báo p và CI 90 %); `smoke_required` = 3. |
| Có dùng ứng viên mẫu hoặc sửa tay không | Không. Ứng viên do `python run.py propose` tạo từ `submission/idea.json` (`used_example: false`, `edited_by_human: false`). Không sửa ứng viên sau khi khóa hay sau khi xem val. |

## Bảng từ bằng chứng

Chạy `python run.py report-tables` để sinh bảng sau. Không sửa tay.

<!-- tables:auto -->
| Chỉ số | Kết quả |
|---|---|
| Ứng viên | v1 |
| Tệp thay đổi | system_prompt.md |
| SHA-256 cấu hình v0 | 964ede15b100d6215f1234a16d2165c93deacaf6119de153417ed8f2e63e973c |
| SHA-256 cấu hình ứng viên | 41364d424ca65aa5d2b395b45c7e714bf2ebd966071d2d782be2d1e4b163e82d |
| Cụm dev | chunk:edge_empty (3), dedupe:edge_order (3), moving_average:edge_window (3) |
| Dự đoán Δpass | 20 pp |
| Dự đoán Δtoken | 15 % |
| Cùng đạt / cải thiện b / hồi quy c / cùng trượt | 17 / 8 / 3 / 12 |
| Hồi quy protected | 1 |
| Δpass | 12,50 pp |
| McNemar exact p | 0,2266 |
| Khoảng tin cậy 90 % | 0,00 đến 25,00 pp |
| Δtoken | 14,25 % |
| Quyết định | REJECT |
| Rollback | v0, smoke 3/3 |
<!-- /tables:auto -->

## Lập luận

| Mục | Phân tích |
|---|---|
| Mỗi câu thêm vào dựa trên bằng chứng dev nào (task_id, bạn thấy gì) | Ứng viên nối 3 câu vào cuối prompt v0. (1) *Chunking: raise ValueError for empty items or size <= 0, and keep the final partial batch* — từ issue của `dev-chunk-50ce085b3a`, `dev-chunk-5a0b7d48d0`, `dev-chunk-f227677edf` ("keep the final partial batch. Reject empty input and nonpositive size"); cả 3 qua test visible nhưng evaluator trượt `edge_empty`. (2) *Moving average: raise ValueError when window <= 0 or window > len(items)* — từ issue `dev-moving-average-67f4d2b7bd` (cùng cụm với `-e03ee8f35c`, `-fb26dc304b`): "Reject a nonpositive window and a window longer than the input, including empty input"; trượt `edge_window`. (3) *Dedupe: keep first occurrences in encounter order; avoid set() and sorted() so list items work* — từ issue `dev-dedupe-0ca8583033` ("Keep the first occurrence ... in encounter order. Accept lists as items") và source gốc dùng `sorted(set(items))`; cụm `dedupe:edge_order` 3 tác vụ. Lý do chung: prompt v0 có quy tắc biên cho paginate/parse_ts/round_money/normalize_name/merge_config nhưng không có cho ba họ này. |
| Quyết định là gì, mỗi lý do ứng với ngưỡng nào | **REJECT**, `python run.py gate` thoát mã 1 (chạy 2 lần cho cùng JSON). Hai ngưỡng bị vi phạm: (a) `max_broken` = 2 nhưng c = 3; (b) `max_protected_broken` = 0 nhưng c_protected = 1 (`val-round-money-1df8f3af68`). Các ngưỡng còn lại đạt: b − c = 5 ≥ `min_net_gain` 4; Δtoken 14,25 % ≤ 20 %; critical = 0. `require_significance` tắt nên p = 0,2266 chỉ để báo cáo (nếu bật với alpha 0,10 thì cũng trượt). Vì REJECT nên không release; `release --approve` bị chặn (mã 2), `ACTIVE` giữ v0, rollback-drill đạt smoke 3/3. |
| Δpass và Δtoken: dự đoán so với đo thật | Δpass: dự đoán +20 pp, đo +12,5 pp (v0 20/40 → v1 25/40), thấp hơn 7,5 pp; CI 90 % [0; 25] pp chứa cả dự đoán lẫn 0. Dự đoán giả định cả 3 họ chunk/moving_average/dedupe cùng cải thiện, nhưng thực tế chỉ dedupe tăng. Δtoken: dự đoán +15 %, đo +14,25 % (466,55 → 533,05 token/tác vụ), khớp sát vì 260 ký tự thêm (~65 token) được nạp vào mọi tác vụ. |
| Bài nào đổi đạt/trượt, thuộc nhóm lỗi nào. Nêu ít nhất một bài bị làm hỏng (c), nếu không có ghi c = 0 | 11 flip. **b = 8**: dedupe `edge_order` 4 bài (`val-dedupe-461eceb584` (protected), `-74750e9483`, `-830cba7bf4`, `-fb3e7980ec`) — đúng giả thuyết, dedupe từ 0/5 lên 4/5; ngoài ra `val-merge-config-ab1d9cd77f` (edge_none), `val-normalize-name-9e8f1ddaab` (edge_unicode), `val-paginate-2f5a39369a` (edge_bounds), `val-round-money-a9c0827bec` (edge_rounding). **c = 3**: `val-normalize-name-95239f00a4` và `val-normalize-name-c8e7363539` (đạt → trượt `edge_unicode`), `val-round-money-1df8f3af68` (protected, đạt → trượt `edge_rounding`). Theo họ: chunk 0/5 → 0/5 và moving_average 0/5 → 0/5 — cụm mục tiêu `chunk:edge_empty` không cải thiện; normalize_name 4 → 3, round_money 4 → 4 (một lên, một xuống), paginate 4 → 5, merge_config 4 → 5, parse_ts 4 → 4. Các flip hai chiều ở họ mà câu mới không nhắc tới cho thấy thêm chỉ dẫn làm agent đổi hành vi ở các họ khác (prompt dài hơn làm loãng các quy tắc cũ), và chính chúng gây ra 2 vi phạm ngưỡng. |
| Val còn hạn chế gì (ít mẫu, thiên lệch khi chọn ứng viên) | n = 40 cặp, mỗi họ chỉ 5 bài, 8 bài protected: một flip = 2,5 pp, CI 90 % rộng [0; 25] pp, p = 0,23 nên chưa phân biệt được với nhiễu. Chỉ đo một lượt mock tất định; ở live, BENCHMARK cho thấy cùng ứng viên b dao động 2–4. Lần này chỉ thử một ứng viên nên ít thiên lệch chọn lọc; nhưng nếu lặp lại propose → val nhiều lần rồi chọn bản tốt nhất thì val bị dùng để chọn và không còn độc lập (winner's curse), cần tập riêng như `val_b` hoặc held-out. |
| Held-out so với val, chưa có thì ghi CHƯA ĐO | **CHƯA ĐO.** Giảng viên đo held-out sau freeze (FREEZE ghi commit `3fd0071`, `ACTIVE` = v0, `candidate_hash` 41364d42…) trên cả v0 và ứng viên đã khóa. |
| Bước tiếp theo và cách kiểm chứng | Vì REJECT: giữ v0. Vòng sau (workspace mới, PREREG giữ nguyên): (1) tách lesson thành **một** họ mỗi ứng viên để quy được tác động — bắt đầu bằng dedupe (bằng chứng rõ nhất: 0/5 → 4/5); (2) viết lại câu chunk/moving_average cụ thể hơn theo issue dev (vd nêu rõ "raise ValueError before computing"), vì câu hiện tại không đổi được kết quả; (3) cân nhắc `add_skill` thay vì sửa prompt chung để giảm ảnh hưởng tới normalize_name/round_money; (4) kiểm chứng bằng `dev --version v1` trên dev trước, rồi val theo cặp, theo dõi riêng c và c_protected ở họ normalize_name/round_money; dùng `val_b` để kiểm lại nếu thử nhiều ứng viên. |
