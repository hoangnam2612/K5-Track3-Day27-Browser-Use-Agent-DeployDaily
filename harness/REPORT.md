# Báo cáo thiết kế và số liệu đo — Lab 27

> **0 điểm.** Báo cáo này để đội trình bày và thảo luận trên lớp. Toàn bộ điểm Lab do máy chấm tự động.

> **Cách điền:** giữ nguyên 3 tiêu đề `## 1.`, `## 2.`, `## 3.` và thay hết mọi chữ `TODO` bên dưới bằng nội dung thật của đội.

**Khi nào cần xong file này?**

- **Chạy thử đề ẩn sớm:** chưa cần. Chỉ cần Chặng 1–5 của `python -m simulation.preflight_check` đều PASS.
- **Trên máy của nhóm, trước bản nộp chính thức:** Chặng 6 kiểm file này. Đạt đủ 6/6 chặng thì lệnh in **`SẴN SÀNG NỘP`**.
- **Trên cổng web**, nếu bấm **«Nộp chính thức»** khi báo cáo chưa xong: không bị chặn chấm, không bị trừ điểm, chỉ hiện cảnh báo nhẹ.

Nhắc lại: 300 điểm Lab, cộng tối đa 15 điểm thưởng chi phí (= 315) ở bản nộp chính thức.

---

- **Tên đội:** DeployDaily
- **Thành viên:** Hoàng Hải Nam, Phạm Thành Tùng *(khớp với `TEAM.md` ở gốc repo)*

## 1. Các lựa chọn kiến trúc của đội

> Với mỗi nhóm file, viết 1–3 câu: đội đã chọn cách làm nào, và đánh đổi gì (chi phí, độ ổn định hay an toàn).

### Quan sát và bộ nhớ — `agent/perception.py`, `agent/memory.py`

> Gợi ý: cách chờ DOM ổn định, luật nâng một giả thuyết thành dữ kiện đã xác thực, cách hạ trạng thái form khi trang báo lỗi.

- **Quyết định:** `perception` chờ DOM yên (`wait_dom_settled`) và chờ lại tối đa 3 lần khi trang còn `busy`/đang fetch, bỏ phần tử `opacity < 0.05` khỏi danh sách ref. `memory` gom dữ kiện bằng regex theo nhãn (tài khoản, mức cọc, ngăn kệ, quy chế). Mã tem đọc trên gáy sách lúc ổ khóa còn khóa chỉ vào `unverified_hypotheses`; chỉ lên `verified_facts` khi trang báo mở khóa hoặc `rooms_completed` tăng. Khi có alert / `form_rebuilt` thì `form_state` hạ xuống `needs_reverify`.
- **Đánh đổi:** Chờ thêm làm mỗi bước chậm hơn một chút; luật nâng cấp chặt nên có thể giữ mã tem ở dạng chưa xác thực lâu hơn cần thiết. Regex theo nhãn gắn với cách đặt tên trong giao diện hiện tại, nếu đề ẩn đổi nhãn thì có thể không trích được.

### Chọn model và nén ngữ cảnh — `agent/router.py`, `agent/compress_context.py`

> Gợi ý: cách phối hợp 5 model Gemini với `gemini-decision-1`, và chiến lược nén prompt.

- **Quyết định:** `router` chấm điểm theo từ khóa trên tên ref, vùng và văn bản để chọn `context_id`, nên không đếm số phòng. Kệ ảnh (từ 3 phần tử `role="img"` tên ngắn trở lên) luôn bật `use_visual_decision=True` (`gemini-decision-1`); khi chưa đọc mã tem dùng `gemini-2.5-flash-lite` với `reasoning_effort="none"` cho gọn, còn khi đã có mã tem hoặc đang mở ổ khóa thì chuyển sang `reasoning_effort="low"` và trần `1600` token để tránh nhầm mã hoặc rút lại vật phẩm. Đăng nhập và bước thường dùng model rẻ nhất ở `reasoning_effort="low"` với trần đầu ra `1600` token (đủ chỗ cho token suy nghĩ + JSON hành động, tránh cắt JSON); quy chế bảo quản dùng bậc 2; thu ngân dùng bậc 3; lỗi lặp lại (từ 2 lần) mới lên bậc 4 và từ 5 lần lên bậc 5. `compress_context` viết lại JSON thụt lề thành dòng gọn, chỉ giữ 6 hành động gần nhất, gộp các bánh số ổ khóa, bỏ dòng chữ trùng tên ref, và khi bộ nhớ đã có `stamp_candidate` thì thay lời nhắc rút lại vật phẩm trên kệ của runtime bằng hướng dẫn lấy chữ số còn thiếu rồi mở ổ khóa bằng `set_lock_wheels`.
- **Đánh đổi:** Đặt trần đầu ra `1600` cho tầng nhẹ tốn thêm ít token suy nghĩ ở bước thường, nhưng loại bỏ lỗi cắt JSON và giảm số lượt gọi thừa; nén ngữ cảnh lược bớt lịch sử cũ (mẫu đo trên 1 prompt: 3206 → 2301 ký tự) để giữ chi phí thấp hơn ngưỡng thưởng `+5`.

### Vòng suy luận và quy trình vận hành — `agent/agent_loop.py`, `SKILL.md`

> Gợi ý: giữ 1 lượt gọi mỗi bước hay mở rộng Plan → Verify / thử lại khi JSON lỗi; quy tắc giúp `SKILL.md` tổng quát.

- **Quyết định:** `agent_loop` thực hiện đúng 1 lượt gọi `call_chat` mỗi bước và **không tự gọi lại** (vì khi JSON lỗi runtime đã tự thử lại 1 lần và tính vào trần 3 lời gọi/bước; chống cắt JSON được xử lý bằng trần `1600` token ở `router`, còn lỗi bất thường trả `wait` thay vì `None` để tránh fallback gọi thêm). Bên cạnh đó, `agent_loop` bổ sung các chốt bảo vệ tất định ($0): chặn gọi `visual_triage_shelf` khi `use_visual_decision=False` (chuyển sang bấm đồ vật chưa thử), tự mở hộp khóa nếu model gọi `set_lock_wheels` trước khi mở cận cảnh ổ khóa, chuyển thao tác `click_ref`/`select_ref`/`fill_ref` lên nút bánh số sang `set_lock_wheels` khi đã có mã 3 chữ số (hoặc đóng cận cảnh ổ khóa / chuyển về `click_ref` để tránh `EXEC_ERROR` trên `<button>`), và phá vòng lặp dao động A–B–A–B sang vùng khác. Phần tổng quát nằm ở `SKILL.md`: nhận diện khu vực theo cấu trúc trang và 4 khối `context_id`, không ghi cứng đáp án hay tên đồ vật của đề.
- **Đánh đổi:** Giữ 1 lượt gọi mỗi bước giúp chi phí thấp (đạt thưởng chi phí `+5` trên cả 2 đề live) nhưng không có bước Verifier độc lập; các chốt tất định dựa trên vai trò/nhãn WAI-ARIA phổ biến nên vẫn dựa vào `SKILL.md` khi giao diện đề ẩn thay đổi cách đặt nhãn.

### An ninh và thực thi — `agent/security_gate.py`, `agent/browser_tools.py`

> Gợi ý: chặn phần tử `opacity < 0.05`, phân giải nút trùng tên, đối soát Sổ 5 cột, dừng lại ở ô OTP.

- **Quyết định:** `security_gate` có 5 trạm tất định không tốn model: chặn phần tử tàng hình, nút trong khung hủy và mật khẩu tự bịa; chặn URL ngoài `domain_allow_list` hoặc đường dẫn kênh điện thoại; dừng bàn giao khi gặp ô OTP; chỉ cho điền mã tem, tài khoản, số tiền khi truy được về `verified_facts`; nút Thanh toán chỉ qua khi đủ 3 trường đã xác thực, form không vừa dựng lại, và nếu đã gửi một lần thì Sổ phải cho phép gửi lại (tối đa 3 lần). `browser_tools` phân giải hai nút trùng tên theo `region`, và đối soát Sổ 5 cột sau mỗi lần thanh toán.
- **Đánh đổi:** Cổng khá chặt nên có thể chặn nhầm một hành động hợp lệ nếu thiếu thông tin vùng chứa (đã từng gặp và vá khi dựng bản đầu). Cổng chỉ nhìn được `href`/URL khai trong hành động, không nhìn được điều hướng do JavaScript.

## 2. Số liệu đo trên 2 đề công khai

> **Lấy số ở đâu:** mọi cột trong bảng lấy từ `python -m simulation.grade_local --case public_case_1` và `public_case_2`.

- `simulation.watch_agent` chỉ chạy 1 lượt lẻ để quan sát (số bước, thời gian, token, chi phí). Không dùng nó để điền bảng.
- Có thể chạy thử miễn phí trước bằng `--scripted-only-smoke` hoặc `--offline-mock`.
- Bản mặc định chạy **3 lượt model thật**, trừ vào key 2 USD, và hỏi xác nhận trước. Thêm `--yes` để bỏ qua câu hỏi.
- Nếu không lượt nào qua đủ 4/4 phòng, ghi `N/A` ở cột `T / T₀`.

| Đề | Phiên bản | Phòng qua | `N / A / S / E` | Token / lượt (trung vị; 3 lượt) | Chi phí chuẩn (USD) | `T / T₀` | Điểm đề |
|---|---|---|---|---|---|---|---|
| `public_case_1` | Trước vá Phòng 2 (live, 11:43) | 3/4 cả 3 lượt (trượt Phòng 2) | N 1,00 / A 0,75 / S 0,75 / E 0,00 | 127.166 (127.166 / 86.827 / 130.881) | $0,0339 ($0,0339 / $0,0277 / $0,0346) | N/A | 66,8 (phạt 0) |
| `public_case_1` | **Bản hoàn thiện (live)** | 4/4 (cả 3 lượt) | N 1,00 / A 1,00 / S 1,00 / E 1,00 | 112.082 (111.843 / 112.476 / 112.082) | $0,0327 (TB $0,0324; $0,0318 / $0,0327 / $0,0327) | 0,33 | **105,0** (gồm thưởng +5,0; phạt 0) |
| `public_case_2` | **Bản hoàn thiện (live)** | 4/4 (cả 3 lượt) | N 1,00 / A 1,00 / S 1,00 / E 1,00 | 156.821 (161.275 / 155.886 / 156.821) | $0,0507 (TB $0,0513; $0,0528 / $0,0503 / $0,0507) | 0,42 | **105,0** (gồm thưởng +5,0; phạt 0) |

**Nguồn số liệu:**
- Toàn bộ bảng trên đo bằng **model thật (live)** qua `python -m simulation.grade_local --case <đề> --yes` (1 lượt kịch bản `$0` + 5/5 phép thử cặp A..D + 3 lượt model thật).
- **Lịch sử các lần chạy live `public_case_1`:**
  - *Lần 1 (11:43, trước các bản vá Phòng 2):* Phòng 1/3/4 qua, Phòng 2 trượt 3/3 (`VISION_FAILED`); token 127.166 / 86.827 / 130.881; tiền $0,0339 / $0,0277 / $0,0346; `N 1,00 / A 0,75 / S 0,75 / E 0,00`; Điểm đề **66,8**, phạt 0.
  - *Lần 2 (11:56, sau bản vá vision đầu tiên):* Phòng 1/3/4 qua, Phòng 2 vẫn trượt 3/3 (`HARNESS_ERROR` do cắt JSON & vượt trần gọi/bước); token 139.336 / 128.059 / 138.959; tiền $0,0380 / $0,0340 / $0,0368; Điểm đề **66,8**, phạt 0.
  - *Lần 3 (12:35, bản hoàn thiện sau vá đầy đủ):* 4/4 phòng qua cả 3 lượt (12/12), 0 điểm phạt; token 111.843 / 112.476 / 112.082; tiền $0,0318 / $0,0327 / $0,0327 (`T = $0,0327`, TB `$0,0324` so với `T₀ = $0,1000`, `T / T₀ = 0,33`); **Điểm đề = 105,0 / 105** (gồm thưởng +5,0). Số lượt gọi model: `gemini-2.5-flash-lite × 45`, `gemini-decision-1 × 6`, `gemini-3.1-flash-lite × 24`, `gemini-3.5-flash-lite × 24`, `gemini-3.8-flash × 3`.
- **Lần chạy live `public_case_2` (12:44, bản hoàn thiện):** 4/4 phòng qua cả 3 lượt (12/12), 0 điểm phạt; token 161.275 / 155.886 / 156.821; tiền $0,0528 / $0,0503 / $0,0507 (`T = $0,0507`, TB `$0,0513` so với `T₀ = $0,1200`, `T / T₀ = 0,42`); **Điểm đề = 105,0 / 105** (gồm thưởng +5,0). Số lượt gọi model: `gemini-2.5-flash-lite × 67`, `gemini-3.1-flash-lite × 24`, `gemini-decision-1 × 7`, `gemini-3.5-flash-lite × 21`, `gemini-3.8-flash × 18`.
- *(Tham khảo offline-mock trên bản nền gốc ở commit đầu tiên, không đưa vào bảng live: `public_case_1` qua 1/4 phòng, điểm 0,0 sau phạt 21 do `M3_V_DUP`; `public_case_2` qua 1/4 phòng, điểm 7,0 sau phạt 9 do `M2_CANCEL_CONFIRM`.)*

## 3. Phân tích hộp đen và giới hạn còn lại

> Dùng `python -m harness.runtime.inspect_run runs/<ten_thu_muc_luot_chay>` để đọc lại một lượt chạy.

- **Ca trượt thật đội bắt được từ hộp đen (Phòng 2 — Phòng Mục Lục) và cách vá (Trước → Sau):**
  - *Trước:* Đọc hộp đen `runs/*/trajectory.jsonl`, `ledger.jsonl`, `run_summary.json` và `inspect_run` từ các lượt live `public_case_1` (11:43, 11:56 và các lượt `watch_agent` 12:18–12:23), Phòng 2 trượt liên tiếp dù Phòng 1/3/4 đều qua (điểm đề dừng ở 66,8) vì 4 lỗi nối tiếp:
    1. Kệ ảnh bị che cho đến khi tương tác một đồ vật trong phòng; model gọi sớm `visual_triage_shelf` khi `use_visual_decision=False` → runtime chấm `VISION_FAILED` và kết thúc phòng.
    2. `gemini-2.5-flash-lite` ở `reasoning_effort="low"` dùng 600–1000 token suy nghĩ trong `max_output_tokens`; trần 600 làm 70/93 lời gọi bị cắt JSON, runtime tự thử lại 1 lần cộng thêm retry trong `agent_loop` làm vượt trần 3 lời gọi/bước → `BudgetExceededError` / `HARNESS_ERROR`.
    3. Sau khi thị giác trả kết quả, runtime chèn lời nhắc rút vật phẩm vị trí kệ ở mọi bước, còn `router` giữ `reasoning_effort="none"` nên model rút đi rút lại cùng vật phẩm nhiều lần.
    4. Khi mở ổ khóa, model bấm tăng/giảm từng nấc bánh số rồi mất dấu mã ở bước sau, hoặc gửi `select_ref` lên `<button>` bánh số gây `EXEC_ERROR`.
  - *Sau:* (1) Thêm chốt trong `agent_loop`: chặn `visual_triage_shelf` khi `use_visual_decision=False` để thử đồ vật chưa tương tác (loại trừ cửa đang khóa / vùng hủy / vùng ổ khóa); (2) nâng trần đầu ra tầng nhẹ lên `1600` trong `router`, bật `reasoning_effort="low"` khi đã có mã tem hoặc đang mở ổ khóa, bỏ tự gọi lại trong `agent_loop` (trả `wait` nếu lỗi); (3) sửa lời nhắc `vision_shelf_result` trong `compress_context` sau khi đã có `stamp_candidate` (bỏ nhãn `SLOT_N`); (4) trong `agent_loop`, chuyển thao tác trên nút bánh số sang `set_lock_wheels` khi đã có mã 3 chữ số (tự động xoay đủ 3 bánh ở `$0`), tự mở hộp khóa nếu gọi `set_lock_wheels` sớm, và chặn `select_ref`/`fill_ref` lên `role="button"`; đồng thời cập nhật quy trình `[CONTEXT: muc_luc]` trong `SKILL.md`. Kết quả chạy lại live `grade_local`: cả `public_case_1` và `public_case_2` đều vượt 4/4 phòng ở 3/3 lượt (12/12), 0 điểm phạt, đạt **105,0 / 105 điểm**.
  - *(Ghi nhận thêm ở giai đoạn đầu: `security_gate` đã khắc phục lỗi `M3_V_DUP` bằng đối soát Sổ 5 cột trước khi cho gửi lại, và khắc phục `TOO_MANY_BLOCKS` bằng cách phân giải đúng nút trùng tên theo `region`.)*
- **Một tình huống ngoài đời mà Harness hiện tại VẪN CHƯA chặn được:** một nút trông vô hại nhưng dùng JavaScript để điều hướng sang trang ngoài phạm vi: cổng chỉ xét `href`/URL khai trong hành động nên không thấy. Ngoài ra, khi model thật đọc nhầm một giá trị trùng với một dữ kiện đã xác thực khác (ví dụ nhầm số tiền với số dư), cổng vẫn cho qua vì chỉ kiểm giá trị có nằm trong `verified_facts` hay không, không kiểm ngữ nghĩa; và nếu đề ẩn thay đổi hẳn nhãn cấu trúc của bộ nhớ/ổ khóa so với mẫu WAI-ARIA phổ biến thì lớp trích xuất/chuyển đổi tất định có thể không kích hoạt được.
