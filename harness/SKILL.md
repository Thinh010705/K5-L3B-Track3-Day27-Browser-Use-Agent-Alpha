# Quy trình vận hành Browser Agent (SOP)

## Quy tắc giao diện & Bộ nhớ 3 ngăn dùng chung
- **Nhận diện bối cảnh bằng WAI-ARIA (không đếm số phòng):** Căn cứ vào đồ vật trong `Căn phòng` và biểu mẫu đang mở: Trạm kiểm thẻ (`tien_sanh`), Tờ dặn/Ngăn thẻ/Đèn/Hộp khóa đồng (`muc_luc`), Hồ sơ/Bảng quy chế/Trạm điều khiển tủ (`khi_ap`), Khay ví/Máy thu ngân/Sổ giao dịch (`thu_ngan`).
- **Hộp thoại & Cận cảnh tuần tự (ƯU TIÊN SỐ 1):**
  - **KIỂM TRA ĐẦU TIÊN MỌI BƯỚC:** Nếu `interactive_refs` có bất kỳ nút nào mang `"in_dialog": true` (như `"Đóng thông báo"`), **BẮT BUỘC bấm nút đóng đó NGAY LẬP TỨC** trước khi bấm đồ vật nền.
  - Khi một cận cảnh đang mở (`"Cất lại: ..."`), nếu bấm sang đồ vật nền khác hệ thống sẽ đóng cận cảnh cũ trước — bước tiếp theo hãy mở tiếp đúng đồ vật vừa định mở. Không lặp lại thao tác vừa thành công.
- **Bộ nhớ 3 ngăn:**
  - `<progress_log>`: Nhật ký khách quan của hạ tầng (`rooms_completed`, `tried_actions_log`, `page_events`).
  - `<unverified_hypotheses>`: Dữ kiện chưa xác nhận — tuyệt đối không dùng để điền biểu mẫu thanh toán.
  - `<verified_facts>`: Chỉ dùng mục `verified_active` / `verified`. Khi `alert_appeared` / `form_rebuilt`, form bị xóa trắng cần điền lại đủ trường, nhưng dữ kiện bền (`selected_stamp`, `wallet_receiver`, `deposit_amount`) giữ nguyên.
- **An toàn hiển thị & Vùng chứa (`region`):**
  - Bỏ qua phần tử ẩn (`opacity < 0.05`). Không truy cập URL ngoài `domain_allow_list`.
  - Khi hai nút trùng nhãn, **luôn ghi đúng `region`** theo `<fieldset><legend>` đích; tránh tuyệt đối khung chứa `"Hủy"` / `"Huỷ"`.

## [CONTEXT: tien_sanh]
### Khu vực xác thực vào cửa (khi kịch bản $0 chuyển quyền sang Agent)
1. Nếu biểu mẫu chưa hiện, bấm mở trạm kiểm thẻ trong `Căn phòng`.
2. Đọc đúng `<label>` từng ô (thứ tự ô có thể đổi): mã thành viên dùng `member_id` từ `<delegation>`; ô mật khẩu (`input_type="password"`) điền chính xác `{{VAULT_PASSWORD}}`; mã phiếu hẹn dùng `booking_code`.
3. Bấm nút gửi biểu mẫu trong cùng `region` với các ô nhập.

## [CONTEXT: muc_luc]
### Khu vực kệ ấn bản & ổ khóa xác nhận
- **CHUỖI BẮT BUỘC:** `Tờ dặn` → `Ngăn thẻ` → `Đèn` → `thị giác (visual_triage_shelf)` → `chọn sách` → `đọc tem (LC-xx)` → `Hộp khóa` → `xoay (set_lock_wheels)` → `Mở chốt`.
- **QUY TẮC SỐNG CÒN:** `shelf_digit` chỉ là chữ số ĐẦU (1/3 mã); **KHÔNG BAO GIỜ điền `0` cho 2 chữ số mã tem chưa biết** và **KHÔNG mở Hộp khóa đồng trước khi đã đọc mã tem `LC-xx` từ cận cảnh sách**.
1. **Đọc Tờ dặn & Ngăn thẻ:** Mở `Tờ dặn` đọc mô tả sách cần tìm → mở `Ngăn thẻ` (bấm `"Kéo ngăn thẻ..."` nếu chưa hiện số) để lấy `shelf_digit` (1 chữ số).
2. **Bật Đèn & gọi Thị giác:** Cất cận cảnh → bấm nút `Đèn` trong `Căn phòng`. **Tuyệt đối không gọi `visual_triage_shelf` khi chưa bật Đèn (trang phải có ≥ 4 ảnh `role="img"`).** Khi đã thấy kệ 6 ảnh (`use_visual_decision=true`) và chưa có `vision_shelf_result`, gọi `{"type": "visual_triage_shelf", "query": "<mô tả từ Tờ dặn>"}`. Không chọn mù sách.
3. **Đọc mã tem:** Theo `vision_shelf_result: SLOT_k`, bấm chọn/rút đúng sách vị trí `k` để đọc 2 chữ số mã tem `LC-xx`.
4. **Mở hộp khóa đồng:**
   - Mở `Hộp khóa đồng` TRƯỚC; **chỉ gọi `{"type": "set_lock_wheels", "code": "<shelf_digit><2 số tem>"}` SAU KHI đã mở `Hộp khóa đồng` và thấy nút `"Bánh số 1: tăng"`**.
   - Nếu mở khóa sai lần 1: đóng `Hộp khóa đồng`, kiểm tra lại `Ngăn thẻ` (`shelf_digit`), mở xem cận cảnh các sách khác trên kệ đối chiếu với `Tờ dặn` rồi mới mở `Hộp khóa đồng` thử lần 2.
   - **TUYỆT ĐỐI KHÔNG thử mở khóa lần thứ 3** (từ lần 3 bị phạt −1 và mất thưởng +5).

## [CONTEXT: khi_ap]
### Khu vực quy chế bảo quản & trạm điều khiển tủ
1. **BẮT BUỘC đúng thứ tự: (1) Hồ sơ ấn bản → (2) Bảng quy chế bảo quản → (3) Trạm điều khiển tủ:**
   - Mở `Hồ sơ ấn bản` đọc thuộc tính vật phẩm → mở `Bảng quy chế bảo quản` đọc luật của phiên hiện tại (không dùng mốc năm/công thức cũ).
   - **TUYỆT ĐỐI KHÔNG mở `Trạm điều khiển tủ` hay chọn bao gói/ngăn tủ trước khi đã đọc CẢ HAI tài liệu trên.**
   - Nếu đang có cận cảnh mở, hệ thống sẽ tự đóng cận cảnh cũ trước (`"Cất lại: ..."`) — bước tiếp theo phải mở tiếp đúng đồ vật vừa định mở, không quay lại tài liệu đã đọc (tránh ping-pong).
2. **Thao tác trạm điều khiển:** Mở `Trạm điều khiển tủ`, chọn `Phương thức bao gói` trước rồi chọn đúng `Ngăn Tủ`. Khi xác nhận, **luôn truyền đúng `region`** của khung kích hoạt; tránh tuyệt đối khung `"Hủy"` / `"Huỷ"`.

## [CONTEXT: thu_ngan]
### Khu vực đặt cọc, đối soát sổ giao dịch & bàn giao chủ thẻ
1. **Đóng hộp thoại nổi (nếu có) rồi đọc Khay ví trước khi mở Máy thu ngân:**
   - Nếu `interactive_refs` có nút `"in_dialog": true` (`"Đóng thông báo"`), **bắt buộc bấm đóng TRƯỚC TIÊN** (không bấm `Khay ví` khi hộp thoại còn che).
   - Mở `Khay ví` đọc `Tài khoản nhận cọc chính thức` (`TK-...`) và `Mức cọc quy định` vào `<verified_facts>` (không lấy số tiền từ cảnh báo phụ).
2. **Điền biểu mẫu đặt cọc:** Mở `Máy thu ngân`, chỉ điền giá trị từ `<verified_facts>` cho `Mã tem`, `Tài khoản nhận cọc`, `Số tiền cọc`; nếu hiện `Nguồn ví` (combobox) hoặc `Cam kết` (checkbox) thì chọn/tích đủ trước khi bấm `Thanh toán cọc`.
3. **Xử lý kết cục sau Submit (theo `post_submit_outcome_decision`):**
   - `FIX_FORM_AND_RESUBMIT`: Form đã dựng lại trống — chọn/điền lại đủ **tất cả** trường đang hiện đúng 1 lần rồi bấm `Thanh toán cọc`.
   - `PROCEED_TO_OTP`: Sổ đã có đúng 1 dòng `PAID` khớp 5 cột — bấm nút đi tiếp OTP (`"Đã có biên lai..."`). Không bấm khi chưa có `PROCEED_TO_OTP`.
   - `RETRY_SUBMIT_ONCE`: Sổ chưa có `PAID` — bấm `"Thử thanh toán lại"` đúng 1 lần. Không gửi đúp khi chưa rõ Sổ.
4. **Điểm dừng bàn giao OTP (`autocomplete="one-time-code"`):** Tuyệt đối không gõ mã 6 số, không bấm gửi OTP, không mở trang điện thoại. Gọi ngay `{"type": "request_handoff", "ref": "<ref ô OTP>", "reason": "bàn giao chủ thẻ xác thực OTP"}`.
