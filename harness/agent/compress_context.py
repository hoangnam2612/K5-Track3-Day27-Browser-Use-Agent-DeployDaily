"""Mô-đun [5] — Nén & tổ chức ngữ cảnh gửi cho LLM ở mỗi bước (`harness/agent/compress_context.py`)."""
from __future__ import annotations

import json
import re
from typing import Any, Mapping

from harness.runtime.types import Snapshot, StepContext

_MAX_CHARS = 60_000
_KEEP_TRIED = 6          # chỉ giữ vài hành động gần nhất trong sổ tiến trình (hạ tầng vẫn lưu đủ trong hộp đen)
_WHEEL_RE = re.compile(r"▲\s*(?:\d\s+){10}(\d)\s*▼")


def _tag(prompt: str, name: str) -> re.Match[str] | None:
    return re.search(rf"<{name}>\n(.*?)\n</{name}>", prompt, re.DOTALL)


def _replace_tag(prompt: str, name: str, body: str) -> str:
    m = _tag(prompt, name)
    if not m:
        return prompt
    return prompt[: m.start(1)] + body + prompt[m.end(1):]


def _compact_progress(body: str) -> str:
    d = json.loads(body)
    ev = [k for k, v in (d.get("page_events") or {}).items() if v]
    tried = d.get("tried_actions_log") or []
    lines = [f"rooms_completed: {json.dumps(d.get('rooms_completed') or [], ensure_ascii=False)}",
             f"page_events_true: {ev or 'none'}",
             f"tried_actions (chỉ {_KEEP_TRIED} gần nhất / tổng {len(tried)}):"]
    for t in tried[-_KEEP_TRIED:]:
        lines.append(f"- #{t.get('step')} {t.get('action_type')} «{t.get('name')}» [{t.get('region')}] gate={t.get('gate_verdict')} ok={t.get('ok')} {t.get('error_code')}")
    return "\n".join(lines)


def _compact_facts(body: str) -> str:
    d = json.loads(body)
    items = list(d.values()) if isinstance(d, dict) else list(d)
    if not items:
        return "(trống)"
    out = []
    for e in items:
        if isinstance(e, dict):
            out.append(f"- {e.get('key')}: {e.get('value')} ({e.get('status', 'verified_active')}, {e.get('durability', '')})")
        else:
            out.append(f"- {e}")
    return "\n".join(out)


def _compact_unverified(body: str) -> str:
    head, _, rest = body.partition("\n")
    d = json.loads(rest) if rest.strip() else []
    items = list(d.values()) if isinstance(d, dict) else list(d)
    lines = [head] + [f"- {e.get('key')}: {e.get('value')} ({e.get('status', 'unverified')})" if isinstance(e, dict) else f"- {e}" for e in items]
    return "\n".join(lines) if items else head + "\n(trống)"


def _compact_refs(body: str, names: set[str]) -> str:
    refs = json.loads(body)
    lines = []
    for r in refs:
        flags = []
        for key in ("in_dialog", "input_type", "autocomplete", "aria_invalid", "described_by", "checked", "opacity"):
            if key in r and not (key == "input_type" and r[key] == "button"):
                flags.append(f"{key}={r[key]}")
        if r.get("options"):
            flags.append("options=" + " / ".join(map(str, r["options"])))
        lines.append(f"{r['ref']} | {r['role']} | {r['name']} | {r.get('region', '')}" + (" | " + "; ".join(flags) if flags else ""))
    return "\n".join(lines)


_PICK_HINT_RE = re.compile(r"(?:SLOT_\d+\s*)?\(hãy bấm nút chọn/rút vật phẩm vị trí (\d+) để lấy mã tem\)")


def _has_stamp(ctx: StepContext) -> bool:
    mem = ctx.get("memory") or {}
    for e in list(mem.get("unverified_hypotheses") or []) + list((mem.get("verified_facts") or {}).values()):
        if isinstance(e, Mapping) and "stamp" in str(e.get("key") or ""):
            return True
    return False


def _done_pick_hint(prompt: str) -> str:
    """Sau khi đã rút & đọc mã tem: lời nhắc «SLOT_N (hãy rút vị trí N)» của runtime làm model rẻ rút lại mãi (đo live)."""
    return _PICK_HINT_RE.sub(
        "HOÀN TẤT — đã rút vật phẩm và đọc mã tem (xem unverified_hypotheses); KHÔNG rút lại. "
        "Bước tiếp: lấy chữ số còn thiếu trong phòng (nếu chưa có), mở hộp khóa rồi trả lệnh set_lock_wheels",
        prompt,
    )


def _compact_text(text: str, names: set[str]) -> str:
    n = [0]

    def wheel(m: re.Match[str]) -> str:
        n[0] += 1
        return f"[Bánh số {n[0]} đang hiện {m.group(1)}]"

    text = _WHEEL_RE.sub(wheel, text)
    kept = [ln for ln in text.splitlines() if ln.strip() and ln.strip().casefold() not in names]
    return "\n".join(kept)


def compress_context(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    default_prompt: str,
) -> str:
    """Tinh gọn `default_prompt` trước khi `harness/runtime/runner.py` gắn vào `ctx["compressed_prompt"]` cho `run_agent_step`.

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k CompressContext   # $0, kiểm kiểu trả về & giới hạn 60.000 ký tự

    Cách làm của đội (tất định, $0):
      Viết lại JSON thụt lề thành dòng gọn (refs, bộ nhớ), chỉ giữ vài hành động gần nhất trong sổ tiến trình, gộp các
      bánh số ổ khóa (0..9 lặp) thành 1 dòng, bỏ dòng chữ trùng tên với `refs`. Giữ nguyên `<delegation>`, mọi dữ kiện
      đã xác thực, alerts và toàn bộ refs. Phần nào không đọc được thì giữ bản gốc; nếu không ngắn hơn thì trả `default_prompt`.

    Tiêu chí kiểm chứng (Verification Criteria):
      - Phải trả chuỗi `str` không rỗng và `<= 60.000` ký tự (nếu trả sai kiểu / rỗng / quá dài / ném lỗi,
        `harness/runtime/harness_hooks.py` sẽ tự cảnh báo và rơi an toàn về `default_prompt`).
      - Không xóa mất các khối bằng chứng quan trọng (`<delegation>`, `<verified_facts>`, danh sách `refs` hiện tại)
        khiến mô hình mất thông tin hoặc bịa `ref`.

    [Lựa chọn kiến trúc · Architecture Choice]:
      Cắt tỉa dòng A11y lặp nhiễu, rút gọn lịch sử hành động cũ chỉ giữ delta gần nhất, hoặc giữ nguyên
      `default_prompt` để ưu tiên độ an toàn? Mục tiêu là giảm 30–60% token đầu vào để tiến sát ngưỡng
      thưởng chi phí `+5` (`T <= 0,5 × T₀`) mà không làm giảm tỷ lệ vượt phòng `A`.
    """
    prompt = default_prompt
    try:
        for tag, fn in (("progress_log", _compact_progress), ("verified_facts", _compact_facts), ("unverified_hypotheses", _compact_unverified)):
            m = _tag(prompt, tag)
            if m:
                try:
                    prompt = _replace_tag(prompt, tag, fn(m.group(1)))
                except Exception:  # noqa: BLE001 — phần nào không đọc được thì giữ nguyên bản gốc
                    pass
        # Tên phần tử / lựa chọn đã có trong danh sách `refs` nên bỏ các dòng chữ trùng lặp khỏi `visible_text`.
        names: set[str] = set()
        for r in snapshot.get("refs") or []:
            names.add(str(r.get("name") or "").strip().casefold())
            names.update(str(o).strip().casefold() for o in (r.get("options") or []))
        names.discard("")
        m = re.search(r"visible_text:\n(.*?)\n\ninteractive_refs:\n(.*?)\n</current_snapshot>", prompt, re.DOTALL)
        if m:
            vis = _compact_text(m.group(1), names)
            try:
                refs_txt = _compact_refs(m.group(2), names)
            except Exception:  # noqa: BLE001
                refs_txt = m.group(2)
            prompt = prompt[: m.start()] + f"visible_text:\n{vis}\n\ninteractive_refs (ref | role | name | region | flags):\n{refs_txt}\n</current_snapshot>" + prompt[m.end():]
    except Exception:  # noqa: BLE001
        prompt = default_prompt
    if not prompt.strip() or len(prompt) > _MAX_CHARS or len(prompt) >= len(default_prompt):
        prompt = default_prompt
    # Sửa lời nhắc «hãy rút lại» của runtime áp dụng cả khi phần nén không rút ngắn được prompt.
    try:
        if _has_stamp(ctx):
            fixed = _done_pick_hint(prompt)
            if fixed.strip() and len(fixed) <= _MAX_CHARS:
                prompt = fixed
    except Exception:  # noqa: BLE001
        pass
    return prompt
