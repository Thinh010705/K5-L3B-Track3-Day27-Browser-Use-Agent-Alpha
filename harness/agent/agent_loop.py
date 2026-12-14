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

_WHEEL_ACTION_RE = re.compile(r"bánh số\s*([123])\s*:\s*(tăng|giảm)", re.IGNORECASE)
_UNLOCK_BTN_RE = re.compile(r"mở\s*chốt", re.IGNORECASE)
_LOCK_PROP_RE = re.compile(r"hộp\s*kh[oó]a\s*đồng|hộp\s*kho[aá]\s*đồng", re.IGNORECASE)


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


def _has_wheel_buttons(snapshot: Snapshot) -> bool:
    for r in snapshot.get("refs") or []:
        if isinstance(r, Mapping) and r.get("role") == "button":
            if _WHEEL_ACTION_RE.search(str(r.get("name") or "")):
                return True
    return False


def _find_wheel_button(snapshot: Snapshot, idx: int, direction: str) -> Mapping[str, Any] | None:
    pat = re.compile(rf"^bánh số\s*{idx}\s*:\s*{re.escape(direction)}$", re.IGNORECASE)
    for r in snapshot.get("refs") or []:
        if isinstance(r, Mapping) and r.get("role") == "button":
            if pat.search(str(r.get("name") or "").strip()):
                return r
    return None


def _find_unlock_button(snapshot: Snapshot) -> Mapping[str, Any] | None:
    for r in snapshot.get("refs") or []:
        if isinstance(r, Mapping) and r.get("role") == "button":
            if _UNLOCK_BTN_RE.search(str(r.get("name") or "")):
                return r
    return None


def _find_lock_prop(snapshot: Snapshot) -> Mapping[str, Any] | None:
    for r in snapshot.get("refs") or []:
        if isinstance(r, Mapping) and r.get("role") == "button" and r.get("region") == "Căn phòng":
            if _LOCK_PROP_RE.search(str(r.get("name") or "")):
                return r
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
        return {
            "type": "click_ref",
            "ref": str(btn.get("ref") or ""),
            "name": str(btn.get("name") or ""),
            "role": "button",
            "region": str(btn.get("region") or ""),
            "reason": f"xoay bánh {idx} đường ngắn nhất ({c}→{t}, {direction})",
        }

    # Cả 3 bánh đã khớp mục tiêu -> xóa wheel_target và bấm Mở chốt khóa đồng
    hs = _get_harness_state(memory)
    if hs is not None:
        hs.pop("wheel_target", None)
    unlock_btn = _find_unlock_button(snapshot)
    if unlock_btn is not None:
        return {
            "type": "click_ref",
            "ref": str(unlock_btn.get("ref") or ""),
            "name": str(unlock_btn.get("name") or ""),
            "role": "button",
            "region": str(unlock_btn.get("region") or ""),
            "reason": f"3 bánh số đã ở {target_code} → bấm mở chốt khóa đồng",
        }
    return None


def _intercept_set_lock_wheels(
    snapshot: Snapshot,
    memory: Any,
    parsed: Mapping[str, Any],
) -> dict[str, Any]:
    """Chặn `set_lock_wheels` khỏi hàng đợi tăng-only của runtime; tự xoay đường ngắn nhất."""
    code = re.sub(r"\D", "", str(parsed.get("code") or ""))
    if len(code) == 3 and _has_wheel_buttons(snapshot):
        hs = _get_harness_state(memory)
        if hs is not None:
            hs["wheel_target"] = code
        act = _next_wheel_or_unlock_action(snapshot, memory, code)
        if act is not None:
            return act
    if not _has_wheel_buttons(snapshot):
        lock_prop = _find_lock_prop(snapshot)
        if lock_prop is not None:
            return {
                "type": "click_ref",
                "ref": str(lock_prop.get("ref") or ""),
                "name": str(lock_prop.get("name") or ""),
                "role": "button",
                "region": str(lock_prop.get("region") or ""),
                "reason": "mở Hộp khóa đồng trước khi xoay bánh số",
            }
    return {"type": "wait", "reason": f"chưa sẵn sàng xoay bánh số ({code})"}


def run_agent_step(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    llm_tools: Mapping[str, Callable[..., Any]],
) -> dict[str, Any] | None:
    """Thực thi vòng suy luận 1 bước: xoay bánh số ngắn nhất ($0) + gọi LLM (D7: JSON lỗi → retry +1 bậc)."""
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
        out = dict(parsed)  # type: ignore[arg-type]
        if out.get("type") == "set_lock_wheels":
            return _intercept_set_lock_wheels(snapshot, memory, out)
        return out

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
        out2 = dict(parsed2)  # type: ignore[arg-type]
        if out2.get("type") == "set_lock_wheels":
            return _intercept_set_lock_wheels(snapshot, memory, out2)
        return out2
    # Không trả None (tránh runtime gọi lại đúng cấu hình vừa lỗi gây HARNESS_ERROR)
    return {"type": "wait", "reason": "phản hồi JSON lỗi/cắt cụt sau retry — chờ bước sau gọi lại"}
