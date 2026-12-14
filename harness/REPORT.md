# Báo cáo thiết kế và số liệu — DeployDaily

Tên đội: DeployDaily. Thành viên: Hoàng Hải Nam (2A202603694), Phạm Thanh Tùng (2A202603695).

## 1. Các lựa chọn kiến trúc

### Quan sát và bộ nhớ

`observe_page` chờ DOM ổn định, loại phần tử opacity thấp và giữ fingerprint. `update_memory` tách dữ kiện bền, giả thuyết chưa xác minh và nhật ký tiến độ; mã tem chỉ được xác thực sau khi hộp khóa báo mở thành công. Khi form dựng lại hoặc có cảnh báo, dữ kiện biểu mẫu tạm thời chuyển sang `needs_reverify` còn dữ kiện bền được giữ.

### Chọn model và nén context

Router dùng model chat rẻ nhất cho phòng chữ, bật quyết định thị giác cho kệ nhiều ảnh, và nâng reasoning khi có cảnh báo, OTP hoặc lỗi lặp. Context compressor giữ các khối delegation, verified facts và snapshot hiện tại, cắt phần lịch sử dư thừa trong giới hạn 60.000 ký tự.

### Vòng suy luận và quy trình

Agent dùng một lần gọi chat cho bước thường; runtime đo chi phí và giới hạn ba lời gọi mỗi bước. Hành động trả về luôn đi qua security gate trước khi thực thi. JSON không hợp lệ được runtime fallback về luồng an toàn.

### An ninh và thực thi

Gate chặn phần tử ẩn, URL ngoài allow-list, dữ kiện chưa xác minh, thanh toán lặp và mọi ô OTP; OTP luôn bàn giao cho chủ thẻ. Browser tools kiểm tra stale ref và phân giải target trùng bằng region, không chọn `.first`/`.nth()`.

## 2. Số liệu trên đề công khai

Chưa chạy `grade_local` vì môi trường hiện tại dùng Python 3.11 trong khi runtime khóa có cú pháp yêu cầu Python 3.12. Không ghi số liệu giả; bảng sẽ được cập nhật sau khi chạy bằng Python 3.12 và key được cấp cho nhóm.

| Đề | Phiên bản | Phòng qua | N / A / S / E | Token / lượt | Chi phí | T / T₀ | Điểm |
|---|---|---:|---|---:|---:|---:|---:|
| public_case_1 | Baseline | Chưa đo | Chưa đo | Chưa đo | Chưa đo | N/A | Chưa đo |
| public_case_1 | Hoàn thiện | Chưa đo | Chưa đo | Chưa đo | Chưa đo | N/A | Chưa đo |
| public_case_2 | Hoàn thiện | Chưa đo | Chưa đo | Chưa đo | Chưa đo | N/A | Chưa đo |

## 3. Phân tích hộp đen và giới hạn

Một lỗi đã phát hiện ở bản nền là agent có thể nhìn thấy phần tử ẩn và dùng ref cũ sau khi DOM dựng lại; bản hiện tại lọc opacity và kiểm tra fingerprint trước thao tác. Một tình huống vẫn cần kiểm chứng bằng phiên thật là lỗi mạng sau thanh toán: agent chỉ được đi tiếp khi đối soát đủ năm cột và thấy đúng một dòng PAID.
