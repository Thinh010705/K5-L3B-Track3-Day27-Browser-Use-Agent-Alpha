"""Mô-đun [3] — Chưng cất Bộ nhớ 3 ngăn thuần Python (`harness/agent/memory.py`, 0 cần trình duyệt, 0 import `perception`)."""
from __future__ import annotations

import re
from typing import Any, Mapping

from harness.runtime.memory_schema import ensure_memory_structure
from harness.runtime.types import Snapshot

_ACTIVE_STATUSES = frozenset({"verified_active", "verified"})
_STAMP_RE = re.compile(r"\bLC-\d{2}\b")
_RECEIVER_LABELED_RE = re.compile(
    r"tài khoản nhận cọc[^\n:]*[:\n]\s*((?-i:TK(?:-[A-Z0-9]+)+))(?=(?-i:Copy|[A-Z][a-z])|[^A-Za-z0-9-]|$)",
    re.IGNORECASE,
)
_RECEIVER_FALLBACK_RE = re.compile(r"\b(TK(?:-[A-Z0-9]+)+?)(?=Copy\b|[A-Z][a-z]|[^A-Za-z0-9-]|$)")
_AMOUNT_LABELED_RE = re.compile(
    r"(?:mức cọc(?:\s+quy định)?|tiền cọc(?:\s+quy định)?)[^\d]{0,40}?([\d.,]+)\s*(?:đ|vnd)?",
    re.IGNORECASE,
)
_UNLOCK_ACTION_RE = re.compile(r"mở\s*(?:chốt|khóa|khoá)", re.IGNORECASE)
_WHEEL_ACTION_RE = re.compile(r"bánh số\s*([123])\s*:\s*(tăng|giảm)", re.IGNORECASE)
_SHELF_DIGIT_RE = re.compile(r"ngăn kệ số\s*[:\-]?\s*(\d)", re.IGNORECASE)


def _read_page_events(memory: Mapping[str, Any], ctx: Mapping[str, Any] | None = None) -> dict[str, bool]:
    """Đọc 3 cờ chuyển trạng thái DOM khách quan theo ưu tiên nguồn mới nhất (ctx -> memory -> progress_log)."""
    out = {"room_changed": False, "alert_appeared": False, "form_rebuilt": False}
    prog = memory.get("progress_log")
    sources = [
        ctx.get("page_events") if isinstance(ctx, Mapping) else None,
        memory.get("page_events"),
        prog.get("page_events") if isinstance(prog, Mapping) else None,
    ]
    for src in sources:
        if isinstance(src, Mapping) and src:
            for k in out:
                out[k] = bool(src.get(k))
            return out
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
    if isinstance(uh, list):
        uh[:] = [x for x in uh if not (isinstance(x, dict) and x.get("key") == key)]
        uh.append({
            "key": key,
            "value": value,
            "status": "unverified",
            "evidence": {"channel": channel, "exact_text": exact_text or value, "step": step},
        })


def _remove_unverified(memory: dict[str, Any], key: str) -> None:
    uh = memory.get("unverified_hypotheses")
    if isinstance(uh, list):
        uh[:] = [x for x in uh if not (isinstance(x, dict) and x.get("key") == key)]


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
    if isinstance(memory.get("verified_facts"), dict):
        memory["verified_facts"][key] = {
            "key": key,
            "value": value,
            "durability": durability,
            "status": status,
            "evidence": ev,
        }


def _has_active_verified(memory: Mapping[str, Any], key: str) -> bool:
    vf = memory.get("verified_facts")
    if not isinstance(vf, Mapping):
        return False
    entry = vf.get(key)
    if not isinstance(entry, Mapping):
        return False
    st = str(entry.get("status") or "").strip().casefold()
    val = str(entry.get("value") or "").strip()
    return bool(val) and st in _ACTIVE_STATUSES


def _ensure_harness_state(memory: dict[str, Any]) -> dict[str, Any]:
    hs = memory.get("_harness")
    if not isinstance(hs, dict):
        hs = {}
        memory["_harness"] = hs
    hs.setdefault("rooms_done", 0)
    if not isinstance(hs.get("notes"), dict):
        hs["notes"] = {}
    if not isinstance(hs.get("stamp_candidates"), list):
        hs["stamp_candidates"] = []
    return hs


def _preserve_prepopulated_stamp(memory: dict[str, Any], step: int) -> None:
    """Bảo toàn `selected_stamp` khi runtime nạp sẵn `resume_memory` (chạy lẻ Quầy Thu Ngân)."""
    if _has_active_verified(memory, "selected_stamp"):
        vf_val = str(memory["verified_facts"]["selected_stamp"].get("value") or "").strip()
        if vf_val:
            memory["selected_stamp"] = vf_val
        return
    flat = str(memory.get("selected_stamp") or "").strip()
    if flat and _STAMP_RE.fullmatch(flat):
        _put_verified(
            memory,
            "selected_stamp",
            flat,
            durability="durable",
            channel="action_result",
            step=step,
            exact_text=flat,
        )


def _extract_wallet_facts(memory: dict[str, Any], text: str, step: int) -> None:
    """Đọc Khay ví: chỉ ghi khi thấy CẢ tài khoản nhận cọc lẫn mức cọc trên cùng trang; không ghi đè (B7)."""
    if _has_active_verified(memory, "wallet_receiver") and _has_active_verified(memory, "deposit_amount"):
        return
    low = text.lower()
    if "sổ giao dịch" in low and "khay ví" not in low:
        return

    m_amt = _AMOUNT_LABELED_RE.search(text)
    if not m_amt:
        return
    m_recv = _RECEIVER_LABELED_RE.search(text)
    if not m_recv and "khay ví" in low:
        m_recv = _RECEIVER_FALLBACK_RE.search(text)
    if not m_recv:
        return

    receiver = m_recv.group(1).strip().upper()
    amount_digits = re.sub(r"\D", "", m_amt.group(1))
    if not receiver or not amount_digits:
        return

    if not _has_active_verified(memory, "wallet_receiver"):
        _put_verified(
            memory,
            "wallet_receiver",
            receiver,
            durability="durable",
            channel="dom_text",
            step=step,
            exact_text=m_recv.group(0),
        )
        memory["wallet_receiver"] = receiver

    if not _has_active_verified(memory, "deposit_amount"):
        _put_verified(
            memory,
            "deposit_amount",
            amount_digits,
            durability="durable",
            channel="dom_text",
            step=step,
            exact_text=m_amt.group(0),
        )
        memory["deposit_amount"] = amount_digits


def _extract_dom_unlocked_stamp(text: str, statuses: list[str]) -> str:
    """Đường 1 (bằng chứng trên trang — phép thử nhóm A): chỉ nhận khi không còn 'đang khóa' và có dấu hiệu đã mở."""
    low = text.lower()
    if "đang khóa" in low or "đang khoá" in low:
        return ""
    st_joined = " ".join(str(s) for s in statuses)
    st_low = st_joined.lower()
    unlocked = (
        any(k in low for k in ("đã mở khóa", "đã mở khoá", "mở khóa thành công", "mở khoá thành công", "mở chốt thành công"))
        or any(k in st_low for k in ("đã mở", "mở khóa thành công", "mở khoá thành công"))
    )
    if not unlocked:
        return ""

    # Ưu tiên lấy mã tem từ statuses hoặc dòng "đang cầm" / "xác nhận"
    m_st = _STAMP_RE.search(st_joined)
    if m_st:
        return m_st.group(0)
    for line in text.splitlines():
        ll = line.lower()
        if any(k in ll for k in ("đang cầm", "xác nhận", "ấn bản", "mã tem")):
            m_ln = _STAMP_RE.search(line)
            if m_ln:
                return m_ln.group(0)
    m_any = _STAMP_RE.search(text)
    return m_any.group(0) if m_any else ""


def _reconstruct_wheels_from_log(tried_log: list[Mapping[str, Any]], end_idx: int) -> tuple[int, int, int]:
    """Dựng lại trạng thái 3 bánh số từ các cú bấm 'Bánh số i: tăng/giảm' thành công trước cú mở khóa."""
    wheels = {1: 0, 2: 0, 3: 0}
    for entry in tried_log[:end_idx]:
        if not isinstance(entry, Mapping) or not entry.get("ok"):
            continue
        name = str(entry.get("name") or "")
        m = _WHEEL_ACTION_RE.search(name)
        if not m:
            continue
        idx = int(m.group(1))
        direction = m.group(2).lower()
        delta = 1 if direction == "tăng" else -1
        wheels[idx] = (wheels[idx] + delta) % 10
    return wheels[1], wheels[2], wheels[3]


def _promote_stamp_via_infra(
    memory: dict[str, Any],
    harness_state: dict[str, Any],
    rooms_completed: list[Any],
    tried_log: list[Any],
    step: int,
) -> None:
    """Đường 2 (bằng chứng hạ tầng — lượt chạy thật, B1): rooms_completed tăng + bấm Mở chốt thành công sau ứng viên."""
    candidates: list[dict[str, Any]] = [
        c for c in harness_state.get("stamp_candidates", []) if isinstance(c, dict) and c.get("stamp")
    ]
    if not candidates:
        return

    cur_rooms = len(rooms_completed)
    unlock_indices = [
        idx
        for idx, entry in enumerate(tried_log)
        if isinstance(entry, Mapping)
        and entry.get("ok")
        and _UNLOCK_ACTION_RE.search(str(entry.get("name") or ""))
    ]
    if not unlock_indices:
        return

    last_unlock_idx = unlock_indices[-1]
    eligible = [
        c
        for c in candidates
        if int(c.get("rooms_done", 0)) < cur_rooms and int(c.get("log_len", 0)) <= last_unlock_idx
    ]
    if not eligible:
        return

    chosen = ""
    if len(eligible) == 1:
        chosen = str(eligible[0]["stamp"])
    else:
        _, w2, w3 = _reconstruct_wheels_from_log(tried_log, last_unlock_idx)
        target_suffix = f"{w2}{w3}"
        for cand in reversed(eligible):
            st = str(cand["stamp"])
            if st.endswith(target_suffix):
                chosen = st
                break
        if not chosen:
            chosen = str(eligible[-1]["stamp"])

    if chosen:
        _put_verified(
            memory,
            "selected_stamp",
            chosen,
            durability="durable",
            channel="action_result",
            step=step,
            exact_text=chosen,
        )
        memory["selected_stamp"] = chosen
        _remove_unverified(memory, "selected_stamp")


def _record_stamp_candidate(
    memory: dict[str, Any],
    harness_state: dict[str, Any],
    text: str,
    refs: list[Mapping[str, Any]],
    rooms_completed: list[Any],
    tried_log: list[Any],
    step: int,
) -> None:
    """Ghi ứng viên mã tem từ cận cảnh sách vào `unverified_hypotheses` (không lấy từ Sổ hay `<select>` — B8)."""
    low = text.lower()
    if "sổ giao dịch" in low or "biểu mẫu đặt cọc" in low:
        return
    if any(
        isinstance(r, Mapping)
        and r.get("role") == "combobox"
        and "mã tem" in str(r.get("name") or "").lower()
        for r in refs
    ):
        return

    is_book_context = any(
        k in low for k in ("cận cảnh", "gáy sách", "mã tem", "đang khóa", "đang khoá", "ấn bản")
    )
    if not is_book_context:
        return

    matches = _STAMP_RE.findall(text)
    if not matches:
        return
    cand = matches[0]
    _put_unverified(memory, "selected_stamp", cand, step=step, exact_text=cand, channel="dom_text")

    cands = harness_state["stamp_candidates"]
    cands[:] = [c for c in cands if not (isinstance(c, dict) and c.get("stamp") == cand)]
    cands.append({
        "stamp": cand,
        "log_len": len(tried_log),
        "rooms_done": len(rooms_completed),
    })


def _update_room_notes(
    harness_state: dict[str, Any],
    text: str,
    refs: list[Mapping[str, Any]],
    rooms_completed: list[Any],
) -> None:
    """Xóa `notes` khi qua phòng mới; lưu tóm tắt các cận cảnh đã mở trong phòng hiện tại."""
    cur_rooms = len(rooms_completed)
    if cur_rooms != int(harness_state.get("rooms_done", 0)):
        harness_state["notes"] = {}
        harness_state["rooms_done"] = cur_rooms

    if not text.strip():
        return
    for r in refs:
        if not isinstance(r, Mapping):
            continue
        name = str(r.get("name") or "")
        if name.startswith("Cất lại:"):
            cu_name = name[len("Cất lại:"):].strip()
            if cu_name:
                harness_state["notes"][cu_name] = text.strip()[:500]
            break


def _update_form_state(
    memory: dict[str, Any],
    refs: list[Mapping[str, Any]],
    alerts: list[str],
    events: Mapping[str, bool],
    step: int,
) -> None:
    """Nhóm D: hạ trạng thái biểu mẫu (`ephemeral`) khi trang báo lỗi/dựng lại form, giữ nguyên dữ kiện bền (`durable`)."""
    has_aria_invalid = any(isinstance(r, Mapping) and bool(r.get("aria_invalid")) for r in refs)
    has_alerts = any(str(a).strip() for a in alerts)
    dirty = bool(events.get("form_rebuilt") or events.get("alert_appeared") or has_alerts or has_aria_invalid)

    vf = memory.get("verified_facts")
    if dirty:
        memory["_form_dirty"] = True
        if isinstance(vf, dict):
            for entry in vf.values():
                if isinstance(entry, dict) and entry.get("durability") == "ephemeral":
                    entry["status"] = "needs_reverify"
        _put_verified(
            memory,
            "form_state",
            "needs_refill",
            durability="ephemeral",
            channel="action_result",
            step=step,
            status="needs_reverify",
        )
    else:
        memory["_form_dirty"] = False
        if isinstance(vf, dict) and isinstance(vf.get("form_state"), dict):
            vf["form_state"]["status"] = "verified_active"
            vf["form_state"]["value"] = "clean"


def update_memory(
    snapshot: Snapshot,
    memory: dict[str, Any],
    ctx: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Chưng cất dữ kiện từ `snapshot` vào Bộ nhớ 3 ngăn (`verified_facts`, `unverified_hypotheses`, `progress_log`)."""
    ensure_memory_structure(memory)
    text = str(snapshot.get("text") or "")
    refs = list(snapshot.get("refs") or [])
    alerts = [str(a) for a in (snapshot.get("alerts") or []) if str(a).strip()]
    statuses = [str(s) for s in (snapshot.get("statuses") or []) if str(s).strip()]
    step = int((ctx or {}).get("step_index") or 0)
    events = _read_page_events(memory, ctx)

    prog = memory.get("progress_log") if isinstance(memory.get("progress_log"), Mapping) else {}
    rooms_completed = list(prog.get("rooms_completed") or [])
    tried_log = list(memory.get("tried_actions_log") or prog.get("tried_actions_log") or [])

    harness_state = _ensure_harness_state(memory)
    _preserve_prepopulated_stamp(memory, step)

    # 1. Trích dữ kiện bền từ Khay ví (không ghi đè, chống B7) & Ngăn thẻ (chữ số ngăn kệ)
    _extract_wallet_facts(memory, text, step)
    if not _has_active_verified(memory, "shelf_digit"):
        m_digit = _SHELF_DIGIT_RE.search(text)
        if m_digit:
            digit_val = m_digit.group(1)
            _put_verified(
                memory,
                "shelf_digit",
                digit_val,
                durability="durable",
                channel="action_result",
                step=step,
                exact_text=m_digit.group(0),
            )
            memory["shelf_digit"] = digit_val

    # 2. Nâng cấp mã tem theo 2 đường (chống B1, B2) hoặc ghi ứng viên chưa xác thực (chống B8)
    if not _has_active_verified(memory, "selected_stamp"):
        dom_stamp = _extract_dom_unlocked_stamp(text, statuses)
        if dom_stamp:
            _put_verified(
                memory,
                "selected_stamp",
                dom_stamp,
                durability="durable",
                channel="action_result",
                step=step,
                exact_text=dom_stamp,
            )
            memory["selected_stamp"] = dom_stamp
            _remove_unverified(memory, "selected_stamp")
        else:
            _promote_stamp_via_infra(memory, harness_state, rooms_completed, tried_log, step)
            if not _has_active_verified(memory, "selected_stamp"):
                _record_stamp_candidate(memory, harness_state, text, refs, rooms_completed, tried_log, step)

    # 3. Cập nhật ghi chú cận cảnh trong phòng hiện tại
    _update_room_notes(harness_state, text, refs, rooms_completed)

    # 4. Nhóm D: quản lý `_form_dirty` và trạng thái biểu mẫu ephemeral (giữ nguyên dữ kiện bền)
    _update_form_state(memory, refs, alerts, events, step)

    return memory
