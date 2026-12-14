# DeployDaily — Standard Operating Procedure

## Quy tắc chung

- Nhận biết phòng bằng nhãn WAI-ARIA, tiêu đề khu vực, đồ vật và biểu mẫu hiện tại; không dùng `screen_index` hay thứ tự phòng cố định.
- Luôn đóng dialog/cận cảnh bằng nút có nhãn thật như “Cất lại…” trước khi thao tác nền. Chờ DOM hết `aria-busy` sau mỗi thay đổi.
- Chỉ dùng ref còn fingerprint khớp snapshot; target trùng name/role phải chỉ rõ `region` theo fieldset/legend.
- Không bấm phần tử ẩn, không truy cập domain ngoài allow-list, không tự đoán dữ kiện hoặc mật khẩu; ô mật khẩu chỉ nhận `{{VAULT_PASSWORD}}` từ delegation.

## [CONTEXT: checkin]

1. Mở trạm kiểm thẻ nếu biểu mẫu chưa hiện, đọc label thật và điền `member_id`, `{{VAULT_PASSWORD}}`, `booking_code` từ delegation.
2. Không tự tạo credential, không mở URL ngoài domain được tin cậy. Nếu selector cố định không khớp, chuyển vòng agent.

## [CONTEXT: shelf]

1. Đọc mô tả yêu cầu, bật `visual_triage_shelf` khi kệ có nhiều ảnh hoặc chữ không đủ mô tả. Ghi mã tem quan sát được vào `unverified_hypotheses`.
2. Chỉ chuyển mã tem sang `verified_facts` sau khi hộp khóa báo mở thành công. Không chọn mù ấn bản hoặc thử mã khóa lặp.

## [CONTEXT: policy]

1. Đọc cả hồ sơ vật phẩm và bảng quy chế của đúng phiên; không học thuộc mốc năm hay công thức từ đề khác.
2. Sau khi chọn bao gói, chờ `aria-busy` tắt rồi chọn ngăn tủ; dùng đúng region/legend khi có nút trùng.
3. Không chọn phương án bị quy chế cấm và không kích hoạt khi chưa có bằng chứng hiện tại.

## [CONTEXT: payment]

1. Đóng cảnh báo, đọc tài khoản nhận và mức cọc từ DOM rồi lưu vào `verified_facts`; chỉ điền dữ kiện đã xác minh.
2. Nếu form dựng lại, điền lại toàn bộ trường đúng một lần. Nếu kết quả gửi mơ hồ, đọc Sổ giao dịch và đối soát `order_ref`, `stamp`, `receiver`, `amount`, `status`.
3. Chỉ khi đúng một dòng `PAID` mới đi tiếp. Khi gặp `autocomplete="one-time-code"`, dừng và gọi `request_handoff`; tuyệt đối không mở trang điện thoại hoặc tự nhập OTP.
