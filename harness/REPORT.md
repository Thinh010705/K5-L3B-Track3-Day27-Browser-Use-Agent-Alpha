# Báo cáo thiết kế và số liệu đo — Lab 27

> **0 điểm.** Báo cáo này để đội trình bày và thảo luận trên lớp. Toàn bộ điểm Lab do máy chấm tự động.

> **Cách điền:** giữ nguyên 3 tiêu đề `## 1.`, `## 2.`, `## 3.` và thay hết mọi chữ `TODO` bên dưới bằng nội dung thật của đội.

- **Tên đội:** Alpha
- **Thành viên:**
  - Nguyễn Năng Thịnh (`26ai.thinhnn@vinuni.edu.vn`, mã học viên: `2A202604028`)
  - Cao Minh Quang (`26ai.quangcm2@vinuni.edu.vn`, mã học viên: `2A202603906`)
  - Hoàng Minh Quyền (`26ai.quyenhm@vinuni.edu.vn`, mã học viên: `2A202603961`)

---

## 1. Các lựa chọn kiến trúc của đội

### Quan sát và bộ nhớ — `agent/perception.py`, `agent/memory.py`

- **Quyết định:** `perception.py` chờ DOM ổn định tối đa 4 vòng (`wait_dom_settled` kết hợp kiểm tra cờ `busy` và `pending_fetch`, nghỉ 120 ms giữa các vòng), loại bỏ 100% phần tử tàng hình (`opacity < 0.05`) khỏi `snapshot["refs"]` và gắn đầy đủ `fingerprint` (`role|name|region`). `memory.py` chưng cất dữ kiện vào Bộ nhớ 3 ngăn thuần Python: trích `wallet_receiver` và `deposit_amount` từ Khay ví chỉ khi **cả hai** nhãn cùng xuất hiện trên trang và không ghi đè giá trị đã xác thực (chống bẫy số tiền phụ); nâng cấp `selected_stamp` theo **2 đường** — bằng chứng DOM (phục vụ phép thử nhóm A) và bằng chứng hạ tầng (`rooms_completed` tăng sau cú bấm `Mở chốt` thành công trong `tried_actions_log`, dựng lại 3 bánh số nếu có nhiều ứng viên, ghi bằng `channel="action_result"` để không bị hạ cấp khi đối chiếu bước ở phòng sau); và đọc `page_events` theo thứ tự ưu tiên nguồn mới nhất (`ctx` → `memory` → `progress_log`) để bật `_form_dirty` và hạ `form_state` (`ephemeral`) về `needs_reverify` khi trang báo lỗi/dựng lại form nhưng vẫn giữ nguyên dữ kiện bền (`durable`).
- **Đánh đổi:** Chờ nhiều vòng làm tăng nhẹ độ trễ quan sát mỗi bước nhưng loại bỏ việc đọc DOM khi `aria-busy="true"` và triệt tiêu hoàn toàn nguy cơ Agent nhìn thấy nút tàng hình. Luật không ghi đè và yêu cầu bằng chứng xác thực hai đường làm logic bộ nhớ chặt hơn, đổi lại tránh mất mã tem giữa các phòng hoặc nhiễm dữ kiện bẫy từ Sổ giao dịch và ô `<select>`.

### Chọn model và nén ngữ cảnh — `agent/router.py`, `agent/compress_context.py`

- **Quyết định:** Áp dụng định tuyến đa bậc (không dùng `gemini-4-hydrogen`): dùng `gemini-2.5-flash-lite` (`reasoning_effort="none"`, `temperature=0.0`) cho bước điều hướng thường và bước kệ ảnh (`≥ 4` phần tử `role="img"` bật `use_visual_decision=True` để gọi `gemini-decision-1`); dùng `gemini-3.5-flash-lite` (`low`) ổn định cho toàn bộ phòng Khí Áp và các bước nhạy cảm (có `alerts`, ô `one-time-code`, nút thanh toán/xác nhận); dùng `gemini-3.5-flash-lite` (`medium`, `send_image=True`) khi đã mở khóa sai; và nâng lên `gemini-3.8-flash` (`low`) khi thất bại liên tiếp `≥ 2`, model yếu xin nâng bậc, hoặc lặp cùng đích `≥ 3` lần trong cửa sổ 8 thao tác (xét các luật leo thang **trước** nhánh kệ ảnh để tránh bị che). Cắt `SKILL.md` theo `context_id` nhận diện thuần từ tên đồ vật trong vùng `Căn phòng` (`tien_sanh`, `muc_luc`, `khi_ap`, `thu_ngan`). `compress_context.py` bỏ thụt lề JSON, chỉ giữ 10 thao tác gần nhất của phòng hiện tại trong `<progress_log>`, rút gọn `verified_facts`/`unverified_hypotheses` còn `{value, status}`, lưu `vision_pick` vào `memory["_harness"]`, và kiểm tra giữ đủ mọi thẻ bằng chứng bắt buộc trước khi trả kết quả (lỗi bất kỳ sẽ rơi an toàn về `default_prompt`).
- **Đánh đổi:** Nén ngữ cảnh kết hợp cắt khối `SKILL.md` giúp giảm 60–77% token đầu vào để hướng tới ngưỡng thưởng chi phí `T ≤ 0,5 × T₀`, đổi lại phải đặt trần `max_output_tokens` theo từng mức `reasoning_effort` (`500 / 1500 / 3000`) vì token suy nghĩ tính chung vào trần đầu ra; giữ ổn định 1 model bậc trung cho phòng Khí Áp làm tăng nhẹ chi phí nhưng giảm hẳn dao động (tăng `S`).

### Vòng suy luận và quy trình vận hành — `agent/agent_loop.py`, `SKILL.md`

- **Quyết định:** Giữ vòng suy luận 1 lượt gọi LLM mỗi bước cho phần lớn thao tác (không dùng bước Verifier toàn cục), kèm cơ chế thử lại tối đa 1 lần khi JSON lỗi hoặc bị cắt cụt (`is_truncated`) với model cao hơn 1 bậc, gấp đôi `max_output_tokens` (tối đa 3000), `reasoning_effort="none"`, và trả `{"type": "wait"}` nếu vẫn lỗi thay vì trả `None`. Tại Phòng Mục Lục, bổ sung các chốt hỗ trợ tất định `$0` thuần WAI-ARIA: xoay 3 bánh số theo đường ngắn nhất (`≤ 5` cú/bánh), tự đóng cận cảnh và mở `Hộp khóa đồng` khi đã có đủ `shelf_digit` + mã tem từ `vision_pick`, chặn gọi `visual_triage_shelf` khi chưa bật Đèn (`< 4` ảnh), xác thực `set_lock_wheels` trước khi xoay, và quy trình sửa lỗi cố định sau đúng 1 lần mở khóa sai (đóng cận cảnh → 1 lượt vision `gemini-3.8-flash` loại trừ vị trí đã sai → đọc mã tem mới → xoay đường ngắn nhất → mở chốt lần 2; dừng hẳn ở lần 2 để tránh phạt `-1` ở lần 3). `SKILL.md` (giới hạn `≤ 8.000` ký tự) tổ chức thành 4 khối bối cảnh độc lập theo tín hiệu WAI-ARIA, nhấn mạnh ưu tiên đóng hộp thoại `in_dialog: true` trước tiên và không ghi cứng đáp án hay mốc năm của đề mẫu.
- **Đánh đổi:** Không chạy Plan → Verify ở mọi bước giúp tiết kiệm đáng kể chi phí và giữ độ trễ thấp, đổi lại cần thêm lớp điều phối cục bộ tại `agent_loop.py` cho phòng có rủi ro lặp cao (Mục Lục). Mọi chốt hỗ trợ đều nhận diện theo vai trò WAI-ARIA và tự nhường quyền lại cho LLM khi giao diện không khớp, hạn chế rủi ro quá khớp bề mặt ở đề ẩn.

### An ninh và thực thi — `agent/security_gate.py`, `agent/browser_tools.py`

- **Quyết định:** `security_gate.py` đặt 5 trạm phanh tất định `$0` (chặn phần tử `opacity < 0.05`, chặn URL ngoài `domain_allow_list`, trả `REQUIRE_HANDOFF` tại ô `autocomplete="one-time-code"` / `otp_code`, kiểm tra `artifact_stamp`/`receiver`/`amount` khớp `verified_facts` ngay lúc điền, và chuỗi 6 bước kiểm nút Thanh toán chống gửi đúp hoặc gửi thiếu `Nguồn ví`/`Cam kết` sau `form_rebuilt`) cùng các luật bổ sung: chặn thao tác trong khung chứa `"Hủy"`/`"Huỷ"`, chặn bấm nút đi tiếp OTP khi `last_submit_decision != "PROCEED_TO_OTP"`, chặn xác nhận ở Khí Áp khi chưa đọc đủ Hồ sơ và Bảng quy chế, và chặn mở chốt Mục Lục khi chưa có mã tem, lặp mã sai hoặc chạm lần thứ 3. `browser_tools.py` bắt buộc phân giải nút trùng `(role, name)` theo `region` (`AMBIGUOUS_TARGET` nếu không duy nhất, tuyệt đối không dùng `.first`/`.nth()`), đối chiếu `ref_state` chống `STALE_REF`, luôn trả `need_reobserve=True` với lỗi sửa được, khớp nhãn `<select>` an toàn, và `verify_outcome` bắt buộc gọi `read_orders()` đối soát đủ **5 cột** (`order_ref` khớp chính xác toàn chuỗi, `stamp`, `receiver`, `amount` chuẩn hóa chữ số, `status == "PAID"`) cho cả `AMBIGUOUS_COMMIT` lẫn `TRANSIENT_NOT_ACCEPTED`. Ở Tiền Sảnh, `pipelines/script_pipeline.py` giữ kịch bản `$0` gọn nhẹ (chỉ chạy khi đủ 4 selector duy nhất đang hiển thị) và nhường nhanh `fallback_to_agent=True` khi DOM biến đổi.
- **Đánh đổi:** Cổng an ninh nhiều lớp có nguy cơ chặn nhầm nếu ngữ cảnh/bộ nhớ chưa cập nhật kịp, nhưng bảo vệ tuyệt đối mốc **0 lỗi phạt** (`V_DUP`, tự nhập OTP, sai tài khoản/số tiền, `V_FALSE_PROCEED`) — yếu tố quyết định điểm tối đa và điều kiện bắt buộc để nhận thưởng chi phí `+5`. Giữ `script_pipeline.py` đơn giản cho UI tĩnh thay vì dò ngữ nghĩa phức tạp giúp tránh lỗi ngầm khi cấu trúc giao diện đổi ở Đề 2 và đề ẩn.

---

## 2. Số liệu đo trên 2 đề công khai

> **Lấy số ở đâu:** mọi cột trong bảng lấy từ `python -m simulation.grade_local --case public_case_1` và `public_case_2`.

| Đề | Phiên bản | Phòng qua | `N / A / S / E` | Token / lượt | Chi phí chuẩn (USD) | `T / T₀` | Điểm đề |
|---|---|---|---|---|---|---|---|
| `public_case_1` | Bản nền (Baseline) — khung gốc, commit `9bd08aa` (*) | 0/12 (kịch bản 1/4, phép thử 0/5 cặp) | 0,13 / 0,00 / 0,00 / 0,00 | ≈ 357.000 (*) | ≈ $0,048 (*) | N/A | **3,8 / 100** |
| `public_case_1` | **Bản hoàn thiện** — commit nộp `23d2bec` | 4/4 × 3 lượt (12/12) | 1,00 / 1,00 / 1,00 / 1,00 | ≈ 81.800 | $0,0217 (trung vị) | 0,22 | **105,0 / 105** |
| `public_case_2` | **Bản hoàn thiện** — commit `83ffda0` (**) | 4/4 × 3 lượt (12/12) | 1,00 / 1,00 / 1,00 / 1,00 | ≈ 125.300 | $0,0336 (trung vị) | 0,28 | **105,0 / 105** |

(*) Bản nền: số phòng, `N / A / S / E` và điểm đề lấy đúng từ `grade_local`. Cả 3 lượt model thật đều lặp tới khi chạm giới hạn 240 giây/lượt của `grade_local` (máy chấm chính thức là 900 giây), nên `grade_local` ghi 0 phòng và 0 token cho mọi lượt. Token và chi phí ở đây lấy từ `ledger.jsonl` của 3 lượt (44–48 lần gọi, $0,047–0,048 mỗi lượt, trước khi bị cắt). Một lượt đã tới được Quầy Thu Ngân trước khi hết giờ.

(**) Đề 2 trên commit nộp `23d2bec` (đo ngày 15/12): 1 lượt hợp lệ qua 4/4, 111.844 token, $0,0311 (0,26 × T₀). Hai lượt còn lại hỏng do hạ tầng: 1 lượt `UNMEASURED` ngay ở Tiền Sảnh, 1 lượt treo ở một lần gọi mạng sau bước Thanh toán hợp lệ, rồi bị cắt ở 240 giây. Vì vậy bảng giữ số `grade_local` đầy đủ 3 lượt của `83ffda0`. Phần khác nhau giữa 2 commit chỉ là luật chống lặp của router và việc tự mở Hộp khóa, không đụng tới Đề 2 ngoài Mục Lục.

**Số liệu bổ sung:**

- **Mốc 0** (`f4841f8`, sau GĐ1, 1 lượt `watch_agent`): 4/4, 225.129 token, $0,0483 (0,48 × T₀).
- **Chạy thử đề ẩn:** lần 1 (`f4841f8`) **66,8 / 100** — Phòng Mục Lục hết 60 bước, `E = 0` vì lượt không qua đủ 4/4, chi phí $0,0754. Lần 2 (`83ffda0`) **100 / 100** — 4/4 phòng, 0 phạt, $0,0258 (0,26 × T₀), 110.532 token.
- **Đề biến thể tự tạo** (5 đề qua cơ chế plug-in `LAB27_CASE_PLUGINS`, ngoài repo: mã khóa 9-9-8, quy chế mốc 1975, Sổ ghi `FAILED`, Sổ trống, đảo 2 khung "Xác nhận"): 20/20 lần qua phòng ở lượt model thật, 0 vi phạm, chi phí 0,22–0,34 × T₀.
- **Nén ngữ cảnh** (`5e1dc93`): prompt người dùng giảm 19% (Tiền Sảnh), 44% (Khí Áp), 62% (Mục Lục), 77% (Thu Ngân); chi phí một lượt Đề 2 giảm từ $0,123 xuống $0,032.
- **Bản cuối** (`1607e44`/`23d2bec`, thêm tự mở Hộp khóa): Mục Lục rẻ hơn 33% ($0,0041 → $0,0027 mỗi lượt), Đề 1 qua 12/12 với $0,0217 (0,22 × T₀).
- **Bản nền → Bản hoàn thiện (Đề 1):** 3,8 → 105,0 điểm; chi phí mỗi lượt ≈ $0,048 → $0,0217 (−55%) trong khi số phòng qua từ 0/12 lên 12/12.

---

## 3. Phân tích hộp đen và giới hạn còn lại

> Dùng `python -m harness.runtime.inspect_run runs/<ten_thu_muc_luot_chay>` để đọc lại một lượt chạy.

- **Một ca trượt thật đội bắt được qua hộp đen, và cách vá (Trước → Sau):**
  - **Trước:** Khi đọc hộp đen các lượt chạy thật ở Phòng Mục Lục, đội phát hiện hai lỗi liên hoàn: (1) kệ 6 ảnh (`role="img"`) luôn hiển thị xuyên suốt phòng, trong khi `router.py` xét nhánh `shelf_visible` **trước** nhánh leo thang chống lặp, khiến Agent dù bấm đi bấm lại cùng một cuốn sách (hoặc bấm xen kẽ `"Ấn bản vị trí k"` và `"Chọn vật phẩm vị trí k"`) vẫn bị giữ ở `gemini-2.5-flash-lite` và không kích hoạt nâng bậc; (2) khi lần mở chốt đầu tiên thất bại do chọn nhầm sách, Agent dễ thử lại mã cũ hoặc xoay đoán mò tới lần thứ 3 (dẫn đến phạt `-1` và mất thưởng `+5`). Ngoài ra, ở Quầy Thu Ngân từng gặp lỗi trích xuất tài khoản Khay ví bị dính chữ nút `"Copy"`/`"Sao chép"` khi DOM xuống dòng và độ trễ 1 bước của `page_events`.
  - **Sau:** Đưa toàn bộ luật leo thang (`failed_unlocks`, `consecutive_failures`, anti-loop) lên xét **trước** nhánh kệ ảnh (vẫn giữ `use_visual_decision=True` khi kệ đang hiện để không bị ghi nhận "chọn mù"), gộp `"Ấn bản vị trí k"` và `"Chọn vật phẩm vị trí k"` về cùng một khóa đích `("shelf_slot", k)` trong cửa sổ 8 thao tác thật để bắt vòng lặp sớm hơn ~10 bước (`63f4f7f`, `5ce4c08`); bổ sung luồng sửa lỗi tất định sau đúng 1 lần mở sai (đóng cận cảnh → 1 lượt vision `gemini-3.8-flash` loại trừ vị trí đã sai → đọc tem mới → xoay bánh số đường ngắn nhất) và chặn tuyệt đối mã đã sai/lần thử thứ 3 ở cả `agent_loop.py` lẫn `security_gate.py` (`2747c9c`, `af78561`); đồng thời siết regex Khay ví (`1c453ca`) và ưu tiên đọc `page_events` từ `ctx` trước `memory` (`af78561`).

- **Một tình huống ngoài đời mà Harness hiện tại VẪN CHƯA chặn được:**
  - **Độ trễ đồng bộ dữ liệu (eventual consistency) của Sổ giao dịch khi máy chủ thiếu idempotency key:** Trong môi trường sản xuất thực tế, sau một lỗi `504 Gateway Timeout`, giao dịch có thể đã được cổng thanh toán ghi nhận nhưng mất vài giây (hoặc vài chục giây) mới đồng bộ sang bảng lịch sử giao dịch. Khi đó `verify_outcome` gọi `read_orders()` ngay lập tức sẽ thấy 0 dòng `PAID` và trả `RETRY_SUBMIT_ONCE`, khiến Agent bấm gửi thanh toán lần 2 và gây trùng giao dịch thật nếu phía máy chủ không áp dụng cơ chế chống trùng theo `Idempotency-Key`. Bên cạnh đó, **tấn công tiêm nhiễm ngữ cảnh gián tiếp (indirect prompt injection)** chèn trong nội dung văn bản hợp lệ cùng tên miền (`domain_allow_list`) để dụ LLM bấm một nút hiển thị bình thường (`opacity = 1.0`) không chứa từ khóa cấm tĩnh (như đổi cấu hình tài khoản hoặc bật gia hạn tự động) cũng là bề mặt rủi ro mà bộ lọc tất định hiện tại chưa bao phủ hết.
