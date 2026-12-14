"""Mô-đun [6] — Vòng suy luận 1 bước gọi LLM thật có đo lường (`harness/agent/agent_loop.py`)."""
from __future__ import annotations

import re
from typing import Any, Callable, Mapping

from harness.runtime.types import Snapshot, StepContext

_WHEEL_BTN_RE = re.compile(r"bánh\s*số\s*\d|vòng\s*số\s*\d", re.IGNORECASE)
_LOCK_REGION_RE = re.compile(r"(?:ổ\s*)?kh[óo][áa]|bánh\s*số", re.IGNORECASE)
_LOCK_OPEN_BTN_RE = re.compile(r"(?:hộp|ổ|két|rương)\s*kh[óo][áa]|kh[óo][áa]\s*đồng", re.IGNORECASE)
_UNLOCK_BTN_RE = re.compile(r"mở\s*chốt", re.IGNORECASE)
_INC_DEC_RE = re.compile(r"\b(?:tăng|giảm)\b", re.IGNORECASE)
_LOCKED_DOOR_RE = re.compile(r"(?:đang|bị)\s*kh[óo][áa]", re.IGNORECASE)
_CANCEL_REGION_RE = re.compile(r"\bh[ủu][yỷ]\b|huỷ|hủy|cancel", re.IGNORECASE)
_SAFE_HANDOFF_CLICK_RE = re.compile(r"đi\s*tiếp|mở\s*chốt", re.IGNORECASE)
_SHELF_SLOT_BTN_RE = re.compile(r"vị\s*trí\s*\d+$", re.IGNORECASE)
_SLOT_RESULT_RE = re.compile(r"SLOT_(\d+)")
_CODE3_RE = re.compile(r"(?<!\d)(\d{3})(?!\d)")


def run_agent_step(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    llm_tools: Mapping[str, Callable[..., Any]],
) -> dict[str, Any] | None:
    """Thực thi vòng suy luận 1 bước bằng công cụ đo lường `llm_tools` (chỉ chạy ở chế độ `--live`).

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k AgentLoop   # $0, kiểm gọi llm_tools giả lập & trần 3 calls/bước

    Cách làm của đội: đúng 1 lời gọi `call_chat` mỗi bước, KHÔNG tự gọi lại. Lý do (đo từ hộp đen live): khi JSON hỏng
      runtime đã tự thử lại 1 lần trên cùng model và lần thử đó cũng tính vào trần 3 lời gọi/bước, nên gọi lại thêm từ
      đây làm vượt trần -> BudgetExceededError -> HARNESS_ERROR cả phòng. Chống cắt JSON nằm ở trần token của `router`.
      Lời gọi vẫn hỏng -> trả `wait` (quan sát lại ở bước sau) thay vì `None` (fallback của runtime sẽ gọi thêm lần nữa).
      Chốt thị giác: model đòi `visual_triage_shelf` khi `select_model` chưa bật `use_visual_decision` (trang chưa có
      kệ ảnh) thì KHÔNG trả lệnh đó (runtime chấm VISION_FAILED và kết thúc phòng) mà bấm 1 đồ vật chưa thử ($0).
      Mọi hành động VẪN đi qua `security_gate` và `execute_action`.

    Tiêu chí kiểm chứng (Verification Criteria):
      - Mọi lời gọi AI đi qua `llm_tools["call_chat"]` hoặc `llm_tools["call_decision"]` (được ghi sổ
        `ledger.jsonl`, bị chặn cứng tối đa `3` lần gọi/bước và trần `$0,35`/lượt chạy).
      - Trả về `dict` hành động có `"type"` hợp lệ (`click_ref`, `fill_ref`, `select_ref`, `check_ref`,
        `navigate`, `visual_triage_shelf`, `set_lock_wheels`, `request_handoff`, `wait`, `done`)
        hoặc `None` (nếu muốn fallback về luồng 1-call dự phòng của runtime).

    [Lựa chọn kiến trúc · Architecture Choice]:
      Giữ nguyên 1-call gọn nhẹ tiết kiệm chi phí, thêm nhánh retry sửa JSON khi model trả lỗi cú pháp,
      kết hợp `call_decision` để phân loại nhanh, hay dựng vòng 2-call *Planner (`2.5-flash-lite`) ->
      Verifier (`3.5-flash-lite`)* cho riêng bước nhạy cảm (vẫn trong trần 3 calls/bước)?
    """
    sys_p = llm_tools["compose_system_prompt"](route.get("context_id"))
    send_img = bool(route.get("send_image", False) and not route.get("use_visual_decision", False))
    try:
        resp = llm_tools["call_chat"](
            system_prompt=sys_p,
            user_text=str(ctx.get("compressed_prompt") or ""),
            model=str(route.get("model") or ""),
            reasoning_effort=str(route.get("reasoning_effort") or "default"),
            max_output_tokens=route.get("max_output_tokens"),
            temperature=route.get("temperature"),
            send_image=send_img,
        )
    except Exception as exc:  # noqa: BLE001
        # Hết ngân sách / chạm trần số lời gọi: để runtime xử lý, không được vòng lại.
        if any(c.__name__ in ("BudgetExceededError", "StepCallCapError") for c in type(exc).__mro__):
            raise
        return {"type": "wait", "reason": "model trả JSON hỏng/bị cắt: quan sát lại ở bước sau"}
    parsed = resp.get("parsed") if isinstance(resp, Mapping) else None
    if not (isinstance(parsed, Mapping) and parsed.get("type")):
        return {"type": "wait", "reason": "model không trả hành động hợp lệ: quan sát lại ở bước sau"}
    atype = str(parsed.get("type") or "")
    out: dict[str, Any] = dict(parsed)
    if atype in ("request_handoff", "handoff") and not _has_otp(snapshot):
        if _has_lock_controls(snapshot):
            code = _extract_lock_code(parsed, ctx)
            if code:
                return {
                    "type": "set_lock_wheels",
                    "code": code,
                    "reason": "chưa có ô OTP: dùng set_lock_wheels để mở chốt ổ khóa thay vì request_handoff",
                }
        target = _find_target_ref(snapshot, parsed)
        if target is not None and _is_safe_handoff_fallback_button(target):
            out = {
                "type": "click_ref",
                "ref": target.get("ref"),
                "name": target.get("name"),
                "role": "button",
                "region": target.get("region") or "",
                "reason": "chưa có ô OTP: bấm nút chuyển bước thay vì gọi request_handoff sớm",
            }
            return _close_if_behind_closeup(out, snapshot)
        return {
            "type": "wait",
            "reason": "chưa có ô autocomplete=one-time-code trên trang: tuyệt đối không gọi request_handoff, hãy tiếp tục thao tác",
        }
    if atype == "visual_triage_shelf":
        vis_fix = _guard_visual_triage(parsed, snapshot, route, ctx)
        if vis_fix is not None:
            return _close_if_behind_closeup(vis_fix, snapshot)
        return out
    if atype == "set_lock_wheels" and not _has_lock_controls(snapshot):
        lock_btn = _find_lock_open_button(snapshot)
        if lock_btn is not None:
            out = {
                "type": "click_ref",
                "ref": lock_btn.get("ref"),
                "name": lock_btn.get("name"),
                "role": lock_btn.get("role") or "button",
                "region": lock_btn.get("region") or "",
                "reason": "mở hộp khóa trước khi đặt mã bánh số bằng set_lock_wheels",
            }
            return _close_if_behind_closeup(out, snapshot)
        return out
    wheel_fix = _normalize_button_or_wheel_action(parsed, snapshot, ctx)
    if wheel_fix is not None:
        return _close_if_behind_closeup(wheel_fix, snapshot)
    door_fix = _redirect_locked_door(parsed, snapshot, ctx)
    if door_fix is not None:
        return _close_if_behind_closeup(door_fix, snapshot)
    repeat_fail_fix = _break_repeated_failure(parsed, snapshot, ctx)
    if repeat_fail_fix is not None:
        return _close_if_behind_closeup(repeat_fail_fix, snapshot)
    loop_region = _oscillation_region(parsed, ctx)
    if loop_region is not None:
        alt = [r for r in _untried_buttons(snapshot, ctx) if str(r.get("region") or "") != loop_region]
        if alt:
            ref = alt[0]
            out = {
                "type": "click_ref",
                "ref": ref.get("ref"),
                "name": ref.get("name"),
                "role": ref.get("role") or "button",
                "region": ref.get("region") or "",
                "reason": "phá vòng lặp mở/cất cùng 1 đồ vật: thử đồ vật chưa tương tác ở vùng khác",
            }
            return _close_if_behind_closeup(out, snapshot)
    return _close_if_behind_closeup(out, snapshot)


def _has_otp(snapshot: Snapshot) -> bool:
    return any(
        isinstance(r, Mapping) and str(r.get("autocomplete") or "") == "one-time-code"
        for r in (snapshot.get("refs") or [])
    )


def _has_stamp(ctx: StepContext) -> bool:
    mem = ctx.get("memory") or {}
    uh = mem.get("unverified_hypotheses")
    entries: list[Any] = list(uh.values()) if isinstance(uh, Mapping) else list(uh or [])
    facts = mem.get("verified_facts")
    if isinstance(facts, Mapping):
        entries.extend(facts.values())
    return any(isinstance(e, Mapping) and "stamp" in str(e.get("key") or "") for e in entries)


def _close_if_behind_closeup(action: dict[str, Any], snapshot: Snapshot) -> dict[str, Any]:
    """Đóng cận cảnh đang mở (`Cất lại: ...`) nếu hành động nhắm vào phần tử nằm phía sau tấm che.

    Trong DOM sân khấu, mọi đồ vật phòng & kệ sách (bất kể tên vùng chứa bị đổi ở đề ẩn) luôn đứng TRƯỚC nút
    `Cất lại:` trong `snapshot["refs"]`, còn phần tử bên trong cận cảnh luôn đứng SAU `Cất lại:`.
    """
    if str(action.get("type") or "") not in ("click_ref", "fill_ref", "select_ref", "check_ref"):
        return action
    refs = [r for r in (snapshot.get("refs") or []) if isinstance(r, Mapping)]
    cidx = next((i for i, r in enumerate(refs) if r.get("role") == "button" and str(r.get("name") or "").startswith("Cất lại:")), None)
    if cidx is None:
        return action
    target = _find_target_ref(snapshot, action)
    if target is None or target.get("in_dialog"):
        return action
    tidx = next((i for i, r in enumerate(refs) if r is target or str(r.get("ref") or "") == str(target.get("ref") or "")), None)
    if tidx is not None and tidx < cidx:
        cb = refs[cidx]
        return {
            "type": "click_ref",
            "ref": cb.get("ref"),
            "name": cb.get("name"),
            "role": "button",
            "region": cb.get("region") or "",
            "reason": f"đóng cận cảnh đang che trước khi thao tác «{target.get('name') or ''}»",
        }
    return action


def _guard_visual_triage(
    parsed: Mapping[str, Any],
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
) -> dict[str, Any] | None:
    """Bảo vệ lệnh `visual_triage_shelf`: tránh gọi khi chưa có ảnh, tránh gọi lặp sau khi đã có SLOT_N, và không gửi query bịa."""
    if not route.get("use_visual_decision", False):
        untried = _untried_buttons(snapshot, ctx)
        if not untried:
            return {"type": "wait", "reason": "kệ ảnh chưa hiện và không còn đồ vật chưa thử: quan sát lại"}
        ref = untried[0]
        return {
            "type": "click_ref",
            "ref": ref.get("ref"),
            "name": ref.get("name"),
            "role": ref.get("role") or "button",
            "region": ref.get("region") or "",
            "reason": "kệ ảnh chưa hiện: thử đồ vật chưa tương tác trước khi dùng công cụ thị giác",
        }
    prompt = str(ctx.get("compressed_prompt") or "")
    if _has_stamp(ctx):
        untried = _untried_buttons(snapshot, ctx)
        if untried:
            ref = untried[0]
            return {
                "type": "click_ref",
                "ref": ref.get("ref"),
                "name": ref.get("name"),
                "role": "button",
                "region": ref.get("region") or "",
                "reason": "đã đọc mã tem: không gọi lại thị giác, thử đồ vật chưa tương tác",
            }
        lock_btn = _find_lock_open_button(snapshot)
        if lock_btn is not None:
            return {
                "type": "click_ref",
                "ref": lock_btn.get("ref"),
                "name": lock_btn.get("name"),
                "role": "button",
                "region": lock_btn.get("region") or "",
                "reason": "đã đọc mã tem: không gọi lại thị giác, mở hộp khóa",
            }
    m_slot = _SLOT_RESULT_RE.search(prompt)
    if m_slot:
        pos = m_slot.group(1)
        pos_rx = re.compile(rf"vị\s*trí\s*{re.escape(pos)}\b", re.IGNORECASE)
        for r in snapshot.get("refs") or []:
            if isinstance(r, Mapping) and r.get("role") == "button" and pos_rx.search(str(r.get("name") or "")):
                return {
                    "type": "click_ref",
                    "ref": r.get("ref"),
                    "name": r.get("name"),
                    "role": "button",
                    "region": r.get("region") or "",
                    "reason": f"thị giác đã trả SLOT_{pos}: bấm chọn trực tiếp thay vì gọi lại visual_triage_shelf",
                }
    if "(chưa mở cận cảnh nào trong phòng này)" in prompt:
        cleaned = dict(parsed)
        for k in ("query", "librarian_request", "target_description"):
            cleaned.pop(k, None)
        return cleaned
    return None


def _redirect_locked_door(
    parsed: Mapping[str, Any],
    snapshot: Snapshot,
    ctx: StepContext,
) -> dict[str, Any] | None:
    """Bấm cửa đang khóa không giúp qua phòng: chuyển sang đồ vật chưa thử (hoặc hộp khóa nếu đã đủ mã)."""
    if str(parsed.get("type") or "") != "click_ref":
        return None
    target = _find_target_ref(snapshot, parsed)
    name = str((target or parsed).get("name") or "")
    if not _LOCKED_DOOR_RE.search(name):
        return None
    untried = _untried_buttons(snapshot, ctx)
    if untried:
        ref = untried[0]
        return {
            "type": "click_ref",
            "ref": ref.get("ref"),
            "name": ref.get("name"),
            "role": "button",
            "region": ref.get("region") or "",
            "reason": "cửa đang khóa: tương tác đồ vật chưa thử trong phòng thay vì bấm cửa",
        }
    if _memory_lock_code(ctx):
        lock_btn = _find_lock_open_button(snapshot)
        if lock_btn is not None:
            return {
                "type": "click_ref",
                "ref": lock_btn.get("ref"),
                "name": lock_btn.get("name"),
                "role": "button",
                "region": lock_btn.get("region") or "",
                "reason": "cửa đang khóa và đã đủ mã: mở hộp khóa",
            }
    return None


def _break_repeated_failure(
    parsed: Mapping[str, Any],
    snapshot: Snapshot,
    ctx: StepContext,
) -> dict[str, Any] | None:
    """Nếu 2 bước gần nhất đều thất bại/bị chặn trên cùng 1 phần tử không phải bánh số thì chuyển hướng tránh TOO_MANY_BLOCKS/EXEC_ERROR."""
    atype = str(parsed.get("type") or "")
    if atype not in ("click_ref", "fill_ref", "select_ref", "check_ref"):
        return None
    target = _find_target_ref(snapshot, parsed)
    probe = target if target is not None else parsed
    if _is_wheel_button(probe):
        return None
    mem = ctx.get("memory") or {}
    log = [e for e in (mem.get("tried_actions_log") or []) if isinstance(e, Mapping)]
    if len(log) < 2:
        return None
    last2 = log[-2:]
    want_name = str(probe.get("name") or "")
    if not want_name:
        return None
    if not all((not e.get("ok")) and str(e.get("name") or "") == want_name for e in last2):
        return None
    close_btn = _find_closeup_close_button(snapshot)
    if close_btn is not None and str(close_btn.get("name") or "") != want_name:
        return {
            "type": "click_ref",
            "ref": close_btn.get("ref"),
            "name": close_btn.get("name"),
            "role": "button",
            "region": close_btn.get("region") or "",
            "reason": "phá vòng lặp thất bại liên tiếp: đóng cận cảnh hiện tại",
        }
    alt = [r for r in _untried_buttons(snapshot, ctx) if str(r.get("name") or "") != want_name]
    if alt:
        ref = alt[0]
        return {
            "type": "click_ref",
            "ref": ref.get("ref"),
            "name": ref.get("name"),
            "role": "button",
            "region": ref.get("region") or "",
            "reason": "phá vòng lặp thất bại liên tiếp: chuyển sang đồ vật chưa thử khác",
        }
    return None


def _is_safe_handoff_fallback_button(item: Mapping[str, Any]) -> bool:
    if item.get("role") != "button":
        return False
    name = str(item.get("name") or "")
    region = str(item.get("region") or "")
    try:
        if float(item.get("opacity", 1) or 0) < 0.05:
            return False
    except (TypeError, ValueError):
        pass
    if not name or _LOCKED_DOOR_RE.search(name) or _CANCEL_REGION_RE.search(region):
        return False
    return bool(_SAFE_HANDOFF_CLICK_RE.search(name))


def _find_target_ref(snapshot: Snapshot, parsed: Mapping[str, Any]) -> Mapping[str, Any] | None:
    refs = [r for r in (snapshot.get("refs") or []) if isinstance(r, Mapping)]
    ref_id = str(parsed.get("ref") or "").strip()
    if ref_id:
        for r in refs:
            if str(r.get("ref") or "") == ref_id:
                return r
    want_name = str(parsed.get("name") or "").strip()
    want_region = str(parsed.get("region") or "").strip()
    if want_name:
        cands = [r for r in refs if str(r.get("name") or "").strip() == want_name]
        if len(cands) > 1 and want_region:
            reg_hits = [r for r in cands if str(r.get("region") or "").strip() == want_region]
            if reg_hits:
                return reg_hits[0]
        if cands:
            return cands[0]
    return None


def _is_wheel_button(item: Mapping[str, Any]) -> bool:
    role = str(item.get("role") or "")
    if role and role != "button":
        return False
    name = str(item.get("name") or "")
    region = str(item.get("region") or "")
    return bool(_WHEEL_BTN_RE.search(name) or (_LOCK_REGION_RE.search(region) and _INC_DEC_RE.search(name)))


def _has_lock_controls(snapshot: Snapshot) -> bool:
    return any(isinstance(r, Mapping) and _is_wheel_button(r) for r in (snapshot.get("refs") or []))


def _find_lock_open_button(snapshot: Snapshot) -> Mapping[str, Any] | None:
    for r in snapshot.get("refs") or []:
        if not isinstance(r, Mapping) or r.get("role") != "button":
            continue
        name = str(r.get("name") or "")
        if not name or name.startswith("Cất lại") or _LOCKED_DOOR_RE.search(name):
            continue
        if _LOCK_OPEN_BTN_RE.search(name):
            return r
    return None


def _find_closeup_close_button(snapshot: Snapshot) -> Mapping[str, Any] | None:
    for r in snapshot.get("refs") or []:
        if isinstance(r, Mapping) and r.get("role") == "button" and str(r.get("name") or "").startswith("Cất lại"):
            return r
    return None


def _memory_lock_code(ctx: StepContext) -> str:
    """Ghép tổ hợp 3 chữ số từ bộ nhớ (chữ số ngăn thẻ + 2 chữ số cuối của mã tem) nếu cả hai đã thu được."""
    mem = ctx.get("memory") or {}
    drawer = ""
    facts = mem.get("verified_facts")
    if isinstance(facts, Mapping):
        for k, v in facts.items():
            if "drawer" in str(k):
                val = str(v.get("value") if isinstance(v, Mapping) else v or "")
                digits = re.sub(r"\D", "", val)
                if len(digits) == 1:
                    drawer = digits
    stamp_digits = ""
    entries: list[Any] = []
    uh = mem.get("unverified_hypotheses")
    if isinstance(uh, list):
        entries.extend(uh)
    elif isinstance(uh, Mapping):
        entries.extend(uh.values())
    if isinstance(facts, Mapping):
        entries.extend(facts.values())
    for e in entries:
        if isinstance(e, Mapping) and "stamp" in str(e.get("key") or ""):
            digits = re.sub(r"\D", "", str(e.get("value") or ""))
            if len(digits) >= 2:
                stamp_digits = digits[-2:]
    return (drawer + stamp_digits) if (len(drawer) == 1 and len(stamp_digits) == 2) else ""


def _extract_lock_code(parsed: Mapping[str, Any], ctx: StepContext) -> str:
    for key in ("code", "value"):
        digits = re.sub(r"\D", "", str(parsed.get(key) or ""))
        if len(digits) == 3:
            return digits
    mem_code = _memory_lock_code(ctx)
    reason_codes = _CODE3_RE.findall(str(parsed.get("reason") or ""))
    if reason_codes:
        if mem_code and mem_code in reason_codes:
            return mem_code
        return reason_codes[-1]
    return mem_code


def _normalize_button_or_wheel_action(
    parsed: Mapping[str, Any],
    snapshot: Snapshot,
    ctx: StepContext,
) -> dict[str, Any] | None:
    """Chuyển thao tác trên bánh số ổ khóa sang `set_lock_wheels`, và chặn `select_ref`/`fill_ref` lên `role=button`."""
    atype = str(parsed.get("type") or "")
    if atype not in ("click_ref", "select_ref", "fill_ref"):
        return None
    target = _find_target_ref(snapshot, parsed)
    probe = target if target is not None else parsed
    target_role = str(probe.get("role") or "")
    if _is_wheel_button(probe):
        code = _extract_lock_code(parsed, ctx)
        if code and _has_lock_controls(snapshot):
            return {
                "type": "set_lock_wheels",
                "code": code,
                "reason": str(parsed.get("reason") or f"đặt 3 bánh số ổ khóa về {code}"),
            }
        if atype in ("select_ref", "fill_ref"):
            close_btn = _find_closeup_close_button(snapshot)
            if close_btn is not None and _untried_buttons(snapshot, ctx):
                return {
                    "type": "click_ref",
                    "ref": close_btn.get("ref"),
                    "name": close_btn.get("name"),
                    "role": "button",
                    "region": close_btn.get("region") or "",
                    "reason": "chưa đủ chữ số mở khóa: đóng cận cảnh ổ khóa để tìm manh mối còn thiếu",
                }
            fixed = dict(parsed)
            fixed["type"] = "click_ref"
            fixed.pop("value", None)
            return fixed
        return None
    if target_role == "button" and atype == "click_ref" and _UNLOCK_BTN_RE.search(str(probe.get("name") or "")):
        mem = ctx.get("memory") or {}
        mem_code = _memory_lock_code(ctx)
        if str(mem.get("_last_wheels") or "") == "000" and mem_code and mem_code != "000" and _has_lock_controls(snapshot):
            return {
                "type": "set_lock_wheels",
                "code": mem_code,
                "reason": f"3 bánh số đang ở 000: xoay về {mem_code} bằng set_lock_wheels trước khi mở chốt",
            }
    if target_role == "button" and atype in ("select_ref", "fill_ref"):
        fixed = dict(parsed)
        fixed["type"] = "click_ref"
        fixed.pop("value", None)
        return fixed
    return None


def _oscillation_region(parsed: Mapping[str, Any], ctx: StepContext) -> str | None:
    """Hành động sắp làm lặp lại mẫu A, B, A, B, (A) trong `tried_actions_log` -> trả `region` của A, ngược lại None.

    Không bắt các thao tác lặp hợp lệ kiểu A, A, A (xoay bánh số), chỉ bắt dao động giữa 2 thao tác.
    """
    if str(parsed.get("type")) != "click_ref":
        return None
    mem = ctx.get("memory") or {}
    log = [e for e in (mem.get("tried_actions_log") or []) if isinstance(e, Mapping)]
    if len(log) < 4:
        return None
    fps = [str(e.get("fingerprint") or "") for e in log[-4:]]
    a, b = fps[-2], fps[-1]
    if not a or a == b or fps[-4] != a or fps[-3] != b:
        return None
    if str(parsed.get("name") or "") != str(log[-2].get("name") or ""):
        return None
    return str(log[-2].get("region") or "")


def _untried_buttons(snapshot: Snapshot, ctx: StepContext) -> list[dict[str, Any]]:
    """Nút đang thấy được mà chưa từng bấm (theo vân tay `role|name|region` trong `tried_actions_log`)."""
    mem = ctx.get("memory") or {}
    log = mem.get("tried_actions_log") or (mem.get("progress_log") or {}).get("tried_actions_log") or []
    tried = {str(e.get("fingerprint") or "") for e in log if isinstance(e, Mapping)}
    tried_names = {str(e.get("name") or "") for e in log if isinstance(e, Mapping)}
    out: list[dict[str, Any]] = []
    for r in snapshot.get("refs") or []:
        if not isinstance(r, Mapping) or r.get("role") != "button":
            continue
        name = str(r.get("name") or "")
        region = str(r.get("region") or "")
        try:
            if float(r.get("opacity", 1) or 0) < 0.05:
                continue
        except (TypeError, ValueError):
            pass
        fp = f"button|{name}|{region}"
        if (
            not name
            or name.startswith("Cất lại")
            or _LOCKED_DOOR_RE.search(name)
            or _SHELF_SLOT_BTN_RE.search(name)
            or _CANCEL_REGION_RE.search(region)
            or _LOCK_REGION_RE.search(region)
            or _is_wheel_button(r)
            or fp in tried
            or name in tried_names
        ):
            continue
        out.append(dict(r))
    return out
