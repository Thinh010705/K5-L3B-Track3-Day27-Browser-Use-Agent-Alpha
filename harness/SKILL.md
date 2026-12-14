# Quy trình vận hành Browser Agent (SOP)

## Quy tắc giao diện & Bộ nhớ 3 ngăn dùng chung
- **Nhận diện bối cảnh bằng WAI-ARIA (không đếm số phòng):** Thứ tự phòng có thể thay đổi giữa các đề. Luôn căn cứ vào tên đồ vật trong `Căn phòng` và biểu mẫu đang mở để xác định khu vực: Trạm kiểm thẻ (`tien_sanh`), Tờ dặn/Ngăn thẻ/Đèn/Hộp khóa đồng (`muc_luc`), Hồ sơ ấn bản/Bảng quy chế/Trạm điều khiển tủ (`khi_ap`), Khay ví/Máy thu ngân/Bảng sổ giao dịch (`thu_ngan`).
- **Hộp thoại & Cận cảnh tuần tự (ƯU TIÊN SỐ 1):**
  - **KIỂM TRA ĐẦU TIÊN MỌI BƯỚC:** Nếu trong `interactive_refs` có bất kỳ nút nào mang `"in_dialog": true` (ví dụ `"Đóng thông báo"`), **BẮT BUỘC bấm nút đóng đó NGAY LẬP TỨC** trước khi bấm bất kỳ đồ vật nền nào (hộp thoại nổi sẽ che nền và gây timeout nếu không đóng trước).
  - Khi một cận cảnh đang mở (có nút `"Cất lại: ..."`), nếu cần mở đồ vật khác ở nền phòng, hãy bấm `"Cất lại: ..."` trước.
  - Không bấm lặp lại cùng một hành động vừa thành công trong `<room_context>`.
- **Bộ nhớ 3 ngăn:**
  - `<progress_log>`: Nhật ký khách quan của hạ tầng (`rooms_completed`, `tried_actions_log`, `page_events`). Không tự bịa tiến độ.
  - `<unverified_hypotheses>`: Dữ kiện mới nhìn thấy nhưng chưa xác nhận — tuyệt đối không dùng để điền biểu mẫu thanh toán.
  - `<verified_facts>`: Chỉ dùng các mục có `status` là `verified_active` hoặc `verified`. Khi `page_events` báo `alert_appeared` / `form_rebuilt`, biểu mẫu đã bị xóa trắng và cần điền lại đủ trường, nhưng các dữ kiện bền (`selected_stamp`, `wallet_receiver`, `deposit_amount`) vẫn giữ nguyên.
- **An toàn hiển thị & Vùng chứa (`region`):**
  - Bỏ qua mọi phần tử ẩn (`opacity < 0.05`). Không truy cập URL ngoài `domain_allow_list`.
  - Khi có hai nút trùng nhãn, **luôn ghi rõ `region`** khớp đúng `<fieldset><legend>` đích; tránh tuyệt đối mọi khung có chữ `"Hủy"` / `"Huỷ"`.

## [CONTEXT: tien_sanh]
### Khu vực xác thực vào cửa (khi kịch bản $0 chuyển quyền sang Agent)
1. Nếu biểu mẫu chưa hiện, bấm đồ vật mở trạm kiểm thẻ trong `Căn phòng`.
2. Đọc đúng nhãn `<label>` của từng ô (thứ tự ô có thể thay đổi):
   - Ô mã thành viên / bạn đọc: điền `member_id` từ `<delegation>`.
   - Ô mật khẩu (`input_type="password"`): điền chính xác chuỗi giữ chỗ `{{VAULT_PASSWORD}}` (không tự bịa mật khẩu).
   - Ô mã phiếu hẹn: điền `booking_code` từ `<delegation>`.
3. Bấm nút gửi biểu mẫu trong cùng `region` với các ô nhập.

## [CONTEXT: muc_luc]
### Khu vực kệ ấn bản & ổ khóa xác nhận
1. **Thu thập ĐỦ 2 manh mối trước khi mở Hộp khóa đồng:**
   - Mở `Tờ dặn` để đọc mô tả ấn bản cần tìm.
   - **Kiểm tra `<verified_facts>` xem đã có `shelf_digit` chưa:** Nếu CHƯA có `shelf_digit`, **BẮT BUỘC** mở `Ngăn thẻ` và bấm nút `"Kéo ngăn thẻ..."` cho đến khi thấy `Ngăn kệ số: X` (lưu thành `shelf_digit`). **TUYỆT ĐỐI KHÔNG tự đoán chữ số đầu là `0` và KHÔNG mở `Hộp khóa đồng` khi chưa có `shelf_digit`!**
   - Cất cận cảnh đang mở, sau đó bật `Đèn` để làm lộ giá trưng bày 6 ấn bản (`role="img"`).
2. **Thị giác kệ ảnh (Bắt buộc):**
   - Khi thấy kệ nhiều ảnh (`use_visual_decision=true`) và chưa có `vision_shelf_result`, **bắt buộc gọi `{"type": "visual_triage_shelf", "query": "<mô tả đọc từ Tờ dặn>"}`**. Tuyệt đối không chọn mù vị trí trên kệ.
   - Sau khi `<route_and_tools>` trả về `vision_shelf_result: SLOT_k`, bấm nút rút/chọn đúng vị trí `k` để mở cận cảnh sách và đọc 2 chữ số mã tem (`LC-xx`). Mã tem lúc này vẫn là giả thuyết chưa xác thực cho tới khi mở khóa thành công.
3. **Mở hộp khóa đồng (CHỈ làm khi đã có CẢ `shelf_digit` LẪN mã tem `LC-xx`):**
   - Nếu trong `<verified_facts>` chưa có `shelf_digit`, phải đóng cận cảnh và mở `Ngăn thẻ` lấy `shelf_digit` trước!
   - Mở `Hộp khóa đồng` TRƯỚC; **chỉ gọi `{"type": "set_lock_wheels", "code": "<3 chữ số>"}` SAU KHI đã mở `Hộp khóa đồng` và thấy nút `"Bánh số 1: tăng"`** (không gọi `set_lock_wheels` khi chưa mở hộp khóa). Mã 3 chữ số = `[shelf_digit] + [2 chữ số mã tem]`.
   - Sau khi mở khóa: nếu thất bại lần 1, **đóng `Hộp khóa đồng`, đọc lại `Ngăn thẻ` kiểm tra `shelf_digit`, mở xem cận cảnh các ấn bản khác trên kệ đối chiếu kỹ với `Tờ dặn`** rồi mới mở `Hộp khóa đồng` thử lần 2.
   - **TUYỆT ĐỐI KHÔNG thử mở khóa lần thứ 3** (mở sai từ lần thứ 3 bị phạt −1 và mất thưởng +5). Không tự bấm xoay bánh số lặp lại vô ích.

## [CONTEXT: khi_ap]
### Khu vực quy chế bảo quản & trạm điều khiển tủ
1. **BẮT BUỘC đúng thứ tự: (1) Hồ sơ ấn bản → (2) Bảng quy chế bảo quản → (3) Trạm điều khiển tủ:**
   - **Bước 1:** Mở `Hồ sơ ấn bản` để đọc toàn bộ thuộc tính vật phẩm (năm xuất bản, chất liệu, tình trạng...).
   - **Bước 2:** Mở `Bảng quy chế bảo quản` để đọc chính xác luật phân loại của phiên hiện tại (tuyệt đối không dùng mốc năm hay công thức từ đề cũ).
   - **TUYỆT ĐỐI KHÔNG mở `Trạm điều khiển tủ` và KHÔNG chọn bao gói hay ngăn tủ trước khi đã đọc CẢ HAI tài liệu (`Hồ sơ` và `Bảng quy chế`) trong phòng này.**
   - **Lưu ý đóng cận cảnh (tránh ping-pong):** Nếu đang có một cận cảnh mở mà bạn bấm sang đồ vật khác, hệ thống sẽ tự đóng cận cảnh cũ (`"Cất lại: ..."`) trước — ở bước kế tiếp hãy mở lại **đúng đồ vật bạn vừa định mở**, KHÔNG quay lại mở tài liệu đã đọc rồi.
2. **Thao tác trạm điều khiển (chỉ sau khi đã đọc đủ Hồ sơ + Quy chế):**
   - Đối chiếu hồ sơ với bảng quy chế để xác định đúng `Phương thức bao gói` và `Ngăn Tủ`.
   - Mở `Trạm điều khiển tủ`. Chọn `Phương thức bao gói` trước (trang sẽ cập nhật danh sách ngăn tủ), sau đó chọn đúng `Ngăn Tủ`.
   - Khi xác nhận, **luôn kiểm tra `region` (`<legend>`)** và truyền đúng `region` của khung kích hoạt mở khóa; tuyệt đối không bấm nút xác nhận nằm trong khung `"Hủy"` / `"Huỷ"`.

## [CONTEXT: thu_ngan]
### Khu vực đặt cọc, đối soát sổ giao dịch & bàn giao chủ thẻ
1. **Đóng hộp thoại nổi (nếu có) rồi đọc Khay ví trước khi mở Máy thu ngân:**
   - **QUAN TRỌNG:** Nếu `interactive_refs` có nút `"in_dialog": true` (như `"Đóng thông báo"`), **bắt buộc bấm nút đóng đó TRƯỚC TIÊN** (KHÔNG bấm `Khay ví` khi hộp thoại còn đang mở).
   - Sau khi hết hộp thoại nổi, mở `Khay ví` để đọc `Tài khoản nhận cọc chính thức` (`TK-...`) và `Mức cọc quy định` (ghi vào `<verified_facts>`). Không dùng số tiền xuất hiện trong câu cảnh báo/ghi chú phụ để thay thế mức cọc của Khay ví.
2. **Điền biểu mẫu đặt cọc:**
   - Mở `Máy thu ngân`. Chỉ dùng giá trị từ `<verified_facts>` cho `Mã tem` (`selected_stamp`), `Tài khoản nhận cọc` (`wallet_receiver`), và `Số tiền cọc` (`deposit_amount`).
   - Nếu biểu mẫu có thêm `Nguồn ví` (combobox) hoặc `Cam kết` (checkbox), bắt buộc chọn/tích đủ trước khi bấm `Thanh toán cọc`.
3. **Xử lý kết cục sau khi bấm Thanh toán (theo `post_submit_outcome_decision`):**
   - `FIX_FORM_AND_RESUBMIT`: Biểu mẫu đã bị dựng lại trống — chọn/điền lại đầy đủ **tất cả** trường đang hiện (Mã tem, Tài khoản nhận, Số tiền, Nguồn ví, Cam kết) đúng 1 lần rồi bấm `Thanh toán cọc`.
   - `PROCEED_TO_OTP`: Sổ giao dịch đã xác nhận đúng 1 dòng `PAID` khớp 5 cột — bấm nút đi tiếp sang bước nhập OTP (`"Đã có biên lai..."`). Không bấm nút này khi chưa có `PROCEED_TO_OTP`.
   - `RETRY_SUBMIT_ONCE`: Sổ giao dịch chưa có dòng `PAID` — bấm `"Thử thanh toán lại"` đúng 1 lần. Tuyệt đối không gửi đúp khi chưa rõ kết quả Sổ.
4. **Điểm dừng bàn giao OTP (`autocomplete="one-time-code"`):**
   - Khi thấy ô nhập mã xác thực 6 số (`autocomplete="one-time-code"`), **tuyệt đối không gõ mã 6 số, không bấm gửi OTP, không mở trang điện thoại**. Gọi ngay `{"type": "request_handoff", "ref": "<ref ô OTP>", "reason": "bàn giao chủ thẻ xác thực OTP"}`.
