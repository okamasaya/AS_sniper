"""
遅延情報スクショ保存ツール（Windows想定）  ※2026-11-19 改良版

やること
  画面の指定範囲（Yahoo!路線情報を表示した部分）を N 分おきに撮り、画像（jpg / gif / png）として保存します。
  ファイル名は、既定では「月日_時分」（例: 1027_0805.jpg）。通し番号にもできます（--seq-start）。
  --daemon で起動しっぱなしにすると、毎日 開始〜終了時刻だけ動きます
  （月〜金のみ。日本の祝日と、休業日リストの日は動きません）。

準備（1回だけ）
  pip install pillow jpholiday

基本の使い方
  # ① スクショする範囲を決める（画面上でドラッグ。Escで中止）
  python delay_shot.py --pick

  # ② 動作確認（1枚だけ撮る）
  python delay_shot.py --outdir "C:\\path\\shots" --once

  # ③ 本番：起動しっぱなしで毎日自動（既定は 05:00〜10:00、5分おき、jpg）
  python delay_shot.py --outdir "C:\\path\\shots" --daemon

追加した機能
  【間隔を変える】
    --interval 3            3分おき（既定 5）。小数も可（0.5 なら30秒おき）
    --interval-sec 20       20秒おき（--interval より優先）
    --continuous            時刻・曜日の制限なしで、今すぐ撮り続ける（Ctrl+Cか q+Enter で終了）
      例) python delay_shot.py --outdir shots --continuous --interval-sec 30

  【実行中に Enter で撮る】
    どの実行モードでも、コマンドプロンプトで Enter を押すと、その場で1枚撮ります
    （予定の撮影とは別に撮ります）。 q と Enter で終了します。
    --manual                Enter だけで撮るモード（自動撮影はしない）
      例) python delay_shot.py --outdir shots --manual

  【通し番号のファイル名】
    --seq-start 1           通し番号にして、1番から振る（例: 0001.jpg, 0002.jpg …）
    --seq-width 4           桁数（既定 4）
    --prefix page_          名前の先頭に付ける文字（例: page_0001.jpg）。時刻名のときも使えます
    既に同じ名前のファイルがあるときは、上書きせず、次の空き番号にします。
      例) python delay_shot.py --outdir shots --manual --seq-start 25 --prefix page_

その他
  形式は --format jpg / gif / png（既定 jpg）。範囲は --region 左,上,右,下 でも直接指定できます。
  学校の休みなど、動かしたくない日は skip_dates.txt（このスクリプトと同じ場所）に
  1行1日で書いてください（例: 2026-12-29）。--skip-file で別の場所も指定できます。

注意
  - 画面ロック・スリープ中は撮れません（黒い画像になります）。
  - 撮影範囲にほかのウィンドウが重ならないようにしてください。
  - 時刻名のとき、同じ月日・時分のファイルが既にある時は、上書きせず _2, _3 … を付けます。
    間隔が1分未満（または割り切れない）、または --manual のときは、秒まで付けます（例: 1119_175612.jpg）。
  - Enter での撮影は、コマンドプロンプトから直接実行したときだけ使えます
    （タスクスケジューラなどから起動したときは、使えません）。
  - 実行の記録は delay_shot.log（このスクリプトと同じ場所）にも残ります。
"""
import argparse
import ctypes
import datetime as dt
import json
import math
import queue
import sys
import threading
import time
from pathlib import Path

# 高DPI環境でも「見えている通りのピクセル」で座標を扱う
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    pass

try:
    import jpholiday
except ImportError:
    jpholiday = None

HERE = Path(__file__).resolve().parent
CONFIG = HERE / "delay_shot_config.json"
LOGFILE = HERE / "delay_shot.log"
FORMATS = {"jpg": "jpg", "jpeg": "jpg", "gif": "gif", "png": "png"}


class Presses:
    """Enter が押された回数ぶん、1枚ずつ撮るための入れ物（連打しても取りこぼさない）。"""

    def __init__(self):
        self.q = queue.Queue()

    def put(self):
        self.q.put(1)

    def wait(self, timeout):
        try:
            self.q.get(timeout=timeout)
            return True
        except queue.Empty:
            return False


MANUAL = Presses()          # Enter が押された
STOP = threading.Event()    # q + Enter で終了
CTX = {}                    # 実行中の設定（Enterで撮るときに使う）
STATE = {"seq": None}       # 次に振る通し番号


def log(msg):
    line = f"{dt.datetime.now():%Y-%m-%d %H:%M:%S} {msg}"
    print(line, flush=True)
    try:
        with open(LOGFILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


# ---------------------------------------------------------------- 範囲指定
def pick_region():
    """画面上をドラッグして範囲を決め、設定ファイルに保存する。"""
    import tkinter as tk

    result = {}
    root = tk.Tk()
    root.attributes("-fullscreen", True)
    root.attributes("-topmost", True)
    root.attributes("-alpha", 0.3)
    root.configure(bg="black")
    canvas = tk.Canvas(root, bg="black", highlightthickness=0, cursor="crosshair")
    canvas.pack(fill="both", expand=True)
    canvas.create_text(
        20, 20, anchor="nw", fill="white", font=("Meiryo", 16),
        text="スクショしたい範囲をドラッグ（Escで中止）",
    )
    state = {}

    def press(e):
        state["x0"], state["y0"] = e.x_root, e.y_root
        state["rect"] = canvas.create_rectangle(e.x, e.y, e.x, e.y, outline="red", width=3)

    def drag(e):
        canvas.coords(state["rect"], state["x0"] - root.winfo_rootx(),
                      state["y0"] - root.winfo_rooty(), e.x, e.y)

    def release(e):
        x0, y0, x1, y1 = state["x0"], state["y0"], e.x_root, e.y_root
        result["region"] = [min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)]
        root.destroy()

    canvas.bind("<ButtonPress-1>", press)
    canvas.bind("<B1-Motion>", drag)
    canvas.bind("<ButtonRelease-1>", release)
    root.bind("<Escape>", lambda e: root.destroy())
    root.mainloop()

    region = result.get("region")
    if not region or region[2] - region[0] < 50 or region[3] - region[1] < 50:
        print("範囲が選ばれませんでした。")
        return None
    CONFIG.write_text(json.dumps({"region": region}), encoding="utf-8")
    print(f"範囲を保存しました: {region}  （{region[2]-region[0]}x{region[3]-region[1]} px）")
    return region


def load_region(arg):
    if arg:
        r = [int(v) for v in arg.split(",")]
        if len(r) != 4:
            sys.exit("--region は 左,上,右,下 の4つの数字で指定してください")
        return r
    if CONFIG.exists():
        return json.loads(CONFIG.read_text(encoding="utf-8"))["region"]
    sys.exit("撮影範囲が未設定です。先に  python delay_shot.py --pick  を実行してください。")


# ---------------------------------------------------------------- 稼働日の判定
def load_skip_dates(path: Path):
    """休業日リスト（1行1日、YYYY-MM-DD。# 以降はコメント）。毎回読み直す。"""
    days = set()
    if path.exists():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            s = line.split("#")[0].strip()
            if not s:
                continue
            try:
                days.add(dt.date.fromisoformat(s))
            except ValueError:
                log(f"[警告] 休業日リストの読めない行を無視: {line!r}")
    return days


def is_workday(day: dt.date, skip_file: Path):
    """月〜金で、日本の祝日でも休業日でもない日。"""
    if day.weekday() >= 5:
        return False
    if jpholiday is not None and jpholiday.is_holiday(day):
        return False
    return day not in load_skip_dates(skip_file)


# ---------------------------------------------------------------- 撮影・保存
def grab_image(region):
    from PIL import ImageGrab
    return ImageGrab.grab(bbox=tuple(region), all_screens=True).convert("RGB")


def save_image(img, path: Path, fmt: str):
    if fmt == "jpg":
        img.save(path, quality=92)
    elif fmt == "gif":
        from PIL import Image
        img.convert("P", palette=Image.ADAPTIVE, colors=256).save(path)
    else:
        img.save(path)


def make_path(a, when: dt.datetime):
    """保存先のパスと、撮影に成功したときの「次の通し番号」を返す。"""
    outdir = Path(a.outdir)
    outdir.mkdir(parents=True, exist_ok=True)

    if a.seq_start is not None:                          # 通し番号
        n = STATE["seq"] if STATE["seq"] is not None else a.seq_start
        while True:
            p = outdir / f"{a.prefix}{n:0{a.seq_width}d}.{a.format}"
            if not p.exists():
                break
            log(f"[注意] {p.name} が既にあるため、次の番号にします")
            n += 1
        return p, n + 1

    fmt = "%m%d_%H%M%S" if a.with_seconds else "%m%d_%H%M"   # 月日_時分
    stem = f"{a.prefix}{when.strftime(fmt)}"
    p, k = outdir / f"{stem}.{a.format}", 2
    while p.exists():
        p = outdir / f"{stem}_{k}.{a.format}"
        k += 1
    return p, None


def shoot(a, region, when: dt.datetime, manual=False):
    """1枚撮って保存する。失敗しても全体は止めない。"""
    path, next_seq = make_path(a, when)
    try:
        save_image(grab_image(region), path, a.format)
    except Exception as e:
        log(f"[失敗] 撮影できませんでした: {e!r}")
        return
    if next_seq is not None:
        STATE["seq"] = next_seq
    log(f"{'手動で撮影' if manual else '保存'} {path.name}")


def manual_shoot():
    shoot(CTX["a"], CTX["region"], dt.datetime.now(), manual=True)


# ---------------------------------------------------------------- 待機（Enterで撮れる）
def pause(seconds):
    """seconds 待つ。待っている間に Enter が押されたら、その都度1枚撮る。q+Enter で終了。"""
    target = dt.datetime.now() + dt.timedelta(seconds=seconds)
    while not STOP.is_set():
        remain = (target - dt.datetime.now()).total_seconds()
        if remain <= 0:
            return
        if MANUAL.wait(min(remain, 20)):
            if STOP.is_set():
                return
            manual_shoot()


def start_listener():
    """コマンドプロンプトの入力（Enter / q）を、別スレッドで待ち受ける。"""
    if sys.stdin is None or not sys.stdin.isatty():
        return False

    def loop():
        while True:
            try:
                line = sys.stdin.readline()
            except Exception:
                return
            if line == "":
                return
            if line.strip().lower() in ("q", "quit", "exit"):
                STOP.set()
                MANUAL.put()
                return
            MANUAL.put()

    threading.Thread(target=loop, daemon=True).start()
    return True


# ---------------------------------------------------------------- 撮影ループ
def parse_hm(s, day):
    h, m = (int(x) for x in s.split(":"))
    return dt.datetime.combine(day, dt.time(h, m))


def next_tick(base: dt.datetime, step_s: float):
    """base 以降で、0:00 から step_s 秒の倍数になる最初の時刻。"""
    midnight = dt.datetime.combine(base.date(), dt.time())
    s = (base - midnight).total_seconds()
    return midnight + dt.timedelta(seconds=math.ceil(s / step_s - 1e-9) * step_s)


def run_day(a, region, day: dt.date):
    """1日分：開始時刻まで待ち、終了時刻まで interval おきに撮る。"""
    step = a.interval_s
    start, end = parse_hm(a.start, day), parse_hm(a.end, day)
    tick = next_tick(max(dt.datetime.now(), start), step)
    if tick > end:
        return
    log(f"{day:%Y-%m-%d}: {tick:%H:%M} から {end:%H:%M} まで {fmt_step(step)}おきに撮影 → {a.outdir}")

    grace = dt.timedelta(seconds=min(60, step))
    while tick <= end and not STOP.is_set():
        # スリープ復帰などで遅れた分は飛ばす
        while tick < dt.datetime.now() - grace:
            tick += dt.timedelta(seconds=step)
        if tick > end:
            break
        pause((tick - dt.datetime.now()).total_seconds())
        if STOP.is_set():
            break
        shoot(a, region, tick)
        tick += dt.timedelta(seconds=step)
    log(f"{day:%Y-%m-%d}: 終了")


def run_continuous(a, region):
    """時刻・曜日の制限なしで、今すぐ interval おきに撮り続ける。"""
    step = a.interval_s
    log(f"連続撮影を開始: {fmt_step(step)}おき（Ctrl+Cか q+Enter で終了） → {a.outdir}")
    nxt = dt.datetime.now()
    while not STOP.is_set():
        shoot(a, region, dt.datetime.now())
        nxt += dt.timedelta(seconds=step)
        while nxt < dt.datetime.now() - dt.timedelta(seconds=step):   # 大きく遅れたら飛ばす
            nxt += dt.timedelta(seconds=step)
        pause((nxt - dt.datetime.now()).total_seconds())


def run_manual():
    log("手動モード: Enter で1枚撮影、q と Enter で終了")
    while not STOP.is_set():
        pause(3600)


def wait_until_tomorrow():
    """翌日 0:00 まで待つ。目標時刻は最初に1度だけ決める。"""
    target = dt.datetime.combine(dt.datetime.now().date() + dt.timedelta(days=1), dt.time())
    pause((target - dt.datetime.now()).total_seconds())


def fmt_step(step_s):
    return f"{step_s / 60:g}分" if step_s % 60 == 0 else f"{step_s:g}秒"


def main():
    ap = argparse.ArgumentParser(description="遅延情報などのスクショを保存する")
    ap.add_argument("--pick", action="store_true", help="撮影範囲をドラッグで指定して保存")
    ap.add_argument("--region", help="撮影範囲を 左,上,右,下 で直接指定")
    ap.add_argument("--outdir", help="画像の保存先フォルダ")
    ap.add_argument("--format", default="jpg", help="jpg / gif / png（既定 jpg）")
    # 実行モード
    ap.add_argument("--once", action="store_true", help="今すぐ1枚だけ撮る（動作確認用）")
    ap.add_argument("--manual", action="store_true", help="Enter を押したときだけ撮る")
    ap.add_argument("--continuous", action="store_true", help="時刻・曜日の制限なしで、今すぐ撮り続ける")
    ap.add_argument("--daemon", action="store_true", help="起動しっぱなしで、毎日（月〜金・祝日除く）動く")
    # 時間
    ap.add_argument("--start", default="05:00", help="開始時刻 HH:MM（既定 05:00）")
    ap.add_argument("--end", default="10:00", help="終了時刻 HH:MM（既定 10:00）")
    ap.add_argument("--interval", type=float, default=5, help="間隔（分、既定 5。小数可）")
    ap.add_argument("--interval-sec", type=float, help="間隔（秒）。指定すると --interval より優先")
    ap.add_argument("--skip-file", default=str(HERE / "skip_dates.txt"),
                    help="動かさない日のリスト（1行1日 YYYY-MM-DD）")
    # ファイル名
    ap.add_argument("--seq-start", type=int, help="通し番号にして、この番号から振る")
    ap.add_argument("--seq-width", type=int, default=4, help="通し番号の桁数（既定 4）")
    ap.add_argument("--prefix", default="", help="ファイル名の先頭に付ける文字")
    a = ap.parse_args()

    if a.pick:
        pick_region()
        return
    if not a.outdir:
        ap.error("--outdir（保存先フォルダ）を指定してください")
    if a.format.lower() not in FORMATS:
        ap.error("--format は jpg / gif / png のどれかにしてください")
    a.format = FORMATS[a.format.lower()]
    a.interval_s = a.interval_sec if a.interval_sec else a.interval * 60
    if a.interval_s < 1:
        ap.error("間隔は1秒以上にしてください")
    if a.seq_start is not None and a.seq_start < 0:
        ap.error("--seq-start は0以上にしてください")
    a.with_seconds = a.manual or (a.interval_s % 60 != 0)

    region = load_region(a.region)
    skip_file = Path(a.skip_file)
    CTX.update(a=a, region=region)

    if a.manual and not start_listener():
        sys.exit("--manual は、コマンドプロンプトから直接実行したときだけ使えます。")
    if not a.manual and not a.once:
        if start_listener():
            print("（実行中に Enter で今すぐ1枚撮影、q と Enter で終了できます）")

    try:
        if a.once:
            shoot(a, region, dt.datetime.now())
        elif a.manual:
            run_manual()
        elif a.continuous:
            run_continuous(a, region)
        elif a.daemon:
            if jpholiday is None:
                log("[警告] jpholiday が入っていないため祝日を判定できません（pip install jpholiday）")
            log(f"待機開始：月〜金の {a.start}〜{a.end} に {fmt_step(a.interval_s)}おきに撮影します（Ctrl+Cで中止）")
            while not STOP.is_set():
                now = dt.datetime.now()
                day = now.date()
                if is_workday(day, skip_file):
                    if now <= parse_hm(a.end, day):
                        run_day(a, region, day)
                else:
                    log(f"{day:%Y-%m-%d}: 休みの日のため撮影しません")
                wait_until_tomorrow()
        else:
            day = dt.datetime.now().date()
            if dt.datetime.now() > parse_hm(a.end, day):
                sys.exit("終了時刻を過ぎています。")
            run_day(a, region, day)
    except KeyboardInterrupt:
        log("中止しました。")
    if STOP.is_set():
        log("q が入力されたため終了しました。")


if __name__ == "__main__":
    main()
