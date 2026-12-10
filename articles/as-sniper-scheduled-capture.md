---
title: "運行情報の定点撮影から生まれたAS_sniperの設計"
emoji: "📷"
type: "tech"
topics: ["python", "pyside6", "windows", "ocr", "個人開発"]
published: false
---

ブラウザーで見ている運行遅延情報を、決まった時間帯に画像で残したい。それがAS_sniperを作ったきっかけです。最初は画面の指定範囲を数分おきに保存するPythonのコマンドでした。範囲や撮影日を画面から設定し、必要なときはホットキーでも撮れるようにしたのが、現在のWindows版です。 [元のコマンド版](https://github.com/okamasaya/AS_sniper/blob/main/delay_shot.py)

同じ位置・大きさの画像を繰り返し集める仕組みは、CSV出力のない業務画面から、AI-OCRに渡す画像を準備する用途にも使えます。この記事では、Windows版 v0.1.2 で、撮影範囲、予定時刻、保存ファイルをどう扱っているかを紹介します。

## 撮影範囲をファイルとして再利用する

「範囲指定」で画面上をドラッグすると、選んだ場所と大きさを確認できます。「保存」を押してファイル名と保存先を選ぶと、左・上・右・下の座標が実ピクセルでJSONに書き込まれます。たとえば次の例は幅640、高さ360ピクセルです。 [範囲ファイルのサンプル](https://github.com/okamasaya/AS_sniper/blob/main/examples/capture-region.json)

```json
{"region": [160, 120, 800, 480]}
```

この形式をコマンド版から引き継いだので、同じJSONを自動撮影、手動撮影、コマンド版で使えます。よく使う範囲を別名で保存し、手動撮影の4枠に登録すれば、既定の `Ctrl+Shift+1`〜`4` で撮り分けられます。

![v0.1.2の範囲指定タブ。選んだ範囲の座標と保存ボタンを表示](https://okamasaya.github.io/AS_sniper/doc/images/fig1_range_tab_v012.png)

座標を再利用する前提は、対象のウィンドウや画面内の項目が同じ位置にあることです。解像度や表示倍率、モニターの配置を変えたときは、赤枠で位置を確かめて取り直します。実装では、Qtの表示座標と撮影に使う実ピクセルが一致するよう、範囲指定時にWindowsのカーソル座標を使っています。 [座標の設計](https://github.com/okamasaya/AS_sniper/blob/main/doc/design.md#座標)

## 撮影時刻を午前0時基準でそろえる

定点観測では、アプリを起動した時刻がずれても、比較しやすい時刻で撮りたいものです。そこで、開始から終了までのうち、午前0時からの経過秒数が撮影間隔の倍数になる時刻を候補にしています。

たとえば05:00〜10:00に5分間隔で撮る設定で、05:02:10に撮影を開始すると、最初の予定は05:05です。予定の計算は画面から独立した `next_tick()` で確認できます。

```python
from datetime import datetime
from shot_core import MODE_ALL, next_tick

now = datetime(2026, 12, 7, 5, 2, 10)
scheduled = next_tick(now, 5 * 3600, 10 * 3600, 5 * 60, MODE_ALL)
print(scheduled)  # 2026-12-07 05:05:00
```

GUIは1秒ごとに予定を確認します。スリープ復帰などで予定より `min(60秒, 撮影間隔)` を超えて遅れた回は、ログに残して次へ進みます。自動撮影のファイル名には予定時刻を使うので、実行のわずかな遅れで名前の時刻が変わることも防げます。撮影対象の日は、営業日・休業日・全日程の3つのモードで指定します。 [自動撮影の設計](https://github.com/okamasaya/AS_sniper/blob/main/doc/design.md#5-自動撮影の予定計算スケジューラ)

## 撮影から保存までを一つの処理にまとめる

自動撮影、ボタン、ホットキーのどの入口からでも、最後は `ShotWindow.take()` で1枚を撮ります。まず赤枠を消します。ウィンドウを隠す設定が有効で、AS_sniper自身のウィンドウが撮影範囲に重なるときは、そのウィンドウを透明にし、150ミリ秒待ってから画面を取得します。撮影に失敗した場合もウィンドウは元に戻り、失敗の内容がログに残ります。

保存名を決める時点で同名の画像があれば、時刻名では末尾に `_2` などを付け、通し番号では次の空き番号を探します。画像は先に `.part` ファイルへ書き出し、完成後に本来の名前へ切り替えます。保存先を別の処理で監視してOCRへ渡す場合は、完成した `.png` などを対象にできます。 [撮影処理の設計](https://github.com/okamasaya/AS_sniper/blob/main/doc/design.md#4-撮影処理の設計) · [保存処理のコード](https://github.com/okamasaya/AS_sniper/blob/main/shot_core.py)

## 画面を開かずに確かめられる部分を増やす

PySide6の画面を持つ `shot_app.py`、範囲ファイル・日程・保存を扱う `shot_core.py`、ホットキーやスリープ抑止などを扱う `shot_winapi.py` に分けました。祝日や休業日をまたぐ予定計算、名前の重複、JSONの読み書きは、画面を出さずに確認できます。WindowsのCIでは簡易テストに加え、PyInstallerで作った実行ファイルが起動直後に終了しないことも確かめています。 [簡易テスト](https://github.com/okamasaya/AS_sniper/blob/main/tests/smoke_test.py) · [配布用ワークフロー](https://github.com/okamasaya/AS_sniper/blob/main/.github/workflows/release.yml)

今後はmacOS・Linuxへの対応も進めたいと考えています。撮影予定や保存名の処理を活かしつつ、画面取得と座標、グローバルホットキーはOSごとに検証する予定です。

Windows版はZIPを展開し、中の `AS_sniper.exe` を起動して使えます。撮影画像は指定したローカルフォルダに保存され、文字認識は保存した画像を外部のOCRツールに渡して行います。 [Windows版 v0.1.2 のZIP](https://github.com/okamasaya/AS_sniper/releases/download/v0.1.2/AS_sniper-windows.zip) · [リリースノート](https://github.com/okamasaya/AS_sniper/releases/tag/v0.1.2) · [AS_sniperの紹介ページ](https://okamasaya.github.io/AS_sniper/) · [設計書](https://github.com/okamasaya/AS_sniper/blob/main/doc/design.md) · [仕様書](https://github.com/okamasaya/AS_sniper/blob/main/doc/specification.md)
