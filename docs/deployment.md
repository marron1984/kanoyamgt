# ネット上だけで完結させる

ローカルに Python を入れる必要はありません。**ブラウザだけ**で、
「毎朝勝手に競合を調べて推奨価格を出し、スマホからでも承認できる」状態まで持っていけます。

```
GitHub（コードと設定）
   │ push すると自動デプロイ
   ▼
Render（Webアプリ + PostgreSQL）  ← 女将・支配人がブラウザから承認
   ▲
   │ 毎朝 5:30 JST に API を叩く
GitHub Actions（日次バッチ）
```

**なぜスケジューラを GitHub Actions に置くのか**: 無料枠の Web ホスティングは
アクセスが無いとプロセスが止まるため、アプリ内の cron は当てになりません。
GitHub Actions は無料で確実に時刻どおり動くので、外から起こす形にしています。

---

## 手順（所要 20〜30分・すべてブラウザ）

### 1. 楽天ウェブサービスのアプリIDを取る

https://webservice.rakuten.co.jp/ で「アプリID発行」。無料です。
発行された **applicationId** を控えます。

（後回しでも構いません。その場合は `KANOYA_COLLECTORS=sample` のまま、
ダミーデータで画面の動きを確認できます。）

### 2. Render にデプロイする

1. https://render.com にサインアップ（GitHub アカウントで可）
2. **Blueprints** → **New Blueprint Instance** → このリポジトリを選ぶ
3. リポジトリ直下の `render.yaml` が読まれ、次の2つが作られます
   - `kanoya-pricing`（Webアプリ）
   - `kanoya-db`（PostgreSQL）
4. 途中で聞かれる `KANOYA_RAKUTEN_APPLICATION_ID` に、手順1で取得したIDを入れる
   （まだ無ければ空のまま）
5. **Apply** を押す。5〜10分でビルドが終わります

### 3. 払い出された秘密を控える

Render のダッシュボード → `kanoya-pricing` → **Environment** を開き、
自動生成された次の2つをコピーします。

| キー | 用途 |
| --- | --- |
| `KANOYA_ACCESS_PASSWORD` | ダッシュボードにログインするパスワード |
| `KANOYA_API_TOKEN` | GitHub Actions がジョブを叩くためのトークン |

同じ画面で `KANOYA_PUBLIC_BASE_URL` に、払い出された URL
（例 `https://kanoya-pricing.onrender.com`）を入れて保存します。
これを入れると、ログイン Cookie に `Secure` 属性が付きます。

### 4. ログインできることを確認する

払い出された URL を開き、`KANOYA_ACCESS_PASSWORD` でログインします。
ダッシュボードが出れば成功です。

この時点ではまだデータが空なので、画面右上の
**「競合レート収集」→「推奨を再計算」** を順に押してください。

### 5. 毎朝の自動実行を仕込む

GitHub リポジトリの **Settings → Secrets and variables → Actions** で登録します。

**Secrets**（New repository secret）

| 名前 | 値 |
| --- | --- |
| `KANOYA_APP_URL` | `https://kanoya-pricing.onrender.com`（末尾のスラッシュ不要） |
| `KANOYA_API_TOKEN` | 手順3で控えたトークン |

**Variables**（任意）

| 名前 | 値 | 意味 |
| --- | --- | --- |
| `KANOYA_AUTO_PUBLISH` | `true` | 承認済みの反映まで自動で行う。既定は行わない |

登録したら **Actions → 日次プライシング → Run workflow** で手動実行し、
緑になることを確認してください。以後は毎朝 5:30 JST に自動で回ります。

### 6. 施設情報を実態に合わせる

**GitHub の Web エディタで直接編集できます**（ローカル不要）。
リポジトリでファイルを開き、鉛筆アイコン → 編集 → Commit。
push されると Render が自動で再デプロイします。

| ファイル | 直すもの |
| --- | --- |
| `config/property.yaml` | 客室名・基準料金・下限/上限（**初期値は仮値です。必ず実態に**） |
| `config/competitors.yaml` | 競合施設と楽天のホテル番号 |
| `config/events.yaml` | 奈良の行事日程・祝日 |
| `config/pricing.yaml` | 各係数（[pricing-model.md](pricing-model.md) 参照） |

競合の楽天ホテル番号は、楽天トラベルの施設ページ URL
`travel.rakuten.co.jp/HOTEL/<番号>/` の `<番号>` です。

番号を埋めたら、Render の Environment で `KANOYA_COLLECTORS` を
`sample` から `rakuten,manual` に変えてください。ここで初めて本物の競合価格が入ります。

---

## 日々の使い方

| やること | 場所 |
| --- | --- |
| 提案を見る・承認する | ダッシュボード（スマホでも可） |
| 反映用CSVを落とす | 「承認済みを反映」を押すと自動でダウンロードされる |
| 設定を変える | GitHub の Web エディタで YAML を編集 |
| バッチが動いたか確認 | GitHub の Actions タブ。実行結果のサマリが残る |

生成した CSV は **DBに保存される**ので、後から `/api/exports` で一覧・再取得できます。
ホスティングのディスクは再起動で消えるため、ファイルとしては当てにしていません。

---

## 費用の目安

| 構成 | 月額 | 向き |
| --- | --- | --- |
| Render 無料枠 | 0円 | 検証用。アクセスが無いとスリープし、復帰に約1分。**Postgres 無料枠は30日で失効** |
| Render Starter + Postgres Basic | 約 $14 | 実運用。常時起動・データが消えない |
| GitHub Actions | 0円 | パブリックリポジトリなら無制限。プライベートでも月2,000分の無料枠内に収まる |

無料枠のまま本番運用するとデータが消えます。3で確認したあと、
実際に運用に入る前に有料プランへ上げてください。

### Render 以外のホスティング

`Dockerfile` があるので、コンテナを動かせるところならどこでも載ります。

| サービス | 手順 |
| --- | --- |
| **Railway** | GitHub リポジトリを繋ぐと Dockerfile を自動検出。Postgres はワンクリックで追加 |
| **Fly.io** | `fly launch`（Dockerfile を検出）。Fly Postgres を `fly postgres attach` |
| **Google Cloud Run** | Artifact Registry に push してデプロイ。DB は Cloud SQL か Neon |
| **さくらのVPS など** | `docker compose` で常設。この場合は `KANOYA_ENABLE_SCHEDULER=true` にすればアプリ内 cron が使える |

どの場合も必要な環境変数は同じです（`.env.example` 参照）。

---

## セキュリティ

ネットに出す以上、価格を配信するボタンが誰でも押せる状態にはできません。
次の造りにしてあります。

| 項目 | 内容 |
| --- | --- |
| 画面 | 共有パスワードでログイン。署名付きセッション Cookie（既定12時間、`SameSite=Lax`、HTTPS 時は `Secure`） |
| 機械 | `Authorization: Bearer <KANOYA_API_TOKEN>`。定数時間比較 |
| 総当たり対策 | 5回失敗で5分ロックアウト |
| 設定漏れ | `KANOYA_ACCESS_PASSWORD` 未設定のとき、ローカル以外は 503 で拒否（**開けっ放しにならない**） |
| API ドキュメント | `/docs` `/openapi.json` は既定で無効 |
| 死活監視 | `/api/health` のみ認証なし |
| HTTPS | ホスティング側が終端。Render / Railway / Fly は自動 |

パスワードを変えると、既存のログインセッションは全て無効になります
（署名鍵をパスワードから導出しているため。`KANOYA_SECRET_KEY` を明示していれば別）。

**残っている課題**（小規模運用では許容、必要なら追加します）

- ログインは共有パスワード1つで、誰が承認したかを個人単位で追えません
  （`price_decisions.actor` の器はあります）
- ロックアウトはプロセス内メモリなので、複数インスタンスでは共有されません

---

## うまくいかないとき

| 症状 | 原因と対処 |
| --- | --- |
| デプロイが失敗する | Render の **Logs** を見る。多くは `render.yaml` の環境変数の入れ忘れ |
| ログイン画面に「パスワードが設定されていません」 | `KANOYA_ACCESS_PASSWORD` が空。Environment で設定して再デプロイ |
| Actions が「アプリが応答しません」 | `KANOYA_APP_URL` の綴り、またはアプリの停止。URL を直接開いて確認 |
| 収集件数が 0 | `KANOYA_COLLECTORS` が `sample` のまま、または `competitors.yaml` の楽天番号が空 |
| データが消えた | Render 無料 Postgres は30日で失効します。有料プランへ |
| 画面が真っ白 / 502 | 無料枠のスリープからの復帰中。1分ほど待って再読み込み |
