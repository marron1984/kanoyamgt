# kanoyamgt — 奈良春日 鹿のや ダイレクトプライシング

周辺の宿泊施設の販売価格を毎日調べ、自社の在庫・販売ペース・暦と突き合わせて
**その日いくらで売るべきか** を提案する仕組みです。
提案は人が承認してから反映され、将来的にはサイトコントローラーへ直接送り込みます。

```
競合レート収集 → 市場指標の集計 → 推奨価格の算出 → 承認 → 反映
   (楽天API/手入力)      (market_daily)     (係数×基準料金)  (画面)  (CSV→将来API)
```

全5室のスモールラグジュアリーという性質上、1室の売り逃しも安売りも効きます。
そのため **自動で値を動かすのではなく、根拠つきの提案を出して人が決める** 形にしています。

---

## 30秒で動かす

```bash
python -m pip install -e ".[dev]"
cp .env.example .env

kanoya demo          # ダミーデータで一式そろえる（APIキー不要）
kanoya serve         # http://127.0.0.1:8000 でダッシュボード
```

`kanoya demo` はサンプル生成器で競合価格と在庫を作ります。本番データには一切触れません。

## 本番の初期設定

1. **楽天ウェブサービスのアプリIDを取得** — https://webservice.rakuten.co.jp/
   `.env` の `KANOYA_RAKUTEN_APPLICATION_ID` に設定し、`KANOYA_COLLECTORS=rakuten,manual` に変更します。
2. **競合の施設番号を埋める** — `config/competitors.yaml` の `rakuten_hotel_no`。
   ```bash
   kanoya competitors resolve "ふふ奈良"
   ```
   で番号を引けます（楽天の施設ページ `travel.rakuten.co.jp/HOTEL/<番号>/` の番号でも可）。
3. **自社の客室と料金を実態に合わせる** — `config/property.yaml`。
   初期値は公開情報だけを根拠にした仮値なので、**必ず実際の客室名・基準料金・下限/上限で上書きしてください**。
4. **在庫を入れる** — PMS から出した CSV を `kanoya import-inventory data/inventory.csv` で取り込みます
   （フォーマットは `data/inventory.csv.example`）。
5. **毎朝の実行を仕込む**
   ```cron
   30 5 * * * cd /srv/kanoyamgt && /usr/bin/env kanoya daily >> /var/log/kanoya.log 2>&1
   ```
   常駐プロセスで回したい場合は `python -m kanoyamgt.jobs.scheduler`。

## 日々の運用

| やること | コマンド / 画面 |
| --- | --- |
| 競合レートを取り直す | `kanoya collect` ／ ダッシュボードの「競合レート収集」 |
| 推奨価格を計算し直す | `kanoya recommend` ／「推奨を再計算」 |
| 提案を確認する | ダッシュボードのカレンダー。セルをクリックすると係数の内訳が出ます |
| 小さい変更をまとめて承認 | `kanoya approve --days 14 --max-change 0.05` ／「まとめて承認」 |
| 反映する | `kanoya publish`（既定は `exports/` に CSV 出力） |
| 会議用に出す | ダッシュボードの「CSV」 |

詳しい手順は [docs/operations.md](docs/operations.md) を参照してください。

## 推奨価格の決め方

```
推奨 = 基準料金 × 曜日 × シーズン × イベント × リードタイム × 販売ペース × 競合相場 × 在庫希少性
     → 下限/上限でクリップ → 前日比の変動制限 → 1,000円単位に丸め
```

係数はすべて `config/pricing.yaml` にあり、1.0 が「基準どおり」です。
各係数の意味とチューニングの考え方は [docs/pricing-model.md](docs/pricing-model.md) にまとめています。

推奨には必ず日本語の根拠文と係数の内訳が保存されるので、
「なぜこの日を上げたのか」を後から説明できます。

## 構成

```
config/           運用者が育てる設定（施設・競合・価格係数・イベント）
src/kanoyamgt/
  collectors/     レート収集（楽天API / 手入力CSV / サンプル生成）
  pricing/        暦・係数・推奨エンジン（DBもネットワークも触らない純粋なロジック）
  services/       収集→集計→推奨→承認→反映のユースケース
  connectors/     サイトコントローラー連携（CSV / dryrun / HTTP骨格）
  api/ web/       FastAPI とダッシュボード
  jobs/           日次バッチ
tests/            71件。価格ロジックは全部ここで固定している
docs/             設計・運用・連携ロードマップ
```

## サイトコントローラー連携について

現在は **CSV を出して管理画面に取り込む** 運用です。
API 接続に切り替えるときに触るのは `connectors/generic_http.py` と `config/sitecontroller.yaml` だけで、
推奨エンジンや承認フローには手を入れません。段取りは [docs/site-controller.md](docs/site-controller.md) に整理しています。

## データ取得について

競合価格の取得には **楽天ウェブサービスの公式 API** を使います。
OTA サイトの HTML スクレイピングは各社の利用規約で禁止されているため、実装していません。
公式 API に載らない販路（一休・Relux・公式直販など）は、手入力 CSV
（`data/manual_rates.csv`、フォーマットは `.example` を参照）で補う設計です。

## 開発

```bash
python -m pytest        # テスト
python -m ruff check .  # 静的チェック
```
