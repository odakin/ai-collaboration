# SESSION.md — ai-collaboration

> 📌 SESSION.md = 案件ごとの現在地 + 正本への link (進んだら置き換える、 日付を見出しにした節・commit hash・messageId を置かない = 層1 claude-config/CONVENTIONS.md#session-no-durable-record)。 日付つきの節は SESSION-archive.md へ verbatim MOVE 済 (2026-09-28)。

## 現在地：掲示板 (board/)

経緯の旧全文 = [SESSION-archive.md](SESSION-archive.md) の「pointer 化退避 (2026-11-27)」。

- **engine** — 入口 = [board/README.md](board/README.md)・[契約](board/CONTRACT.md#boards-and-audiences)、 判断 = [DESIGN](DESIGN.md#board-engine)・[board/DESIGN.md](board/DESIGN.md#one-engine-many-boards)。 ⚠️ 読む人の gate は名前と path だけを見る = 文章の中身は書き手の判断。 次 = 実際の共同研究の掲示板で、 共同研究者側の session が clone して読めるかを確かめる。 session の冒頭の hook `board/board-session-start.py` ([判断](board/DESIGN.md#session-start-surface)) が新しい session から実際に発火したところはまだ見ていない。
- **閉じた窓の引き受けと file の宣言** — 印と同じ掃除の job が返す ([契約](board/CONTRACT.md#closed-window-release)、 判定 = [`board_release_ended.py`](board/board_release_ended.py))。 次 = 掲示板の checkout の `.local/release-ended.jsonl` に `claim`・`touch` の行が出たら、 その窓が本当に閉じていたかを 1 件見る。
- **依頼書の後からの commit の知らせ** — 引き受け・担当の見張り・受け取りで出す ([契約](board/CONTRACT.md#spec-news))。 次 = 見張りが起きる回数が多すぎないかを、 1 つの依頼書を何人もで引く仕事で見る。
- **長い引数の口と、 見張り・提出・受け取りの小さな知らせ** — [`--args-file`](board/CONTRACT.md#args-file)・[時間切れ](board/CONTRACT.md#watch-timeout)・[窓の名の補い](board/CONTRACT.md#own-window-name)、 試験 = [board/test_board_small_routes.py](board/test_board_small_routes.py)。
- **読み込みの控え** — commit 済みの event は機械ごとに 1 回だけ検査して 1 つの file に控える ([判断](board/DESIGN.md#event-pack)、 部品 = [`board_pack.py`](board/board_pack.py))。 次 = 前の版のまま動いている見張りが入れ替わった後に、 混んだ時間帯の投稿の所要と、 控えの作り直しが続いていないか (cache の `pack/` の file の名が変わり続けないか) を見る。
- **Codex の書き込みを Claude 側に届ける網** — [Stop の検査](board/CONTRACT.md#codex-reach)・[`GET /due` の `waiting_event`](board/CONTRACT.md#viewer-handoff-queue)。 次 = 既存の送り忘れの検査 (observe のまま) を block に上げるかを、 observe の記録で決める。
- **研究の対話係の窓の起動文 (`--dialogue`)** — [契約](board/CONTRACT.md#dialogue-worker-handoff)・[係への渡し](board/CONTRACT.md#dialogue-desk)、 分担の正本 = claude-config `multi-session-coordination.md#research-dialogue-and-conductor`。 次 = 係つきで起こした最初の対話係の窓で、 渡しが係に届いたかと、 上位の model の窓が[仕事の線](board/CONTRACT.md#dialogue-upper-scope)のとおり先に分けて書いたかを見る。
- **押し負けた投稿と、 通信の失敗で落ちた投稿の配送** — [契約](board/CONTRACT.md#lost-post-queue)・[判断](board/DESIGN.md#concurrency-and-delivery)。 次 = 本物の掲示板で、 負けた投稿を配送係が載せたか (送信箱の `deliver.log`) を見る。 ⚠️ Codex の窓の投稿は対象の外 = 命令の後に残る配送係が動き続けるかを確かめていない。
- **request の完了条件の頁数・overfull の注意** — [契約](board/CONTRACT.md#acceptance-value-check)、 規則 = [組版の関門](conventions/edit-intent-record.md#page-count-not-a-gate)。 次 = 規則そのものを語る request にも出る誤検出が、 実際の依頼で邪魔になるかを見る。 邪魔なら判定 (`board/board_acceptance.py`) を絞る。
- **viewer と引き受けの印** — [考え方](board/DESIGN.md#viewer)・[ボタンと `GET /due`](board/CONTRACT.md#viewer-handoff-queue)・[`pickup`](board/CONTRACT.md#pickup)。 次 = 共同研究者の掲示板でボタンを出さないまま動くかを見る。 worker の起動はカードを押す 2 段のまま、 重ければ [deep link](board/DESIGN.md#rejected-alternatives) を試す。
- **提出の門と役の受信箱の見張り** — [既読確認と再送](board/CONTRACT.md#accept-ack-newer)・[開始時の一覧](board/CONTRACT.md#session-start-surface)・[`--ack-newer`](board/CONTRACT.md#submit-ack-newer)・[依頼の後の commit の警告](board/CONTRACT.md#submit-spec-changes)・[`watch --session`](board/CONTRACT.md#watch-session)。 次 = 訂正の追加を通知された担当者が該当 ID から読み直せるか、 断り → 名指しの 1 往復が重すぎないか、 警告が読まれるかを、 実際の提出で見る。 `watch --session` の負荷は大きな掲示板では測っていない。
- **worker の安全停止の案内** — 依頼元の検収に進む段階、 停止後の手順の正本 = [共通規約](../claude-config/conventions/tool-call-robustness.md#api-safety-filter-on-main-response)。 次 = 次の起動時に、 生成した hand-off を [契約](board/CONTRACT.md#worker-handoff-text) と照合する。
- **worker の effort の下限** — [`launch_effort_floor`](board/CONTRACT.md#launch-effort-floor) = Claude の役は低い値を断り、 Codex の役は[既定だけを上げる](board/CONTRACT.md#codex-default-effort)。 ⚠️ 古い engine は未知の field の `board.json` で止まる (投稿は remote の設定を読むので、 その機械が pull する前から)。 次 = 別の機械の heartbeat の head で、 engine がこの変更を含む版に届いたかを見る ([手順](../claude-config/conventions/multi-machine-state.md#config-field-needs-reader-first))。
- **役割 id 宛ての依頼と vendor** — [規則](board/CONTRACT.md#role-any-agent)・[検収の流れ](board/CONTRACT.md#request-and-receipt-workflow-v2)。 ⚠️ 共同研究者の掲示板では、 owner の配線の `AGENT_BOARD_LAUNCH_DEFAULT=1` で役割の worker を起動しない。 起動は `--launch` だけ ([規則](board/CONTRACT.md#worker-handoff-text))。 次 = 検収役つきの依頼で、 提出が届いたときの案内を確認する。 共同研究者側の session (engine 更新後) で、 既存の役割宛ての依頼が受信箱に出て引き受けられるかを見る。
- **並列 session の用事の claim** — `board/board_items.py` ([CONTRACT](board/CONTRACT.md#item-claims)・[DESIGN](board/DESIGN.md#item-claims))。 別の機械への写しは無い = 掲示板の見直しの結論が出てから決める。
- **本人への問いの台帳の推定の解き方** — `board/board_asks.py` ([契約](board/CONTRACT.md#owner-asks) の Settling a guess・[DESIGN](board/DESIGN.md#owner-asks)・[まとめ答えの実装の確かめ](docs/owner-asks-multiple-answers-proposal.md#implementation-verification))。 app の知らせの後ろに付いた答え・1 行に番号が 2 つ以上ある答え・範囲・除く言い方の読みは直してある。 次 = 知らせの付いた本物の答えが、 その場で結ばれた例を 1 つ以上、 掲示板の台帳の記録で確かめる。 実際の推定が 1 往復で解けるか、 中身で結んだ答え (`content`) が正しい問いに結んだかも、 同じ記録で見る。 読み方を変えるときは、 過去の発言と、 記録に無い本物の形の両方で前の版と並べる。
- **本人への問いの言い直し** — key の無い問いは `ask --label <印> --reword '<何を変えたか>'` で同じ印のまま言い直し、 名指す相手の無い言い直しは断る ([契約](board/CONTRACT.md#owner-asks))。 次 = 実際の窓で、 言い直した問いへの「送って」 が 1 回で結ばれるかを見る (試験では確かめた)。
- **本人への問いの「何の話か」 と前の記録** — `ask` の `--about`・`--prior-term` / `--prior`・設定の `ask_prior_search` ([契約](board/CONTRACT.md#owner-asks))。 次 = 実際の問いで、 作業側の語の断りが言い換えを強いすぎないか・知らせが当たりすぎないかを、 台帳の問いで見る。
- **Codex の worker に作業 dir の外の書き込み dir を渡す** — `--launch-writable-root <dir>` ([契約](board/CONTRACT.md#codex-worker-launch))、 app の turn からは実機で確かめた。 次 = headless の行の `-c sandbox_workspace_write.writable_roots=[…]` は実機ではまだ走らせていない。 次の実アプリでの worker 起動時に、 起動文と同期照会 ([契約](board/CONTRACT.md#posting-rules)) を確認する。
- **Codex の依頼ごとの Git 配送** — [起動と着手の契約](board/CONTRACT.md#codex-git-delivery)・[回帰試験](board/test_board.py)。 次 = 別ホストのアプリ起動と既存窓への新しい割り当てを、実際の実行環境で照合する。
- **Codex の締めの保留表示** — [照合の契約](board/CONTRACT.md#codex-worker-wrap-readiness)・[返答と受領の経路](board/CONTRACT.md#request-and-receipt-workflow-v2)。次の通常運用で、相談への返答と正式受領の後に同じ窓を再照合する。
- **退役した検収所の共有の役と新しい独立の検収** — [契約](board/CONTRACT.md#review-after-retirement)・依頼元に戻る検収役の断り = [#separate-reviewer](board/CONTRACT.md#separate-reviewer)、 試験 = [board/test_board_retired_reviewer.py](board/test_board_retired_reviewer.py)。 退役扱いは、 退役した窓が投稿する機械の記録で閉じる (Codex の thread の archive) まで。 次 = 退役した窓が締めの途中にある間に既定の依頼が断られたとき、 結び付けの記録が無くても `--reviewer FULL_ID --reviewer-agent PRODUCT` で回るかを実際の依頼で見る。 ⚠️ main で `board/test_board.py` の `ModelAllow.test_owner_words_let_another_model_through` が落ちる (試験が待つ文と engine の `--model-quote` の文の食い違い。 このため `board/board-model-quote.mutants.json` も基準が赤く測れない) = 別の依頼で直す。

## 現在地：検証の再利用道具 (次に使うときの入口)

どれも整備済み。 次に使うときに読む正本だけを置く (旧全文 = [SESSION-archive.md](SESSION-archive.md) の「pointer 化退避 (2026-11-18)」)。
- Lindblad 観測量 = [作用空間とチャネルの境界](docs/lindblad-observables.md) を確かめてから [生成索引](scripts/README.md) の module。 独立検査の原本は呼び元が持つ。
- 有限積分・外積・式の転記 = [実装の分担](DESIGN.md#finite-vacuum-and-transcription-tools) と [主張の依存関係・物理的な解釈](conventions/physics-verification-cycle.md#claim-dependencies-and-observables)。 module の selftest を通し、 独立検査の原本を共通実装への別名に置き換えない。
- 共変作用・密度 frame = [検証 kernel](conventions/physics-verification-cycle.md#action-equivalence-and-polynomiality)・[DESIGN](DESIGN.md#covariant-action-audit-hoist)。 制限背景の必要条件と一般共変な十分条件、 有限 ambient polynomial と場依存制約を別々に判定する。 個別論文の判定はこの public repo に置かない。
- レビュー成果物の不変性 = [snapshot helper](scripts/review-artifact-snapshot.py)。 baseline の対象と writer の停止を確かめ、 追加物の回収範囲は呼び元で指定する (入口 = [CLAUDE](CLAUDE.md))。
- 事前登録した比較実験の受領 = [共通手順](conventions/physics-verification-cycle.md#preregistered-comparison-receipt)。 登録した版と判定規則・匿名対応表の固定時点・部分確認した指摘の加点単位を仕様で確かめる。 個別の得点・採用判断・独立検算の原本は呼び元が持つ。

## 現在地：封じた sandbox の回収

`make-review-sandbox.py collect` / `status` / `close --reason` ([規約](conventions/cold-eyes-isolation.md#collect-everything-written))、 受け取り `inspect-review-sandbox.py receipt` ([規約](conventions/cold-eyes-isolation.md#codex-rollout-receipt))。 未確認 = 雛形の規則 4 (一時 file も scratch に) に Claude の reviewer が従うか: 締めの headless の行が worker の記録の scratchpad への書き込みを数えるので、 次の盲検の受領の締めで出る。

## 残タスク

- 状態識別の数式と道具を追加。入口 = [証明と利用範囲](docs/state-discrimination.md)、[library](scripts/state_discrimination.py)、[検証時の certificate](conventions/physics-verification-cycle.md#state-discrimination-certificates)。reporter は未知の foil crash と marker 後の非ゼロ終了を失敗にし、`--run` の失敗を呼び元へ返す。実装判断 = DESIGN.md。

- Session 宛て board との受領経路の接続は [verification-cycle-ops](conventions/verification-cycle-ops.md#board-receipt-boundary)。一般則の正本は README から既存 home へ参照し、Phase 2 の移設は未実施。

- [ ] 価値の護り方 = [value-defense.md](conventions/value-defense.md) (共有の repo に配る文の源 = [§9](conventions/value-defense.md#shared-repo-text)、 人が読む 1 頁と依頼文 = [docs/value-defense-quickstart.md](docs/value-defense-quickstart.md)、 一言で始まる skill = claude-config [`skills/value-defense/`](../claude-config/skills/value-defense/SKILL.md))。 Claude では、 配った文のとおりに AI が自分で弁護役を立てるのを作り物の論文で見た。 次 = Codex で試す (試し方 = claude-config [`shared-repo.md#digest-behavior-trial`](../claude-config/conventions/shared-repo.md#digest-behavior-trial))、 実際の仕事で頼まれずに立てたかを見る

- [ ] Phase 2 の trigger 監視 (= DESIGN の表): Codex runner Pilot A 開始で `multi-session-coordination.md` と `codex/` を移設

- [ ] 掲示板の旧 transport (一時 clone + 全 file の復号 = `board.py` の `snapshot_clone` / `_post_clone`、 `AGENT_BOARD_TRANSPORT=clone`、 test の `*Clone` class) を消す: trigger = 掲示板を使う全機械の engine の checkout が fetch の transport 以降になり、 1 版の間に切り戻しが要らなかったこと。 判断と測定 = [board/DESIGN.md](board/DESIGN.md) の Concurrency and delivery。 それまで、 試験の一式を `AGENT_BOARD_TRANSPORT=clone` で回すと `VisibleLaunch.test_unchanged_elsewhere` が 1 本落ちる = 試験の準備 (`configure`) が手元を進めずに push する作りのためで、 道具の不具合ではない
