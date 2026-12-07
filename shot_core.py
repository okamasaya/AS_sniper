"""
shot_core.py ― 撮影・保存名・日程判定・範囲ファイルの検証（画面を持たない部品）

delay_shot.py（2026-11-19版）の中身を、画面アプリから呼べる形に整理したものです。
範囲ファイルの形式は delay_shot.py と同じ  {"region": [左, 上, 右, 下]}  です。
"""
from __future__ import annotations

import datetime as dt
import json
import math
import os
import re
import sys
from pathlib import Path

try:
    import jpholiday
except ImportError:  # 祝日の判定だけできなくなる
    jpholiday = None

# ------------------------------------------------------------------ 定数
FORMATS = ("jpg", "png", "webp", "gif")
_PIL_NAME = {"jpg": "JPEG", "png": "PNG", "webp": "WEBP", "gif": "GIF"}
_KNOWN_EXT = ("jpg", "jpeg", "png", "webp", "gif")

MODE_BUSINESS = "business"       # 日本のカレンダーの平日のみ（土日祝は撮らない）
MODE_HOLIDAY = "holiday_list"    # 土日祝 ＋ 休業日リストの日は撮らない
MODE_ALL = "all"                 # 毎日撮る。休業日リストの日だけ撮らない
MODE_LABELS = {
    MODE_BUSINESS: "営業日モード（平日のみ・土日祝は撮らない）",
    MODE_HOLIDAY: "休業日モード（土日祝＋リストの日は撮らない）",
    MODE_ALL: "全日程モード（リストの日だけ撮らない）",
}

MIN_REGION_PX = 20
_BAD_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


# ------------------------------------------------------------------ 範囲ファイル
class RegionError(ValueError):
    """範囲ファイルの問題（メッセージは、そのまま画面に出せる日本語）。"""


def read_region(path) -> list[int]:
    p = Path(path)
    if not p.is_file():
        raise RegionError("ファイルが見つかりません")
    try:
        data = json.loads(p.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        raise RegionError("JSONとして読めません")
    region = data.get("region") if isinstance(data, dict) else None
    if (not isinstance(region, list) or len(region) != 4
            or not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in region)):
        raise RegionError("region が［左, 上, 右, 下］の4つの数字になっていません")
    left, top, right, bottom = (int(v) for v in region)
    if right - left < MIN_REGION_PX or bottom - top < MIN_REGION_PX:
        raise RegionError(f"範囲が小さすぎます（{MIN_REGION_PX}px以上）／左<右・上<下になっていません")
    return [left, top, right, bottom]


def write_region(path, region) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"region": [int(v) for v in region]}), encoding="utf-8")


def check_region(path, bounds=None):
    """範囲ファイルを点検する。戻り値は (正しいか, 表示用メッセージ, 範囲 or None)。

    bounds は 画面全体（仮想デスクトップ）の (左, 上, 右, 下)。渡されたら、はみ出しも点検する。
    """
    if not str(path).strip():
        return False, "範囲ファイルが指定されていません", None
    try:
        region = read_region(path)
    except RegionError as e:
        return False, str(e), None
    left, top, right, bottom = region
    if bounds is not None:
        bl, bt, br, bb = bounds
        if left < bl or top < bt or right > br or bottom > bb:
            return False, "今の画面の外にはみ出しています（画面の構成が変わった可能性）", region
    return True, f"左{left}  上{top}  右{right}  下{bottom}   {right - left}×{bottom - top} px", region


# ------------------------------------------------------------------ ファイル名
def clean_header(header: str) -> str:
    """ヘッダーが空ならそのまま空。入力があれば末尾に _ を付ける（すでにあれば付けない）。"""
    h = header.strip()
    if not h:
        return ""
    return h if h.endswith("_") else h + "_"


def header_error(header: str):
    """ヘッダーにファイル名に使えない文字があれば、その説明。なければ None。"""
    h = header.strip()
    if _BAD_NAME.search(h):
        return r'ファイル名に使えない文字があります（ \ / : * ? " < > | ）'
    if h.endswith("."):
        return "末尾にピリオドは使えません"
    return None


def _stem_taken(outdir: Path, stem: str) -> bool:
    return any((outdir / f"{stem}.{e}").exists() for e in _KNOWN_EXT)


def time_name(outdir, header: str, when: dt.datetime, fmt: str,
              with_seconds: bool = False, numbering: bool = True) -> Path:
    """「ヘッダー_月日_時分.拡張子」。同名があれば _2, _3 … を付ける（上書きはしない）。

    numbering=False のときは、重複を避けるために秒まで付ける（月日_時分秒）。
    """
    outdir = Path(outdir)
    pattern = "%m%d_%H%M%S" if (with_seconds or not numbering) else "%m%d_%H%M"
    stem = f"{clean_header(header)}{when.strftime(pattern)}"
    name, k = stem, 2
    while _stem_taken(outdir, name):
        name = f"{stem}_{k}"
        k += 1
    return outdir / f"{name}.{fmt}"


def serial_name(outdir, header: str, number: int, width: int, fmt: str):
    """「ヘッダー_0025.拡張子」。同名があれば次の空き番号へ進む。戻り値は (パス, 使った番号)。"""
    outdir = Path(outdir)
    n = max(0, int(number))
    while _stem_taken(outdir, f"{clean_header(header)}{n:0{width}d}"):
        n += 1
    return outdir / f"{clean_header(header)}{n:0{width}d}.{fmt}", n


# ------------------------------------------------------------------ 撮影・保存
def grab_image(region):
    """画面の範囲を撮る（Windows。マルチモニターも可）。"""
    from PIL import ImageGrab
    return ImageGrab.grab(bbox=tuple(region), all_screens=True).convert("RGB")


def save_image(img, path, fmt: str) -> None:
    """書きかけのファイルを残さないよう、一時ファイルに書いてから名前を付け替える。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    try:
        if fmt == "jpg":
            img.convert("RGB").save(tmp, format="JPEG", quality=92)
        elif fmt == "gif":
            from PIL import Image
            img.convert("P", palette=Image.ADAPTIVE, colors=256).save(tmp, format="GIF")
        elif fmt == "webp":
            img.save(tmp, format="WEBP", lossless=True)
        else:
            img.save(tmp, format="PNG")
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


# ------------------------------------------------------------------ 日程
def load_skip_dates(path):
    """休業日リスト（1行1日 YYYY-MM-DD、# 以降はコメント）。戻り値は (日付の集合, 警告のリスト)。"""
    days, warnings = set(), []
    if path and Path(path).is_file():
        for line in Path(path).read_text(encoding="utf-8-sig").splitlines():
            s = line.split("#")[0].strip()
            if not s:
                continue
            try:
                days.add(dt.date.fromisoformat(s))
            except ValueError:
                warnings.append(f"休業日リストの読めない行を無視: {line!r}")
    return days, warnings


def is_holiday_or_weekend(day: dt.date) -> bool:
    return day.weekday() >= 5 or (jpholiday is not None and jpholiday.is_holiday(day))


def is_shoot_day(day: dt.date, mode: str, skip_dates=()) -> bool:
    if mode == MODE_BUSINESS:
        return not is_holiday_or_weekend(day)
    if mode == MODE_HOLIDAY:
        return not is_holiday_or_weekend(day) and day not in skip_dates
    if mode == MODE_ALL:
        return day not in skip_dates
    raise ValueError(f"不明なモード: {mode}")


def hm_to_seconds(hm: str) -> int:
    h, m = (int(x) for x in hm.split(":"))
    return h * 3600 + m * 60


def next_tick(after: dt.datetime, start_s: int, end_s: int, step_s: float, mode: str, skip_dates=()):
    """after 以降で、最初に撮る時刻。0:00 から step_s 秒の倍数の時刻だけを撮る。なければ None。"""
    day = after.date()
    for _ in range(400):
        midnight = dt.datetime.combine(day, dt.time())
        if is_shoot_day(day, mode, skip_dates):
            lo = max((after - midnight).total_seconds(), start_s)
            tick = math.ceil(lo / step_s - 1e-9) * step_s
            if tick <= end_s:
                return midnight + dt.timedelta(seconds=tick)
        day += dt.timedelta(days=1)
        after = dt.datetime.combine(day, dt.time())
    return None


def fmt_step(step_s: float) -> str:
    return f"{step_s / 60:g}分" if step_s % 60 == 0 else f"{step_s:g}秒"


def virtual_screen_bounds():
    """画面全体の (左, 上, 右, 下)。実ピクセル。Windows以外は None。"""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        u = ctypes.windll.user32
        left, top = u.GetSystemMetrics(76), u.GetSystemMetrics(77)
        return (left, top, left + u.GetSystemMetrics(78), top + u.GetSystemMetrics(79))
    except Exception:
        return None
