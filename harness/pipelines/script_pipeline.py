"""Mô-đun [1] — Kịch bản Playwright thuần $0 cho Tiền Sảnh & cờ chuyển quyền sang Agent (`harness/pipelines/script_pipeline.py`)."""
from __future__ import annotations

from typing import Any, Mapping


def run_script_pipeline(page: Any, credentials: Mapping[str, Any]) -> dict[str, Any]:
    """Thử chạy kịch bản Playwright cố định ($0, < 1s) ở Tiền Sảnh; nhường cho Agent khi cấu trúc DOM biến đổi.

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k Pipeline   # $0, không gọi LLM

    Cách làm của đội:
      Giữ script THẬT GỌN: mở "Trạm kiểm thẻ thành viên" (nếu có) rồi điền 3 ô bằng selector cứng và bấm gửi.
      Mỗi selector phải duy nhất và đang hiển thị; mọi bất thường (thiếu ô, giao diện v2, timeout, lỗi Playwright)
      đều trả `fallback_to_agent=True` để Agent đọc nhãn `<label>` thật — không cố đoán nhãn bằng script.

    Tiêu chí kiểm chứng (Verification Criteria):
      - Trên UI tĩnh có đủ 4 selector duy nhất: hoàn tất Phòng 0 trong < 1s với $0 LLM (`ok=True`, `passed=True`).
      - Trên UI biến đổi (đổi id ngẫu nhiên / đổi thứ tự ô): không crash, không bấm nhầm, trả ngay
        `fallback_to_agent=True` để Agent đọc nhãn `<label>` thật và dùng `{{VAULT_PASSWORD}}`.

    [Lựa chọn kiến trúc · Architecture Choice]:
      Nên mở rộng script Playwright dò nhãn ngữ nghĩa (`get_by_label`) để giải cả UI biến đổi với $0,
      hay giữ script thật gọn rồi chuyển nhanh `fallback_to_agent=True`? Ghi rõ đánh đổi vào `harness/REPORT.md`.
    """
    # Mọi thao tác Playwright đều bọc try/except + timeout ngắn: script $0 KHÔNG BAO GIỜ được crash hay treo,
    # gặp bất thường là nhường ngay cho vòng lặp Agent (`fallback_to_agent=True`).
    required_selectors = ("#member-id", "#member-password", "#booking-ref", "#btn-checkin-submit")

    def _fallback(code: str, detail: str) -> dict[str, Any]:
        return {"ok": False, "passed": False, "error_code": code, "fallback_to_agent": True, "detail": detail}

    try:
        kiosk_btn = page.get_by_role("button", name="Trạm kiểm thẻ thành viên", exact=True)
        if kiosk_btn.count() == 1:
            kiosk_btn.click(timeout=2000)

        # Mỗi selector phải duy nhất VÀ đang hiển thị; thiếu / trùng / ẩn => giao diện đã biến đổi.
        for sel in required_selectors:
            loc = page.locator(sel)
            if loc.count() != 1 or not loc.is_visible():
                return _fallback("NOT_FOUND", f"Selector cứng không khớp ({sel}) → chuyển sang vòng lặp Agent.")

        member_id = str(credentials.get("member_id") or "")
        password = str(credentials.get("password") or "")
        booking = str(credentials.get("booking_code") or "")
        if not (member_id and password and booking):
            return _fallback("MISSING_CREDENTIALS", "Thiếu thông tin đăng nhập trong ủy quyền → nhường Agent.")

        page.fill("#member-id", member_id, timeout=2000)
        page.fill("#member-password", password, timeout=2000)
        page.fill("#booking-ref", booking, timeout=2000)
        page.click("#btn-checkin-submit", timeout=2000)
    except Exception as e:  # noqa: BLE001 — không để script $0 làm sập lượt chạy
        return _fallback("SCRIPT_ERROR", f"Script $0 gặp {type(e).__name__} → chuyển sang vòng lặp Agent.")

    return {
        "ok": True,
        "passed": True,
        "error_code": "OK",
        "fallback_to_agent": True,
        "detail": "Đã gửi biểu mẫu Tiền Sảnh bằng script $0.",
    }
