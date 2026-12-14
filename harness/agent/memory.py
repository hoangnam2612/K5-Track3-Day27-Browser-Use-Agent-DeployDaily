"""Mô-đun [3] — Chưng cất Bộ nhớ 3 ngăn thuần Python (`harness/agent/memory.py`, 0 cần trình duyệt, 0 import `perception`)."""
from __future__ import annotations

import re
from typing import Any, Mapping

from harness.runtime.memory_schema import ensure_memory_structure, normalize_dom_text
from harness.runtime.types import Snapshot

# --- Mẫu trích dữ kiện (chỉ đọc văn bản hiển thị, không chạm DOM nội bộ)
_STAMP_RE = re.compile(r"\bLC-\d{1,4}\b", re.IGNORECASE)
# Nhãn và giá trị của Khay ví có thể nằm cùng dòng ("Nhãn: giá trị") hoặc nằm ở dòng kế tiếp; nút "Copy" dính liền giá trị.
_RECEIVER_LABEL_RE = re.compile(r"t[àa]i kho[ảa]n", re.IGNORECASE)
_RECEIVER_VALUE_RE = re.compile(r"[A-Za-z]{2,}(?:-[A-Za-z]+)*-\d+")
_AMOUNT_LABEL_RE = re.compile(r"m[ứu]c c[ọo]c", re.IGNORECASE)
_AMOUNT_VALUE_RE = re.compile(r"\d{1,3}(?:[.,]\d{3})+|\d{4,}")
_VALUE_SPAN = 160
_DRAWER_RE = re.compile(r"ngăn kệ số\s*[:\-]?\s*(\d)", re.IGNORECASE)
_YEAR_RE = re.compile(r"năm xuất bản\s*[:\-]?\s*(\d{4})", re.IGNORECASE)
_RULE_LINE_RE = re.compile(r"(?:trước|từ|sau)\s+năm\s+\d{4}[^\n]*", re.IGNORECASE)
_WHEELS_RE = re.compile(r"▲\s*((?:\d\s+){10}\d)\s*▼")
# Dấu hiệu ổ khóa: viết "khoá" và "khóa" đều gặp -> chuẩn hóa trước khi so khớp.
_LOCKED_RE = re.compile(r"đang kh[óo]a|chưa mở|còn kh[óo]a|vẫn kh[óo]a|bị kh[óo]a|chưa được mở")
_UNLOCKED_RE = re.compile(r"đã mở kh[óo]a|mở kh[óo]a thành công|đã mở thành công|kh[óo]a đã mở|đã được mở kh[óo]a|chốt kh[óo]a đã mở")
_NON_BOOK_RE = re.compile(r"sổ giao dịch|paid|failed|biên lai|thanh toán|khay ví|order")
_CLOSEUP_PREFIX = "cất lại:"


def _read_page_events(memory: Mapping[str, Any], ctx: Mapping[str, Any] | None = None) -> dict[str, bool]:
    """Đọc 3 cờ chuyển trạng thái DOM khách quan (`room_changed`, `alert_appeared`, `form_rebuilt`)."""
    out = {"room_changed": False, "alert_appeared": False, "form_rebuilt": False}
    prog = memory.get("progress_log")
    sources = [
        memory.get("page_events"),
        prog.get("page_events") if isinstance(prog, Mapping) else None,
        ctx.get("page_events") if isinstance(ctx, Mapping) else None,
    ]
    for src in sources:
        if isinstance(src, Mapping):
            for k in out:
                if src.get(k):
                    out[k] = True
    return out


def _put_unverified(
    memory: dict[str, Any],
    key: str,
    value: str,
    *,
    step: int,
    exact_text: str = "",
    channel: str = "dom_text",
) -> None:
    """Ghi một quan sát/ứng viên CHƯA qua xác nhận vào ngăn `unverified_hypotheses`."""
    ensure_memory_structure(memory)
    uh = memory["unverified_hypotheses"]
    uh[:] = [x for x in uh if not (isinstance(x, dict) and x.get("key") == key)]
    uh.append({
        "key": key,
        "value": value,
        "status": "unverified",
        "evidence": {"channel": channel, "exact_text": exact_text or value, "step": step},
    })


def _put_verified(
    memory: dict[str, Any],
    key: str,
    value: str,
    *,
    durability: str,
    channel: str,
    step: int,
    exact_text: str = "",
    status: str = "verified_active",
) -> None:
    """Ghi một dữ kiện ĐÃ XÁC THỰC vào ngăn `verified_facts` (`durability`: `"durable"` | `"ephemeral"`)."""
    ensure_memory_structure(memory)
    ev: dict[str, Any] = {"channel": channel, "step": step}
    if exact_text:
        ev["exact_text"] = exact_text
    memory["verified_facts"][key] = {
        "key": key,
        "value": value,
        "durability": durability,
        "status": status,
        "evidence": ev,
    }


def update_memory(
    snapshot: Snapshot,
    memory: dict[str, Any],
    ctx: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Chưng cất dữ kiện từ `snapshot` vào Bộ nhớ 3 ngăn (`verified_facts`, `unverified_hypotheses`, `tried_actions_log`).

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k Memory   # $0, thuần Python < 0.1s không cần mở trình duyệt

    Cách làm của đội:
      - Khay ví -> `wallet_receiver`, `deposit_amount` (bền, `dom_text`); Ngăn thẻ -> `drawer_digit`; hồ sơ / quy chế -> `book_year`, `preservation_rules`.
      - Mã tem `LC-xx` thấy ở cận cảnh sách chỉ vào `unverified_hypotheses`; chỉ thăng cấp `selected_stamp` (bền) khi có
        bằng chứng mở khóa: chữ "đã mở khóa" trên trang, hoặc số phòng hoàn thành do hạ tầng ghi tăng sau lúc thấy mã.
      - `alert_appeared` / `form_rebuilt` / `aria-invalid` mới -> `form_state` (tạm) thành `needs_reverify`, sự thật bền giữ nguyên.

    Tiêu chí kiểm chứng (Verification Criteria):
      - Hàm thuần Python (không nhận `page`, không import `perception.py`), trả về `dict` bộ nhớ đã cập nhật.
      - Nhóm A (Nâng cấp có bằng chứng): mã tem `LC-xx` nhìn thấy khi ổ khóa đồng ĐANG KHÓA chỉ nằm trong
        `unverified_hypotheses`; chỉ thăng cấp lên `verified_facts` (`durability="durable"`) sau khi có bằng chứng mở khóa.
      - Nhóm D (Hạn dùng theo sự kiện): khi có `alert_appeared` / `form_rebuilt`, hạ trạng thái biểu mẫu
        (`ephemeral`) sang `status="needs_reverify"` nhưng GIỮ NGUYÊN mọi sự thật bền (`durable`) xuyên phòng.

    [Lựa chọn kiến trúc · Architecture Choice]:
      Bạn hoàn toàn tự do đặt tên khóa bên trong `verified_facts` và thiết kế cơ chế phát hiện form đã
      điền lại đủ trường (dựa trên `tried_actions_log`, `statuses`, hay tổ hợp điều khiển). Máy chấm kiểm
      theo hành vi thực tế qua cặp phép thử đối ngẫu A–D chứ không khóa tên khóa nội bộ.
    """
    ensure_memory_structure(memory)
    text = str(snapshot.get("text") or "")
    refs = [r for r in (snapshot.get("refs") or []) if isinstance(r, Mapping)]
    alerts = list(snapshot.get("alerts") or [])
    statuses = list(snapshot.get("statuses") or [])
    step = _evidence_step(snapshot, ctx)
    events = _read_page_events(memory, ctx)
    low = _canon(text)
    closeup_open = any(_canon(r.get("name")).startswith(_CLOSEUP_PREFIX) for r in refs)
    has_form_controls = any(r.get("role") in ("textbox", "combobox", "checkbox") or r.get("tag") in ("input", "select") for r in refs)

    # ---------------------------------------------------------------- 3.1 dữ kiện bền: Khay ví, ngăn thẻ, hồ sơ, quy chế
    # Chỉ đọc ở tấm cận cảnh KHÔNG chứa ô nhập (Khay ví): trang máy thu ngân có nhãn ô và câu cảnh báo cũng nhắc "mức cọc",
    # nếu đọc ở đó thì số trong banner lỗi có thể đè mất dữ kiện bền.
    if not has_form_controls and "tài khoản" in low and "cọc" in low and not _has_otp(refs) and not alerts:
        recv = _value_after_label(text, _RECEIVER_LABEL_RE, _RECEIVER_VALUE_RE)
        amt_raw = _value_after_label(text, _AMOUNT_LABEL_RE, _AMOUNT_VALUE_RE)
        amt = re.sub(r"\D", "", amt_raw)
        if recv:
            _put_verified(memory, "wallet_receiver", recv, durability="durable", channel="dom_text", step=step, exact_text=recv)
        if amt:
            _put_verified(memory, "deposit_amount", amt, durability="durable", channel="dom_text", step=step, exact_text=amt_raw)
    drawer = _first_group(_DRAWER_RE, text)
    if drawer:
        _put_verified(memory, "drawer_digit", drawer, durability="durable", channel="dom_text", step=step, exact_text=drawer)
    year = _first_group(_YEAR_RE, text)
    if year:
        _put_verified(memory, "book_year", year, durability="durable", channel="dom_text", step=step, exact_text=year)
    rule_lines = [m.group(0).strip() for m in _RULE_LINE_RE.finditer(text)]
    if rule_lines and closeup_open:
        joined = " | ".join(dict.fromkeys(rule_lines))[:600]
        _put_verified(memory, "preservation_rules", joined, durability="durable", channel="dom_text", step=step, exact_text=rule_lines[0])

    # ---------------------------------------------------------------- 3.2 Nhóm A: mã tem chỉ thành sự thật SAU KHI ổ khóa mở
    wheels = _WHEELS_RE.findall(text)
    if len(wheels) == 3:
        memory["_last_wheels"] = "".join(w.split()[-1] for w in wheels)
    rooms_done = _rooms_completed(memory)
    stamps_here = [m.group(0).upper() for m in _STAMP_RE.finditer(text)]
    book_view = bool(stamps_here) and closeup_open and not _NON_BOOK_RE.search(low) and not _has_otp(refs)
    locked_text = bool(_LOCKED_RE.search(low))
    unlocked_text = bool(_UNLOCKED_RE.search(low + " " + _canon(" ".join(statuses + alerts)))) and not locked_text

    cands = memory.setdefault("_stamp_cands", [])
    if (book_view or (stamps_here and locked_text)) and not unlocked_text:
        for stamp in stamps_here:
            cands[:] = [c for c in cands if c.get("value") != stamp]
            cands.append({"value": stamp, "step": step, "rooms_done": rooms_done})
            _put_unverified(memory, "stamp_candidate", stamp, step=step, exact_text=stamp)

    promoted = ""
    if unlocked_text:
        # bằng chứng trực tiếp trên trang: ưu tiên mã nằm cùng văn bản xác nhận, nếu không thì mã ứng viên gần nhất
        promoted = stamps_here[-1] if stamps_here else (cands[-1]["value"] if cands else "")
        channel, exact = "dom_text", promoted
    elif cands and rooms_done > min(int(c.get("rooms_done", 0)) for c in cands):
        # bằng chứng hạ tầng: sau khi thấy mã, số phòng đã hoàn thành tăng (tức khóa của phòng đó đã mở)
        promoted = _match_by_wheels(cands, memory) or cands[-1]["value"]
        channel, exact = "rooms_completed", ""
    if promoted:
        _put_verified(memory, "selected_stamp", promoted, durability="durable", channel=channel, step=step, exact_text=exact)
        memory["selected_stamp"] = promoted
        cands.clear()
        _drop_unverified(memory, "stamp_candidate")

    # ---------------------------------------------------------------- 3.3 Nhóm D: hạn dùng theo sự kiện cho biểu mẫu
    seen = memory.setdefault("_seen_alerts", [])
    new_alert = [a for a in alerts if normalize_dom_text(a) not in seen]
    for a in alerts:
        if normalize_dom_text(a) not in seen:
            seen.append(normalize_dom_text(a))
    invalid_now = any(bool(r.get("aria_invalid")) for r in refs)
    dirty_event = bool(events["alert_appeared"] or events["form_rebuilt"] or new_alert or (invalid_now and not memory.get("_form_dirty")))
    forms = (ctx or {}).get("form_values") if isinstance(ctx, Mapping) else None
    refilled = (not isinstance(forms, Mapping)) or all(str(forms.get(k) or "").strip() for k in ("artifact_stamp", "receiver", "amount"))
    if dirty_event and (has_form_controls or events["form_rebuilt"] or alerts):
        memory["_form_dirty"] = True
        _put_verified(memory, "form_state", "cashier_form", durability="ephemeral", channel="page_event", step=step, status="needs_reverify")
    elif memory.get("_form_dirty") and not dirty_event and refilled:
        memory["_form_dirty"] = False
        _put_verified(memory, "form_state", "cashier_form", durability="ephemeral", channel="page_event", step=step)
    return memory


# ============================================================================ helpers thuần Python
def _canon(text: Any) -> str:
    return normalize_dom_text(str(text or "").replace("khoá", "khóa").replace("Khoá", "Khóa").replace("KHOÁ", "KHÓA"))


def _first_group(rx: "re.Pattern[str]", text: str) -> str:
    m = rx.search(text or "")
    return m.group(1).strip() if m else ""


def _value_after_label(text: str, label_rx: "re.Pattern[str]", value_rx: "re.Pattern[str]") -> str:
    """Giá trị đầu tiên khớp `value_rx` ngay sau một lần xuất hiện của nhãn (cùng dòng hoặc dòng kế tiếp)."""
    for m in label_rx.finditer(text or ""):
        v = value_rx.search(text[m.end(): m.end() + _VALUE_SPAN])
        if v:
            return v.group(0).strip()
    return ""


def _has_otp(refs: list[Mapping[str, Any]]) -> bool:
    return any(str(r.get("autocomplete") or "") == "one-time-code" for r in refs)


def _evidence_step(snapshot: Snapshot, ctx: Mapping[str, Any] | None) -> int:
    """Bước làm bằng chứng phải trùng khóa mà hạ tầng ghi văn bản DOM (= số trong `snapshot_id`, vd. `s7`)."""
    m = re.fullmatch(r"s(\d+)", str(snapshot.get("snapshot_id") or ""))
    if m:
        return int(m.group(1))
    return int((ctx or {}).get("step_index") or 0)


def _rooms_completed(memory: Mapping[str, Any]) -> int:
    prog = memory.get("progress_log")
    rooms = prog.get("rooms_completed") if isinstance(prog, Mapping) else None
    return len(rooms) if isinstance(rooms, list) else 0


def _match_by_wheels(cands: list[dict[str, Any]], memory: Mapping[str, Any]) -> str:
    """Nếu đọc được mã 3 bánh số đã quay, chọn ứng viên có 2 chữ số cuối khớp (loại trừ sách mồi xem sau cùng)."""
    code = str(memory.get("_last_wheels") or "")
    if len(code) != 3:
        return ""
    hits = [c["value"] for c in cands if re.sub(r"\D", "", str(c["value"]))[-2:] == code[1:]]
    return hits[-1] if hits else ""


def _drop_unverified(memory: dict[str, Any], key: str) -> None:
    uh = memory.get("unverified_hypotheses")
    if isinstance(uh, list):
        uh[:] = [x for x in uh if not (isinstance(x, dict) and x.get("key") == key)]
    elif isinstance(uh, dict):
        uh.pop(key, None)
