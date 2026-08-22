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

## ネット上だけで完結します

ローカルに Python を入れる必要はありません。ブラウザだけで運用に入れます。

```
GitHub（コードと設定）
   │ push すると自動デプロイ
   ▼
Vercel（ダッシュボード）────┐
   ↑ 女将・支配人が承認      ├──▶ Neon（PostgreSQL）
GitHub Actions（日次バッチ）─┘
   毎朝 5:30 JST に収集・推奨
```

| やること | 場所 |
| --- | --- |
| 提案を見る・承認する | ダッシュボード（スマホ可） |
| 反映用CSVを落とす | 「承認済みを反映」を押すと自動でダウンロード |
| 設定を変える | GitHub の Web エディタで `config/*.yaml` を編集 → 自動で再デプロイ |
| バッチが動いたか確認 | GitHub の Actions タブ |

**手順は [docs/deployment.md](docs/deployment.md)**（所要 20〜30分、すべてブラウザ）。

> **本番は `main` ブランチです。** Vercel は Production Branch に指定された
> ブランチだけを本番URLへ配信します（既定は `main`）。開発ブランチへの push は
> Preview デプロイになるだけで本番は変わりません。変更を反映するときは
> `main` にも push してください。

> **重い処理を Vercel に置いていない理由**: サーバレス関数には実行時間の上限
> （プランにより 10〜300秒）があります。120日ぶんの空室検索は楽天APIのレート制限を
> 守ると10分以上かかるので、関数の中では終わりません。収集と推奨は GitHub Actions が
> DB に直接つないで回し、Vercel はダッシュボードと承認だけを受け持ちます。
>
> Railway / Fly.io / VPS で動かしたい場合は同梱の `Dockerfile` が使えます。
> 常駐プロセスなら `KANOYA_ENABLE_SCHEDULER=true` でアプリ内 cron が使え、
> GitHub Actions すら不要になります。

### 公開時の守り

価格を各OTAに配信するボタンがある画面なので、URL を知られただけで押せる状態にはしていません。

- 画面は共有パスワードでログイン（署名付きセッション Cookie、5回失敗で5分ロックアウト）
- 日次バッチは `Authorization: Bearer` トークン
- `KANOYA_ACCESS_PASSWORD` を設定し忘れたまま公開した場合、**開けっ放しにはならず** 外部アクセスを 503 で拒否します
- `/docs` `/openapi.json` は既定で無効、`nosniff` / `X-Frame-Options` / HSTS を付与

## 手元で動かす（開発・動作確認）

```bash
python -m pip install -e ".[dev]"
cp .env.example .env

kanoya demo          # ダミーデータで一式そろえる（APIキー不要）
kanoya serve         # http://127.0.0.1:8000 でダッシュボード
```

`kanoya demo` はサンプル生成器で競合価格と在庫を作ります。本番データには一切触れません。
パスワード未設定でもローカルからは素通しで入れます。

## 施設情報を実態に合わせる

デプロイ後、GitHub の Web エディタで直接編集できます。

1. **自社の客室と料金** — `config/property.yaml`。
   初期値は公開情報だけを根拠にした仮値なので、**必ず実際の客室名・基準料金・下限/上限で上書きしてください**。
2. **競合の施設番号** — `config/competitors.yaml` の `rakuten_hotel_no`。
   楽天の施設ページ `travel.rakuten.co.jp/HOTEL/<番号>/` の番号です。
   手元にCLIがあれば `kanoya competitors resolve "ふふ奈良"` でも引けます。
3. **楽天ウェブサービスのアプリID** — https://webservice.rakuten.co.jp/ で無料発行。
   環境変数 `KANOYA_RAKUTEN_APPLICATION_ID` に設定し、`KANOYA_COLLECTORS` を
   `sample` から `rakuten,manual` に変えると本物の競合価格が入ります。
4. **在庫** — PMS から出した CSV を `kanoya import-inventory` で取り込みます
   （フォーマットは `data/inventory.csv.example`）。
   将来サイトコントローラーAPIが繋がれば自動取得に置き換わります。

## 日々の運用

| やること | コマンド / 画面 |
| --- | --- |
| 競合レートを取り直す | `kanoya collect` ／ ダッシュボードの「競合レート収集」 |
| 推奨価格を計算し直す | `kanoya recommend` ／「推奨を再計算」 |
| 提案を確認する | ダッシュボードのカレンダー。セルをクリックすると係数の内訳が出ます |
| 小さい変更をまとめて承認 | `kanoya approve --days 14 --max-change 0.05` ／「まとめて承認」 |
| 反映する | ダッシュボードの「承認済みを反映」（CSVが自動で落ちてくる）／ `kanoya publish` |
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
api/index.py      Vercel サーバレス関数のエントリポイント（app はトップレベル必須）
Pipfile           Vercel の Python バージョン指定（3.12）。依存管理には使わない
api/debug.py      デプロイ診断（/api/debug）。標準ライブラリのみで動く最後の砦
vercel.json       Vercel の設定（rewrites・実行時間・セキュリティヘッダ）
requirements.txt  Vercel 用の依存リスト（CI で pyproject との整合を検証）
.github/workflows/ CI と日次バッチ（GitHub Actions）
Dockerfile        Vercel 以外（Railway / Fly.io / VPS）で動かすとき用
config/           運用者が育てる設定（施設・競合・価格係数・イベント）
src/kanoyamgt/
  collectors/     レート収集（楽天API / 手入力CSV / サンプル生成）
  pricing/        暦・係数・推奨エンジン（DBもネットワークも触らない純粋なロジック）
  services/       収集→集計→推奨→承認→反映のユースケース
  connectors/     サイトコントローラー連携（CSV / dryrun / HTTP骨格）
  api/ web/       FastAPI とダッシュボード
  jobs/           日次バッチ
tests/            144件。価格ロジック・認証・起動失敗時の挙動・デプロイ設定を固定している
docs/             設計・運用・デプロイ・連携ロードマップ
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

## ドキュメント

| | |
| --- | --- |
| [docs/deployment.md](docs/deployment.md) | ネット上だけで立ち上げる手順・費用・セキュリティ |
| [docs/operations.md](docs/operations.md) | 日次/週次/月次の運用とトラブル対応 |
| [docs/pricing-model.md](docs/pricing-model.md) | 各係数の意味とチューニングの考え方 |
| [docs/architecture.md](docs/architecture.md) | レイヤ構成とデータの流れ |
| [docs/site-controller.md](docs/site-controller.md) | サイトコントローラー接続への移行手順 |

## 開発

```bash
python -m pytest        # テスト
python -m ruff check .  # 静的チェック
docker build -t kanoya . && docker run -p 8000:8000 kanoya
```

push すると GitHub Actions が3つ回ります。

| ジョブ | 内容 |
| --- | --- |
| `test` | ruff・pytest・CLI の一連の流れ（収集→推奨→承認→反映） |
| `docker` | イメージのビルド、起動確認、未認証アクセスが401で弾かれること |
| `vercel` | `requirements.txt` だけの環境で `api/index.py` が起動するか（依存の二重管理が壊れていないか）／設定不足のときに案内画面が出るか |
