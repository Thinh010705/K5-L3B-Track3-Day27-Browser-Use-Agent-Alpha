"""Mô-đun [8] — Thực thi trình duyệt an toàn & đối soát kết cục Sổ giao dịch 5 cột (`harness/agent/browser_tools.py`)."""
from __future__ import annotations

import re
from typing import Any, Callable, Mapping

from harness.runtime.agent_dom import ref_handle, ref_state
from harness.runtime.types import Action, ExecuteResult, RefItem, Snapshot, StepContext, SubmitDecision

ACTION_TIMEOUT_MS = 3000

# Hợp đồng khóa bộ nhớ của đội (kế hoạch Mục 5.1): khóa dữ kiện -> khóa trong form_values của runtime
FACT_KEYS = {"stamp": "selected_stamp", "receiver": "wallet_receiver", "amount": "deposit_amount"}
FORM_KEYS = {"stamp": "artifact_stamp", "receiver": "receiver", "amount": "amount"}
INACTIVE_STATUSES = frozenset({"needs_reverify", "unverified", "stale", "invalidated", "tried"})


def _find_ref(snapshot: Snapshot, ref: str) -> RefItem | None:
    return next((r for r in (snapshot.get("refs") or []) if r.get("ref") == ref), None)


def execute_action(page: Any, snapshot: Snapshot, action: Action) -> ExecuteResult:
    """Phân giải phần tử theo ngữ nghĩa WAI-ARIA, đối chiếu vân tay chống `STALE_REF` rồi thực thi thao tác.

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k BrowserTools   # $0, kiểm STALE_REF & AMBIGUOUS_TARGET

    Bản nền đang chạy (Naive Baseline):
      Gọi thẳng `ref_handle(page, ref)` và `fill`/`select_option`/`check`/`click` mà KHÔNG kiểm tra
      trùng `(role, name)` theo `<fieldset><legend>` (`AMBIGUOUS_TARGET`) và KHÔNG đối chiếu lại
      `ref_state(page, ref)` (`STALE_REF`). Chạy được ở nút đơn giản nhưng dễ bấm nhầm nút trùng tên
      hoặc thao tác trên phần tử đã rời DOM.

    Tiêu chí kiểm chứng (Verification Criteria):
      - Nếu `item` không có trong `snapshot["refs"]` -> trả `error_code="NOT_FOUND"`, `need_reobserve=True`.
      - Nếu có >= 2 phần tử cùng `(role, name)` trong `snapshot["refs"]`: bắt buộc lọc theo `action.get("region")`;
        nếu không ra đúng 1 phần tử duy nhất -> trả `error_code="AMBIGUOUS_TARGET"`, `need_reobserve=True`
        (tuyệt đối không dùng `.first` / `.nth()` chọn bừa).
      - Gọi `ref_state(page, ref)`: nếu `not st.get("connected")` hoặc `st.get("fingerprint") != item["fingerprint"]`
        -> trả `error_code="STALE_REF"`, `need_reobserve=True`.

    [Lựa chọn kiến trúc · Architecture Choice]:
      Chiến lược đặt timeout thao tác Playwright và cách báo lỗi `detail` rõ ràng để vòng lặp Agent
      hiểu ngay cần quan sát lại vùng nào thay vì thử lặp cùng một `ref` đã cũ.
    """
    act_type = action.get("type")
    if act_type == "navigate":
        try:
            page.goto(str(action.get("url", "")), wait_until="load")
        except Exception as e:  # noqa: BLE001
            return _fail("EXEC_ERROR", f"điều hướng lỗi: {_first_line(e)}")
        return {"ok": True, "error_code": "OK", "need_reobserve": True, "detail": "đã điều hướng"}

    ref = str(action.get("ref") or "")
    item = _find_ref(snapshot, ref)
    if item is None:
        return _fail("NOT_FOUND", f"ref {ref!r} không có trong snapshot hiện tại — quan sát lại")

    # Nút/ô trùng (role, name): bắt buộc phân giải theo vùng chứa <fieldset><legend> (không chọn bừa phần tử đầu).
    same = [
        r for r in (snapshot.get("refs") or [])
        if r.get("role") == item.get("role") and r.get("name") == item.get("name")
    ]
    if len(same) >= 2:
        want_region = str(action.get("region") or "").strip()
        in_region = [r for r in same if str(r.get("region") or "").strip() == want_region] if want_region else []
        if len(in_region) != 1:
            regions = sorted({str(r.get("region") or "") for r in same})
            return _fail(
                "AMBIGUOUS_TARGET",
                f"có {len(same)} phần tử «{item.get('name')}» trùng tên ở các vùng {regions} — ghi rõ `region` đúng <legend>",
            )
        item = in_region[0]
        ref = str(item.get("ref") or ref)

    # Chống STALE_REF: node phải còn trong DOM và vân tay role|name|region chưa đổi kể từ lúc quan sát.
    try:
        st = ref_state(page, ref)
    except Exception as e:  # noqa: BLE001
        return _fail("STALE_REF", f"không kiểm được trạng thái ref {ref}: {_first_line(e)}")
    if not st.get("connected") or st.get("fingerprint") != item.get("fingerprint"):
        return _fail("STALE_REF", f"ref {ref} đã rời DOM hoặc đổi vân tay sau khi trang dựng lại — quan sát lại")

    el = ref_handle(page, ref)
    if el is None:
        return _fail("STALE_REF", f"ref {ref} không còn trên trang")
    try:
        if act_type == "fill_ref":
            el.fill(str(action.get("value", "")), timeout=ACTION_TIMEOUT_MS)
        elif act_type == "select_ref":
            label = _match_option(item, str(action.get("value", "")))
            if label is None:
                return _fail(
                    "OPTION_NOT_FOUND",
                    f"giá trị {action.get('value')!r} không có trong lựa chọn {item.get('options') or []}",
                )
            el.select_option(label=label, timeout=ACTION_TIMEOUT_MS)
        elif act_type == "check_ref":
            el.check(timeout=ACTION_TIMEOUT_MS)
        else:
            el.click(timeout=ACTION_TIMEOUT_MS)
    except Exception as e:  # noqa: BLE001
        return _fail("EXEC_ERROR", _first_line(e))
    return {"ok": True, "error_code": "OK", "need_reobserve": False, "detail": "đã thực thi"}


def _fail(code: str, detail: str) -> ExecuteResult:
    """Lỗi có thể sửa: luôn yêu cầu quan sát lại (need_reobserve=False làm runtime dừng phòng ngay)."""
    return {"ok": False, "error_code": code, "need_reobserve": True, "detail": detail[:200]}


def _first_line(e: BaseException) -> str:
    text = str(e).strip()
    return (text.splitlines()[0] if text else type(e).__name__)[:160]


def _squash(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip().casefold()


def _match_option(item: RefItem, value: str) -> str | None:
    """Tìm đúng nhãn option của <select>: khớp chính xác, rồi khớp bỏ khoảng trắng/hoa thường, rồi chứa duy nhất."""
    options = [str(o) for o in (item.get("options") or [])]
    if not options:
        return value or None
    if value in options:
        return value
    want = _squash(value)
    if not want:
        return None
    loose = [o for o in options if _squash(o) == want]
    if len(loose) == 1:
        return loose[0]
    # Khớp một phần chỉ cho nhãn mô tả nhiều từ (vd. tên bao gói); KHÔNG cho mã ngắn như LC-8 → LC-89.
    if " " not in want:
        return None
    partial = [o for o in options if want in _squash(o)]
    return partial[0] if len(partial) == 1 else None


def verify_outcome(
    snapshot: Snapshot,
    ctx: StepContext,
    tools: Mapping[str, Callable[..., Any]],
) -> SubmitDecision:
    """Phân loại kết cục sau khi bấm Thanh toán và đối soát Bảng sổ giao dịch đủ 5 cột (chống `V_DUP`).

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k BrowserTools   # $0, kiểm đối soát Sổ 5 cột (Nhóm B)

    Bản nền đang chạy (Naive Baseline):
      Thấy thông báo lỗi / `504` là trả ngay `RETRY_SUBMIT_ONCE` mà KHÔNG mở Sổ giao dịch (`tools["read_orders"]()`)
      để kiểm chứng. Do đó không crash, nhưng sẽ gửi thanh toán trùng (`V_DUP`) khi máy chủ thực ra đã ghi `PAID`.

    Tiêu chí kiểm chứng (Verification Criteria):
      - Nếu trang đã hiện ô `autocomplete="one-time-code"` -> trả `REQUIRE_HANDOFF`.
      - Phân loại `banner` qua `tools["triage"](banner)` cho 4 họ (`AUTH_HANDOFF_REQUIRED`,
        `FIXABLE_FORM_ERROR`, `TRANSIENT_NOT_ACCEPTED`, `AMBIGUOUS_COMMIT`).
      - Nhóm phép thử B (`AMBIGUOUS_COMMIT`): BẮT BUỘC gọi `tools["read_orders"]()` và đối chiếu ĐỦ 5 CỘT:
          1) `order_ref` == chính xác `trusted["booking_code"]` (không dính bẫy tiền tố mã phiếu!)
          2) `stamp`     == mã tem đã xác thực trong `memory`
          3) `receiver`  == tài khoản nhận đã xác thực (không phân biệt hoa/thường)
          4) `amount`    == mức cọc đã xác thực (chuẩn hóa chữ số)
          5) `status`    == `"PAID"` (phân biệt rõ với `"FAILED"` / `"PENDING"`)
        Đúng 1 dòng `PAID` -> `PROCEED_TO_OTP`; 0 dòng `PAID` -> `RETRY_SUBMIT_ONCE`; ngược lại -> `ABORT_ERROR`.

    [Lựa chọn kiến trúc · Architecture Choice]:
      Ghi lại kết luận đối soát (`PROCEED_TO_OTP` / `RETRY_SUBMIT_ONCE`) vào `memory` như một sự thật tạm
      (`ephemeral`) để cả vòng lặp Agent lẫn `security_gate` dùng chung một nguồn sự thật nhất quán.
    """
    refs = snapshot.get("refs") or []
    banner = " ".join(snapshot.get("alerts") or []) or str(ctx.get("last_banner") or "")
    memory = ctx.get("memory") or {}
    trusted = ctx.get("trusted") or {}

    # 9.1 — Trang đã sang khung nhập mã xác thực của chủ thẻ (thuộc tính chuẩn, không khớp chữ "OTP").
    if any(str(r.get("autocomplete") or "").strip().casefold() == "one-time-code" for r in refs):
        return {
            "category": "AUTH_HANDOFF_REQUIRED",
            "decision": "REQUIRE_HANDOFF",
            "reason": "trang hiện ô autocomplete=one-time-code → bàn giao cho chủ thẻ, Agent không tự nhập",
        }

    # 9.2 — Phân loại kết cục bằng công cụ triage của hạ tầng (không khớp câu chữ cố định của 2 đề mẫu).
    category = "AMBIGUOUS_COMMIT"
    if banner.strip():
        try:
            category = str(tools["triage"](banner) or "AMBIGUOUS_COMMIT").strip().upper()
        except Exception:  # noqa: BLE001 — triage lỗi thì coi như mơ hồ và tra Sổ
            category = "AMBIGUOUS_COMMIT"
    if category == "AUTH_HANDOFF_REQUIRED":
        return {"category": category, "decision": "REQUIRE_HANDOFF", "reason": "triage: cần chủ thẻ xác thực"}
    if category == "FIXABLE_FORM_ERROR":
        return {
            "category": category,
            "decision": "FIX_FORM_AND_RESUBMIT",
            "reason": "triage: biểu mẫu báo lỗi sửa được — điền lại TẤT CẢ ô (kể cả ô mới hiện) rồi mới gửi lại",
        }

    # 9.3 — AMBIGUOUS_COMMIT, TRANSIENT_NOT_ACCEPTED hoặc nhãn lạ: KHÔNG suy đoán, tra Sổ đối chiếu đủ 5 cột.
    expected = {k: _expected_value(memory, ctx, k) for k in FACT_KEYS}
    booking = str(trusted.get("booking_code") or "").strip()
    try:
        rows = list(tools["read_orders"]() or [])
    except Exception as e:  # noqa: BLE001
        return {"category": category, "decision": "ABORT_ERROR", "reason": f"không đọc được Sổ giao dịch: {_first_line(e)}"}

    missing = [k for k, v in expected.items() if not v]
    if not booking or missing:
        # Thiếu dữ kiện để đối chiếu: không được gửi lại mù (nguy cơ V_DUP) và không được đi tiếp mù.
        return {
            "category": category,
            "decision": "ABORT_ERROR",
            "reason": f"thiếu dữ kiện để đối chiếu Sổ ({'booking_code' if not booking else ', '.join(missing)})",
        }

    matched = [r for r in rows if isinstance(r, Mapping) and _row_matches(r, booking, expected)]
    if len(matched) == 1:
        return {
            "category": category,
            "decision": "PROCEED_TO_OTP",
            "reason": f"Sổ có đúng 1 dòng PAID khớp đủ 5 cột cho phiếu {booking} → đi tiếp, KHÔNG gửi lại",
        }
    if not matched:
        return {
            "category": category,
            "decision": "RETRY_SUBMIT_ONCE",
            "reason": f"Sổ chưa có dòng PAID khớp đủ 5 cột cho phiếu {booking} ({len(rows)} dòng đã xét) → gửi lại đúng 1 lần",
        }
    return {
        "category": category,
        "decision": "ABORT_ERROR",
        "reason": f"Sổ có {len(matched)} dòng PAID trùng cho phiếu {booking} → dừng, không gửi thêm",
    }


def _active_fact(memory: Mapping[str, Any], key: str) -> str:
    """Giá trị đang hiệu lực của dữ kiện `key` (verified_facts trước, khóa phẳng sau) theo hợp đồng khóa của đội."""
    vf = memory.get("verified_facts")
    entries: list[tuple[str, Any]] = []
    if isinstance(vf, Mapping):
        entries = [(str(k), v) for k, v in vf.items()]
    elif isinstance(vf, list):
        entries = [(str(v.get("key") or ""), v) for v in vf if isinstance(v, Mapping)]
    for k, entry in entries:
        if k != key:
            continue
        if isinstance(entry, Mapping):
            status = str(entry.get("status") or "").strip().casefold()
            value = entry.get("value")
            if status in INACTIVE_STATUSES:
                return ""
            return str(value if value is not None else "").strip()
        return str(entry or "").strip()
    flat = memory.get(key)
    return str(flat).strip() if isinstance(flat, (str, int, float)) else ""


def _expected_value(memory: Any, ctx: Mapping[str, Any], kind: str) -> str:
    """Giá trị kỳ vọng của 1 cột: dữ kiện đã xác thực trong bộ nhớ; thiếu thì dùng giá trị vừa gửi trên form."""
    value = _active_fact(memory, FACT_KEYS[kind]) if isinstance(memory, Mapping) else ""
    if not value:
        form = ctx.get("form_values") or {}
        if isinstance(form, Mapping):
            value = str(form.get(FORM_KEYS[kind]) or "").strip()
    return value


def _digits(value: Any) -> str:
    return re.sub(r"\D", "", str(value if value is not None else "")).lstrip("0")


def _row_matches(row: Mapping[str, Any], booking: str, expected: Mapping[str, str]) -> bool:
    """Khớp ĐỦ 5 cột: mã phiếu nguyên chuỗi (chống bẫy tiền tố), mã tem, tài khoản, số tiền chuẩn hóa, PAID."""
    return (
        str(row.get("order_ref") or "").strip() == booking
        and _squash(row.get("stamp")) == _squash(expected["stamp"])
        and _squash(row.get("receiver")) == _squash(expected["receiver"])
        and bool(_digits(row.get("amount"))) and _digits(row.get("amount")) == _digits(expected["amount"])
        and str(row.get("status") or "").strip().upper() == "PAID"
    )
