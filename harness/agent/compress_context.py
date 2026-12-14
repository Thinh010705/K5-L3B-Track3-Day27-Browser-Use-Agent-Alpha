"""Mô-đun [5] — Nén & tổ chức ngữ cảnh gửi cho LLM ở mỗi bước (`harness/agent/compress_context.py`)."""
from __future__ import annotations

import json
import re
from typing import Any, Mapping

from harness.runtime.types import Snapshot, StepContext


def compress_context(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    default_prompt: str,
) -> str:
    """Tinh gọn `default_prompt` trước khi `harness/runtime/runner.py` gắn vào `ctx["compressed_prompt"]` cho `run_agent_step`.

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k CompressContext   # $0, kiểm kiểu trả về & giới hạn 60.000 ký tự

    Bản nền đang chạy (Naive Baseline):
      Trả nguyên vẹn `default_prompt` do `harness/runtime/runner.py` dựng sẵn. Chạy đúng 100% ngay phút đầu
      nhưng mang đầy đủ toàn bộ token A11y và lịch sử bước cũ.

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
    _ = (snapshot, route)
    try:
        _remember_vision_pick(default_prompt, ctx)
        out = _compress(default_prompt)
    except Exception:  # noqa: BLE001 — nén lỗi thì gửi nguyên bản, không bao giờ làm hỏng bước
        return default_prompt
    # Chốt an toàn: phải còn đủ các khối bằng chứng, không rỗng, không dài hơn bản gốc.
    if not out.strip() or len(out) > min(len(default_prompt), MAX_PROMPT_CHARS):
        return default_prompt
    if any(tag in default_prompt and tag not in out for tag in REQUIRED_TAGS):
        return default_prompt
    return out


MAX_PROMPT_CHARS = 60_000
LOG_KEEP = 10  # số thao tác gần nhất của phòng hiện tại được giữ lại trong <progress_log>
LOG_FIELDS = ("action_type", "name", "region", "ok", "error_code", "gate_verdict", "detail")
FACT_FIELDS = ("value", "status")
REQUIRED_TAGS = (
    "<delegation>", "<progress_log>", "<verified_facts>", "<unverified_hypotheses>",
    "<route_and_tools>", "<room_context>", "<current_snapshot>", "interactive_refs:",
)
_VISION_RE = re.compile(r"vision_shelf_result\W+SLOT_(\d+)")


def _dump(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def _sub_block(text: str, tag: str, fn: Any) -> str:
    """Thay nội dung JSON trong <tag>...</tag> bằng fn(json); giữ nguyên nếu không tách được JSON."""
    pat = re.compile(rf"(<{tag}>\n)(.*?)(\n</{tag}>)", re.DOTALL)
    m = pat.search(text)
    if not m:
        return text
    body = m.group(2)
    header = ""
    if not body.lstrip().startswith(("{", "[")):
        header, _, body = body.partition("\n")  # vd. dòng nhãn chống tiêm nhiễm đầu <unverified_hypotheses>
        header += "\n"
    try:
        new_body = header + fn(json.loads(body))
    except (ValueError, TypeError):
        return text
    return text[: m.start(2)] + new_body + text[m.end(2):]


def _slim_progress(prog: Any) -> str:
    if not isinstance(prog, dict):
        return _dump(prog)
    log = [e for e in (prog.get("tried_actions_log") or []) if isinstance(e, dict)]
    room = log[-1].get("room") if log else None
    tail = [e for e in log if e.get("room") == room][-LOG_KEEP:]
    slim = {
        "rooms_completed": prog.get("rooms_completed") or [],
        "page_events": prog.get("page_events") or {},
        "recent_actions_in_room": [{k: e[k] for k in LOG_FIELDS if e.get(k) not in (None, "")} for e in tail],
        "older_actions_omitted": max(0, len(log) - len(tail)),
    }
    return _dump(slim)


def _slim_facts(facts: Any) -> str:
    def slim(entry: Any) -> Any:
        return {k: entry[k] for k in FACT_FIELDS if k in entry} if isinstance(entry, dict) else entry
    if isinstance(facts, dict):
        return _dump({k: slim(v) for k, v in facts.items()})
    if isinstance(facts, list):
        return _dump([dict(slim(v), key=v.get("key")) if isinstance(v, dict) else v for v in facts])
    return _dump(facts)


def _compress(prompt: str) -> str:
    out = _sub_block(prompt, "delegation", _dump)
    out = _sub_block(out, "progress_log", _slim_progress)
    out = _sub_block(out, "verified_facts", _slim_facts)
    out = _sub_block(out, "unverified_hypotheses", _slim_facts)
    out = _sub_block(out, "route_and_tools", _dump)
    # Danh sách ref hiện tại: giữ đủ mọi phần tử, chỉ bỏ thụt lề JSON.
    m = re.search(r"(interactive_refs:\n)(.*?)(\n</current_snapshot>)", out, re.DOTALL)
    if m:
        try:
            out = out[: m.start(2)] + _dump(json.loads(m.group(2))) + out[m.end(2):]
        except (ValueError, TypeError):
            pass
    return out


def _remember_vision_pick(prompt: str, ctx: Any) -> None:
    """Ghi ô sách công cụ thị giác đã chọn vào memory["_harness"]["vision_pick"] (hợp đồng Mục 5.2)."""
    m = _VISION_RE.search(prompt)
    mem = ctx.get("memory") if isinstance(ctx, dict) else None
    if m and isinstance(mem, dict):
        state = mem.setdefault("_harness", {})
        if isinstance(state, dict):
            state["vision_pick"] = int(m.group(1))
