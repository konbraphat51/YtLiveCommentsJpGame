# 対象ゲーム配信の選定(論文用の文面)

このデータセットを使う論文の、方法の節に入れる配信の選定についての短いサブセクション。厳密な仕様は [ChannelPolicy.ja.md](ChannelPolicy.ja.md)、実測値は [Cohorts/Policy1.1.0_20261124/Summary.md](../Cohorts/Policy1.1.0_20261124/Summary.md) にある。

- 英語版(正): [SelectionPolicyForPaper.md](SelectionPolicyForPaper.md)

---

### 配信の選定

配信は 2 段階で選んだ。まずチャンネルのコホートを定め、次にそのチャンネルの配信を選んだ。

**チャンネル。** 候補のチャンネルは 2 つの経路から集めた。1 つ目は YouTube Data API の検索で、日本地域の Gaming カテゴリの終了済みライブ配信を、基準日 2026-11-24 の前 28 日間について、日・時刻・検索語に均等に分散させて検索した(Rieder et al. 2025; Efstratiou 2025)。2 つ目は、VTuber 事務所 2 社(hololive、にじさんじ)の公開されたタレント一覧である。すべての候補を、経路によらず、基準日前の 180 日間について同じ 6 基準で判定した。

- (C1)ライブ配信のタイトルの 80% 以上がかなを含む。
- (C2)ゲーム配信(Gaming カテゴリの 15 分以上のライブ配信)が 8 本以上ある。
- (C3)ゲーム配信がライブ配信の 30% 以上を占める。
- (C4)登録者が 1 万人以上いる。
- (C5)最大 5 本のゲーム配信の再現可能な無作為標本の半数以上に、チャットリプレイがある。
- (C6)配信の大半がビデオゲームである個人の配信者または VTuber のチャンネルで、切り抜き・企業・子ども向けのチャンネルではない。

C3 と C4 は Ledwich and Zaitsev (2019) に従った。C6 は文書化したチェックリストに従って LLM ベースのアシスタントが判定し、判定とその理由はデータセットとともに公開した。1,467 の候補のうち 382 チャンネルが合格した。そのうち検索で見つかったものは 237、名簿で見つかったものは 167 で、22 は両方で見つかった。捕獲再捕獲法(Chapman 1951)によると、条件を満たすチャンネルは約 1,737(95% 信頼区間 1,123〜2,352)と推定される。コホートを最も大きく変えたのは C4 で、閾値を 5,000 人に下げると 472 チャンネル、10 万人に上げると 230 チャンネルになる。

**配信。** コホートのチャンネルから、2025-12-01〜2026-12-01(日本時間)に始まった、公開かつ終了済みの Gaming カテゴリのライブ配信のうち、チャットリプレイのあるものをすべて収集した。メンバー限定、非公開、削除済みの配信は除いた。

**参考文献**

- Chapman, D. G. (1951). Some properties of the hypergeometric distribution with applications to zoological sample censuses. _University of California Publications in Statistics_, 1, 131–160.
- Efstratiou, A. (2025). On YouTube Search API use in research. _Proceedings of the ACM Internet Measurement Conference (IMC 2025)_.
- Ledwich, M., & Zaitsev, A. (2019). Algorithmic extremism: Examining YouTube's rabbit hole of radicalization. arXiv:1912.11211.
- Rieder, B., Padilla, & Coromina, Ò. (2025). Forgetful by design? _Information, Communication & Society_.

---

## 著者向けの注記(本文には含めない)

- 投稿前に参考文献を補完・確認すること(Rieder et al. 2025 の著者名や DOI など)。
- 紙面に余裕があれば、次の限界にも触れること。コホートは 2026-11-24 までの 180 日間の活動で固定したので、収集期間の前半だけ活動していたチャンネルは含まれない。また、15 分の下限は収集した配信には適用していない。
- 配信の最終的な本数は、書き出したデータセットの `MANIFEST.json` から取ること。
