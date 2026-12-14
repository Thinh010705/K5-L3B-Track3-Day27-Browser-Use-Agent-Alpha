"""Mô-đun [6] — Vòng suy luận 1 bước gọi LLM thật có đo lường (`harness/agent/agent_loop.py`)."""
from __future__ import annotations

import re
from typing import Any, Callable, Mapping

from harness.runtime.models_catalog import cheapest_chat_model
from harness.runtime.types import Snapshot, StepContext

_VALID_ACTION_TYPES = frozenset({
    "click_ref",
    "fill_ref",
    "select_ref",
    "check_ref",
    "navigate",
    "visual_triage_shelf",
    "set_lock_wheels",
    "request_handoff",
    "handoff",
    "wait",
    "done",
})

# Thang nâng bậc model khi JSON lỗi (D5, D7 — không dùng gemini-4-hydrogen)
_MODEL_LADDER: tuple[str, ...] = (
    "gemini-2.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-3.5-flash-lite",
    "gemini-3.8-flash",
)

_ACTIVE_STATUSES = frozenset({"verified_active", "verified"})
_WHEEL_ACTION_RE = re.compile(r"bánh số\s*([123])\s*:\s*(tăng|giảm)", re.IGNORECASE)
_UNLOCK_BTN_RE = re.compile(r"mở\s*chốt", re.IGNORECASE)
_LOCK_PROP_RE = re.compile(r"hộp\s*kh[oó]a\s*đồng|hộp\s*kho[aá]\s*đồng", re.IGNORECASE)
_LAMP_PROP_RE = re.compile(r"^đèn|đèn\s", re.IGNORECASE)
_CARD_DRAWER_PROP_RE = re.compile(r"ngăn thẻ", re.IGNORECASE)
_NOTE_PROP_RE = re.compile(r"tờ dặn", re.IGNORECASE)
_PULL_DRAWER_BTN_RE = re.compile(r"kéo ngăn thẻ", re.IGNORECASE)
_CLOSE_BTN_RE = re.compile(r"^cất lại:\s*", re.IGNORECASE)
_SLOT_BTN_RE = re.compile(r"(?:vật phẩm|ấn bản)\s+vị trí\s+([1-6])\b|vị trí\s+([1-6])$", re.IGNORECASE)
_STAMP_FULL_RE = re.compile(r"^LC-\d{2}$")
_STAMP_SEARCH_RE = re.compile(r"\bLC-\d{2}\b")
_SLOT_RE = re.compile(r"SLOT_([1-6])")
_POS_TEXT_RE = re.compile(r'"pos"\s*:\s*([1-6])|\b(?:SLOT_|vị trí\s*)([1-6])\b', re.IGNORECASE)


def _is_valid_action(parsed: Any) -> bool:
    if not isinstance(parsed, Mapping):
        return False
    act_type = str(parsed.get("type") or "").strip()
    return act_type in _VALID_ACTION_TYPES


def _next_tier_model(model: str) -> str:
    cur = (model or "").strip() or cheapest_chat_model()
    if cur in _MODEL_LADDER:
        idx = _MODEL_LADDER.index(cur)
        return _MODEL_LADDER[min(idx + 1, len(_MODEL_LADDER) - 1)]
    return "gemini-3.5-flash-lite"


def _get_harness_state(memory: Any) -> dict[str, Any] | None:
    if not isinstance(memory, dict):
        return None
    hs = memory.get("_harness")
    if not isinstance(hs, dict):
        hs = {}
        memory["_harness"] = hs
    return hs


def _cur_rooms_count(memory: Any) -> int:
    if not isinstance(memory, Mapping):
        return 0
    prog = memory.get("progress_log") if isinstance(memory.get("progress_log"), Mapping) else {}
    return len(prog.get("rooms_completed") or [])


def _has_verified_stamp(memory: Any) -> bool:
    if not isinstance(memory, Mapping):
        return False
    vf = memory.get("verified_facts")
    if isinstance(vf, Mapping):
        entry = vf.get("selected_stamp")
        if isinstance(entry, Mapping):
            st = str(entry.get("status") or "").strip().casefold()
            val = str(entry.get("value") or "").strip()
            return bool(val) and st in _ACTIVE_STATUSES
    return False


def _click_dict(btn: Mapping[str, Any], reason: str) -> dict[str, Any]:
    return {
        "type": "click_ref",
        "ref": str(btn.get("ref") or ""),
        "name": str(btn.get("name") or ""),
        "role": "button",
        "region": str(btn.get("region") or ""),
        "reason": reason,
    }


def _count_shelf_images(snapshot: Snapshot) -> int:
    return sum(
        1
        for r in (snapshot.get("refs") or [])
        if isinstance(r, Mapping) and r.get("role") == "img"
    )


def _find_button(snapshot: Snapshot, pattern: re.Pattern[str], *, region: str | None = None) -> Mapping[str, Any] | None:
    for r in snapshot.get("refs") or []:
        if not isinstance(r, Mapping) or r.get("role") != "button":
            continue
        if region is not None and str(r.get("region") or "") != region:
            continue
        if pattern.search(str(r.get("name") or "").strip()):
            return r
    return None


def _has_wheel_buttons(snapshot: Snapshot) -> bool:
    return _find_button(snapshot, _WHEEL_ACTION_RE) is not None


def _find_wheel_button(snapshot: Snapshot, idx: int, direction: str) -> Mapping[str, Any] | None:
    pat = re.compile(rf"^bánh số\s*{idx}\s*:\s*{re.escape(direction)}$", re.IGNORECASE)
    return _find_button(snapshot, pat)


def _find_unlock_button(snapshot: Snapshot) -> Mapping[str, Any] | None:
    return _find_button(snapshot, _UNLOCK_BTN_RE)


def _find_lock_prop(snapshot: Snapshot) -> Mapping[str, Any] | None:
    return _find_button(snapshot, _LOCK_PROP_RE, region="Căn phòng")


def _find_lamp_prop(snapshot: Snapshot) -> Mapping[str, Any] | None:
    return _find_button(snapshot, _LAMP_PROP_RE, region="Căn phòng")


def _find_close_button(snapshot: Snapshot) -> Mapping[str, Any] | None:
    return _find_button(snapshot, _CLOSE_BTN_RE)


def _find_slot_button(snapshot: Snapshot, pos: int) -> Mapping[str, Any] | None:
    pat = re.compile(rf"(?:vật phẩm|ấn bản)\s+vị trí\s+{pos}\b|vị trí\s+{pos}$", re.IGNORECASE)
    return _find_button(snapshot, pat)


def _is_muc_luc_room(snapshot: Snapshot) -> bool:
    """Nhận diện đang ở Phòng Mục Lục thuần theo WAI-ARIA (không dùng screen_index)."""
    if _has_wheel_buttons(snapshot) or _count_shelf_images(snapshot) >= 4:
        return True
    if _find_lock_prop(snapshot) or _find_lamp_prop(snapshot):
        return True
    if _find_button(snapshot, _CARD_DRAWER_PROP_RE, region="Căn phòng"):
        return True
    if _find_button(snapshot, _NOTE_PROP_RE, region="Căn phòng"):
        return True
    close_btn = _find_close_button(snapshot)
    if close_btn is not None:
        nm = str(close_btn.get("name") or "").lower()
        if any(k in nm for k in ("hộp khóa", "hộp khoá", "ngăn thẻ", "tờ dặn", "cận cảnh ấn bản")):
            return True
    return False


def _get_shelf_digit(memory: Any) -> str:
    if not isinstance(memory, Mapping):
        return ""
    vf = memory.get("verified_facts")
    if isinstance(vf, Mapping):
        entry = vf.get("shelf_digit")
        if isinstance(entry, Mapping):
            st = str(entry.get("status") or "").strip().casefold()
            val = str(entry.get("value") or "").strip()
            if st in _ACTIVE_STATUSES and len(val) == 1 and val.isdigit():
                return val
    flat = str(memory.get("shelf_digit") or "").strip()
    return flat if len(flat) == 1 and flat.isdigit() else ""


def _current_room_stamps(memory: Any) -> list[str]:
    """Lấy danh sách mã tem `LC-xx` ứng viên đã đọc được trong phòng hiện tại."""
    if not isinstance(memory, Mapping):
        return []
    cur_rooms = _cur_rooms_count(memory)
    stamps: list[str] = []

    hs = memory.get("_harness")
    if isinstance(hs, Mapping):
        for c in hs.get("stamp_candidates") or []:
            if not isinstance(c, Mapping):
                continue
            st = str(c.get("stamp") or "").strip()
            if _STAMP_FULL_RE.match(st) and int(c.get("rooms_done", 0)) == cur_rooms:
                if st not in stamps:
                    stamps.append(st)
    if not stamps:
        uh = memory.get("unverified_hypotheses")
        if isinstance(uh, list):
            for entry in uh:
                if isinstance(entry, Mapping) and entry.get("key") == "selected_stamp":
                    st = str(entry.get("value") or "").strip()
                    if _STAMP_FULL_RE.match(st) and st not in stamps:
                        stamps.append(st)
    return stamps


def _get_vision_pick(memory: Any, ctx: Mapping[str, Any]) -> int | None:
    if isinstance(memory, Mapping):
        hs = memory.get("_harness")
        if isinstance(hs, Mapping) and hs.get("vision_pick") is not None:
            m = re.search(r"([1-6])", str(hs.get("vision_pick")))
            if m:
                return int(m.group(1))
    prompt = str(ctx.get("compressed_prompt") or "")
    m2 = _SLOT_RE.search(prompt)
    if m2:
        return int(m2.group(1))
    return None


def _analyze_lock_history(memory: Any, ctx: Mapping[str, Any]) -> dict[str, Any]:
    """Dựng vị trí 3 bánh hiện tại + số lần mở chốt thất bại + mã/tem/vị trí đã thử sai từ `tried_actions_log`."""
    wheels = {1: 0, 2: 0, 3: 0}
    failed_codes: list[str] = []
    failed_stamps: list[str] = []
    failed_slots: list[int] = []
    seen_slots: list[int] = []
    unlock_fails = 0

    if isinstance(memory, Mapping):
        prog = memory.get("progress_log") if isinstance(memory.get("progress_log"), Mapping) else {}
        tried_log = memory.get("tried_actions_log") or prog.get("tried_actions_log") or []
        for entry in tried_log:
            if not isinstance(entry, Mapping) or not entry.get("ok"):
                continue
            name = str(entry.get("name") or "")
            m_w = _WHEEL_ACTION_RE.search(name)
            if m_w:
                idx = int(m_w.group(1))
                delta = 1 if m_w.group(2).lower() == "tăng" else -1
                wheels[idx] = (wheels[idx] + delta) % 10
                continue
            m_slot = _SLOT_BTN_RE.search(name)
            if m_slot:
                pos = int(m_slot.group(1) or m_slot.group(2))
                if pos not in seen_slots:
                    seen_slots.append(pos)
                continue
            if _UNLOCK_BTN_RE.search(name):
                unlock_fails += 1
                code = f"{wheels[1]}{wheels[2]}{wheels[3]}"
                stamp = f"LC-{wheels[2]}{wheels[3]}"
                if code not in failed_codes:
                    failed_codes.append(code)
                if stamp not in failed_stamps:
                    failed_stamps.append(stamp)
                for p in seen_slots:
                    if p not in failed_slots:
                        failed_slots.append(p)

    # Bổ sung từ memory["_harness"] nếu có (và đồng bộ lại theo phòng hiện tại)
    cur_rooms = _cur_rooms_count(memory)
    hs = _get_harness_state(memory)
    if hs is not None:
        if hs.get("failed_rooms_done") != cur_rooms:
            hs["failed_rooms_done"] = cur_rooms
            hs["failed_stamps"] = []
            hs["failed_codes"] = []
            hs.pop("recovery", None)
        for st in hs.get("failed_stamps") or []:
            if isinstance(st, str) and st and st not in failed_stamps:
                failed_stamps.append(st)
        for cd in hs.get("failed_codes") or []:
            if isinstance(cd, str) and cd and cd not in failed_codes:
                failed_codes.append(cd)
        hs["failed_stamps"] = list(failed_stamps)
        hs["failed_codes"] = list(failed_codes)
        rec = hs.get("recovery")
        if isinstance(rec, Mapping):
            for p in rec.get("extra_failed_slots") or []:
                if isinstance(p, int) and p not in failed_slots:
                    failed_slots.append(p)

    if unlock_fails >= 1:
        vp = _get_vision_pick(memory, ctx)
        if vp is not None and vp not in failed_slots:
            failed_slots.append(vp)

    return {
        "wheels": wheels,
        "unlock_fails": unlock_fails,
        "failed_codes": failed_codes,
        "failed_stamps": failed_stamps,
        "failed_slots": failed_slots,
    }


def _reconstruct_wheels(memory: Any) -> dict[int, int]:
    """Dựng lại vị trí 3 bánh số từ `tried_actions_log` (chỉ đếm các cú `ok=True`)."""
    return _analyze_lock_history(memory, {})["wheels"]


def _get_librarian_note(memory: Any, ctx: Mapping[str, Any]) -> str:
    """Lấy nội dung Tờ dặn từ `memory['_harness']['notes']` hoặc `<room_context>`."""
    if isinstance(memory, Mapping):
        hs = memory.get("_harness")
        notes = hs.get("notes") if isinstance(hs, Mapping) else None
        if isinstance(notes, Mapping):
            for k, v in notes.items():
                if any(tok in str(k).lower() for tok in ("tờ dặn", "thủ thư")):
                    return str(v).strip()
            for v in notes.values():
                low = str(v).lower()
                if any(tok in low for tok in ("lấy giúp", "nhờ bạn", "rút giúp", "tìm giúp")):
                    return str(v).strip()
    prompt = str(ctx.get("compressed_prompt") or "")
    m = re.search(r"-\s*\[[^\]]*Tờ dặn[^\]]*\]:\s*(.+?)(?=\n-\s*\[|\n\n|\Z)", prompt, re.IGNORECASE | re.DOTALL)
    if m:
        return m.group(1).strip()[:500]
    return ""


def _parse_pos_response(resp: Any, failed_slots: list[int]) -> int | None:
    if not isinstance(resp, Mapping):
        return None
    parsed = resp.get("parsed")
    if isinstance(parsed, Mapping) and parsed.get("pos") is not None:
        try:
            pos = int(parsed["pos"])
            if 1 <= pos <= 6 and pos not in failed_slots:
                return pos
        except (TypeError, ValueError):
            pass
    raw_txt = str(resp.get("text") or "")
    m = _POS_TEXT_RE.search(raw_txt)
    if m:
        pos = int(m.group(1) or m.group(2))
        if 1 <= pos <= 6 and pos not in failed_slots:
            return pos
    return None


def _next_wheel_or_unlock_action(
    snapshot: Snapshot,
    memory: Any,
    target_code: str,
) -> dict[str, Any] | None:
    """Trả cú bấm bánh số theo đường ngắn nhất (tăng/giảm ≤ 5 cú/bánh), xoay xong thì bấm Mở chốt ($0 LLM)."""
    if len(target_code) != 3 or not target_code.isdigit():
        return None
    if not _has_wheel_buttons(snapshot):
        return None

    cur = _reconstruct_wheels(memory)
    for idx in (1, 2, 3):
        t = int(target_code[idx - 1])
        c = cur[idx]
        if c == t:
            continue
        up = (t - c) % 10
        down = (c - t) % 10
        direction = "tăng" if up <= down else "giảm"
        btn = _find_wheel_button(snapshot, idx, direction) or _find_wheel_button(snapshot, idx, "tăng")
        if btn is None:
            return None
        return _click_dict(btn, f"xoay bánh {idx} đường ngắn nhất ({c}→{t}, {direction})")

    # Cả 3 bánh đã khớp mục tiêu -> xóa wheel_target và bấm Mở chốt khóa đồng
    hs = _get_harness_state(memory)
    if hs is not None:
        hs.pop("wheel_target", None)
    unlock_btn = _find_unlock_button(snapshot)
    if unlock_btn is not None:
        return _click_dict(unlock_btn, f"3 bánh số đã ở {target_code} → bấm mở chốt khóa đồng")
    return None


def _run_muc_luc_recovery(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: Mapping[str, Any],
    memory: Any,
    llm_tools: Mapping[str, Callable[..., Any]],
    hist: Mapping[str, Any],
) -> dict[str, Any] | None:
    """Quy trình sửa lỗi cố định sau đúng 1 lần mở khóa sai (đóng cận cảnh → 1 call Vision → đọc tem → xoay ngắn nhất → Mở chốt lần 2)."""
    hs = _get_harness_state(memory)
    if hs is None:
        return None

    cur_rooms = _cur_rooms_count(memory)
    rec = hs.get("recovery")
    if not isinstance(rec, dict) or rec.get("rooms_done") != cur_rooms:
        rec = {"rooms_done": cur_rooms, "new_pos": None, "new_stamp": "", "extra_failed_slots": []}
        hs["recovery"] = rec

    failed_stamps = set(hist["failed_stamps"])
    failed_codes = set(hist["failed_codes"])
    failed_slots = list(hist["failed_slots"])
    for p in rec.get("extra_failed_slots") or []:
        if p not in failed_slots:
            failed_slots.append(p)

    close_btn = _find_close_button(snapshot)
    shelf_digit = _get_shelf_digit(memory)

    # Kiểm tra nếu đang mở cận cảnh sách và thấy mã tem mới (khác failed_stamps)
    if rec.get("new_pos") and not rec.get("new_stamp") and close_btn is not None:
        close_nm = str(close_btn.get("name") or "").lower()
        if "hộp khóa" not in close_nm and "hộp khoá" not in close_nm:
            m_st = _STAMP_SEARCH_RE.search(str(snapshot.get("text") or ""))
            if m_st:
                found_st = m_st.group(0)
                if found_st not in failed_stamps:
                    rec["new_stamp"] = found_st
                else:
                    # Cuốn này trùng tem đã thử sai -> loại vị trí này và chọn lại
                    bad_p = int(rec["new_pos"])
                    if bad_p not in rec["extra_failed_slots"]:
                        rec["extra_failed_slots"].append(bad_p)
                    rec["new_pos"] = None
                    return _click_dict(close_btn, f"sách vị trí {bad_p} trùng tem đã sai ({found_st}) → đóng cận cảnh")

    # (c-2) Đã có tem mới -> đóng cận cảnh -> mở Hộp khóa -> xoay đường ngắn nhất -> Mở chốt lần 2 ($0 LLM)
    if rec.get("new_stamp"):
        if not shelf_digit:
            if close_btn is not None:
                return _click_dict(close_btn, "recovery: đóng cận cảnh để mở Ngăn thẻ đọc shelf_digit")
            drawer = _find_button(snapshot, _CARD_DRAWER_PROP_RE, region="Căn phòng")
            if drawer is not None:
                return _click_dict(drawer, "recovery: mở Ngăn thẻ đọc shelf_digit")
            return None

        target_code = shelf_digit + str(rec["new_stamp"])[-2:]
        if target_code in failed_codes:
            rec["new_stamp"] = ""
            rec["new_pos"] = None
        else:
            if _has_wheel_buttons(snapshot):
                hs["wheel_target"] = target_code
                return _next_wheel_or_unlock_action(snapshot, memory, target_code)
            if close_btn is not None:
                return _click_dict(close_btn, "recovery: đóng cận cảnh sách để mở Hộp khóa đồng")
            lock_prop = _find_lock_prop(snapshot)
            if lock_prop is not None:
                return _click_dict(lock_prop, f"recovery: mở Hộp khóa đồng để nhập mã mới {target_code}")
            return None

    # (c-1) Đã chọn vị trí mới `new_pos` nhưng chưa mở sách -> đóng cận cảnh nếu có, rồi bấm chọn sách vị trí `new_pos`
    if rec.get("new_pos"):
        if close_btn is not None:
            return _click_dict(close_btn, f"recovery: đóng cận cảnh trước khi mở sách vị trí {rec['new_pos']}")
        slot_btn = _find_slot_button(snapshot, int(rec["new_pos"]))
        if slot_btn is not None:
            return _click_dict(slot_btn, f"recovery: bấm chọn vật phẩm vị trí {rec['new_pos']} để đọc mã tem")
        return None

    # (a) Chưa chọn vị trí mới: bắt buộc đóng hết cận cảnh & bật đèn để kệ 6 ảnh hiện đầy đủ
    if close_btn is not None:
        return _click_dict(close_btn, "recovery: đóng cận cảnh để chụp ảnh đầy đủ kệ 6 ấn bản")
    if _count_shelf_images(snapshot) < 4:
        lamp = _find_lamp_prop(snapshot)
        if lamp is not None:
            return _click_dict(lamp, "recovery: bật Đèn để hiện kệ 6 ảnh")
        return None

    note_text = _get_librarian_note(memory, ctx)
    if not note_text:
        note_prop = _find_button(snapshot, _NOTE_PROP_RE, region="Căn phòng")
        if note_prop is not None:
            return _click_dict(note_prop, "recovery: mở Tờ dặn lấy mô tả trước khi đối chiếu ảnh kệ")

    # (b) Gọi đúng 1 lần call_chat(send_image=True) bằng gemini-3.8-flash soi từng ô 1..6 rồi chốt pos (trừ failed_slots)
    excluded_str = ", ".join(str(x) for x in sorted(failed_slots)) or "(không có)"
    sys_prompt = (
        "Bạn là chuyên gia thị giác đối chiếu chính xác 6 bìa sách trên kệ ảnh (mỗi ô có nhãn vị trí 1 đến 6 trên trang). "
        "Hãy soi kỹ từng chi tiết trực quan (màu bìa, hoa văn, biểu tượng, viền, dây đánh dấu, kiểu chữ/gáy sách) của từng ô 1..6 "
        'rồi đối chiếu với Tờ dặn trước khi chốt đáp án. Chỉ trả về ĐÚNG MỘT JSON object duy nhất: '
        '{"analysis": "<mô tả ngắn từng vị trí 1..6>", "pos": <số nguyên 1..6>}, không kèm văn bản ngoài JSON.'
    )
    user_prompt = (
        f"Dựa vào ảnh kệ 6 ấn bản và mô tả trên Tờ dặn:\n{note_text or '(xem trong ảnh)'}\n\n"
        f"Vị trí đã thử nhưng SAI (tuyệt đối KHÔNG chọn lại): [{excluded_str}].\n"
        'Hãy phân tích nhanh từng vị trí 1–6 (trừ vị trí đã sai) rồi chọn ĐÚNG 1 vị trí khớp nhất mọi chi tiết. '
        'Trả JSON {"analysis": "...", "pos": n}.'
    )
    resp = llm_tools["call_chat"](
        system_prompt=sys_prompt,
        user_text=user_prompt,
        model="gemini-3.8-flash",
        reasoning_effort="medium",
        max_output_tokens=1500,
        temperature=0.0,
        send_image=True,
    )
    pos = _parse_pos_response(resp, failed_slots)
    if pos is None:
        resp2 = llm_tools["call_chat"](
            system_prompt=sys_prompt,
            user_text=user_prompt + '\nLƯU Ý: Chỉ trả đúng JSON {"pos": n} với n là số từ 1 đến 6 khác vị trí đã sai.',
            model="gemini-3.8-flash",
            reasoning_effort="none",
            max_output_tokens=1000,
            temperature=0.0,
            send_image=True,
        )
        pos = _parse_pos_response(resp2, failed_slots)

    if pos is not None:
        rec["new_pos"] = pos
        slot_btn = _find_slot_button(snapshot, pos)
        if slot_btn is not None:
            return _click_dict(slot_btn, f"recovery vision chọn vị trí {pos} (loại trừ {excluded_str}) → bấm xem sách")
    return {"type": "wait", "reason": "recovery vision chưa tách được vị trí hợp lệ — thử lại bước sau"}


def _guard_visual_triage(snapshot: Snapshot, action: dict[str, Any]) -> dict[str, Any]:
    """Tuyệt đối không để `visual_triage_shelf` đi tới runtime khi trang có < 4 ảnh `role=img`."""
    if _count_shelf_images(snapshot) >= 4:
        return action
    lamp = _find_lamp_prop(snapshot)
    if lamp is not None:
        return _click_dict(lamp, "chưa bật đèn (chưa có ≥ 4 ảnh kệ) → bật Đèn trước khi gọi thị giác")
    return {"type": "wait", "reason": "chưa có ≥ 4 ảnh kệ sách — chặn visual_triage_shelf"}


def _redirect_missing_muc_luc_step(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: Mapping[str, Any],
    memory: Any,
    shelf_digit: str,
    stamps: list[str],
    code: str,
) -> dict[str, Any]:
    """Dẫn về bước còn thiếu ở Phòng Mục Lục thay vì xoay mã đoán mò (như '400')."""
    if not shelf_digit:
        pull_btn = _find_button(snapshot, _PULL_DRAWER_BTN_RE)
        if pull_btn is not None:
            return _click_dict(pull_btn, "chưa có shelf_digit → kéo ngăn thẻ để đọc chữ số đầu")
        drawer = _find_button(snapshot, _CARD_DRAWER_PROP_RE, region="Căn phòng")
        if drawer is not None:
            return _click_dict(drawer, "chưa có shelf_digit → mở Ngăn thẻ đọc chữ số đầu")

    if _count_shelf_images(snapshot) < 4:
        lamp = _find_lamp_prop(snapshot)
        if lamp is not None:
            return _click_dict(lamp, "chưa có mã tem LC-xx và kệ chưa sáng → bật Đèn")

    if not stamps:
        pick = _get_vision_pick(memory, ctx)
        if pick is None:
            if route.get("use_visual_decision") and _count_shelf_images(snapshot) >= 4:
                return {"type": "visual_triage_shelf", "reason": "chưa có kết quả thị giác kệ ảnh để chọn sách đọc mã tem"}
        else:
            slot_btn = _find_slot_button(snapshot, pick)
            if slot_btn is not None:
                return _click_dict(slot_btn, f"đã có SLOT_{pick} nhưng chưa đọc mã tem → mở sách vị trí {pick}")

    return {
        "type": "wait",
        "reason": f"từ chối xoay mã {code!r}: chưa khớp shelf_digit ({shelf_digit or '?'}) + mã tem hợp lệ ({','.join(stamps) or 'chưa có'})",
    }


def _intercept_set_lock_wheels(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: Mapping[str, Any],
    memory: Any,
    parsed: Mapping[str, Any],
) -> dict[str, Any]:
    """Chỉ xoay bánh số khi đã có đủ `shelf_digit` + `LC-xx` chưa thử sai và `code` khớp cả hai."""
    code = re.sub(r"\D", "", str(parsed.get("code") or ""))
    hist = _analyze_lock_history(memory, ctx)
    failed_codes = set(hist["failed_codes"])
    failed_stamps = set(hist["failed_stamps"])

    if hist["unlock_fails"] >= 2:
        return {"type": "done", "reason": "đã mở khóa sai 2 lần — dừng để tránh phạt -1 ở lần thứ 3"}

    shelf_digit = _get_shelf_digit(memory)
    all_stamps = _current_room_stamps(memory)
    valid_stamps = [s for s in all_stamps if s not in failed_stamps]
    valid_suffixes = {s[-2:] for s in valid_stamps}

    hs = _get_harness_state(memory)
    is_verified_combo = (
        len(code) == 3
        and code not in failed_codes
        and bool(shelf_digit)
        and bool(valid_suffixes)
        and code[0] == shelf_digit
        and code[1:] in valid_suffixes
    )
    if not is_verified_combo:
        if hs is not None:
            hs.pop("wheel_target", None)
        return _redirect_missing_muc_luc_step(snapshot, route, ctx, memory, shelf_digit, valid_stamps, code)

    if _has_wheel_buttons(snapshot):
        if hs is not None:
            hs["wheel_target"] = code
        act = _next_wheel_or_unlock_action(snapshot, memory, code)
        if act is not None:
            return act
    lock_prop = _find_lock_prop(snapshot)
    if lock_prop is not None:
        return _click_dict(lock_prop, "mở Hộp khóa đồng trước khi xoay bánh số")
    return {"type": "wait", "reason": f"chưa sẵn sàng xoay bánh số ({code})"}


def _postprocess_action(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: Mapping[str, Any],
    memory: Any,
    action: dict[str, Any],
) -> dict[str, Any]:
    atype = action.get("type")
    if atype == "visual_triage_shelf":
        return _guard_visual_triage(snapshot, action)
    if atype == "set_lock_wheels":
        return _intercept_set_lock_wheels(snapshot, route, ctx, memory, action)
    return action


def _maybe_auto_open_lock(
    snapshot: Snapshot,
    ctx: Mapping[str, Any],
    memory: Any,
    hist: Mapping[str, Any],
) -> dict[str, Any] | None:
    """Khi đã có đủ shelf_digit + mã tem từ đúng ô sách vision_pick mà chưa mở Hộp khóa -> tự đóng cận cảnh / mở Hộp khóa ($0)."""
    if hist["unlock_fails"] > 0 or _has_wheel_buttons(snapshot):
        return None
    shelf_digit = _get_shelf_digit(memory)
    if not shelf_digit:
        return None
    pick = _get_vision_pick(memory, ctx)
    if pick is None or not isinstance(memory, Mapping):
        return None

    prog = memory.get("progress_log") if isinstance(memory.get("progress_log"), Mapping) else {}
    tried_log = list(memory.get("tried_actions_log") or prog.get("tried_actions_log") or [])
    cur_rooms = _cur_rooms_count(memory)
    failed_stamps = set(hist["failed_stamps"])
    failed_codes = set(hist["failed_codes"])

    # Phải đã bấm thành công vào đúng ô sách `pick` trong phòng hiện tại
    first_slot_idx: int | None = None
    for idx, entry in enumerate(tried_log):
        if not isinstance(entry, Mapping) or not entry.get("ok"):
            continue
        m_slot = _SLOT_BTN_RE.search(str(entry.get("name") or ""))
        if m_slot and int(m_slot.group(1) or m_slot.group(2)) == pick:
            first_slot_idx = idx
            break
    if first_slot_idx is None:
        return None

    hs = _get_harness_state(memory)
    if hs is None:
        return None
    chosen_cand: Mapping[str, Any] | None = None
    for c in reversed(hs.get("stamp_candidates") or []):
        if not isinstance(c, Mapping):
            continue
        st = str(c.get("stamp") or "").strip()
        if not _STAMP_FULL_RE.match(st) or st in failed_stamps:
            continue
        if int(c.get("rooms_done", 0)) != cur_rooms:
            continue
        if int(c.get("log_len", -1)) > first_slot_idx:
            chosen_cand = c
            break
    if chosen_cand is None:
        return None

    stamp = str(chosen_cand["stamp"]).strip()
    target_code = shelf_digit + stamp[-2:]
    if target_code in failed_codes:
        return None

    # Kể từ lúc đọc tem, Hộp khóa đồng chưa từng được mở thành công
    read_log_len = int(chosen_cand.get("log_len", 0))
    for entry in tried_log[read_log_len:]:
        if not isinstance(entry, Mapping) or not entry.get("ok"):
            continue
        nm = str(entry.get("name") or "")
        if _LOCK_PROP_RE.search(nm) or _WHEEL_ACTION_RE.search(nm) or _UNLOCK_BTN_RE.search(nm):
            return None

    close_btn = _find_close_button(snapshot)
    if close_btn is not None:
        return _click_dict(
            close_btn,
            f"đã đủ shelf_digit ({shelf_digit}) + mã tem ({stamp}) từ vị trí {pick} → đóng cận cảnh để mở Hộp khóa đồng",
        )

    lock_prop = _find_lock_prop(snapshot)
    if lock_prop is not None:
        hs["wheel_target"] = target_code
        return _click_dict(
            lock_prop,
            f"đã đủ shelf_digit ({shelf_digit}) + mã tem ({stamp}) từ vị trí {pick} → tự mở Hộp khóa đồng ($0)",
        )
    return None


def run_agent_step(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    llm_tools: Mapping[str, Callable[..., Any]],
) -> dict[str, Any] | None:
    """Thực thi vòng suy luận 1 bước: xoay bánh số ngắn nhất ($0) + recovery sau 1 lần mở sai + gọi LLM."""
    memory = ctx.get("memory")
    hs = _get_harness_state(memory)

    # 0. Nếu đang xoay dở bánh số theo mục tiêu và Hộp khóa đồng đang mở -> trả ngay cú bấm ($0, 0 call LLM)
    if hs is not None and hs.get("wheel_target"):
        if _has_wheel_buttons(snapshot):
            wheel_act = _next_wheel_or_unlock_action(snapshot, memory, str(hs["wheel_target"]))
            if wheel_act is not None:
                return wheel_act
        hs.pop("wheel_target", None)

    # 0.5. Tại Phòng Mục Lục (khi chưa mở khóa): xử lý sau 1 lần mở sai (recovery cố định), >= 2 lần (dừng), hoặc đủ tem+chữ số (tự mở Hộp khóa $0)
    if _is_muc_luc_room(snapshot) and not _has_verified_stamp(memory):
        hist = _analyze_lock_history(memory, ctx)
        if hist["unlock_fails"] >= 2:
            if hs is not None:
                hs.pop("wheel_target", None)
                hs.pop("recovery", None)
            return {"type": "done", "reason": "đã mở khóa sai 2 lần — dừng để tránh phạt -1 ở lần thứ 3"}
        if hist["unlock_fails"] == 1:
            rec_act = _run_muc_luc_recovery(snapshot, route, ctx, memory, llm_tools, hist)
            if rec_act is not None:
                return rec_act
        if hist["unlock_fails"] == 0:
            auto_lock_act = _maybe_auto_open_lock(snapshot, ctx, memory, hist)
            if auto_lock_act is not None:
                return auto_lock_act

    sys_p = llm_tools["compose_system_prompt"](route.get("context_id"))
    user_text = str(ctx.get("compressed_prompt") or "")
    send_img = bool(route.get("send_image", False))
    base_model = str(route.get("model") or "")
    base_effort = str(route.get("reasoning_effort") or "default")
    max_tokens = route.get("max_output_tokens")
    temperature = route.get("temperature")

    # Lần gọi 1: theo đúng cấu hình router đã chọn
    resp = llm_tools["call_chat"](
        system_prompt=sys_p,
        user_text=user_text,
        model=base_model,
        reasoning_effort=base_effort,
        max_output_tokens=max_tokens,
        temperature=temperature,
        send_image=send_img,
    )
    parsed = resp.get("parsed") if isinstance(resp, Mapping) else None
    truncated = bool(isinstance(resp, Mapping) and resp.get("is_truncated"))
    if _is_valid_action(parsed) and not truncated:
        return _postprocess_action(snapshot, route, ctx, memory, dict(parsed))  # type: ignore[arg-type]

    # Lần gọi 2 (tối đa 1 lần retry khi JSON lỗi / bị cắt cụt): gấp đôi max_output_tokens (<=3000), reasoning_effort="none"
    retry_model = _next_tier_model(base_model)
    base_cap = int(max_tokens) if max_tokens is not None else 500
    retry_max_tokens = min(3000, max(1000, base_cap * 2))
    retry_text = (
        f"{user_text}\n\n"
        "[LƯU Ý ĐỊNH DẠNG] Phản hồi trước bị cắt cụt hoặc không phải JSON hành động hợp lệ. "
        'Hãy trả về ĐÚNG MỘT JSON object ngắn gọn duy nhất có trường "type" hợp lệ, không kèm văn bản ngoài JSON.'
    )
    resp2 = llm_tools["call_chat"](
        system_prompt=sys_p,
        user_text=retry_text,
        model=retry_model,
        reasoning_effort="none",
        max_output_tokens=retry_max_tokens,
        temperature=0.0 if temperature is None else temperature,
        send_image=send_img,
    )
    parsed2 = resp2.get("parsed") if isinstance(resp2, Mapping) else None
    if _is_valid_action(parsed2):
        return _postprocess_action(snapshot, route, ctx, memory, dict(parsed2))  # type: ignore[arg-type]
    # Không trả None (tránh runtime gọi lại đúng cấu hình vừa lỗi gây HARNESS_ERROR)
    return {"type": "wait", "reason": "phản hồi JSON lỗi/cắt cụt sau retry — chờ bước sau gọi lại"}
