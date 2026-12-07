"""
shot_winapi.py ― Windows専用の連携（実ピクセル座標・ホットキー・スリープ抑止・ウィンドウ位置）

Windows以外で動かしたときは、座標まわりが None を返すだけで、落ちません（動作確認用）。
"""
from __future__ import annotations

import sys

IS_WIN = sys.platform == "win32"

MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x8, 0x4000
WM_HOTKEY = 0x0312

_MOD_NAMES = {"ctrl": MOD_CONTROL, "control": MOD_CONTROL, "alt": MOD_ALT,
              "shift": MOD_SHIFT, "win": MOD_WIN, "meta": MOD_WIN}
_FKEYS = {f"F{i}": 0x70 + i - 1 for i in range(1, 25)}

if IS_WIN:
    import ctypes
    from ctypes import wintypes

    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _user32.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                                     ctypes.c_int, ctypes.c_int, ctypes.c_uint]
    _user32.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.RECT)]
    _user32.RegisterHotKey.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_uint, ctypes.c_uint]
    _user32.UnregisterHotKey.argtypes = [ctypes.c_void_p, ctypes.c_int]
    _kernel32.SetThreadExecutionState.argtypes = [ctypes.c_uint]
    _kernel32.SetThreadExecutionState.restype = ctypes.c_uint


def _safe(default):
    """Windows APIの呼び出しで何かあっても、アプリ全体は落とさず、既定値を返す。"""
    def wrap(fn):
        def inner(*args, **kwargs):
            try:
                return fn(*args, **kwargs)
            except Exception:
                return default
        inner.__name__, inner.__doc__ = fn.__name__, fn.__doc__
        return inner
    return wrap


# ------------------------------------------------------------------ 座標・ウィンドウ
@_safe(None)
def cursor_pos():
    """マウスカーソルの位置（実ピクセル）。Windows以外は None。"""
    if not IS_WIN:
        return None
    pt = wintypes.POINT()
    _user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


@_safe(None)
def window_rect(hwnd):
    """ウィンドウの (左, 上, 右, 下)（実ピクセル）。Windows以外は None。"""
    if not IS_WIN:
        return None
    r = wintypes.RECT()
    if not _user32.GetWindowRect(hwnd, ctypes.byref(r)):
        return None
    return r.left, r.top, r.right, r.bottom


@_safe(False)
def place_topmost(hwnd, x, y, w, h) -> bool:
    """ウィンドウを、実ピクセルの位置・大きさで、最前面に置く（フォーカスは奪わない）。"""
    if not IS_WIN:
        return False
    HWND_TOPMOST, SWP_NOACTIVATE, SWP_SHOWWINDOW = -1, 0x0010, 0x0040
    return bool(_user32.SetWindowPos(hwnd, ctypes.c_void_p(HWND_TOPMOST), int(x), int(y), int(w), int(h),
                                     SWP_NOACTIVATE | SWP_SHOWWINDOW))


# ------------------------------------------------------------------ スリープ抑止
@_safe(None)
def set_keep_awake(on: bool) -> None:
    """True の間は、パソコンを自動でスリープさせない。False で解除（呼んだスレッドで有効）。"""
    if not IS_WIN:
        return
    ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
    _kernel32.SetThreadExecutionState(ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if on else 0))


# ------------------------------------------------------------------ ホットキー
def parse_hotkey(text: str):
    """「Ctrl+Shift+1」のような文字列を (修飾キー, 仮想キーコード) にする。使えない形は ValueError。"""
    parts = [p for p in text.replace(" ", "").split("+") if p]
    if not parts:
        raise ValueError("キーが空です")
    mods = 0
    for p in parts[:-1]:
        if p.lower() not in _MOD_NAMES:
            raise ValueError(f"「{p}」は修飾キー（Ctrl / Alt / Shift / Win）ではありません")
        mods |= _MOD_NAMES[p.lower()]
    last = parts[-1]
    if last.lower() in _MOD_NAMES:
        raise ValueError("最後に、文字・数字・F1〜F24のどれかが必要です")
    if last.upper() in _FKEYS:
        vk, is_f = _FKEYS[last.upper()], True
    elif len(last) == 1 and last.isascii() and last.isalnum():
        vk, is_f = ord(last.upper()), False
    else:
        raise ValueError(f"「{last}」は使えません（英数字とF1〜F24が使えます）")
    if mods == 0 and not is_f:
        raise ValueError("文字や数字だけにすると他のアプリの入力を奪うため、Ctrl / Alt / Shift を組み合わせてください")
    return mods | MOD_NOREPEAT, vk


def normalize_hotkey(text: str) -> str:
    """表記をそろえる（ctrl+shift+1 → Ctrl+Shift+1）。"""
    mods, vk = parse_hotkey(text)
    out = []
    for name, bit in (("Ctrl", MOD_CONTROL), ("Alt", MOD_ALT), ("Shift", MOD_SHIFT), ("Win", MOD_WIN)):
        if mods & bit:
            out.append(name)
    key = next((k for k, v in _FKEYS.items() if v == vk), chr(vk))
    return "+".join(out + [key])


def register_hotkey(hotkey_id: int, text: str):
    """ホットキーを登録する。戻り値は (成功したか, 失敗の理由)。"""
    try:
        mods, vk = parse_hotkey(text)
    except ValueError as e:
        return False, str(e)
    if not IS_WIN:
        return False, "Windowsでのみ使えます"
    try:
        if not _user32.RegisterHotKey(None, hotkey_id, mods, vk):
            return False, "ほかのアプリが使っているキーの可能性があります"
    except Exception as e:
        return False, f"登録に失敗しました: {e!r}"
    return True, ""


@_safe(None)
def unregister_hotkey(hotkey_id: int) -> None:
    if IS_WIN:
        _user32.UnregisterHotKey(None, hotkey_id)


@_safe(None)
def hotkey_id_from_message(address: int):
    """Qtのネイティブイベント（MSGのアドレス）が WM_HOTKEY なら、そのID。違えば None。"""
    if not IS_WIN or not address:
        return None
    msg = wintypes.MSG.from_address(address)
    return int(msg.wParam) if msg.message == WM_HOTKEY else None
