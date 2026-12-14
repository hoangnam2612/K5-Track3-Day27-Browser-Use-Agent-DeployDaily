"""Mô-đun [4] — Định tuyến 5 model Gemini, cắt khối `SKILL.md` & bật thị giác kệ ảnh (`harness/agent/router.py`)."""
from __future__ import annotations

import re

from harness.runtime.models_catalog import cheapest_chat_model
from harness.runtime.types import ModelRoute, Snapshot, StepContext

# --- Tên model (đều nằm trong `models_allowed.json`; `gemini-decision-1` KHÔNG BAO GIỜ đặt vào khóa "model")
_TIER1 = "gemini-2.5-flash-lite"   # rẻ nhất: thao tác đơn giản, đọc nhãn, bước chỉ cần bấm
_TIER2 = "gemini-3.1-flash-lite"   # rẻ bậc 2: đọc biểu mẫu / quy chế cần cẩn thận hơn
_TIER3 = "gemini-3.5-flash-lite"   # trung bình: thu ngân, Sổ giao dịch, bàn giao OTP
_TIER4 = "gemini-3.8-flash"        # khá đắt: chỉ khi có cảnh báo lỗi hoặc thất bại liên tiếp
_TIER5 = "gemini-4-hydrogen"       # đắt nhất: chỉ gỡ tình huống thật sự bế tắc
_LITE_LOW_MAX_OUT = 1600           # đủ chỗ cho token suy nghĩ + 1 JSON hành động (xem bước 5 của select_model)

# --- Tên khối `## [CONTEXT: <tên>]` trong harness/SKILL.md
CTX_LOGIN = "tien_sanh"
CTX_SHELF = "muc_luc"
CTX_PRESERVE = "khi_ap"
CTX_CASHIER = "thu_ngan"

_WS = re.compile(r"\s+")
# Tên ảnh của kệ sách chỉ là «Ấn bản vị trí k» — không mô tả màu bìa / họa tiết nên kênh chữ "mù".
_SHELF_MIN_IMAGES = 3
_SHELF_MAX_AVG_NAME_LEN = 40


def _norm(text: str) -> str:
    return _WS.sub(" ", (text or "").replace("khoá", "khóa").replace("Khoá", "Khóa")).strip().casefold()


def _is_visual_shelf(refs: list[dict]) -> bool:
    """Kệ ảnh = nhiều phần tử `role="img"` có tên truy cập ngắn, không mô tả được đặc điểm bìa sách."""
    imgs = [r for r in refs if r.get("role") == "img"]
    if len(imgs) < _SHELF_MIN_IMAGES:
        return False
    avg = sum(len(str(r.get("name") or "")) for r in imgs) / len(imgs)
    return avg <= _SHELF_MAX_AVG_NAME_LEN


_DOOR_LINE_RE = re.compile(r"cửa[^\n]*?(?:sang|đang kh[óo][áa])[^\n]*", re.IGNORECASE)

_KEYWORDS: dict[str, tuple[str, ...]] = {
    "cashier": ("thu ngân", "khay ví", "biên lai", "sổ giao dịch", "tiền cọc", "đặt cọc", "mức cọc", "thanh toán", "tài khoản nhận", "nguồn ví"),
    "preserve": ("bao gói", "quy chế", "hồ sơ ấn bản", "bảo quản", "ngăn tủ", "trạm điều khiển", "kích hoạt", "độ ẩm"),
    "shelf": ("bánh số", "ngăn thẻ", "hộp khóa", "tờ dặn", "ổ khóa", "giá trưng bày", "chốt khóa", "kéo ngăn thẻ", "lưu chiểu", "mục lục", "đèn", "giật dây", "cận cảnh", "bác thủ thư"),
    "login": ("trạm kiểm thẻ", "mật khẩu", "mã thành viên", "thẻ thành viên", "phiếu hẹn", "xác thực vào"),
}


def _signals(snapshot: Snapshot) -> dict[str, int]:
    """Điểm nhận diện từng khu vực, thuần theo nhãn / vai trò / thuộc tính WAI-ARIA (không đếm số phòng).

    Loại bỏ nhãn «Cửa ... sang ... (đang khóa)» để tên phòng kế tiếp không làm lệch khu vực hiện tại.
    """
    refs = [r for r in (snapshot.get("refs") or []) if isinstance(r, dict)]
    non_door_refs = [r for r in refs if not _DOOR_LINE_RE.search(_norm(str(r.get("name") or "")))]
    clean_text = _DOOR_LINE_RE.sub(" ", _norm(str(snapshot.get("text") or "")))
    blob = _norm(" ".join(str(r.get("name") or "") + " " + str(r.get("region") or "") for r in non_door_refs)) + " " + clean_text
    sig = {k: sum(1 for kw in kws if kw in blob) for k, kws in _KEYWORDS.items()}
    if any(r.get("autocomplete") == "one-time-code" for r in refs):
        sig["cashier"] += 5
    if any(r.get("input_type") == "password" for r in refs):
        sig["login"] += 5
    if _is_visual_shelf(refs):
        sig["shelf"] += 5
    return sig


# Thứ tự ưu tiên khi hòa điểm: rủi ro cao trước.
_CONTEXT_BY_SIGNAL = (("cashier", CTX_CASHIER), ("preserve", CTX_PRESERVE), ("shelf", CTX_SHELF), ("login", CTX_LOGIN))


def _pick_context(sig: dict[str, int]) -> str | None:
    best_name, best_score = None, 0
    for key, name in _CONTEXT_BY_SIGNAL:
        if sig.get(key, 0) > best_score:
            best_name, best_score = name, sig[key]
    return best_name


def _has_stamp_or_lock_open(refs: list[dict], ctx: StepContext) -> bool:
    """Đã có mã tem trong bộ nhớ hoặc cận cảnh ổ khóa đang mở -> cần reasoning_effort='low' thay vì 'none'."""
    if any(
        r.get("role") == "button"
        and ("bánh số" in _norm(str(r.get("name") or "")) or "mở chốt" in _norm(str(r.get("name") or "")))
        for r in refs
    ):
        return True
    mem = ctx.get("memory") or {}
    for e in list(mem.get("unverified_hypotheses") or []) + list((mem.get("verified_facts") or {}).values()):
        if isinstance(e, dict) and "stamp" in str(e.get("key") or ""):
            return True
    return False


def _route(model: str, effort: str, max_out: int, ctx_id: str | None, subgoal: str, reason: str,
           *, visual: bool = False) -> ModelRoute:
    return {
        "model": model,
        "reasoning_effort": effort,
        "max_output_tokens": max_out,
        "temperature": 0.0,
        "send_image": False,          # ảnh chụp tốn token; kệ ảnh đã có kênh `gemini-decision-1` riêng
        "use_visual_decision": visual,
        "context_id": ctx_id,
        "subgoal": subgoal,
        "reason": reason,
    }


def select_model(snapshot: Snapshot, ctx: StepContext) -> ModelRoute:
    """Chọn model Gemini từ `harness/runtime/config/models_allowed.json`, khối `context_id` và cờ thị giác `use_visual_decision`.

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k Router   # $0, kiểm định tuyến model & không đếm screen_index

    Cách làm của đội:
      - Nhận diện khu vực CHỈ bằng tín hiệu trên trang (`role="img"` nhiều và tên ngắn, ô `one-time-code`,
        nhãn / vùng chứa, `alerts`) nên đúng dù thứ tự phòng bị đảo và tên đồ vật bị đổi; không bao giờ đọc `screen_index`.
      - Kệ ảnh: bật `use_visual_decision=True` (model chat rẻ nhất chỉ việc phát lệnh `visual_triage_shelf`).
      - Bậc model tăng theo rủi ro: bước đọc / điều hướng -> bậc 1-2; thu ngân & OTP -> bậc 3; có `alerts`
        hoặc lỗi lặp >= 2 -> bậc 4; lỗi lặp >= 5 -> bậc 5.
      - `context_id` cắt `SKILL.md` còn quy tắc chung + đúng 1 khối nên token đầu vào giảm đáng kể.
    """
    refs = [r for r in (snapshot.get("refs") or []) if isinstance(r, dict)]
    has_alert = bool(snapshot.get("alerts"))
    failures = int(ctx.get("consecutive_failures") or 0)
    upgrade_requested = bool(ctx.get("weak_requested_upgrade"))
    sig = _signals(snapshot)
    context_id = _pick_context(sig)
    area = context_id
    has_otp = any(r.get("autocomplete") == "one-time-code" for r in refs)

    # 1) Kệ ảnh nhiều `role="img"` mà tên không mô tả bìa sách -> công cụ thị giác `gemini-decision-1`.
    if _is_visual_shelf(refs):
        if failures >= 4:
            return _route(_TIER4, "low", 1000, CTX_SHELF, "gỡ bế tắc ở khu kệ ảnh / ổ khóa",
                          f"kệ ảnh có {failures} lần lỗi liên tiếp: nâng bậc 4 nhưng giữ use_visual_decision", visual=True)
        if failures >= 2 or has_alert:
            return _route(_TIER3, "low", 800, CTX_SHELF, "gỡ lỗi / cảnh báo ở khu kệ ảnh / ổ khóa",
                          f"kệ ảnh có cảnh báo hoặc {failures} lần lỗi: nâng bậc 3 nhưng giữ use_visual_decision", visual=True)
        if _has_stamp_or_lock_open(refs, ctx):
            return _route(_TIER2, "low", 800, CTX_SHELF, "ghép manh mối và mở ổ khóa",
                          "đã có mã tem hoặc đang mở ổ khóa: dùng 3.1-flash-lite nhanh & chính xác hơn 2.5-flash-lite low", visual=True)
        return _route(_TIER1, "none", 800, CTX_SHELF, "đọc kệ ảnh bằng công cụ thị giác",
                      "kệ ảnh có nhiều role=img tên ngắn: bật use_visual_decision", visual=True)

    # 2) Lỗi lặp lại / yêu cầu nâng bậc: leo thang dần, bậc cao nhất chỉ khi thật sự bế tắc.
    if failures >= 5:
        return _route(_TIER5, "medium", 1200, context_id, "gỡ bế tắc", f"lỗi liên tiếp {failures} lần")
    if failures >= 2 or (upgrade_requested and failures >= 1):
        return _route(_TIER4, "medium", 1000, context_id, "gỡ lỗi sau thất bại liên tiếp",
                      f"nâng bậc: {failures} lần lỗi liên tiếp")

    # 3) Quầy thu ngân (tiền, Sổ giao dịch, OTP): bước rủi ro cao nhất.
    if area == CTX_CASHIER:
        if has_otp:
            return _route(_TIER1, "none", 400, context_id, "bàn giao OTP cho chủ thẻ",
                          "đã thấy ô one-time-code: chỉ cần dừng lại và bàn giao")
        if has_alert:
            return _route(_TIER4, "low", 1000, context_id, "xử lý cảnh báo sau khi thanh toán",
                          "có role=alert ở quầy thu ngân: cần suy luận đối soát")
        return _route(_TIER3, "low", 800, context_id, "điền biểu mẫu thu ngân từ dữ kiện đã xác thực",
                      "bước tiền bạc: dùng model cân bằng")

    # 4) Quy chế bảo quản / điều khiển động: cần đọc kỹ 2 văn bản và so khớp điều kiện.
    if area == CTX_PRESERVE:
        return _route(_TIER3 if has_alert else _TIER2, "low", 800, context_id, "đọc hồ sơ & quy chế rồi chọn thiết lập",
                      "suy luận so khớp quy chế")

    # 5) Đăng nhập fallback / mục lục / điều hướng: dùng `3.1-flash-lite` (low, 800) thay vì `2.5-flash-lite` (low, 1600)
    # vì đo hộp đen cho thấy `3.1-flash-lite` nhanh hơn gấp đôi (2,06s so với 4,50s), ít token suy nghĩ hơn 5x (130 so với 713)
    # và suy luận ở phòng mục lục ổn định hơn hẳn trong khi vẫn giữ chi phí dưới ngưỡng thưởng 0,5×T₀.
    if area == CTX_LOGIN:
        return _route(_TIER3 if has_alert else _TIER2, "low", 800, context_id, "điền biểu mẫu đăng nhập theo nhãn",
                      "biểu mẫu đăng nhập đổi cấu trúc: dùng 3.1-flash-lite nhanh & chính xác")
    if area == CTX_SHELF:
        return _route(_TIER3 if has_alert else _TIER2, "low", 800, context_id, "thu thập manh mối và bật nguồn sáng kệ ảnh",
                      "phòng mục lục: dùng 3.1-flash-lite nhanh & tránh lặp")
    return _route(cheapest_chat_model() if not has_alert else _TIER2, "low", _LITE_LOW_MAX_OUT, context_id,
                  "đọc nhãn và thao tác đồ vật", "bước đơn giản ưu tiên model nhẹ")
