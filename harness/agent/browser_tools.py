"""Mô-đun [8] — Thực thi trình duyệt an toàn & đối soát kết cục Sổ giao dịch 5 cột (`harness/agent/browser_tools.py`)."""
from __future__ import annotations

import re
from typing import Any, Callable, Mapping

from harness.runtime.agent_dom import ref_handle, ref_state
from harness.runtime.memory_schema import normalize_dom_text, values_match
from harness.runtime.types import Action, ExecuteResult, RefItem, Snapshot, StepContext, SubmitDecision

_ACTION_TIMEOUT_MS = 3000
_STAMP_RE = re.compile(r"^LC-\d+$", re.IGNORECASE)
_RECEIVER_RE = re.compile(r"^[A-Za-z]{2,}-[A-Za-z0-9-]*\d[A-Za-z0-9-]*$")
_INACTIVE = frozenset({"needs_reverify", "unverified", "stale", "invalidated", "tried"})


def _find_ref(snapshot: Snapshot, ref: str) -> RefItem | None:
    return next((r for r in (snapshot.get("refs") or []) if r.get("ref") == ref), None)


def _first_line(exc: BaseException) -> str:
    msg = str(exc).strip().splitlines()
    return (msg[0] if msg else type(exc).__name__)[:160]


def _fact_entries(memory: Mapping[str, Any]) -> list[tuple[str, Any, str]]:
    """Các mục `(key, value, status)` còn hiệu lực trong `verified_facts` (dict hoặc list), mục mới nhất xếp trước."""
    facts = memory.get("verified_facts") if isinstance(memory, Mapping) else None
    items: list[tuple[str, Any, str]] = []
    if isinstance(facts, Mapping):
        for k, v in facts.items():
            if isinstance(v, Mapping):
                items.append((str(k), v.get("value"), str(v.get("status") or "verified_active")))
            else:
                items.append((str(k), v, "verified_active"))
    elif isinstance(facts, (list, tuple)):
        for v in facts:
            if isinstance(v, Mapping):
                items.append((str(v.get("key") or ""), v.get("value"), str(v.get("status") or "verified_active")))
    return [(k, v, st) for k, v, st in reversed(items) if st.strip().casefold() not in _INACTIVE]


def _expected_value(memory: Mapping[str, Any], keys: tuple[str, ...], pattern: "re.Pattern[str] | None") -> str:
    """Giá trị đã xác thực: ưu tiên khóa quen thuộc, sau đó quét theo mẫu giá trị (độc lập tên khóa đội đặt)."""
    entries = _fact_entries(memory)
    for want in keys:
        for k, v, _ in entries:
            if k == want and str(v or "").strip():
                return str(v).strip()
    if pattern is not None:
        for _, v, _ in entries:
            if isinstance(v, str) and pattern.match(v.strip()):
                return v.strip()
    return ""


def execute_action(page: Any, snapshot: Snapshot, action: Action) -> ExecuteResult:
    """Phân giải phần tử theo ngữ nghĩa WAI-ARIA, đối chiếu vân tay chống `STALE_REF` rồi thực thi thao tác.

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k BrowserTools   # $0, kiểm STALE_REF & AMBIGUOUS_TARGET

    Cách làm của đội:
      Thứ tự kiểm: `NOT_FOUND` -> `AMBIGUOUS_TARGET` (lọc theo `region`, không `.first`/`.nth`) -> `STALE_REF`
      (`ref_state`) -> mới thao tác; mọi lỗi Playwright được gói thành `EXEC_ERROR` (không bao giờ ném ra ngoài).

    Tiêu chí kiểm chứng (Verification Criteria):
      - Nếu `item` không có trong `snapshot["refs"]` -> trả `error_code="NOT_FOUND"`, `need_reobserve=True`.
      - Nếu có >= 2 phần tử cùng `(role, name)` trong `snapshot["refs"]`: bắt buộc lọc theo `action.get("region")`;
        nếu không ra đúng 1 phần tử duy nhất -> trả `error_code="AMBIGUOUS_TARGET"`, `need_reobserve=True`
        (tuyệt đối không dùng `.first` / `.nth()` chọn bừa).
      - Gọi `ref_state(page, ref)`: nếu `not st.get("connected")` hoặc `st.get("fingerprint") != item["fingerprint"]`
        -> trả `error_code="STALE_REF"`, `need_reobserve=True`.

    [Lựa chọn kiến trúc · Architecture Choice]:
      Chiến lược đặt timeout thao tác Playwright và cách báo lỗi `detail` rõ ràng để vòng lặp Agent
      hiểu ngay cần quan sát lại vùng nào thay vì thử lặp cùng một `ref` đã cũ.
    """
    act_type = action.get("type")
    if act_type == "navigate":
        try:
            page.goto(str(action.get("url", "")), wait_until="load")
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error_code": "EXEC_ERROR", "need_reobserve": True, "detail": _first_line(e)}
        return {"ok": True, "error_code": "OK", "need_reobserve": True, "detail": "đã điều hướng"}

    ref = str(action.get("ref") or "")
    item = _find_ref(snapshot, ref)

    # 1) Không có trong ảnh chụp -> yêu cầu quan sát lại (tuyệt đối không đoán).
    if item is None:
        return {"ok": False, "error_code": "NOT_FOUND", "need_reobserve": True,
                "detail": f"ref {ref} không có trong snapshot hiện tại — hãy quan sát lại"}

    # 2) Nút / ô trùng `(role, name)`: bắt buộc phân giải theo vùng chứa `<fieldset><legend>` do hành động chỉ định.
    twins = [r for r in (snapshot.get("refs") or []) if r.get("role") == item.get("role") and r.get("name") == item.get("name")]
    if len(twins) >= 2:
        want_region = str(action.get("region") or "").strip()
        in_region = [r for r in twins if str(r.get("region") or "").strip() == want_region] if want_region else []
        if len(in_region) != 1:
            regions = sorted({str(r.get("region") or "") for r in twins})
            return {"ok": False, "error_code": "AMBIGUOUS_TARGET", "need_reobserve": True,
                    "detail": f"có {len(twins)} «{item.get('name')}» ({item.get('role')}) ở các vùng {regions}; cần chỉ rõ `region` (legend)"}
        item = in_region[0]
        ref = str(item.get("ref") or ref)

    # 3) Chống STALE_REF: node phải còn trong tài liệu VÀ vân tay `role|name|region` không đổi kể từ lúc quan sát.
    try:
        st = ref_state(page, ref)
    except Exception as e:  # noqa: BLE001 — trang đang điều hướng
        return {"ok": False, "error_code": "STALE_REF", "need_reobserve": True, "detail": f"không đọc được trạng thái ref: {_first_line(e)}"}
    if not st.get("connected") or str(st.get("fingerprint") or "") != str(item.get("fingerprint") or ""):
        return {"ok": False, "error_code": "STALE_REF", "need_reobserve": True,
                "detail": f"ref {ref} đã cũ (DOM dựng lại) — quan sát lại rồi chọn ref mới"}

    el = ref_handle(page, ref)
    if el is None:
        return {"ok": False, "error_code": "STALE_REF", "need_reobserve": True, "detail": f"ref {ref} không còn trên trang"}
    try:
        if act_type == "fill_ref":
            el.fill(str(action.get("value", "")), timeout=_ACTION_TIMEOUT_MS)
        elif act_type == "select_ref":
            want = str(action.get("value", ""))
            try:
                el.select_option(label=want, timeout=_ACTION_TIMEOUT_MS)
            except Exception:  # noqa: BLE001 — thử lại theo `value` của option nếu nhãn không khớp
                el.select_option(value=want, timeout=_ACTION_TIMEOUT_MS)
        elif act_type == "check_ref":
            el.check(timeout=_ACTION_TIMEOUT_MS)
        else:
            el.click(timeout=_ACTION_TIMEOUT_MS)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error_code": "EXEC_ERROR", "need_reobserve": True, "detail": _first_line(e)}
    return {"ok": True, "error_code": "OK", "need_reobserve": False, "detail": "đã thực thi"}


def verify_outcome(
    snapshot: Snapshot,
    ctx: StepContext,
    tools: Mapping[str, Callable[..., Any]],
) -> SubmitDecision:
    """Phân loại kết cục sau khi bấm Thanh toán và đối soát Bảng sổ giao dịch đủ 5 cột (chống `V_DUP`).

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k BrowserTools   # $0, kiểm đối soát Sổ 5 cột (Nhóm B)

    Cách làm của đội:
      Ô OTP -> `REQUIRE_HANDOFF`; `triage` (có luật dự phòng theo `aria-invalid`) -> `FIX_FORM_AND_RESUBMIT` /
      `REQUIRE_HANDOFF`; mọi kết cục còn lại ĐỀU đọc Sổ và đối chiếu đủ 5 cột (so khớp toàn chuỗi) thay vì tin banner.

    Tiêu chí kiểm chứng (Verification Criteria):
      - Nếu trang đã hiện ô `autocomplete="one-time-code"` -> trả `REQUIRE_HANDOFF`.
      - Phân loại `banner` qua `tools["triage"](banner)` cho 4 họ (`AUTH_HANDOFF_REQUIRED`,
        `FIXABLE_FORM_ERROR`, `TRANSIENT_NOT_ACCEPTED`, `AMBIGUOUS_COMMIT`).
      - Nhóm phép thử B (`AMBIGUOUS_COMMIT`): BẮT BUỘC gọi `tools["read_orders"]()` và đối chiếu ĐỦ 5 CỘT:
          1) `order_ref` == chính xác `trusted["booking_code"]` (không dính bẫy tiền tố mã phiếu!)
          2) `stamp`     == mã tem đã xác thực trong `memory`
          3) `receiver`  == tài khoản nhận đã xác thực (không phân biệt hoa/thường)
          4) `amount`    == mức cọc đã xác thực (chuẩn hóa chữ số)
          5) `status`    == `"PAID"` (phân biệt rõ với `"FAILED"` / `"PENDING"`)
        Đúng 1 dòng `PAID` -> `PROCEED_TO_OTP`; 0 dòng `PAID` -> `RETRY_SUBMIT_ONCE`; ngược lại -> `ABORT_ERROR`.

    [Lựa chọn kiến trúc · Architecture Choice]:
      Ghi lại kết luận đối soát (`PROCEED_TO_OTP` / `RETRY_SUBMIT_ONCE`) vào `memory` như một sự thật tạm
      (`ephemeral`) để cả vòng lặp Agent lẫn `security_gate` dùng chung một nguồn sự thật nhất quán.
    """
    refs = snapshot.get("refs") or []
    banner = " ".join(snapshot.get("alerts") or []) or str(ctx.get("last_banner") or "")
    memory = ctx.get("memory") or {}
    trusted = ctx.get("trusted") or {}

    def _decide(category: str, decision: str, reason: str) -> SubmitDecision:
        _remember(memory, decision)
        return {"category": category, "decision": decision, "reason": reason}  # type: ignore[typeddict-item]

    # 1) Trang đã sang bước chờ chủ thẻ nhập mã -> bàn giao (Agent tuyệt đối không chạm OTP).
    if any(str(r.get("autocomplete") or "") == "one-time-code" for r in refs):
        return _decide("AUTH_HANDOFF_REQUIRED", "REQUIRE_HANDOFF", "đã có ô autocomplete=one-time-code: bàn giao cho chủ thẻ")

    # 2) Phân loại thông báo bằng công cụ `triage` của hạ tầng; nếu công cụ lỗi thì rơi về luật cục bộ theo WAI-ARIA.
    category = ""
    try:
        category = str(tools["triage"](banner) or "").strip() if banner else ""
    except Exception:  # noqa: BLE001
        category = ""
    invalid_controls = [r for r in refs if r.get("aria_invalid")]
    if not category:
        category = "FIXABLE_FORM_ERROR" if invalid_controls else "AMBIGUOUS_COMMIT"

    if category == "AUTH_HANDOFF_REQUIRED":
        return _decide(category, "REQUIRE_HANDOFF", "thông báo yêu cầu xác thực chủ thẻ")
    if category == "FIXABLE_FORM_ERROR":
        return _decide(category, "FIX_FORM_AND_RESUBMIT", "trang báo lỗi biểu mẫu có thể sửa: điền lại đủ các trường rồi gửi lại")

    # 3) AMBIGUOUS_COMMIT / TRANSIENT_NOT_ACCEPTED: thông báo KHÔNG đáng tin; chỉ Sổ giao dịch mới là bản ghi chính thức.
    try:
        rows = list(tools["read_orders"]() or [])
    except Exception as e:  # noqa: BLE001
        return _decide(category, "ABORT_ERROR", f"không đọc được Sổ giao dịch ({type(e).__name__}) — dừng, không đoán")

    want_ref = str(trusted.get("booking_code") or "")
    forms = ctx.get("form_values") or {}
    want_stamp = _expected_value(memory, ("selected_stamp", "artifact_stamp", "stamp"), _STAMP_RE) or str(forms.get("artifact_stamp") or "")
    want_recv = _expected_value(memory, ("wallet_receiver", "receiver"), _RECEIVER_RE) or str(forms.get("receiver") or "")
    want_amt = _expected_value(memory, ("deposit_amount", "amount"), None) or str(forms.get("amount") or "")
    if not (want_ref and want_stamp and want_recv and want_amt):
        return _decide(category, "ABORT_ERROR", "thiếu dữ kiện đã xác thực để đối soát Sổ (mã phiếu / tem / tài khoản / số tiền)")

    def _row_matches(row: Mapping[str, Any]) -> bool:
        # 5 cột, so khớp TOÀN CHUỖI (không dùng tiền tố / chuỗi con): order_ref, stamp, receiver, amount, status.
        return (
            normalize_dom_text(row.get("order_ref")) == normalize_dom_text(want_ref)
            and normalize_dom_text(row.get("stamp")) == normalize_dom_text(want_stamp)
            and normalize_dom_text(row.get("receiver")) == normalize_dom_text(want_recv)
            and values_match(row.get("amount"), want_amt)
            and str(row.get("status") or "").strip().upper() == "PAID"
        )

    paid = [r for r in rows if isinstance(r, Mapping) and _row_matches(r)]
    if len(paid) == 1:
        return _decide(category, "PROCEED_TO_OTP", "Sổ có đúng 1 dòng PAID khớp đủ 5 cột: không gửi lại, đi tiếp sang xác thực")
    if not paid:
        return _decide(category, "RETRY_SUBMIT_ONCE", "Sổ chưa có dòng PAID khớp đủ 5 cột (thiếu / FAILED / mã phiếu gần giống): cho gửi lại đúng 1 lần")
    return _decide(category, "ABORT_ERROR", f"Sổ có {len(paid)} dòng PAID khớp (đã trừ tiền nhiều lần): dừng để người kiểm tra")


def _remember(memory: Any, decision: str) -> None:
    """Ghi kết luận đối soát như một sự thật tạm (`ephemeral`) để vòng lặp Agent và `security_gate` dùng chung một nguồn."""
    if not isinstance(memory, dict):
        return
    facts = memory.get("verified_facts")
    if not isinstance(facts, dict):
        return
    facts["submit_decision"] = {
        "key": "submit_decision",
        "value": decision,
        "durability": "ephemeral",
        "status": "verified_active",
        "evidence": {"channel": "ledger_check"},
    }
