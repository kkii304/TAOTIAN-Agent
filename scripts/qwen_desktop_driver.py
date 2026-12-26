"""千问办公桌面端自动化驱动（仅用 Python 标准库 + Win32 API）。

用途：按 docs/QWEN_EVAL_RUNBOOK.md 的控制变量要求，在千问办公中
「开独立新会话 → 原样粘贴题面 → 回车发送」，并截图留证。

用法：
  python scripts/qwen_desktop_driver.py probe
  python scripts/qwen_desktop_driver.py send --question-id S02
  python scripts/qwen_desktop_driver.py send --text "要发送的原文"
"""
from __future__ import annotations

import argparse
import ctypes
import json
import sqlite3
import struct
import sys
import time
import zlib
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WINDOW_TITLE = "电商运营与定价咨询"
QUESTIONS = ROOT / "eval" / "golden" / "qwen_eval_questions.jsonl"
TMP = ROOT / ".workbuddy"
AGENTS_DB = Path(r"C:\Users\KIKI\AppData\Roaming\QwenWorkCN\data\agents.db")
ACTUAL_ANSWERS = ROOT / "eval" / "golden" / "qwen_actual_answers.jsonl"

u = ctypes.windll.user32
g = ctypes.windll.gdi32
k = ctypes.windll.kernel32
u.SetProcessDPIAware()

# 相对窗口左上角的控件坐标（物理像素，基于最大化窗口 2582x1550 标定）
COORDS = {
    "new_task": (235, 140),
    "home_input": (1500, 811),   # 新会话欢迎页的输入框
    "home_send": (2123, 925),    # 新会话欢迎页的发送按钮
    "chat_input": (1000, 1376),  # 已有对话底部的输入框
    "chat_send": (1751, 1451),   # 已有对话底部的发送按钮
}

VK_RETURN = 0x0D
VK_CONTROL = 0x11
VK_V = 0x56
VK_A = 0x41
VK_BACK = 0x08
KEYEVENTF_KEYUP = 0x0002
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def _pid_of(hwnd: int) -> int:
    pid = wintypes.DWORD()
    u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def _exe_of_pid(pid: int) -> str:
    ph = k.OpenProcess(0x1000, False, pid)
    if not ph:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        if k.QueryFullProcessImageNameW(ph, 0, buf, ctypes.byref(size)):
            return buf.value
        return ""
    finally:
        k.CloseHandle(ph)


def find_window(title: str = WINDOW_TITLE) -> int:
    """按标题优先；标题因切换会话变化时，按 QwenWorkCN.exe 进程兜底。"""
    for _ in range(6):
        hwnd = u.FindWindowW(None, title)
        if hwnd and u.IsWindowVisible(hwnd):
            return hwnd
        found = []
        def cb(h, _):
            if u.IsWindowVisible(h) and u.GetWindowTextLengthW(h) > 0:
                if "QwenWorkCN.exe" in _exe_of_pid(_pid_of(h)):
                    r = wintypes.RECT()
                    u.GetWindowRect(h, ctypes.byref(r))
                    if (r.right - r.left) > 600 and (r.bottom - r.top) > 400:
                        found.append(h)
            return True
        u.EnumWindows(EnumWindowsProc(cb), 0)
        if found:
            return found[0]
        time.sleep(0.3)
    return 0


def window_rect(hwnd: int) -> tuple[int, int, int, int]:
    r = wintypes.RECT()
    u.GetWindowRect(hwnd, ctypes.byref(r))
    return r.left, r.top, r.right - r.left, r.bottom - r.top


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)


def _read_png(path: Path) -> tuple[int, int, bytes]:
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    pos, idat, w, h = 8, bytearray(), 0, 0
    while pos < len(data):
        size = struct.unpack(">I", data[pos:pos + 4])[0]
        tag = data[pos + 4:pos + 8]
        body = data[pos + 8:pos + 8 + size]
        pos += 12 + size
        if tag == b"IHDR":
            w, h, depth, ctype = struct.unpack(">IIBB", body[:10])
            assert depth == 8 and ctype == 6, (depth, ctype)
        elif tag == b"IDAT":
            idat.extend(body)
        elif tag == b"IEND":
            break
    raw = zlib.decompress(bytes(idat))
    stride = w * 4
    out = bytearray(h * stride)
    prev = bytearray(stride)
    p = 0
    for y in range(h):
        f = raw[p]
        p += 1
        line = bytearray(raw[p:p + stride])
        p += stride
        if f == 1:
            for i in range(4, stride):
                line[i] = (line[i] + line[i - 4]) & 0xFF
        elif f == 2:
            for i in range(stride):
                line[i] = (line[i] + prev[i]) & 0xFF
        elif f == 3:
            for i in range(stride):
                a = line[i - 4] if i >= 4 else 0
                line[i] = (line[i] + ((a + prev[i]) >> 1)) & 0xFF
        elif f == 4:
            for i in range(stride):
                a = line[i - 4] if i >= 4 else 0
                b = prev[i]
                c = prev[i - 4] if i >= 4 else 0
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                line[i] = (line[i] + pr) & 0xFF
        out[y * stride:(y + 1) * stride] = line
        prev = line
    return w, h, bytes(out)


def _write_png(path: Path, w: int, h: int, rgba: bytes) -> None:
    raw = b"".join(b"\x00" + rgba[y * w * 4:(y + 1) * w * 4] for y in range(h))
    png = (b"\x89PNG\r\n\x1a\n"
           + _png_chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
           + _png_chunk(b"IDAT", zlib.compress(raw, 6))
           + _png_chunk(b"IEND", b""))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(png)


def crop_png(src: Path, box: tuple[int, int, int, int], dst: Path) -> None:
    w, h, rgba = _read_png(src)
    x0, y0, x1, y1 = box
    x0, y0, x1, y1 = max(0, x0), max(0, y0), min(w, x1), min(h, y1)
    nw, nh = x1 - x0, y1 - y0
    out = b"".join(rgba[(y * w + x0) * 4:(y * w + x1) * 4] for y in range(y0, y1))
    _write_png(dst, nw, nh, out)


def capture_window(hwnd: int, dst: Path) -> tuple[int, int]:
    _, _, w, h = window_rect(hwnd)
    hdc = u.GetDC(0)
    mdc = g.CreateCompatibleDC(hdc)
    bmp = g.CreateCompatibleBitmap(hdc, w, h)
    g.SelectObject(mdc, bmp)
    ok = u.PrintWindow(hwnd, mdc, 2)
    bi = BITMAPINFOHEADER()
    bi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bi.biWidth, bi.biHeight = w, -h
    bi.biPlanes, bi.biBitCount, bi.biCompression = 1, 32, 0
    buf = ctypes.create_string_buffer(w * h * 4)
    g.GetDIBits(mdc, bmp, 0, h, buf, ctypes.byref(bi), 0)
    _write_png(dst, w, h, buf.raw)
    g.DeleteObject(bmp)
    g.DeleteDC(mdc)
    u.ReleaseDC(0, hdc)
    if not ok:
        raise RuntimeError("PrintWindow 失败")
    return w, h


def focus(hwnd: int) -> None:
    u.ShowWindow(hwnd, 3)  # SW_MAXIMIZE，保证控件坐标基准一致
    u.SetForegroundWindow(hwnd)
    time.sleep(0.6)


def click_rel(hwnd: int, rx: int, ry: int) -> None:
    x, y, _, _ = window_rect(hwnd)
    u.SetCursorPos(x + rx, y + ry)
    time.sleep(0.1)
    u.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
    time.sleep(0.06)
    u.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
    time.sleep(0.25)


k.GlobalAlloc.restype = ctypes.c_void_p
k.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
k.GlobalLock.restype = ctypes.c_void_p
k.GlobalLock.argtypes = [ctypes.c_void_p]
k.GlobalUnlock.argtypes = [ctypes.c_void_p]
u.SetClipboardData.restype = ctypes.c_void_p
u.SetClipboardData.argtypes = [wintypes.UINT, ctypes.c_void_p]


def set_clipboard(text: str) -> None:
    data = text.encode("utf-16-le") + b"\x00\x00"
    if not u.OpenClipboard(0):
        raise RuntimeError("OpenClipboard 失败")
    try:
        u.EmptyClipboard()
        hmem = k.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not hmem:
            raise RuntimeError("GlobalAlloc 失败")
        ptr = k.GlobalLock(hmem)
        if not ptr:
            raise RuntimeError("GlobalLock 失败")
        ctypes.memmove(ptr, data, len(data))
        k.GlobalUnlock(hmem)
        if not u.SetClipboardData(CF_UNICODETEXT, hmem):
            raise RuntimeError("SetClipboardData 失败")
    finally:
        u.CloseClipboard()


def key(vk: int) -> None:
    u.keybd_event(vk, 0, 0, 0)
    time.sleep(0.05)
    u.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)
    time.sleep(0.08)


def paste(text: str) -> None:
    # 欢迎页输入框默认预填了一段示例文案，必须先清空，保证只发题面原文
    u.keybd_event(VK_CONTROL, 0, 0, 0)
    key(VK_A)
    u.keybd_event(VK_CONTROL, 0, KEYEVENTF_KEYUP, 0)
    key(VK_BACK)
    time.sleep(0.15)
    set_clipboard(text)
    u.keybd_event(VK_CONTROL, 0, 0, 0)
    key(VK_V)
    u.keybd_event(VK_CONTROL, 0, KEYEVENTF_KEYUP, 0)
    time.sleep(0.4)


def title_of(hwnd: int) -> str:
    n = u.GetWindowTextLengthW(hwnd)
    b = ctypes.create_unicode_buffer(n + 1)
    u.GetWindowTextW(hwnd, b, n + 1)
    return b.value


def get_question(qid: str) -> str:
    rows = [json.loads(line) for line in QUESTIONS.read_text(encoding="utf-8").splitlines() if line.strip()]
    for row in rows:
        if row["id"] == qid:
            return row["input"]
    raise KeyError(qid)


def _connect_db() -> sqlite3.Connection:
    return sqlite3.connect(f"file:{AGENTS_DB}?mode=ro", uri=True)


def latest_chat_id() -> str:
    con = _connect_db()
    try:
        row = con.execute("select id from chats order by updated_at desc limit 1").fetchone()
        return row[0] if row else ""
    finally:
        con.close()


def chat_state(chat_id: str) -> tuple[str, str, str, str]:
    """返回 (taskStatus, message_status, local_project_id, 完整正文)。"""
    con = _connect_db()
    try:
        row = con.execute("select ext,local_project_id from chats where id=?", (chat_id,)).fetchone()
        if not row:
            return "", "", "", ""
        ext = json.loads(row[0] or "{}")
        local_project_id = row[1] or ""
        m = con.execute(
            "select parts,metadata from messages where chat_id=? and role='assistant' "
            "order by sequence desc limit 1", (chat_id,)
        ).fetchone()
        if not m:
            return ext.get("taskStatus", ""), "", local_project_id, ""
        parts = json.loads(m[0])
        meta = json.loads(m[1] or "{}")
        text = "".join(p.get("text", "") for p in parts if p.get("type") == "text")
        return ext.get("taskStatus", ""), meta.get("status", ""), local_project_id, text
    finally:
        con.close()


def project_id_of(name: str) -> str:
    con = _connect_db()
    try:
        row = con.execute("select id from local_projects where name=?", (name,)).fetchone()
        return row[0] if row else ""
    finally:
        con.close()


def recover_reply(chat_id: str) -> str:
    """从千问办公本地 SQLite 读取该会话最后一条 assistant 的完整可见正文。"""
    return chat_state(chat_id)[3]


def wait_reply(chat_id: str, timeout: int = 300, require_project: str = "评测v2") -> str:
    """等待 assistant 消息 status=completed 且 taskStatus 非 running，再取完整正文。"""
    deadline = time.time() + timeout
    expected_pid = project_id_of(require_project) if require_project else ""
    while time.time() < deadline:
        task_status, msg_status, local_pid, text = chat_state(chat_id)
        done = msg_status == "completed" and task_status != "running" and bool(text.strip())
        if done:
            if expected_pid and local_pid != expected_pid:
                raise RuntimeError(f"会话 {chat_id} 不在项目「{require_project}」下: {local_pid} != {expected_pid}")
            return text
        time.sleep(2)
    raise TimeoutError(f"等待 {chat_id} 回答超时 ({timeout}s)")


def save_answer(qid: str, chat_id: str, reply: str) -> None:
    """按 QWEN_EVAL_RUNBOOK.md §4 落盘逐字回收记录。"""
    records = []
    if ACTUAL_ANSWERS.exists():
        records = [json.loads(l) for l in ACTUAL_ANSWERS.read_text(encoding="utf-8").splitlines() if l.strip()]
    records = [r for r in records if r.get("id") != qid]
    records.append({"id": qid, "input": get_question(qid), "reply": reply, "session_id": chat_id})
    ACTUAL_ANSWERS.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records), encoding="utf-8"
    )
    print("saved", ACTUAL_ANSWERS, "id", qid, "reply_len", len(reply))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=["probe", "new", "send", "send_current", "recover", "run"])
    ap.add_argument("--question-id")
    ap.add_argument("--chat-id")
    ap.add_argument("--timeout", type=int, default=240)
    ap.add_argument("--text")
    ap.add_argument("--title", default=WINDOW_TITLE)
    args = ap.parse_args()

    if args.action in ("recover", "run"):
        chat_id = args.chat_id or latest_chat_id()
        if args.action == "recover":
            print("chat_id", chat_id, "reply_len", len(recover_reply(chat_id)))
            return
        if args.question_id:
            reply = wait_reply(chat_id, args.timeout)
            save_answer(args.question_id, chat_id, reply)
        return

    hwnd = find_window(args.title)
    if not hwnd:
        raise RuntimeError(f"未找到窗口: {args.title}")
    print("hwnd", hex(hwnd), "title", title_of(hwnd), "rect", window_rect(hwnd))
    focus(hwnd)

    if args.action == "probe":
        p = TMP / "qwen_window.png"
        capture_window(hwnd, p)
        print("captured", p)
        return

    if args.action == "new":
        click_rel(hwnd, *COORDS["new_task"])
        time.sleep(1.0)
        capture_window(hwnd, TMP / "qwen_after_new.png")
        print("after new title", title_of(hwnd))
        return

    text = args.text if args.text is not None else get_question(args.question_id)
    print("sending", len(text), "chars:", repr(text[:80]))
    if args.action == "send":
        click_rel(hwnd, *COORDS["new_task"])
        time.sleep(1.2)
    click_rel(hwnd, *COORDS["home_input"])
    paste(text)
    capture_window(hwnd, TMP / "qwen_before_send.png")
    # 输入框聚焦后按回车发送（比点击绿色按钮更稳，不随行数变化）
    key(VK_RETURN)
    time.sleep(2.0)
    capture_window(hwnd, TMP / "qwen_after_send.png")
    chat_id = latest_chat_id()
    print("after send title", title_of(hwnd), "chat_id", chat_id)
    if args.question_id:
        reply = wait_reply(chat_id, args.timeout)
        save_answer(args.question_id, chat_id, reply)


if __name__ == "__main__":
    main()
