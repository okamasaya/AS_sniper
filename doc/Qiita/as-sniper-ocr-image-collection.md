---
title: "AS_sniperでCSV出力のない画面からAI-OCR用の画像を定期収集する"
tags:
  - Windows
  - OCR
  - 業務効率化
  - 個人開発
private: false
updated_at: ""
id: null
organization_url_name: null
slide: false
ignorePublish: true
---

業務画面に表示されるステータスや件数を、後から時間順に確認したいことがあります。CSV出力が見当たらないときは、画面の必要な部分を時刻つきの画像として残し、後からOCRで文字にする方法があります。

運行遅延情報を定期的に保存するために作ったWindows用の **AS_sniper** を使い、今回は架空の運行情報から、同じ欄の画像を繰り返し集めます。AS_sniperは範囲指定・撮影・ファイル保存を担当し、文字認識には別のOCRツールを使います。 [AS_sniperの仕様書](https://github.com/okamasaya/AS_sniper/blob/main/doc/specification.md)

## 練習用の画面を用意する

次の内容をUTF-8で `sample-status.html` として保存し、ブラウザーで開きます。枠内の3行だけを撮る例なので、実際の業務データがなくても試せます。

```html
<!doctype html>
<html lang="ja">
<meta charset="utf-8">
<title>運行情報のサンプル</title>
<style>
  body { margin: 40px; color: #152431; font: 24px/1.5 Meiryo, sans-serif; }
  #status { width: 420px; padding: 20px 24px; border: 2px solid #233648; background: #fff; }
  #status p { margin: 0; }
</style>
<h1>運行情報のサンプル</h1>
<section id="status" aria-label="運行状況">
  <p>サンプル線</p>
  <p>運行状況　遅延</p>
  <p>遅れ　12分</p>
</section>
<p>ヘルプ・その他のお知らせ</p>
</html>
```

## 先に1枚撮って範囲を確かめる

1. Windows版 v0.1.2 の `AS_sniper-windows.zip` を展開し、その中の `AS_sniper.exe` を起動します。初回のWindowsの警告については、リリースノートに案内があります。 [Windows版 v0.1.2 のZIP](https://github.com/okamasaya/AS_sniper/releases/download/v0.1.2/AS_sniper-windows.zip) · [リリースノート](https://github.com/okamasaya/AS_sniper/releases/tag/v0.1.2)
2. 最上段で保存先を指定し、画像形式を **png** にします。PNGは可逆圧縮なので、小さな文字の輪郭を保存時の圧縮で変えずに済みます。
3. 「範囲指定」タブの「範囲を指定…」を押し、ブラウザー上のカードを少し余白を含めて囲みます。「赤枠で確認（5秒）」で位置を確かめ、「保存」で開いたダイアログで保存先とファイル名を選びます。ここでは `status-region.json` として保存します。
4. 「手動撮影」タブの枠1で「参照…」を押し、`status-region.json` を選びます。「1 を撮影」か、登録できていれば既定の `Ctrl+Shift+1` で1枚撮ります。保存したPNGを開き、3行とも欠けずに写っていることを確認します。

![v0.1.2の範囲指定タブ。座標を確認し、保存ボタンから名前と保存先を選べる](https://okamasaya.github.io/AS_sniper/doc/images/fig1_range_tab_v012.png)

## 同じ範囲を10秒間隔で保存する

「自動撮影」タブに、手動で確かめたJSONを指定します。以下は10:50前に準備できた場合の設定例です。試すときは開始・終了を現在時刻に合わせて調整してください。

| 項目 | 設定例 |
| --- | --- |
| ファイル名のヘッダー | `demo` |
| 撮影モード | 全日程モード。休業日リストで当日を除外しない |
| 開始・終了 | 10:50〜10:51 |
| 間隔 | `00:00:10` |

「撮影開始」を押すと、次の予定が表示されます。撮影時刻は午前0時からの間隔の倍数にそろうので、10:50:03に開始した場合は10:50:10が次の予定になります。数枚保存できたら「撮影を停止」を押します。

12月7日の例では、保存先に次のような名前が並びます。間隔が60秒の倍数でなければ秒まで入り、自動撮影の名前には予定時刻が使われます。

```text
demo_1207_105010.png
demo_1207_105020.png
demo_1207_105030.png
```

実際の操作画面では、画像の保存先を開くと撮影結果を確認できます。下は同じ10秒間隔でJPGを保存した例です。

![10秒間隔の自動撮影中に、保存フォルダに時刻名の画像が並んでいる例](https://okamasaya.github.io/AS_sniper/doc/images/fig5_auto_result.png)

画像は、撮影対象のウィンドウが選んだ座標に表示されている状態で集めます。撮影中はAS_sniperを開いたままにし、対象を別のウィンドウで覆わないようにします。ロックやスリープで撮影できないときは、ロックを解除して対象を表示し、手動撮影で写り方を確認します。ブラウザーの拡大やスクロール、ウィンドウの移動で欄の位置が変わった場合は、範囲を取り直します。

## 保存したPNGをOCRに渡す

保存した画像を、ファイル入力に対応するOCRやAI-OCRに渡します。最初は1枚だけ読み取り、「12分」のような数値と単位が元画像どおりかを確認します。読み取りが不安定なら、対象の文字を画面側で拡大してから範囲を取り直すと調整しやすくなります。

掲載したHTMLサンプルの枠内をPNGにして、WindowsのOCR API `Windows.Media.Ocr` で日本語として読み取ったところ、次の3行が得られました。文字間の空白は出力のままです。 [Windows OCR APIのドキュメント](https://learn.microsoft.com/en-us/uwp/api/windows.media.ocr.ocrengine)

```text
サ ン プ ル 線
運 行 状 況 遅 延
遅 れ 12 分
```

複数枚を扱うときは、認識結果と元のファイル名を一緒に残すと、読み間違いを画像までさかのぼって確認できます。時刻名には年が入らないため、年をまたいで集める用途では保存先を年や日付で分けておくと扱いやすくなります。

まず手動で撮った1枚を読み取り、使える範囲が決まってから自動撮影に切り替えると、画像をまとめて集める前に設定を見直せます。 [AS_sniperの紹介ページと操作画面](https://okamasaya.github.io/AS_sniper/#screenshots) · [自動撮影とファイル名の仕様](https://github.com/okamasaya/AS_sniper/blob/main/doc/specification.md)
