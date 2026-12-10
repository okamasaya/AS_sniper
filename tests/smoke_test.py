"""
起動確認用の簡易テスト（GitHub Actions でも実行します）。

画面は出さず（Qtのoffscreen）、部品の組み合わせが動くかを確かめます。
Windows のときだけ、Windows API まわり（座標・ホットキー・スリープ抑止）も呼びます。

  python tests/smoke_test.py
"""
import datetime as dt
import json
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# Windowsの既定の文字コード(cp1252)では日本語を出力できずに落ちるため、UTF-8にそろえる
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image  # noqa: E402

import shot_core as core  # noqa: E402
import shot_winapi as winapi  # noqa: E402

FAILS = []


def check(name, cond, detail=""):
    print(("OK   " if cond else "NG   ") + name + (f"  {detail}" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def warn(message):
    print("WARN " + message)


def test_core(tmp: Path):
    D, T = dt.date, dt.datetime
    skip = {D(2026, 12, 29)}
    check("営業日モード: 土曜は撮らない", not core.is_shoot_day(D(2026, 12, 5), core.MODE_BUSINESS, skip))
    check("休業日モード: リストの日は撮らない", not core.is_shoot_day(D(2026, 12, 29), core.MODE_HOLIDAY, skip))
    check("全日程モード: 日曜も撮る", core.is_shoot_day(D(2026, 12, 6), core.MODE_ALL, skip))
    start, end = core.hm_to_seconds("05:00"), core.hm_to_seconds("10:00")
    nxt = core.next_tick(T(2026, 12, 4, 10, 1), start, end, 300, core.MODE_HOLIDAY, skip)
    check("金曜の終了後は月曜05:00", nxt == T(2026, 12, 7, 5, 0), nxt)

    when = T(2026, 12, 7, 8, 5, 9)
    first = core.time_name(tmp, "", when, "jpg")
    check("時刻名", first.name == "1207_0805.jpg", first.name)
    core.save_image(Image.new("RGB", (40, 30), (10, 120, 200)), first, "jpg")
    check("同名があれば _2", core.time_name(tmp, "", when, "jpg").name == "1207_0805_2.jpg")
    path, number = core.serial_name(tmp, "page_", 25, 4, "png")
    check("通し番号", path.name == "page_0025.png" and number == 25, path.name)
    for fmt in core.FORMATS:
        out = tmp / f"fmt.{fmt}"
        core.save_image(Image.new("RGB", (40, 30)), out, fmt)
        check(f"保存できる: {fmt}", Image.open(out).size == (40, 30))
    region_file = tmp / "region.json"
    core.write_region(region_file, [10, 20, 110, 90])
    ok, message, region = core.check_region(region_file)
    check("範囲ファイルの書き込みと点検", ok and region == [10, 20, 110, 90], message)
    check("存在しない範囲ファイルはNG", not core.check_region(tmp / "none.json")[0])


def test_winapi():
    check("ホットキーの解釈", winapi.parse_hotkey("Ctrl+Shift+1")[1] == ord("1"))
    if not winapi.IS_WIN:
        print("（Windows以外のため、Windows APIの確認は省略）")
        return
    import ctypes
    bounds = core.virtual_screen_bounds()
    check("画面全体の範囲を取れる", bounds is not None and bounds[2] > bounds[0] and bounds[3] > bounds[1], bounds)
    check("カーソル位置を取れる", isinstance(winapi.cursor_pos(), tuple))
    rect = winapi.window_rect(ctypes.windll.user32.GetDesktopWindow())
    check("ウィンドウの位置を取れる", rect is not None and rect[2] > rect[0], rect)
    ok, reason = winapi.register_hotkey(99, "Ctrl+Alt+Shift+F24")
    if ok:
        winapi.unregister_hotkey(99)
    else:
        warn(f"ホットキーを登録できませんでした（実行環境の都合の可能性）: {reason}")
    winapi.set_keep_awake(True)
    winapi.set_keep_awake(False)
    try:
        size = core.grab_image((0, 0, 64, 64)).size
        check("実際の画面を撮れる", size == (64, 64), size)
    except Exception as e:  # CI の実行環境によっては、画面を撮れない
        warn(f"画面を撮れませんでした（実行環境の都合の可能性）: {e!r}")


def test_gui(tmp: Path):
    from PySide6.QtWidgets import QApplication

    import shot_app

    app = QApplication.instance() or QApplication([])
    shot_app.LOG_FILE = tmp / "smoke.log"
    region_file = tmp / "gui_region.json"
    core.write_region(region_file, [10, 20, 210, 120])

    def fake_grab(region):
        return Image.new("RGB", (region[2] - region[0], region[3] - region[1]), (30, 90, 160))

    window = shot_app.ShotWindow(settings_path=tmp / "settings.json", grabber=fake_grab)
    window.output.edit.setText(str(tmp / "shots"))
    window.output.hide_check.setChecked(False)
    window.show()
    app.processEvents()
    check("画面を作れる（3タブ）", window.tabs.count() == 3)
    window.slots[0].row.set_path(region_file)
    window.auto_row.set_path(region_file)
    app.processEvents()
    check("手動撮影: 範囲ファイルが正しいと撮影ボタンが有効", window.slots[0].shoot.isEnabled())
    check("手動撮影: 撮影できる", window.capture_slot(0))
    check("手動撮影: ファイルができる", len(list((tmp / "shots").glob("*.jpg"))) == 1)
    check("自動撮影: 範囲ファイルが正しいと開始ボタンが有効", window.auto_button.isEnabled())
    test_range_save(window, region_file)
    window.save_settings()
    window.close()
    check("設定ファイルが保存される", (tmp / "settings.json").exists())
    app.processEvents()


def test_range_save(window, original: Path):
    from PySide6.QtWidgets import QApplication, QFileDialog

    window.range_row.set_path(original)
    previous = original.read_bytes()
    region = [25, 30, 175, 165]
    window.pending_region = region
    window.update_range_metric()

    def cancel(dialog):
        files = dialog.selectedFiles()
        selected = Path(files[0]) if len(files) == 1 else None
        check("範囲指定: 保存ダイアログに現在のファイル名が入る",
              selected is not None and selected.is_file() and selected.samefile(original), files)
        return QFileDialog.DialogCode.Rejected

    with patch.object(QFileDialog, "exec", cancel):
        window.save_range_button.click()
    check("範囲指定: 保存を取り消しても選択中の範囲と元ファイルが残る",
          window.pending_region == region and original.read_bytes() == previous)

    def save_to(path):
        def select_file(dialog):
            check("範囲指定: ダイアログは名前を付けて保存", dialog.acceptMode() == QFileDialog.AcceptMode.AcceptSave)
            dialog.selectFile(str(path))
            return QFileDialog.DialogCode.Accepted

        with patch.object(QFileDialog, "exec", select_file):
            window.save_range_button.click()

    named = original.with_name("manual-capture.json")
    save_to(named.with_suffix(""))
    check("範囲指定: 別名で従来形式のJSONを作成",
          named.is_file() and json.loads(named.read_text(encoding="utf-8")) == {"region": region})
    check("範囲指定: 別名保存で元ファイルと自動撮影の指定が残る",
          original.read_bytes() == previous and Path(window.auto_row.path()) == original)
    check("範囲指定: 保存済みの範囲も別名で保存できる",
          window.pending_region is None and Path(window.range_row.path()) == named
          and window.save_range_button.isEnabled())
    window.slots[1].row.set_path(named)
    window.slots[1].header.setText("manual2")
    window.on_hotkey(2)
    QApplication.processEvents()
    shots = list(Path(window.output.folder()).glob("manual2_*.jpg"))
    check("手動撮影: 別名のJSONを使う枠をホットキーから起動できる", len(shots) == 1)
    if shots:
        with Image.open(shots[0]) as image:
            check("手動撮影: 別名のJSONで指定したサイズで保存する", image.size == (150, 135))

    save_to(original)
    check("自動撮影: 選択中のJSONを保存し直すと範囲が更新される", window.auto_row.region == region)


def main():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        test_core(tmp)
        test_winapi()
        test_gui(tmp)
    print("\n失敗:", FAILS if FAILS else "なし")
    return 1 if FAILS else 0


if __name__ == "__main__":
    raise SystemExit(main())
