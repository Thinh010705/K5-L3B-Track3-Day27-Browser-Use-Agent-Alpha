"""Mô-đun [6] — Vòng suy luận 1 bước gọi LLM thật có đo lường (`harness/agent/agent_loop.py`)."""
from __future__ import annotations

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


def run_agent_step(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    llm_tools: Mapping[str, Callable[..., Any]],
) -> dict[str, Any] | None:
    """Thực thi vòng suy luận 1 bước bằng `llm_tools` (D7: JSON lỗi → gọi lại 1 lần với model cao hơn 1 bậc)."""
    _ = snapshot
    sys_p = llm_tools["compose_system_prompt"](route.get("context_id"))
    user_text = str(ctx.get("compressed_prompt") or "")
    send_img = bool(route.get("send_image", False) and not route.get("use_visual_decision", False))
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
    if _is_valid_action(parsed):
        return dict(parsed)  # type: ignore[arg-type]

    # Lần gọi 2 (tối đa 1 lần retry khi JSON lỗi / thiếu `type`): nâng 1 bậc model
    retry_model = _next_tier_model(base_model)
    retry_text = (
        f"{user_text}\n\n"
        "[LƯU Ý ĐỊNH DẠNG] Phản hồi trước không phải JSON hành động hợp lệ. "
        'Hãy trả về ĐÚNG MỘT JSON object duy nhất có trường "type" hợp lệ, không kèm văn bản ngoài JSON.'
    )
    resp2 = llm_tools["call_chat"](
        system_prompt=sys_p,
        user_text=retry_text,
        model=retry_model,
        reasoning_effort="low",
        max_output_tokens=max_tokens if max_tokens is not None else 500,
        temperature=0.0 if temperature is None else temperature,
        send_image=send_img,
    )
    parsed2 = resp2.get("parsed") if isinstance(resp2, Mapping) else None
    if _is_valid_action(parsed2):
        return dict(parsed2)  # type: ignore[arg-type]
    return None
