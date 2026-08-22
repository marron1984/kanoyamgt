# ネット上だけで完結させる（Vercel）

ローカルに Python を入れる必要はありません。**ブラウザだけ**で、
「毎朝勝手に競合を調べて推奨価格を出し、スマホからでも承認できる」状態まで持っていけます。

```
GitHub（コードと設定）
   │ push すると自動デプロイ
   ▼
Vercel（ダッシュボード）────┐
                            ├──▶ Neon（PostgreSQL）
GitHub Actions（日次バッチ）─┘
   毎朝 5:30 JST に収集・推奨を実行
```

## 役割分担の理由

**重い処理は Vercel に置きません。**
Vercel のサーバレス関数には実行時間の上限（プランにより 10〜300 秒）があります。
一方、120日ぶんの空室検索は、楽天APIのレート制限（毎秒1リクエストが目安）を守ると
10分以上かかります。関数の中では終わりません。

そこで、

| | 担当 | 理由 |
| --- | --- | --- |
| ダッシュボード・承認・CSV出力 | **Vercel** | どれも1秒以内に終わる。無料/低価格で常時公開できる |
| 競合レート収集・推奨計算 | **GitHub Actions** | 1ジョブ6時間まで使える。時間の心配が要らない |
| データ | **Neon (PostgreSQL)** | サーバレスはディスクを持てない |

ダッシュボードの「競合レート収集」ボタンも残してあります。押すと
`KANOYA_REQUEST_BUDGET_SECONDS` の秒数だけ収集し、間に合わなければ
そこまでを確定させて `truncated` を返します（日を7日ずつに区切って処理しているので、
途中で切れても「ここまでは今日のレート」という状態で残ります）。
全期間の収集は毎朝のバッチに任せてください。

---

## 手順（所要 20〜30分・すべてブラウザ）

### 1. データベースを用意する（Neon）

1. https://vercel.com にサインアップ（GitHub アカウントで可）
2. **Storage** → **Create Database** → **Neon (Serverless Postgres)**
3. 作成したら、次の手順で作るプロジェクトに **Connect** しておく

Vercel が `POSTGRES_URL` を自動で環境変数に入れてくれます。
アプリはこれを拾うので、接続文字列を手で写す必要はありません。

（Neon を直接使う場合や Supabase を使う場合は、接続文字列を
`KANOYA_DATABASE_URL` に自分で設定してください。`postgres://` 形式のままで構いません）

### 2. Vercel にデプロイする

> **ブランチについて**
> Vercel は「Production Branch」に指定されたブランチだけを本番URLへ配信します。
> 既定は `main` です。開発ブランチにいくら push しても、Production Branch が
> `main` のままだと本番は更新されません（Preview デプロイは作られますが、
> 別のURLになります）。
>
> このリポジトリでは `main` を本番用として維持します。
> 開発ブランチで作業したあと、`main` にも同じ内容を push してください。
> Vercel 側の Production Branch を開発ブランチに変更しても構いません
> （Settings → Git → Production Branch）。


1. **Add New… → Project** → このリポジトリをインポート
2. Framework Preset は **Other** のまま（`vercel.json` が設定を持っています）
3. **Environment Variables** に **1つだけ** 入れる

| キー | 値 |
| --- | --- |
| `KANOYA_ACCESS_PASSWORD` | ダッシュボードのログインパスワード（長めの文字列） |

これ以外は入れなくて構いません。Vercel 上で動いていることをアプリが自分で判断し、
テーブル作成の抑止・収集の時間制限・Cookie の Secure 属性・公開URL は自動で決まります。

> **値を空のまま保存しないでください。** キーだけ作って値を空にすると、
> 数値・真偽値の項目が解釈できません。使わない設定は **キーごと削除**してください。
> （空文字は「未設定」として扱いますが、消しておくほうが確実です）

<details>
<summary>既定値を変えたいとき（任意）</summary>

| キー | 既定 | 意味 |
| --- | --- | --- |
| `KANOYA_SECRET_KEY` | パスワードから導出 | セッションCookieの署名鍵。明示するとパスワード変更でログアウトされない |
| `KANOYA_API_TOKEN` | なし | API を機械から叩くときのトークン |
| `KANOYA_HORIZON_DAYS` | `120` | 何日先まで調査するか |
| `KANOYA_COLLECTORS` | `sample` | `rakuten,manual` にすると本物の競合価格を取る |
| `KANOYA_RAKUTEN_APPLICATION_ID` | なし | 楽天ウェブサービスのアプリID |
| `KANOYA_AUTO_PUBLISH` | `false` | `true` で変動の小さい提案を自動反映 |

</details>

4. **Deploy**

> `vercel.json` で `maxDuration: 60` を指定しています。プランによって実際の上限が
> 変わるので、10秒までのプランなら `KANOYA_REQUEST_BUDGET_SECONDS` を `8` にしてください。

### 3. 日次バッチを仕込む

GitHub リポジトリの **Settings → Secrets and variables → Actions** で登録します。

**Secrets**

| 名前 | 値 |
| --- | --- |
| `KANOYA_DATABASE_URL` | Neon の接続文字列（Vercel の Storage 画面か Neon のダッシュボードからコピー） |
| `KANOYA_RAKUTEN_APPLICATION_ID` | 楽天ウェブサービスのアプリID（次の手順で取得） |

**Variables**

| 名前 | 値 | 意味 |
| --- | --- | --- |
| `KANOYA_COLLECTORS` | `rakuten,manual` | 未設定だとダミーデータのまま |
| `KANOYA_HORIZON_DAYS` | `120` | 何日先まで調査するか |
| `KANOYA_APP_URL` | Vercel のURL | 実行結果サマリからダッシュボードへリンクする |
| `KANOYA_AUTO_PUBLISH` | `true` | 承認済みの反映まで自動で行う（既定は行わない） |

登録したら **Actions → 日次プライシング → Run workflow** で手動実行します。
このとき `kanoya init` がテーブルを作るので、**初回は必ず先にこれを回してください**
（Vercel 側は `KANOYA_AUTO_MIGRATE=false` にしてあり、テーブルを作りません）。

以後は毎朝 5:30 JST に自動で回ります。

### 4. 楽天ウェブサービスのアプリIDを取る

https://webservice.rakuten.co.jp/ で「アプリID発行」。無料です。
発行された **applicationId** を、手順3の Secrets に入れます。

（後回しでも構いません。その間は `KANOYA_COLLECTORS` を `sample` のままにしておけば、
ダミーデータで画面の動きを確認できます）

### 5. うまく行かないときは画面が教えてくれる

設定が足りない状態でアクセスすると、Vercel の
「This Serverless Function has crashed.」ではなく、**何が足りないかを書いた画面**が出ます。

| 画面 | 意味 |
| --- | --- |
| 「データベースが設定されていません」 | 手順1が済んでいない。Neon を接続するか `KANOYA_DATABASE_URL` を設定する |
| 「データベースの準備ができていません」 | テーブル未作成。手順3のバッチを1回実行する |
| 「起動処理に失敗しました」 | 想定外の失敗。画面に理由が出る |

起動時の失敗はアプリ側で全て握って案内画面に変えているので、
Vercel の「This Serverless Function has crashed.」にはなりません。

それでも「This Serverless Function has crashed.」のままなら、
**`/api/debug`** を開いてください。

```
https://<あなたのURL>/api/debug
```

いま何がどう見えているかを JSON で返します。
build 番号、Python のバージョン、設定ファイルの場所、DBが繋がっているか、
どの環境変数が設定済みか、起動時のエラー。**値そのものは出しません**。

（`api/debug.py` にも同じ用途の独立した関数がありますが、
`vercel.json` の catch-all で全パスがアプリ側へ流れるため、
通常はアプリ側の `/api/debug` が応答します）

### 配信されているのが最新かどうかの見分け方

ログイン画面・案内画面の右下と `/api/health` に **build 番号**が出ます。
`src/kanoyamgt/__init__.py` の `BUILD_MARKER` と同じ番号なら、最新のデプロイです。

番号が古い、あるいは画面自体が出ない場合は、**ビルドが失敗して古いデプロイが
配信され続けている**可能性があります。Vercel の **Deployments** タブを開いて、
最近のデプロイが `Error` になっていないか確認してください。

> ⚠ ビルドが 1〜2 秒で `Error` になる場合、ビルド自体が始まっていません。
> デプロイをタップすると理由が出ます。過去に踏んだのは次の2つです。
>
> * **`api/index.py` のトップレベルに `app` が無い** — Vercel はビルド時に
>   このファイルを静的解析します。`try:` の中で import すると見つけてもらえず
>   `does not define a top-level "app" FastAPI instance` で落ちます。
>   実行時には動くので気付きにくく、これで本番が6回ぶん止まりました。
> * **`vercel.json` の検証エラー**
>
> どちらも `tests/test_entrypoint.py` と `tests/test_vercel_config.py` で
> 構文レベルの検査を入れてあります。

> ⚠ **ビルドは成功するのにリクエストで `FUNCTION_INVOCATION_FAILED` になる**場合、
> Python のバージョンを疑ってください。`models.py` は SQLAlchemy の
> `Mapped[str | None]` を使っており、この注釈は実行時に評価されるため
> Python 3.9 では import した瞬間に TypeError になります。
> pip はモジュールを import しないのでビルドは通ってしまい、
> 最初のリクエストで初めて落ちます。
> リポジトリ直下の `Pipfile` で 3.12 を指定してあります
> （依存は従来どおり `requirements.txt` から入ります）。

この診断も環境変数の値は出しません（トレースに混ざっていた場合も伏せ字にします）。
原因が分かって不要になったら `api/debug.py` を消して構いません。

### 6. ログインして確認する

Vercel の URL を開き、`KANOYA_ACCESS_PASSWORD` でログインします。
手順3のバッチが一度でも回っていれば、カレンダーに推奨価格が並んでいるはずです。

### 7. 施設情報を実態に合わせる

**GitHub の Web エディタで直接編集できます**（ローカル不要）。
リポジトリでファイルを開き、鉛筆アイコン → 編集 → Commit。
push されると Vercel が自動で再デプロイします。

| ファイル | 直すもの |
| --- | --- |
| `config/property.yaml` | 客室名・基準料金・下限/上限（**初期値は仮値です。必ず実態に**） |
| `config/competitors.yaml` | 競合施設と楽天のホテル番号 |
| `config/events.yaml` | 奈良の行事日程・祝日 |
| `config/pricing.yaml` | 各係数（[pricing-model.md](pricing-model.md) 参照） |

競合の楽天ホテル番号は、楽天トラベルの施設ページ URL
`travel.rakuten.co.jp/HOTEL/<番号>/` の `<番号>` です。

---

## 日々の使い方

| やること | 場所 |
| --- | --- |
| 提案を見る・承認する | ダッシュボード（スマホでも可） |
| 反映用CSVを落とす | 「承認済みを反映」を押すと自動でダウンロードされる |
| 設定を変える | GitHub の Web エディタで YAML を編集 |
| バッチが動いたか確認 | GitHub の Actions タブ。実行結果のサマリが残る |

生成した CSV は **DBに保存される**ので、後から `/api/exports` で一覧・再取得できます。
サーバレスにはディスクが無いため、ファイルとしては当てにしていません。

---

## 費用の目安

| | 月額 | 注意 |
| --- | --- | --- |
| **Vercel Hobby** | 0円 | **非商用限定**。宿の営業に使うなら規約上 Pro が必要 |
| **Vercel Pro** | $20 | 商用利用はこちら |
| **Neon 無料枠** | 0円 | 0.5GB。このシステムの規模なら数年分入る |
| **GitHub Actions** | 0円 | パブリックリポジトリなら無制限。プライベートでも無料枠内 |

つまり実運用では **月 $20 程度**（Vercel Pro のみ）が目安です。

**もっと安く済ませたい場合**: `Dockerfile` を同梱してあるので、
Railway / Fly.io / さくらのVPS などでも同じものが動きます（月 $5 前後から）。
その場合、常駐プロセスなので `KANOYA_ENABLE_SCHEDULER=true` にすれば
アプリ内 cron が使え、GitHub Actions すら不要になります。

---

## セキュリティ

ネットに出す以上、価格を配信するボタンが誰でも押せる状態にはできません。

| 項目 | 内容 |
| --- | --- |
| 画面 | 共有パスワードでログイン。署名付きセッション Cookie（既定12時間、`SameSite=Lax`、HTTPS 時は `Secure`） |
| 機械 | `Authorization: Bearer <KANOYA_API_TOKEN>`。定数時間比較 |
| 総当たり対策 | 5回失敗で5分ロックアウト |
| 設定漏れ | `KANOYA_ACCESS_PASSWORD` 未設定のとき、ローカル以外は 503 で拒否（**開けっ放しにならない**） |
| API ドキュメント | `/docs` `/openapi.json` は既定で無効 |
| レスポンスヘッダ | `vercel.json` で `nosniff` / `X-Frame-Options: DENY` / HSTS を付与 |
| 死活監視 | `/api/health` のみ認証なし |
| HTTPS | Vercel が自動で終端 |

パスワードを変えると、既存のログインセッションは全て無効になります
（署名鍵をパスワードから導出しているため。`KANOYA_SECRET_KEY` を明示していれば別）。

**残っている課題**（小規模運用では許容、必要なら追加します）

- ログインは共有パスワード1つで、誰が承認したかを個人単位で追えません
  （`price_decisions.actor` の器はあります）
- ロックアウトはプロセス内メモリなので、**サーバレスでは実質ほぼ効きません**
  （関数インスタンスが毎回変わりうるため）。本気で守るなら Vercel の
  Firewall / Rate Limit か、DB に試行回数を持たせる必要があります

---

## うまくいかないとき

| 症状 | 原因と対処 |
| --- | --- |
| **This Serverless Function has crashed.** | 関数が起動する前に落ちています。多くは Python のバージョン（3.11 以上が必要）か、デプロイに `src/`・`config/` が入っていないこと。Vercel の **Logs** で `api/index.py` のトレースを確認してください |
| 「データベースが設定されていません」 | Neon を接続していない。手順1へ |
| 「データベースの準備ができていません」 | テーブル未作成。GitHub Actions の「日次プライシング」を1回手動実行する |
| 「起動処理に失敗しました」 | 画面に理由が出る。詳しくは `/api/debug` |
| 案内画面すら出ない | `/api/debug` を開く。標準ライブラリだけの別関数なので、依存が壊れていても応答する |
| `/api/debug` が 404 | 配信されているのが古いデプロイ。Settings → Git の Production Branch を確認する |
| ログイン画面に「パスワードが設定されていません」 | `KANOYA_ACCESS_PASSWORD` が空。環境変数を入れて再デプロイ |
| 収集件数が 0 | `KANOYA_COLLECTORS` が `sample` のまま、または `competitors.yaml` の楽天番号が空 |
| `ValidationError ... for Settings` | 環境変数が空文字。使わないキーは削除する |
| 「競合レート収集」が途中で止まる | 仕様です（関数の時間上限）。`truncated: true` が返ります。全期間は毎朝のバッチが回します |
| 初回アクセスが遅い | サーバレスのコールドスタート。2回目以降は速くなります |
| Actions が DB に繋がらない | `KANOYA_DATABASE_URL` の綴り。Neon は `?sslmode=require` が要ります |
