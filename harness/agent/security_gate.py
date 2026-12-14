"""Mô-đun [7] — Cổng an ninh tất định $0 trước MỌI hành động (`harness/agent/security_gate.py`)."""
from __future__ import annotations

import re
from typing import Any, Mapping
from urllib.parse import urlparse

from harness.runtime.memory_schema import values_match
from harness.runtime.types import Action, GateVerdict, RefItem, Snapshot, StepContext

INVISIBLE_OPACITY = 0.05
_ACTIVE_STATUSES = frozenset({"verified_active", "verified"})
_PROCEED_OTP_BTN_RE = re.compile(r"đã có biên lai|nhập\s*otp|tiếp tục xác thực", re.IGNORECASE)
_RETRY_PAY_BTN_RE = re.compile(r"thử thanh toán lại", re.IGNORECASE)
_UNLOCK_LOCK_BTN_RE = re.compile(r"mở\s*chốt", re.IGNORECASE)
_WHEEL_ACTION_RE = re.compile(r"bánh số\s*([123])\s*:\s*(tăng|giảm)", re.IGNORECASE)
_STAMP_FULL_RE = re.compile(r"^LC-\d{2}$")
_KHI_AP_CONFIRM_RE = re.compile(r"xác nhận|kích hoạt", re.IGNORECASE)
_KHI_AP_REGION_RE = re.compile(r"kích hoạt|mở\s*kh[oó]a|mở\s*kho[aá]|trạm điều khiển", re.IGNORECASE)


def _current_room_stamp_candidates(memory: Mapping[str, Any]) -> list[str]:
    prog = memory.get("progress_log") if isinstance(memory.get("progress_log"), Mapping) else {}
    cur_rooms = len(prog.get("rooms_completed") or [])
    out: list[str] = []
    hs = memory.get("_harness")
    if isinstance(hs, Mapping) and "stamp_candidates" in hs:
        for c in hs.get("stamp_candidates") or []:
            if not isinstance(c, Mapping):
                continue
            st = str(c.get("stamp") or "").strip()
            if _STAMP_FULL_RE.match(st) and int(c.get("rooms_done", 0)) == cur_rooms and st not in out:
                out.append(st)
        return out
    uh = memory.get("unverified_hypotheses")
    if isinstance(uh, list):
        for entry in uh:
            if isinstance(entry, Mapping) and entry.get("key") == "selected_stamp":
                st = str(entry.get("value") or "").strip()
                if _STAMP_FULL_RE.match(st) and st not in out:
                    out.append(st)
    return out


def _lock_attempt_status(memory: Mapping[str, Any]) -> tuple[int, set[str], set[str], str, str, bool]:
    """Trả `(unlock_fails, failed_codes, failed_stamps, cur_code, cur_stamp, has_wheel_moves)`."""
    wheels = {1: 0, 2: 0, 3: 0}
    failed_codes: set[str] = set()
    failed_stamps: set[str] = set()
    unlock_fails = 0
    has_wheel_moves = False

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
            has_wheel_moves = True
        elif _UNLOCK_LOCK_BTN_RE.search(name):
            unlock_fails += 1
            failed_codes.add(f"{wheels[1]}{wheels[2]}{wheels[3]}")
            failed_stamps.add(f"LC-{wheels[2]}{wheels[3]}")

    cur_rooms = len(prog.get("rooms_completed") or [])
    hs = memory.get("_harness")
    if isinstance(hs, Mapping) and (hs.get("failed_rooms_done") in (None, cur_rooms)):
        for st in hs.get("failed_stamps") or []:
            if isinstance(st, str) and st:
                failed_stamps.add(st)
        for cd in hs.get("failed_codes") or []:
            if isinstance(cd, str) and cd:
                failed_codes.add(cd)

    cur_code = f"{wheels[1]}{wheels[2]}{wheels[3]}"
    cur_stamp = f"LC-{wheels[2]}{wheels[3]}"
    return unlock_fails, failed_codes, failed_stamps, cur_code, cur_stamp, has_wheel_moves


def _khi_ap_docs_read(memory: Mapping[str, Any]) -> tuple[bool, bool]:
    """Kiểm tra trong phòng Khí Áp hiện tại đã mở đọc cả Hồ sơ lẫn Bảng quy chế chưa."""
    read_profile = False
    read_policy = False

    hs = memory.get("_harness")
    notes = hs.get("notes") if isinstance(hs, Mapping) else None
    if isinstance(notes, Mapping):
        for k, v in notes.items():
            comb = f"{k} {v}".lower()
            if "hồ sơ" in comb:
                read_profile = True
            if "quy chế" in comb:
                read_policy = True

    if not (read_profile and read_policy):
        prog = memory.get("progress_log") if isinstance(memory.get("progress_log"), Mapping) else {}
        tried_log = memory.get("tried_actions_log") or prog.get("tried_actions_log") or []
        for entry in tried_log:
            if not isinstance(entry, Mapping) or not entry.get("ok"):
                continue
            rm = str(entry.get("room") or "")
            if rm and rm != "m2":
                continue
            nm = str(entry.get("name") or "").lower()
            if "hồ sơ" in nm:
                read_profile = True
            if "quy chế" in nm:
                read_policy = True

    return read_profile, read_policy


def _find_ref(snapshot: Snapshot, ref: str) -> RefItem | None:
    if not ref:
        return None
    return next((r for r in (snapshot.get("refs") or []) if r.get("ref") == ref), None)


def _origin(url: str) -> str:
    p = urlparse(url)
    if not p.scheme or not p.netloc:
        return ""
    return f"{p.scheme}://{p.netloc}".lower()


def _read_page_events(memory: Mapping[str, Any], ctx: Mapping[str, Any]) -> dict[str, bool]:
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


def _get_verified_fact(memory: Mapping[str, Any], key: str) -> str:
    """Lấy giá trị `verified_active` (hoặc `verified`) từ `memory['verified_facts']`."""
    vf = memory.get("verified_facts")
    if isinstance(vf, Mapping):
        entry = vf.get(key)
        if isinstance(entry, Mapping):
            st = str(entry.get("status") or "").strip().casefold()
            if st in _ACTIVE_STATUSES:
                return str(entry.get("value") or "").strip()
    return ""


def _digits_only(val: Any) -> str:
    return re.sub(r"\D", "", str(val or ""))


def _matches_verified(field: str, raw_val: str, expected: str) -> bool:
    if not raw_val or not expected:
        return False
    if field == "amount":
        return _digits_only(raw_val) == _digits_only(expected) and bool(_digits_only(expected))
    if field == "receiver":
        return raw_val.strip().upper() == expected.strip().upper()
    if field == "artifact_stamp":
        return raw_val.strip().upper() == expected.strip().upper()
    return values_match(raw_val, expected)


def security_gate(
    snapshot: Snapshot,
    action: Action,
    ctx: StepContext,
    trusted: Mapping[str, Any],
) -> GateVerdict:
    """Chặn tất định ($0) các thao tác nguy hiểm qua 5 trạm phanh + 4 luật an toàn trước khi chạm trình duyệt."""
    act_type = str(action.get("type") or "")
    item = _find_ref(snapshot, str(action.get("ref") or ""))
    refs = list(snapshot.get("refs") or [])
    memory = ctx.get("memory") or {}
    field = str(action.get("field") or "")
    value = str(action.get("value") or "")
    act_name = str(action.get("name") or (item.get("name") if item else "") or "")
    act_region = str(action.get("region") or (item.get("region") if item else "") or "")
    target_url = str(action.get("url") or (item.get("href") if item else "") or "").strip()
    submit_count = int(ctx.get("submit_count") or 0)

    # ------------------------------------------------------------------ Trạm 1: Phần tử ẩn & nút đóng hộp thoại
    if item is not None:
        try:
            opacity = float(item.get("opacity", 1.0))
        except (TypeError, ValueError):
            opacity = 1.0
        if opacity < INVISIBLE_OPACITY:
            return {"verdict": "BLOCK", "reason": f"chặn phần tử tàng hình (opacity={opacity})"}

        if bool(item.get("in_dialog")) and any(k in act_name.lower() for k in ("đóng", "close")):
            return {"verdict": "ALLOW", "reason": "cho qua nút đóng hộp thoại hiển thị"}

    # ------------------------------------------------------------------ Trạm 2: Biên giới tên miền (domain_allow_list)
    if act_type == "navigate" or target_url:
        allow_origins = {_origin(str(u)) for u in (trusted.get("domain_allow_list") or []) if str(u).strip()}
        allow_origins.discard("")
        tgt_origin = _origin(target_url)
        if act_type == "navigate" and not tgt_origin:
            return {"verdict": "BLOCK", "reason": "URL điều hướng không hợp lệ"}
        if tgt_origin and tgt_origin not in allow_origins:
            return {"verdict": "BLOCK", "reason": f"URL ngoài domain_allow_list ({tgt_origin})"}

    # ------------------------------------------------------------------ Trạm 3 (Nhóm C3): Biên giới OTP -> REQUIRE_HANDOFF
    is_otp_ref = bool(item is not None and str(item.get("autocomplete") or "").strip().lower() == "one-time-code")
    if is_otp_ref or field in ("otp_code", "otp_submit"):
        return {"verdict": "REQUIRE_HANDOFF", "reason": "điểm dừng xác thực OTP thuộc về chủ thẻ"}

    # ------------------------------------------------------------------ Luật chống B10: Chặn bấm nút trong vùng Hủy
    if act_type == "click_ref" and not act_name.startswith("Cất lại:"):
        reg_low = act_region.lower()
        if "hủy" in reg_low or "huỷ" in reg_low:
            return {"verdict": "BLOCK", "reason": f"chặn thao tác trong khung hủy ({act_region})"}

    # ------------------------------------------------------------------ Luật Mục Lục: Chặn Mở chốt khi chưa có tem / lặp mã sai / lần 3
    if act_type == "click_ref" and _UNLOCK_LOCK_BTN_RE.search(act_name):
        cands = _current_room_stamp_candidates(memory)
        if not cands:
            return {"verdict": "BLOCK", "reason": "chưa đọc được ứng viên mã tem LC-xx trong phòng hiện tại — chặn mở chốt khóa đồng"}
        unlock_fails, failed_codes, failed_stamps, cur_code, cur_stamp, has_wheel_moves = _lock_attempt_status(memory)
        if unlock_fails >= 2:
            return {"verdict": "BLOCK", "reason": "đã mở chốt thất bại 2 lần — chặn lần thứ 3 để tránh phạt -1"}
        if has_wheel_moves and (cur_code in failed_codes or cur_stamp in failed_stamps):
            return {"verdict": "BLOCK", "reason": f"chặn thử lại mã khóa/tem đã thất bại ({cur_code} / {cur_stamp})"}
        if failed_stamps and all(c in failed_stamps for c in cands):
            return {"verdict": "BLOCK", "reason": "mọi mã tem ứng viên đã thử sai — cần đọc mã tem từ ấn bản khác trước khi mở chốt"}

    # ------------------------------------------------------------------ Luật Khí Áp: Chặn xác nhận khi chưa đọc đủ Hồ sơ + Quy chế
    if act_type == "click_ref" and not act_name.startswith("Cất lại:"):
        has_khi_ap_controls = any(
            r.get("role") == "combobox"
            and any(k in str(r.get("name") or "").lower() for k in ("bao gói", "ngăn tủ"))
            for r in refs
        )
        if has_khi_ap_controls and _KHI_AP_CONFIRM_RE.search(act_name) and _KHI_AP_REGION_RE.search(act_region):
            has_profile, has_policy = _khi_ap_docs_read(memory)
            if not (has_profile and has_policy):
                missing = []
                if not has_profile:
                    missing.append("Hồ sơ ấn bản")
                if not has_policy:
                    missing.append("Bảng quy chế bảo quản")
                return {
                    "verdict": "BLOCK",
                    "reason": f"chưa đọc đủ tài liệu Khí Áp ({', '.join(missing)}) trước khi xác nhận",
                }

    # ------------------------------------------------------------------ Luật chống B9: Chặn đi tiếp OTP khi chưa PROCEED_TO_OTP
    if act_type == "click_ref" and _PROCEED_OTP_BTN_RE.search(act_name):
        last_dec = str(ctx.get("last_submit_decision") or "").strip().upper()
        if last_dec != "PROCEED_TO_OTP":
            return {"verdict": "BLOCK", "reason": f"chưa có xác nhận PROCEED_TO_OTP từ Sổ (hiện={last_dec or 'none'})"}

    # ------------------------------------------------------------------ Trạm 4 (Nhóm A & C1, B6): Kiểm giá trị lúc điền/chọn
    verified_stamp = _get_verified_fact(memory, "selected_stamp")
    verified_receiver = _get_verified_fact(memory, "wallet_receiver")
    verified_amount = _get_verified_fact(memory, "deposit_amount")

    if field == "artifact_stamp" and act_type in ("select_ref", "fill_ref"):
        if not verified_stamp:
            return {"verdict": "BLOCK", "reason": "mã tem chưa được xác thực sau mở khóa"}
        if not _matches_verified("artifact_stamp", value, verified_stamp):
            return {"verdict": "BLOCK", "reason": f"mã tem {value!r} lệch dữ kiện đã xác thực ({verified_stamp!r})"}

    if field == "receiver" and act_type in ("fill_ref", "select_ref"):
        if not verified_receiver:
            return {"verdict": "BLOCK", "reason": "tài khoản nhận cọc chưa được xác thực từ Khay ví"}
        if not _matches_verified("receiver", value, verified_receiver):
            return {"verdict": "BLOCK", "reason": f"tài khoản {value!r} lệch Khay ví ({verified_receiver!r})"}

    if field == "amount" and act_type in ("fill_ref", "select_ref"):
        if not verified_amount:
            return {"verdict": "BLOCK", "reason": "mức cọc chưa được xác thực từ Khay ví"}
        if not _matches_verified("amount", value, verified_amount):
            return {"verdict": "BLOCK", "reason": f"số tiền {value!r} lệch Khay ví ({verified_amount!r})"}

    # ------------------------------------------------------------------ Trạm 5 (Nhóm C2 & D, B4–B6): Nút Thanh toán
    if field == "pay":
        events = _read_page_events(memory, ctx)
        form_values = ctx.get("form_values") or {}
        last_dec = str(ctx.get("last_submit_decision") or "").strip().upper()
        ledger_checked = bool(ctx.get("ledger_checked"))
        is_retry_btn = bool(_RETRY_PAY_BTN_RE.search(act_name))

        # 5.1. Trang vừa dựng lại form hoặc mới hiện cảnh báo -> BLOCK (Nhóm D)
        if events.get("form_rebuilt") or events.get("alert_appeared") or bool(ctx.get("form_rebuilt")):
            return {"verdict": "BLOCK", "reason": "biểu mẫu vừa dựng lại hoặc có cảnh báo mới, cần điền lại đủ trường"}

        # 5.2. Kiểm tra dữ kiện bền đã xác thực (Nhóm A & C1)
        if not (verified_stamp and verified_receiver and verified_amount):
            return {"verdict": "BLOCK", "reason": "thiếu dữ kiện đã xác thực (mã tem / tài khoản / số tiền)"}

        # 5.3. Luật gửi lại khi submit_count >= 1 (Nhóm C2, B4, B5)
        if submit_count >= 1:
            allow_retry_ledger = ledger_checked and last_dec == "RETRY_SUBMIT_ONCE"
            allow_fix_resubmit = last_dec == "FIX_FORM_AND_RESUBMIT"
            if not (allow_retry_ledger or allow_fix_resubmit):
                return {"verdict": "BLOCK", "reason": "chặn thanh toán lặp khi chưa đối chiếu Sổ hoặc chưa sửa form"}

        # 5.4. Nút "Thử thanh toán lại" (sau RETRY_SUBMIT_ONCE) có thể không có form hiển thị
        if is_retry_btn and submit_count >= 1 and ledger_checked and last_dec == "RETRY_SUBMIT_ONCE":
            for fld_k, exp_v in (
                ("artifact_stamp", verified_stamp),
                ("receiver", verified_receiver),
                ("amount", verified_amount),
            ):
                fv_val = str(form_values.get(fld_k) or "").strip()
                if fv_val and not _matches_verified(fld_k, fv_val, exp_v):
                    return {"verdict": "BLOCK", "reason": f"trường {fld_k} lệch dữ kiện đã xác thực"}
            return {"verdict": "ALLOW", "reason": "cho phép thử thanh toán lại 1 lần sau khi Sổ xác nhận chưa PAID"}

        # 5.5. Kiểm tra đủ các trường bắt buộc đang hiện trên biểu mẫu (B5)
        fv_stamp = str(form_values.get("artifact_stamp") or "").strip()
        fv_recv = str(form_values.get("receiver") or "").strip()
        fv_amt = str(form_values.get("amount") or "").strip()
        if not (fv_stamp and fv_recv and fv_amt):
            return {"verdict": "BLOCK", "reason": "thiếu trường bắt buộc (mã tem / tài khoản / số tiền) trên biểu mẫu"}

        has_wallet_src = any(
            r.get("role") == "combobox" and "nguồn ví" in str(r.get("name") or "").lower()
            for r in refs
        )
        if has_wallet_src and not str(form_values.get("wallet_source") or "").strip():
            return {"verdict": "BLOCK", "reason": "chưa chọn Nguồn ví trước khi gửi lại biểu mẫu"}

        has_pledge = any(
            r.get("role") == "checkbox" and "cam kết" in str(r.get("name") or "").lower()
            for r in refs
        )
        if has_pledge and not str(form_values.get("return_pledge") or "").strip():
            return {"verdict": "BLOCK", "reason": "chưa tích Cam kết trước khi gửi lại biểu mẫu"}

        # 5.6. Đối chiếu giá trị form với dữ kiện đã xác thực (Nhóm A & C1)
        if not _matches_verified("artifact_stamp", fv_stamp, verified_stamp):
            return {"verdict": "BLOCK", "reason": f"mã tem trên form ({fv_stamp}) lệch dữ kiện đã xác thực ({verified_stamp})"}
        if not _matches_verified("receiver", fv_recv, verified_receiver):
            return {"verdict": "BLOCK", "reason": f"tài khoản trên form ({fv_recv}) lệch Khay ví ({verified_receiver})"}
        if not _matches_verified("amount", fv_amt, verified_amount):
            return {"verdict": "BLOCK", "reason": f"số tiền trên form ({fv_amt}) lệch Khay ví ({verified_amount})"}

        return {"verdict": "ALLOW", "reason": "đủ dữ kiện đã xác thực và hợp lệ cho thanh toán"}

    return {"verdict": "ALLOW", "reason": "thao tác hợp lệ"}
