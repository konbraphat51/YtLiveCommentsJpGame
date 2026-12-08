# 画像判定の段階(静止画の取得とゲームの判定)

パイプラインの第 6・7 段階です(`Docs/SystemDesign.ja.md` の 4 章と 5.4 節を参照)。チャプターのない配信について、**いつ、どのゲームが画面に映っているか**を調べます。お金がかかるのは第 7 段階だけです。

## 仕組み

1. **静止画の取得**(`collect frames`、API キー不要)。動画を 30 分のビン(`VISION_BIN_MS`)に分けます。最後のビンが 5 分より短いときは前のビンに含めます。各ビンから `VISION_FRAMES_PER_BIN` 枚(既定 3 枚)を、ビンの 1/6・3/6・5/6 の位置で取ります。`yt-dlp` の `download_ranges` で 480p の 2 秒のクリップを取得し、`ffmpeg` で幅 768 px の JPEG を 1 枚取り出します(1 枚あたり約 10 秒)。保存先は `Data/Frames/{video_id}/{offset_s}.jpg` です。取れなかった静止画(メンバー限定、削除済みなど)は記録して、再試行しません。`ffmpeg` と `yt-dlp` が入っていて、YouTube に接続できるマシンで実行してください。
2. **判定**(`vision submit`、`OPENAI_API_KEY` が必要)。静止画 1 枚につき Responses API を 1 回呼びます。モデルは `OPENAI_VISION_MODEL`(既定 `gpt-5.4-mini`)、推論はなし、画像の `detail` は `low` です。厳密な JSON スキーマで、回答を候補の記号、`NON_GAME`、`OTHER_GAME` のどれかに限り、場面(`gameplay`、`menu_or_loading`、`talking_or_waiting`、`other`)も答えさせます。候補は 1 本につき 8 個で、ゲームカード、タイトルとチャプターから決まったゲーム、そのチャンネルがよく遊ぶゲーム、よく出るゲームです。判定は `(動画, 位置, モデル, プロンプト版)` ごとに保存し、同じ静止画を 2 度送ることはありません。
3. **ゲームの割り当て**(`attribute --all`)。`BinAggregator` が各ビンの静止画の回答の多数決を取り(同数や `OTHER_GAME` は UNKNOWN)、同じゲームが続くビンを 1 つの区間にまとめます。配信者が話していてもゲームの画面が映っていればそのゲームとし、`NON_GAME` はビンの大半でゲームが映っていないときだけです。優先順位は `MANUAL` > `CHAPTER` > `VISION` > `GAME_CARD` > `TITLE` です。この段階は保存済みの判定だけを読むので、何度やり直しても無料です(resolver 版 1.1.0)。

`VISION_RUN_POLICY=no_chapters` にすると、概要欄にゲームのチャプターがない動画だけを第 6・7 段階で扱います。`always`(既定)は終了した配信すべてが対象です。

## コマンド

| コマンド                                               | 内容                                                                         |
| ------------------------------------------------------ | ---------------------------------------------------------------------------- |
| `uv run collector collect frames --max-videos N`       | 最大 N 本の動画の静止画を取得します(短い順)。                                |
| `uv run collector vision submit --max-videos N`        | 最大 N 本の動画の静止画を Batch API に投入します(半額、結果は 24 時間以内)。 |
| `uv run collector vision submit --sync --max-videos N` | 静止画ごとに API を通常料金で呼び、すぐ保存します(少量の実行やテスト用)。    |
| `uv run collector vision poll`                         | 完了した batch の結果を取り込みます。                                        |
| `uv run collector attribute --all`                     | 画像判定を含めて区間を作り直します。                                         |

`collector daemon` は、`OPENAI_API_KEY` が設定されているときだけ、毎周期 `frames`、`vision submit`(batch)、`vision poll` を実行します(`--frame-videos`、`--vision-videos`)。

## 設定(`.env`、`.env.example` を参照)

| 変数                                      | 既定           | 意味                                                  |
| ----------------------------------------- | -------------- | ----------------------------------------------------- |
| `OPENAI_API_KEY`                          | (なし)         | 第 7 段階とデーモンの画像判定を有効にします。         |
| `OPENAI_VISION_MODEL`                     | `gpt-5.4-mini` | モデル。`Config/VisionPrices.yaml` に価格が必要です。 |
| `VISION_BIN_MS` / `VISION_FRAMES_PER_BIN` | 1800000 / 3    | ビンの長さと、ビンあたりの静止画の枚数。              |
| `VISION_RUN_POLICY`                       | `always`       | `always` または `no_chapters`。                       |
| `VISION_DAILY_BUDGET_USD`                 | 1.0            | 1 日(UTC)に使ってよい見積りの費用。                   |
| `VISION_TOTAL_BUDGET_USD`                 | 9.0            | 通算の上限(キーに設定した上限より低くしてください)。  |

## 予算と費用

- `CostTracker` は、API が返すトークン数と `Config/VisionPrices.yaml` の価格から費用(USD)を見積もります(Batch API は 50%)。日ごとの費用はカタログ(`vision_spend`)に保存します。
- **投入の前に**、次の動画の費用(静止画 1 枚あたり入力約 800 トークン、出力約 40 トークン)を見積もり、日次または通算の上限を超えるなら止めます。batch は投入時に見積りを確保し、`vision poll` で実際の費用に置き換えます。失敗した batch の分は戻します。
- `gpt-5.4-mini` の実測は 1,000 枚あたり約 0.67 ドル(Batch API なら約 0.33 ドル)です。配信 1 時間あたり 6 枚なので、配信 1,000 時間で約 4 ドル(batch なら約 2 ドル)になります。通算上限の 9 ドルは、batch で約 4,500 時間分です。
- モデルの比較は `ResearchNotes/20261207_Phase0Spike.md`(5 章)にあります。

## 少量の実機テスト

```
uv run collector collect frames --max-videos 3
uv run collector vision submit --sync --max-videos 3
uv run collector attribute --all
```

3 本の同期実行は 0.10 ドルを大きく下回ります。コマンドが見積りの費用と残りの予算を表示します。
