"""Mô-đun [4] — Định tuyến 5 model Gemini, cắt khối `SKILL.md` & bật thị giác kệ ảnh (`harness/agent/router.py`)."""
from __future__ import annotations

import re
import unicodedata
from typing import Any

from harness.runtime.models_catalog import cheapest_chat_model, list_models
from harness.runtime.types import ModelRoute, Snapshot, StepContext


def select_model(snapshot: Snapshot, ctx: StepContext) -> ModelRoute:
    """Chọn model Gemini từ `harness/runtime/config/models_allowed.json`, khối `context_id` và cờ thị giác `use_visual_decision`.

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k Router   # $0, kiểm định tuyến model & không đếm screen_index

    Bản nền đang chạy (Naive Baseline):
      Luôn trả về model chat rẻ nhất (`cheapest_chat_model()`) với `reasoning_effort="low"`,
      `use_visual_decision=False`, `send_image=False`, `context_id=None`. Nhờ vậy bản nền chạy `--live`
      rất rẻ (theo đơn giá thấp nhất trong `harness/runtime/config/models_allowed.json`) nhưng sẽ bị "mù chữ" ở Phòng Kệ 6 Ảnh (không bật `gemini-decision-1`) và gửi trọn
      `SKILL.md` ở mọi bước.

    Tiêu chí kiểm chứng (Verification Criteria):
      - Tên `model` PHẢI nằm trong 5 model chat của `harness/runtime/config/models_allowed.json` (tuyệt đối không
        gán `gemini-decision-1` vào khóa `"model"` — công cụ thị giác chỉ bật qua `use_visual_decision=True`).
      - Không rẽ nhánh theo `screen_index` hay `step_index` (thứ tự phòng đảo giữa Đề 1 / Đề 2 / Đề ẩn).
      - Phát hiện kệ ảnh có nhiều `role="img"` thiếu mô tả chi tiết bìa sách để bật `use_visual_decision=True`.

    [Lựa chọn kiến trúc · Architecture Choice]:
      Cân bằng giữa chất lượng suy luận (`A`, `S`) và chi phí chuẩn (`E`, thưởng `+5` khi `T <= 0,5 × T₀`):
      chọn bậc model nào cho bước đọc chữ thường vs bước đối soát thu ngân/quy chế phức tạp, mức
      `reasoning_effort`, và có cắt `context_id` trong `harness/SKILL.md` để giảm ~50% token hay không.
    """
    refs = snapshot.get("refs") or []
    img_refs = [r for r in refs if r.get("role") == "img"]
    has_alert = bool(snapshot.get("alerts"))
    has_otp_input = any(str(r.get("autocomplete") or "").casefold() == "one-time-code" for r in refs)
    failures = int(ctx.get("consecutive_failures") or 0)
    upgrade_requested = bool(ctx.get("weak_requested_upgrade"))
    context_id = _detect_context(refs)
    shelf_visible = len(img_refs) >= VISUAL_MIN_IMAGES
    # Các luật nâng bậc (0, 1) xét TRƯỚC luật kệ ảnh: kệ ảnh hiện suốt phòng, nếu xét trước sẽ che mất chống lặp.
    room_log = _current_room_log(ctx, ROOM_CODE.get(context_id or ""))

    # Ưu tiên 0 — Đã bấm mở khóa mà phòng chưa qua (mã sai: thường do chọn nhầm sách hoặc đọc nhầm chữ số).
    # Nâng model khá + gửi ảnh chụp để tự nhìn bìa sách / thẻ (3.8-flash kèm ảnh tốn ~3 lần mà không chính xác hơn rõ rệt).
    failed_unlocks = sum(
        1 for e in room_log
        if e.get("ok") and e.get("action_type") == "click_ref" and UNLOCK_NAME.search(_fold(e.get("name")))
    )
    if failed_unlocks >= 1:
        return _route(
            BALANCED_MODEL, "medium", context_id or "muc_luc",
            use_visual=shelf_visible,  # kệ ảnh còn hiện → giữ thị giác bật, tránh bị ghi "chọn mù"
            send_image=True,
            subgoal="mở khóa sai — đối chiếu lại Tờ dặn, bìa sách, mã tem và chữ số Ngăn thẻ trước khi thử lại",
            reason=f"đã bấm mở khóa {failed_unlocks} lần trong phòng này mà chưa qua phòng",
        )

    # Ưu tiên 1 — Thất bại liên tiếp, model yếu xin nâng bậc, hoặc lặp lại đúng 1 thao tác (dấu hiệu đi vòng).
    repeats = _loop_count(room_log)
    if failures >= ESCALATE_AFTER_FAILURES or upgrade_requested or repeats >= LOOP_REPEATS:
        return _route(
            STRONG_MODEL, "low", context_id,
            use_visual=shelf_visible,  # kệ ảnh còn hiện → giữ thị giác bật, tránh bị ghi "chọn mù"
            subgoal="gỡ tình huống kẹt: đổi cách làm, không lặp lại thao tác vừa thử",
            reason=f"consecutive_failures={failures}, weak_requested_upgrade={upgrade_requested}, lặp={repeats}",
        )

    # Ưu tiên 2 — Kệ nhiều ảnh: kênh chữ chỉ có "Ấn bản vị trí k", phải bật công cụ thị giác gemini-decision-1.
    if shelf_visible:
        return _route(
            CHEAP_MODEL, "none", context_id or "muc_luc",
            use_visual=True,
            subgoal="đối chiếu kệ ảnh với Tờ dặn bằng công cụ thị giác",
            reason=f"{len(img_refs)} phần tử role=img, chữ không mô tả bìa sách",
        )

    # Ưu tiên 2b — Khí Áp: phòng ngắn nhưng phải suy luận quy chế → giữ 1 model cho cả phòng (không đổi qua lại gây ping-pong).
    if context_id == "khi_ap":
        return _route(
            BALANCED_MODEL, "low", context_id,
            subgoal="đọc Hồ sơ và Bảng quy chế rồi mới chọn bao gói, ngăn tủ",
            reason="khu vực quy chế bảo quản: dùng ổn định 1 model cho cả phòng",
        )

    # Ưu tiên 3 — Bước nhạy cảm: có cảnh báo, ô OTP, biểu mẫu thanh toán, hoặc đang đọc quy chế / hồ sơ.
    risky = _risky_reason(refs, has_alert, has_otp_input)
    if risky:
        return _route(
            BALANCED_MODEL, "low", context_id,
            subgoal="bước nhiều ràng buộc hoặc không hoàn tác",
            reason=risky,
        )

    # Ưu tiên 4 — Mọi bước khác: model rẻ nhất, không suy nghĩ thêm.
    return _route(CHEAP_MODEL, "none", context_id, subgoal="đọc nhãn và điều hướng", reason="bước thường")


# ---- Bảng bậc model đã chốt (kế hoạch Mục 5.6, D5, D6)
CHEAP_MODEL = "gemini-2.5-flash-lite"
BALANCED_MODEL = "gemini-3.5-flash-lite"
STRONG_MODEL = "gemini-3.8-flash"
VISUAL_MIN_IMAGES = 4
ESCALATE_AFTER_FAILURES = 2
# Token suy nghĩ tính chung vào trần đầu ra → trần thấp làm JSON bị cắt cụt khi reasoning bật.
MAX_OUTPUT_TOKENS = {"none": 500, "low": 1500, "medium": 1500, "high": 3000}
TEMPERATURE = 0.0

# Nhận diện khu vực theo tên đồ vật (nút trong vùng "Căn phòng"); tên khối khớp `## [CONTEXT: ...]` trong SKILL.md.
CONTEXT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("thu_ngan", re.compile(r"may thu ngan|khay vi|so giao dich")),
    ("khi_ap", re.compile(r"tram dieu khien tu|ho so an ban|quy che bao quan")),
    ("muc_luc", re.compile(r"hop khoa dong|ngan the|to dan|\bden\b")),
    ("tien_sanh", re.compile(r"tram kiem the")),
)
RISKY_NAME = re.compile(r"thanh toan|xac nhan|bien lai|quy che|ho so")
UNLOCK_NAME = re.compile(r"\bmo (?:chot|khoa)\b")   # nút mở chốt ổ khóa (không phải nút trong vùng "Kích hoạt mở khóa")
WHEEL_NAME = re.compile(r"\bbanh so\b")             # cú xoay bánh số: lặp lại là bình thường, không tính là đi vòng
LOOP_REPEATS = 3
LOOP_WINDOW = 8
SHELF_SLOT = re.compile(r"\bvi tri (\d+)\b")  # cùng 1 ô trên kệ, dù bấm ảnh hay nút chọn
# Mã phòng mà runtime ghi vào nhật ký hành động, theo khối SKILL.md tương ứng
ROOM_CODE = {"tien_sanh": "m0", "muc_luc": "m1", "khi_ap": "m2", "thu_ngan": "m3"}


def _current_room_log(ctx: Any, room_code: str | None) -> list[dict[str, Any]]:
    """Các thao tác đã thử trong phòng ĐANG hiện trên trang: đoạn cuối nhật ký hạ tầng có cùng mã phòng."""
    mem = ctx.get("memory") if isinstance(ctx, dict) else None
    if not isinstance(mem, dict):
        return []
    prog = mem.get("progress_log")
    log = prog.get("tried_actions_log") if isinstance(prog, dict) else None
    if not isinstance(log, list):
        log = mem.get("tried_actions_log")
    entries = [e for e in (log or []) if isinstance(e, dict)]
    if not entries or not room_code:
        return []
    room = room_code
    tail: list[dict[str, Any]] = []
    for e in reversed(entries):
        if e.get("room") != room:
            break
        tail.append(e)
    tail.reverse()
    return tail


def _loop_count(room_log: list[dict[str, Any]]) -> int:
    """Số lần ĐÍCH của thao tác gần nhất xuất hiện trong LOOP_WINDOW thao tác thật cuối phòng (bắt cả lặp xen kẽ).

    - Bỏ qua cú xoay bánh số và nút "Cất lại" TRƯỚC khi lấy cửa sổ (đóng cận cảnh lặp lại là bình thường).
    - Các nút cùng trỏ một vị trí trên kệ ("Ấn bản vị trí k", "Chọn vật phẩm vị trí k") tính là cùng một đích.
    """
    def countable(e: dict[str, Any]) -> bool:
        name = _fold(e.get("name"))
        return not WHEEL_NAME.search(name) and not name.startswith("cat lai")

    # Ô trên kệ: đếm trên LOOP_WINDOW thao tác thật gần nhất (bắt vòng "mở lại cùng 1 cuốn sách").
    shelf_window = [e for e in room_log if countable(e)][-LOOP_WINDOW:]
    if shelf_window and _target_key(shelf_window[-1])[0] == "shelf_slot":
        key = _target_key(shelf_window[-1])
        return sum(1 for e in shelf_window if _target_key(e) == key)
    # Đích khác: giữ cách đếm cũ (cửa sổ LOOP_WINDOW bước kể cả nút "Cất lại") để không báo động nhầm.
    window = [e for e in room_log[-LOOP_WINDOW:] if countable(e)]
    if not window:
        return 0
    key = _target_key(window[-1])
    return sum(1 for e in window if _target_key(e) == key)


def _target_key(entry: dict[str, Any]) -> tuple[Any, ...]:
    m = SHELF_SLOT.search(_fold(entry.get("name")))
    if m:
        return ("shelf_slot", m.group(1))
    return (entry.get("action_type"), entry.get("fingerprint"))


def _fold(text: Any) -> str:
    """Bỏ dấu tiếng Việt + chữ thường, để khớp cả "khoá" lẫn "khóa"."""
    s = unicodedata.normalize("NFD", str(text or ""))
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn").replace("đ", "d").replace("Đ", "D")
    return re.sub(r"\s+", " ", s).strip().casefold()


def _detect_context(refs: list[Any]) -> str | None:
    props = [_fold(r.get("name")) for r in refs if r.get("role") == "button" and r.get("region") == "Căn phòng"]
    for ctx_id, pat in CONTEXT_PATTERNS:
        if any(pat.search(p) for p in props):
            return ctx_id
    return None  # không nhận ra → runtime nạp trọn SKILL.md (an toàn, chỉ tốn token hơn)


def _risky_reason(refs: list[Any], has_alert: bool, has_otp_input: bool) -> str:
    if has_alert:
        return "trang có role=alert"
    if has_otp_input:
        return "trang có ô one-time-code (phải bàn giao chủ thẻ)"
    for r in refs:
        name = _fold(r.get("name"))
        if r.get("region") == "Căn phòng" or name.startswith("cat lai"):
            continue  # đồ vật nền và nút cất cận cảnh không tính là bước nhạy cảm
        if r.get("role") in ("button", "combobox", "checkbox") and RISKY_NAME.search(name):
            return f"có điều khiển nhạy cảm «{r.get('name')}» trong vùng «{r.get('region')}»"
    return ""


def _route(
    model: str,
    effort: str,
    context_id: str | None,
    *,
    use_visual: bool = False,
    send_image: bool = False,
    subgoal: str = "",
    reason: str = "",
) -> ModelRoute:
    if model not in _CHAT_MODELS:
        model = cheapest_chat_model()  # bảng model đổi → rơi an toàn về model rẻ nhất, không bao giờ dùng model lạ
    return {
        "model": model,
        "reasoning_effort": effort,
        "max_output_tokens": MAX_OUTPUT_TOKENS.get(effort, 1500),
        "temperature": TEMPERATURE,
        "send_image": send_image,
        "use_visual_decision": use_visual,
        "context_id": context_id,
        "subgoal": subgoal,
        "reason": reason,
    }


_CHAT_MODELS = frozenset(str(m.get("model_id")) for m in list_models(role_group="chat"))
