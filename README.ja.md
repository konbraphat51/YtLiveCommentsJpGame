# GameChatCollector

日本のゲーム配信者のYouTube Liveチャットを収集し、データセットを作るパイプラインです。各チャットメッセージを、その時点でプレイ中のゲームタイトルに紐づけます。

- 英語版(正): [README.md](README.md)
- 設計書: [Docs/SystemDesign.ja.md](Docs/SystemDesign.ja.md)
- チャンネルの包含基準とAPIの優先度ルール: [Docs/ChannelPolicy.ja.md](Docs/ChannelPolicy.ja.md)
- 論文の方法の節に使える、対象配信の選定基準: [Docs/SelectionPolicyForPaper.ja.md](Docs/SelectionPolicyForPaper.ja.md)

## ステータス

チャンネル選定と、アーカイブ収集のパイプライン(Phase 1 の MVP)を実装済みです。具体的には、配信の発見(RSS と過去分の遡り)、メタデータとゲームカード、チャットリプレイの取得、正規化、チャプター・ゲームカード・タイトルによるゲームの紐づけ、版付きのデータセットの書き出し、検索の層、常時収集のデーモン、紐づけを検証する道具です。現在のチャンネル方針は 1.1.0 で、その 2026-11-24 のコホート 237 チャンネル(すべて Data API の検索の枠組みで見つかったもの)は [Cohorts/Policy1.1.0_20261124/](Cohorts/Policy1.1.0_20261124/) にあります(方針 1.0.0 の 248 チャンネルのコホートは [Cohorts/Policy1.0.0_20261124/](Cohorts/Policy1.0.0_20261124/) に残しています)。画像による区間分け(`gpt-5.4-mini` で静止画を判定。[Docs/Vision.ja.md](Docs/Vision.ja.md))は実装済みです。ライブ取得(Phase 3)、API 作業の永続キュー(`ApiScheduler`)は、まだありません。

## セットアップ(初回)

必要なもの: Python 3.12 以上、[uv](https://docs.astral.sh/uv/)、YouTube Data API v3 のキー、YouTube の視聴ページが読み込めるネットワーク(クラウドの IP アドレスは不可)。

```bash
git clone https://github.com/konbraphat51/YtLiveCommentsJpGame.git
```

```bash
cd YtLiveCommentsJpGame
```

```bash
uv sync
```

`.env.example` を `.env` にコピーします。`YOUTUBE_API_KEY`(`YT_API` という名前でも読み込めます)と `AUTHOR_HASH_SECRET` を設定してください。`AUTHOR_HASH_SECRET` はコメント投稿者を仮名化するための長いランダムな文字列で、同じデータセットの途中では変えないでください。1 年分の収集には約 70 GB が必要です。`DATA_DIR` でデータフォルダーを容量の大きいドライブに置いてください(例: `DATA_DIR=D:/YtLiveCommentsGameJp/Data`)。カタログは生ファイルをこのフォルダーからの相対パスで記録するので、後からフォルダーごと移動できます。そのドライブが HDD の場合は、`CATALOG_PATH` でカタログ(`Catalog.sqlite`、1 GB 未満)だけを SSD に置いてください(例: `CATALOG_PATH=C:/YtLiveCommentsGameJp/Catalog.sqlite`)。カタログは細かいランダムな読み込みが多く、USB 接続の HDD ではデーモンの 1 周が数倍遅くなりました。

## 実行(2回目以降)

基準日を指定して、コホートを作るか、作ったコホートを広げます。各コマンドは、担当するクォータのレーンを使い切ると安全に止まります。次のクォータ日にもう一度実行すれば、続きから進みます(クォータの日付は太平洋時間の0時に切り替わります)。

```bash
uv run collector channels discover --reference-date 2026-11-24 --max-calls 30 --profile bootstrap
```

```bash
uv run collector channels evaluate --reference-date 2026-11-24 --profile bootstrap
```

```bash
uv run collector channels check-chat --reference-date 2026-11-24
```

```bash
uv run collector channels report --reference-date 2026-11-24
```

C1〜C5 の規則が変わらない新しい方針の版にコホートを移すときは、測り直さずに測定値を引き継ぎます(`channels carry-over --reference-date 2026-11-24 --from-version 1.0.0`)。

`check-chat` は視聴ページを読むので、YouTube が視聴ページを返すネットワークで実行してください。クラウドのIPアドレスでは、ボット確認の画面になります。2026-11-24 のコホートを別のマシンで続けるときは、先に `Cohorts/Policy1.0.0_20261124/Catalog.sqlite`(カタログのスナップショット)を `Data/Catalog.sqlite` にコピーしてください。そうすれば、クォータを使い直さずに済みます。C6 の判定を `Config/ChannelTypeReviews.csv` に記録したら、`apply-reviews` を実行してから、もう一度 `report` を実行します。

### チャットの収集

コホートの PASSED のチャンネルを収集対象にしてから、パイプラインを実行します。`collector run` は、発見・メタデータ・チャット・正規化・紐づけを 1 回ずつ実行します。定期実行に登録できます(例: Windows のタスク スケジューラで 30 分ごと)。

```bash
uv run collector channels activate --reference-date 2026-11-24
```

```bash
uv run collector run
```

常時収集するには、デーモンを動かします。これから先の配信と、深さ無制限の過去分の遡りを集め、クォータのレーンを使い切ったステージは止まります。ステージごと・1 周ごとに 1 行を `<DATA_DIR>/Logs/Daemon.log` に記録し、Ctrl+C で止まります。`Scripts/RegisterCollectorTask.ps1` で、Windows のログオン時にコンソール画面なしで起動するよう登録できます(解除は `Scripts/UnregisterCollectorTask.ps1`)。動いている間は、タスクトレイのアイコンが状態を示します。緑は収集中、青は次のサイクルの待機中、橙はステージの一時停止中(YouTube のボット確認の後など)、灰は停止です。アイコンのメニューからは、ログを開く、デーモンを再起動する、今のステージが終わったところで止める、のいずれかを選べます。再起動は、VPN の接続などネットワークが変わってデーモンが止まったときに使います(`Scripts/RestartCollector.ps1` と同じ動きで、最大 2 分は穏やかな終了を待ち、残ったプロセスを強制終了してからタスクを起動し直します)。シェルからは `Scripts/StopCollector.ps1` で止まります。アイコンが隠れているときは、隠れているインジケーター(^)からタスクバーへドラッグしてください。`.env` に `UI_LANGUAGE=ja` を設定すると、トレイの表示が日本語になります。

YouTube 本体へのアクセスは、`Config/YouTubeBudget.yaml` で 1 時間あたりの上限を決めています(`hourly_units` は、ボット確認が出ない間だけ少しずつ上げてください)。

収集するのは `Config/CollectionWindow.yaml` の期間(現在は日本の日付で 2025-12-01〜2026-12-01)の配信だけで、固定したランダムな順番(`order: RANDOM`)で集めます。そのため、途中までに集めた分は、期間全体からの無作為抽出になります。クォータの増枠申請の下書きは [Docs/QuotaIncreaseRequest.ja.md](Docs/QuotaIncreaseRequest.ja.md) にあります。

```bash
uv run collector daemon --chat-workers 3
```

過去の配信を加えるとき(レーン L2)は、`collect backfill` を実行してから `collect metadata` を実行します。データセットを作って検索するには、次のようにします。

```bash
uv run collector export
```

```bash
uv run collector query --dataset Dataset/v20261207 --game マイクラ --keyword 草 --out Out/kusa.parquet
```

同じフィルタは、Python からも `GameChatCollector.Query.DatasetQuery` で使えます。

### 事後コメントの収集

アーカイブに投稿されたコメントを Data API で取得します(1 配信あたり約 1 ユニット)。各配信につき、終了から 14 日以上たってから 1 回だけ取得します。次の 2 つのコマンドを実行するか、`Config/CommentCollection.yaml` で `is_enabled: true` にしてデーモンを再起動すると、継続して収集します。ファイルは `<DATA_DIR>/Normalized/Comments/` に書き出します。`collector export` は、これを `comments.parquet` とビュー `v_comments` として出力します(配信と、そこで遊んだ全てのゲームに紐づきます)。

```bash
uv run collector collect comments --max-videos 1000
```

```bash
uv run collector collect normalize-comments
```

### 画像判定(静止画とゲームの判定)

静止画(30 分ビンごとに 3 枚)から、ゲームと遊んだ時間を調べます。`collect frames`(yt-dlp と ffmpeg を使い、キーは不要)、`vision submit`(Batch API。少量なら `--sync`)、`vision poll`、`attribute --all` の順に実行します。`.env` に `OPENAI_API_KEY` が必要で、費用は `VISION_DAILY_BUDGET_USD` と `VISION_TOTAL_BUDGET_USD` で制限します。`collector daemon` は、キーがあるときだけこれらのステージを実行します。詳細は [Docs/Vision.ja.md](Docs/Vision.ja.md)。

```bash
uv run collector collect frames --max-videos 20
```

```bash
uv run collector vision submit --max-videos 20
```

```bash
uv run collector vision poll
```

### 紐づけの検証

アノテーション用に区間の層別標本を作り([Docs/AnnotationGuide.ja.md](Docs/AnnotationGuide.ja.md))、記入した CSV を採点します。

```bash
uv run collector annotate sample --out Annotation/Round1.csv
```

```bash
uv run collector annotate evaluate Annotation/Round1.csv
```

## 主なCLI

| コマンド                               | 用途                                                                                                  |
| -------------------------------------- | ----------------------------------------------------------------------------------------------------- |
| `collector channels discover`          | `Config/ChannelCandidates.csv` と `search.list` による探索の枠から候補を追加する(レーン L4)           |
| `collector channels evaluate`          | 候補の C1〜C4 と C6 を測定する(レーン L3)                                                             |
| `collector channels check-chat`        | 視聴ページから C5(チャットリプレイ)を測定する                                                         |
| `collector channels apply-reviews`     | C6 の人手判定を記録した後、保存済みの評価を判定し直す(通信なし)                                       |
| `collector channels report`            | `Cohorts/` の下に `ChannelEligibility.csv`、`Cohort.csv`、`Summary.md` を書き出す                     |
| `collector channels activate`          | コホートの PASSED のチャンネルを収集対象にする(通信なし)                                              |
| `collector collect discover`           | コホートのチャンネルの新しいアップロードを RSS から登録する(クォータ不要)                             |
| `collector collect backfill`           | 過去のアップロードを、期間ごとにチャンネルを順番に回って登録する(レーン L2)                           |
| `collector collect metadata`           | 動画のメタデータを更新し(レーン L1/L2)、配信終了後にゲームカードを読む                                |
| `collector collect chat`               | 終了したゲーム配信のチャットリプレイを yt-dlp で取得する                                              |
| `collector collect normalize`          | 正規化・仮名化したメッセージを Parquet に書き出す                                                     |
| `collector collect comments`           | 収集済みの配信に投稿されたコメントを Data API で取得する(レーン L2)                                   |
| `collector collect normalize-comments` | 正規化・仮名化したコメントを Parquet に書き出す(オフライン)                                           |
| `collector attribute`                  | 動画にゲームの区間を付ける(通信なし。`--all` で全件をやり直す)                                        |
| `collector daemon`                     | discover、backfill、metadata、chat、normalize、attribute を繰り返し、常時収集する                     |
| `collector annotate sample`            | 区間の層別標本(乱数の種を固定)をアノテーション用の CSV に書き出す                                     |
| `collector annotate evaluate`          | 記入済みの CSV を採点する(根拠ごとの正解率と Wilson の 95% 区間、混同表、Cohen の κ)                  |
| `collector channels carry-over`        | 前の方針の版の測定値を今の版に写し、判定し直す(オフライン)                                            |
| `collector run`                        | discover、metadata、chat、normalize、attribute を 1 回ずつ実行する                                    |
| `collector export`                     | `Dataset/` の下に版付きのデータセットを書き出す(Parquet、DuckDB のビュー、マニフェスト、データシート) |
| `collector query`                      | データセットをゲーム・コメント・チャンネル・時間で絞り込み、結果を書き出す                            |
| `collector status`                     | レーンごとのクォータ、状態ごとの動画数、最近の失敗、未解決のタイトルの語を表示する                    |

## 開発

```bash
uv run pytest
```

```bash
uv run mypy
```

```bash
uv run ruff check Src Tests
```

```bash
uv run black Src Tests
```

## ライセンスと公開

- ソースコード: MIT([LICENSE](LICENSE))。
- `collector export` で作るデータセット: CC BY-SA 4.0(Wikipedia の本文と同じライセンス)。書き出すたびに `LICENSE.md` を作り、`MANIFEST.json` の `license` に記録します。
- コメントの投稿者は仮名化します(`author_key`)。配信したチャンネルは ID と名前を開示します。チャットの本文の権利は投稿者に残り、利用には YouTube の利用規約も適用されます。
- データセットは git に入れるには大きすぎるので、この GitHub リポジトリのリリースの添付ファイルとして公開します。手順は [Docs/DatasetRelease.ja.md](Docs/DatasetRelease.ja.md) にあります。
