# サイトコントローラー連携

## 現在地

```
推奨 → 承認 → CsvExportConnector → exports/rates_*.csv → 人が管理画面にアップロード
```

## 目指す形

```
推奨 → 承認 → GenericHttpConnector → サイトコントローラー API → 各OTAへ配信
                     ↑
              在庫・現行価格を取り込む（双方向）
```

## なぜいま繋がないのか

技術的な難しさではなく、順番の問題です。

1. **推奨の精度が運用に耐えるかを先に確かめる必要がある。**
   おかしな価格を自動配信すると、全 OTA に一斉に出てしまいます。
   CSV 経由なら、人の目が最後の砦として必ず1枚入ります。
2. **ペースカーブが実績で置き換わっていない。**
   いま最も効く係数が仮置きのままです（[pricing-model.md](pricing-model.md) 参照）。
3. **ベンダとの接続契約が要る。** API 利用は多くの場合オプション契約です。

目安としては、**CSV 運用で3か月ほど回して提案の8割をそのまま承認できる状態**になったら、
API 接続に進むのが自然な段取りです。

## 移行するときにやること

コードで触るのは2ファイルだけです。推奨エンジンにも承認フローにも手を入れません。

### 1. `config/sitecontroller.yaml` を埋める

```yaml
hotel_code: "先方の施設コード"
rooms:
  R101: "先方の客室タイプID"
  ...
plans:
  STANDARD_2MEALS: "先方のプランID"
```

### 2. `connectors/generic_http.py::_build_payload()` をベンダの形式に合わせる

国内の主要なサイトコントローラー（TL-リンカーン / 手間いらず / ねっぱん! など）は
いずれも「認証 → 日付 × 客室 × プランの料金・在庫を一括送信 → 結果を受け取る」という同じ形です。
ベンダごとに違うのは次の3点だけで、そこは `_build_payload()` と YAML に閉じ込めてあります。

| 違う点 | 対応箇所 |
| --- | --- |
| 認証方式（Basic / トークン / IP制限） | `.env` の `KANOYA_SITECONTROLLER_*` と `_send()` |
| リクエストの器（JSON / XML / フォーム） | `_build_payload()` と `_send()` |
| 客室・プランのID体系 | `config/sitecontroller.yaml` |

XML を要求するベンダの場合は `_send()` の `json=payload` を
`content=xml_body, headers={"Content-Type": "application/xml"}` に置き換えます。

### 3. `.env` を切り替える

```bash
KANOYA_CONNECTOR=http
KANOYA_SITECONTROLLER_ENDPOINT=https://...
KANOYA_SITECONTROLLER_USER=...
KANOYA_SITECONTROLLER_PASSWORD=...
```

### 4. 段階的に本番へ

1. ベンダのサンドボックスで往復を確認する
2. `KANOYA_CONNECTOR=dryrun` で、送信する内容をログで目視する
3. `KANOYA_AUTO_PUBLISH=false` のまま、承認した分だけ本番送信する（ここで1〜2週間様子を見る）
4. 問題がなければ `KANOYA_AUTO_PUBLISH=true`。
   それでも変動 5% 超の提案は人の承認が必要なままです

## 双方向連携（在庫の取り込み）

いまは在庫を CSV（`kanoya import-inventory`）で入れています。
サイトコントローラーの参照 API が使えるようになったら
`GenericHttpConnector.pull_inventory()` を実装し、朝バッチの先頭で呼ぶようにします。

```python
# jobs/scheduler.py の morning_batch に1行足すだけ
snapshots = connector.pull_inventory(stay_dates)
```

これが入ると、**販売ペース係数が当日の実売に追随する** ようになり、
推奨の精度が一段上がります。優先度の高い項目です。

## 実装済みの安全策

| 項目 | 内容 |
| --- | --- |
| バッチ送信 | 100件ずつに分割 |
| リトライ | 5xx と通信エラーのみ最大3回、指数バックオフ。4xx は投げ直しても直らないので即座に諦める |
| 事前チェック | エンドポイント未設定・客室IDの未定義を送信前に弾く |
| 全件記録 | 送信結果は成功も失敗も `publish_logs` に残る |
| 部分失敗 | バッチ単位で失敗しても、他のバッチは送信を続ける |
