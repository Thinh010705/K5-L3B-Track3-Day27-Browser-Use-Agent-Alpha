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
_PULL_DRAWER_BTN_RE = re.compile(r"kéo ngăn thẻ", re.IGNORECASE)
_STAMP_FULL_RE = re.compile(r"^LC-\d{2}$")
_SLOT_RE = re.compile(r"SLOT_(\d)")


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
    prog = memory.get("progress_log") if isinstance(memory.get("progress_log"), Mapping) else {}
    cur_rooms = len(prog.get("rooms_completed") or [])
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
            raw = str(hs.get("vision_pick"))
            m = re.search(r"(\d)", raw)
            if m:
                return int(m.group(1))
    prompt = str(ctx.get("compressed_prompt") or "")
    m2 = _SLOT_RE.search(prompt)
    if m2:
        return int(m2.group(1))
    return None


def _reconstruct_wheels(memory: Any) -> dict[int, int]:
    """Dựng lại vị trí 3 bánh số từ `tried_actions_log` (chỉ đếm các cú `ok=True`)."""
    wheels = {1: 0, 2: 0, 3: 0}
    if not isinstance(memory, Mapping):
        return wheels
    prog = memory.get("progress_log") if isinstance(memory.get("progress_log"), Mapping) else {}
    tried_log = memory.get("tried_actions_log") or prog.get("tried_actions_log") or []
    for entry in tried_log:
        if not isinstance(entry, Mapping) or not entry.get("ok"):
            continue
        m = _WHEEL_ACTION_RE.search(str(entry.get("name") or ""))
        if not m:
            continue
        idx = int(m.group(1))
        delta = 1 if m.group(2).lower() == "tăng" else -1
        wheels[idx] = (wheels[idx] + delta) % 10
    return wheels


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
            slot_btn = _find_button(
                snapshot,
                re.compile(rf"(?:vật phẩm|ấn bản)\s+vị trí\s+{pick}\b|vị trí\s+{pick}$", re.IGNORECASE),
            )
            if slot_btn is not None:
                return _click_dict(slot_btn, f"đã có SLOT_{pick} nhưng chưa đọc mã tem → mở sách vị trí {pick}")

    return {
        "type": "wait",
        "reason": f"từ chối xoay mã {code!r}: chưa khớp shelf_digit ({shelf_digit or '?'}) + mã tem ({','.join(stamps) or 'chưa có'})",
    }


def _intercept_set_lock_wheels(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: Mapping[str, Any],
    memory: Any,
    parsed: Mapping[str, Any],
) -> dict[str, Any]:
    """Chỉ xoay bánh số khi đã có đủ `shelf_digit` + `LC-xx` cùng phòng và `code` khớp cả hai."""
    code = re.sub(r"\D", "", str(parsed.get("code") or ""))
    shelf_digit = _get_shelf_digit(memory)
    stamps = _current_room_stamps(memory)
    stamp_suffixes = {s[-2:] for s in stamps}

    hs = _get_harness_state(memory)
    is_verified_combo = (
        len(code) == 3
        and bool(shelf_digit)
        and bool(stamp_suffixes)
        and code[0] == shelf_digit
        and code[1:] in stamp_suffixes
    )
    if not is_verified_combo:
        if hs is not None:
            hs.pop("wheel_target", None)
        return _redirect_missing_muc_luc_step(snapshot, route, ctx, memory, shelf_digit, stamps, code)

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


def run_agent_step(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    llm_tools: Mapping[str, Callable[..., Any]],
) -> dict[str, Any] | None:
    """Thực thi vòng suy luận 1 bước: xoay bánh số ngắn nhất ($0) + gọi LLM (D7: JSON lỗi/cắt cụt → retry)."""
    memory = ctx.get("memory")
    hs = _get_harness_state(memory)

    # 0. Nếu đang xoay dở bánh số theo mục tiêu và Hộp khóa đồng đang mở -> trả ngay cú bấm ($0, 0 call LLM)
    if hs is not None and hs.get("wheel_target"):
        if _has_wheel_buttons(snapshot):
            wheel_act = _next_wheel_or_unlock_action(snapshot, memory, str(hs["wheel_target"]))
            if wheel_act is not None:
                return wheel_act
        hs.pop("wheel_target", None)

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
