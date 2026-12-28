# データセットの公開

`collector export` で作ったデータセットの公開方法です。2026-12-08 にプロジェクトの責任者が次のように決めました。倫理審査は不要。この GitHub リポジトリから公開する。コメントの投稿者は仮名化し、配信したチャンネルは開示する。データは CC BY-SA 4.0、ソースコードは MIT。

- 英語版(正): [DatasetRelease.md](DatasetRelease.md)

## 公開するもの

| 項目                                                  | 公開         | 備考                                                                                                                                                                        |
| ----------------------------------------------------- | ------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `Dataset/v<YYYYMMDD>/`(Parquet、DuckDB のビュー)      | する         | リリースの添付ファイル。版ごとに 1 つのアーカイブ                                                                                                                           |
| 事後コメント(`comments.parquet`)                      | する         | 本文を含め、チャットと同じ方法で仮名化する(2026-12-29 のオーナーの決定)。Data API で取得したデータなので、公開前に YouTube API サービスの規約で保存と再配布の条件を確認する |
| `MANIFEST.json`、`DATASHEET.md`、`LICENSE.md`         | する         | アーカイブに含める。データシートはリリースの本文にも貼る                                                                                                                    |
| 投稿者のチャンネル ID と表示名                        | しない       | `author_key`(鍵付き HMAC)だけを含める                                                                                                                                       |
| `AUTHOR_HASH_SECRET`                                  | 絶対にしない | 公開すると投稿者を特定できてしまう                                                                                                                                          |
| `Data/`(カタログ、生のチャットとコメント、視聴ページ) | しない       | 生のデータは手元にだけ置く                                                                                                                                                  |

## 手順

1. 書き出す: `uv run collector export --version v<YYYYMMDD>`
2. `DATASHEET.md` と `MANIFEST.json`(件数、方針のバージョン、`license`)を確認する。
3. まとめる: `tar -czf v<YYYYMMDD>.tar.gz -C Dataset v<YYYYMMDD>`
4. 公開する: `gh release create dataset-v<YYYYMMDD> v<YYYYMMDD>.tar.gz --title "Dataset v<YYYYMMDD>" --notes-file Dataset/v<YYYYMMDD>/DATASHEET.md`

GitHub のリリースの添付ファイルは 1 つ 2 GiB 未満です。超える場合は、月ごとの区分(`Messages/year_month=...`)でアーカイブを分けます。

## 削除の依頼

投稿者やチャンネルから削除を求められたら、その行(`author_key` または `channel_id`)を消して新しい版を書き出し、古いリリースに「置き換え済み」と記します。
