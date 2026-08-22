# 設計

## レイヤ

```
┌─────────────────────────────────────────────────────────┐
│ api/ + web/     ダッシュボード・JSON API                  │
├─────────────────────────────────────────────────────────┤
│ cli.py, jobs/   コマンド・日次バッチ                      │
├─────────────────────────────────────────────────────────┤
│ services/       収集 → 集計 → 推奨 → 承認 → 反映          │
├──────────────┬──────────────┬───────────────────────────┤
│ collectors/  │ pricing/     │ connectors/               │
│ 外部から取る  │ 純粋なロジック │ 外部へ送る                 │
├──────────────┴──────────────┴───────────────────────────┤
│ models.py + db.py     SQLAlchemy / SQLite（PostgreSQL可） │
└─────────────────────────────────────────────────────────┘
```

境界の引き方には理由があります。

- **`pricing/` は DB もネットワークも触りません。** 入力は数値と日付だけ、出力は係数と価格だけ。
  価格ロジックの回帰テストがフィクスチャなしで書けるのはこのためです。
- **`collectors/` と `connectors/` が外部との唯一の接点です。**
  楽天API が仕様変更しても、サイトコントローラーのベンダが変わっても、影響はこの2つのディレクトリで止まります。
- **`services/` はトランザクション境界と業務手順だけを持ちます。**

## データの流れ

```
config/competitors.yaml ─┐
                         ├→ collectors → rate_snapshots ─→ market_daily ─┐
外部（楽天API / 手入力CSV）─┘                                              │
                                                                        ├→ pricing → price_recommendations
PMS / サイトコントローラー ──→ inventory ────────────────────────────────┘         │
                                                                                  ↓
                                                                          price_decisions（人の承認）
                                                                                  ↓
                                                                     connectors → publish_logs
                                                                                  ↓
                                                                        inventory.current_rate を更新
```

最後の1本が効いています。反映した価格を自社の「現在価格」として書き戻すので、
翌日の推奨は必ず **実際に売っている価格との差分** として出ます。

## テーブル

| テーブル | 役割 | 粒度 |
| --- | --- | --- |
| `competitors` | 競合マスタ（YAML から同期） | 施設 |
| `rate_snapshots` | ある調査日に見えた販売価格 | 調査日 × 収集元 × 施設 × 宿泊日 × プラン |
| `market_daily` | 市場サマリと market_index | 調査日 × 宿泊日 |
| `inventory` | 自社の在庫と現在価格 | 宿泊日 × 客室 |
| `price_recommendations` | 推奨価格（履歴として積む） | 計算のたびに1行 |
| `price_decisions` | 承認 / 却下 / 手動上書き | 判断のたびに1行 |
| `publish_logs` | 反映の結果 | 送信のたびに1行 |
| `export_files` | 生成した反映用CSVの実体 | 反映のたびに1行 |
| `job_runs` | バッチの実行記録 | 実行のたびに1行 |

**更新ではなく履歴で積む** 方針です。
「あの日をいくらで出すと決めたのは誰で、そのとき競合はいくらだったのか」を
後から completely に再現できることを、ストレージ効率より優先しています。
1日あたり数千行なので、SQLite でも数年は問題になりません。

`rate_snapshots` だけは例外で、同じ調査日・同じ収集元の分は毎回入れ替えます。
1日に複数回バッチを回しても行が膨らまず、かつ
「前回は取れたが今回は満室で取れなかった」プランが残らないようにするためです。

## 実行環境

ネット上で完結させる前提で組んである。

```
GitHub ──push──▶ ホスティング（Dockerfile 1本でどこでも）──▶ PostgreSQL
   ▲                        ▲
   │ Actions cron           │ ブラウザから承認
   └── 毎朝 API を叩く ──────┘
```

- **スケジューラは外に置く。** 無料枠のホスティングはアイドルでプロセスが止まるため、
  アプリ内 cron は当てにならない。GitHub Actions から `/api/jobs/*` を叩く形にしてある
  （常駐するホスティングなら `KANOYA_ENABLE_SCHEDULER=true` でアプリ内 cron も使える）。
- **ディスクに永続性を期待しない。** 生成した反映用CSVは `export_files` に本体を持ち、
  ファイルはあくまで副産物として書く。コンテナが作り直されても取り直せる。
- **設定ファイルの置き場は実行時に解決する。** editable インストールでも通常インストールでも、
  `config/` が実在する場所を探す（`config.py::_project_root`）。

## 認証

価格を各OTAに配信するボタンがある画面なので、公開する以上は鍵が要る（`api/security.py`）。

| 入り口 | 方式 |
| --- | --- |
| 人（ブラウザ） | 共有パスワード → 署名付きセッション Cookie |
| 機械（GitHub Actions） | `Authorization: Bearer <KANOYA_API_TOKEN>`、定数時間比較 |

`KANOYA_ACCESS_PASSWORD` 未設定のときは、ローカル以外を 503 で拒否する。
設定を忘れたまま公開しても開けっ放しにならないよう、閉じる側に倒してある。

## 価格の正規化

施設によって1室売り・1名売りが混在するので、`rate_snapshots` に入れる時点で
**1名1泊あたり税込** に揃えています（`collectors/base.py::normalize_per_person`）。
比較の土台が揃っていないと中央値に意味がなくなるためです。

## 時刻の扱い

- **業務日付**は必ず施設のタイムゾーン（`KANOYA_TIMEZONE`、既定 Asia/Tokyo）で決めます。
  UTC のサーバに載せると、日本時間の未明に丸一日ずれた日付でバッチが回るためです。
- **記録時刻**は UTC（tz なし）で保存し、画面側で現地時刻に直します。

どちらも `clock.py` に閉じ込めてあり、`date.today()` や `datetime.utcnow()` を
直接呼ばないよう ruff（DTZ ルール）で縛っています。

## 拡張するとき

| やりたいこと | 触る場所 |
| --- | --- |
| 調査元を足す（一休、Booking.com、じゃらん） | `collectors/` に `RateCollector` を実装して `REGISTRY` に登録 |
| サイトコントローラーに繋ぐ | `connectors/generic_http.py` と `config/sitecontroller.yaml` |
| 係数を足す | `pricing/rules.py` に関数を足し、`engine.py::_factors` に1行 |
| PostgreSQL に移す | `KANOYA_DATABASE_URL` を変えるだけ（SQLite 固有の記述はありません） |
| 複数施設に広げる | `property.yaml` を施設ごとに分け、各テーブルに `property_id` を足す |
