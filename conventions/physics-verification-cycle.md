<!-- doc-meta
when: 論文・研究ノートの主張を機械検査で守る体制を組むとき / 外部論文を検証読みするとき / 検証系 AI workflow (verify-to-learn・adversarial pass) を設計するとき / 検証 campaign の repo・ledger・spec・第二の目・繰り越しを整備するとき / 連続 outcome の rank-one POVM の極値性・joint 一意性を検証するとき / POVM moment・非有界作用素・有限観測窓の定義域を査読するとき / 別の agent や人が書いたノートの値・計算・「独立」 の主張を検収するとき (#originals-first-note-review) / 原文を写せない文献を要約で引いて表やノートにするとき (#paraphrase-with-place) / 先行研究の図や数えを型ごとの表に並べるとき (#compared-with-column) / 答えがゲージ・内積・正則化の長さなど補助の選び方に依らない事を数で確かめるとき (#auxiliary-choice-independence)
category: research-domain
summary: 物理主張の検証サイクル (= 生成 → 機械検査 → 独立した第二の目 → 人間の判断) — 主張ごとの機械 anchor / foil (negative control) / 検証 tier 宣言 / claim 3 状態 / verify-to-learn / 第二の目の独立性 / rubric 事前登録 / 止まる規律 / cross-vendor 盲検 (= 同系統 AI の N 実装一致は独立でない) / campaign 運用 (ledger schema・2 段階第二の目・👁 繰り越し・cadence gate・git 由来 stats・efficacy proxy) / 近似階層の妥当性は判断でなく計算 / 外部 AI 査読レポートの前提検証 pass / verify-to-learn campaign の実測 kernel (certificate ベース定性判定・正規化検査・無限次元 supp→range・問いと主張の refuted 分離・foil の前提・WLOG 分岐・連続 rank-one POVM の極値性→joint 一意性) / 盲検 reviewer 側の道具と kernel (公開 chain の HPD 信用水準・図の等高線復元・厳密背景の Floquet・完了予算・一ループ極の厳密抽出・mostly-plus Dirac 代数・heat kernel a4 の fit・Ward 恒等式の符号を不変汎関数で検証・「残差なし」 の構造数え・制限背景の cross-check の死角・Stückelberg mode の符号)。 数ヶ月の paper-anchored audit fleet 運用 + 2026-08 の散文主張 RCA + 2026-09 campaign からの hoist
-->
# 物理主張の検証サイクル (verification cycle)

> **位置づけと credit**: 本リポ維持者が自分の物理研究で運用している「主張を検査で守る」体制の一般則。 実 instance (個別 paper の audit script 群・claim ledger) は各 private paper repo に残置 (= kernel-up / instance-down)。 **命名・提示 form の一部 = 日高義将氏 (京都大学基礎物理学研究所) の公開講演「AI による理論物理研究の自動化」 (PPP2026、 2026-08)**: **verify-to-learn** の名と scratch 隔離の detail・**FCIR** (Fibered Claim IR = 原文/読み方/前提/根拠) の読み多義分析・「根拠がない時に止まる」「確かめられなかった項目を分かったことにしない」 の標語・integrity ≠ efficacy の評価 form・4 station の compact な図式化は同講演由来。 一方、 **実践の大半は当方の運用が講演に先行して独立に発達した収斂** (git 記録で確認済): 機械 anchor と各 station の実践 (2026-05 月〜)・foil (初出 2026-07-01)・外部論文の抽出 → 分類 → 1 件ずつ機械検査 → ledger の手順 (2026-08-08 の検証読みで運用)・検証 tier (同日)・claim 3 状態 (refuted 追跡 + 未検証 marker、 2026-06 月〜) — 講演はこれらに収斂の確認と一部の命名を与えた。 過剰帰属も過小帰属もしない (= credit も主張であり、 検証してから書く)。 本 doc は自前運用で incident-backed になった kernel のみを書く (借り物の未検証手法は書かない — 例: FCIR の台帳 form 自体は氏の実演でも効果判定不能と報告されており、 採らない)。

## <a id="cycle-shape"></a>1. サイクルの形 — 4 station + 「1 つでも fail したら進めない」

```
調べる・生成 (文献の選定と検証読み・計算・導出・散文)
  → 機械検査 (standing audit: 式・係数・引用・数値を決めた方法で確かめる)
  → 独立した第二の目 (別 pass / 別 session の AI が疑う: 抜け・飛躍・偽主張)
  → 人間の判断 (意味・価値・公表可否 — ここだけは人間が引き受ける)
```

- **gate**: 用意した検査に 1 つでも fail したら自動では先へ進まない (fix → 再測 ALL PASS が前提)。 検査を持たない対象を通すときは **「検査なしで通した」 を記録に残して**通す — 検査の不在が沈黙と区別できない状態を作らない ([`convention-design-principles.md#conditional-firing-visibility`](../../claude-config/docs/convention-design-principles.md#conditional-firing-visibility))。
- **構造的な非対称を知って配る**: standing 機械検査は「登録済みの主張」しか守れない — 新規に書かれた主張は、書かれてから anchor 化されるまで**構造的に無防備** (= latency 窓)。この窓を受け持つのが第二の目と手術時 sweep ([`paper-audit.md#relocation-rebinding-sweep`](../../claude-config/conventions/paper-audit.md#relocation-rebinding-sweep))。「機械が 0 件捕捉」を能力欠如と誤診しない ([`convention-design-principles.md#detection-zero-location`](../../claude-config/docs/convention-design-principles.md#detection-zero-location))。

## <a id="machine-anchor-per-claim"></a>2. 主張ごとの機械 anchor — 安定した主張は audit script に固定する

**ルール:** 論文・ノートの機械検査可能な主張 (係数・恒等式・終端/非終端・rank・符号・引用式の転記) は、安定した時点で **1 claim-cluster = 1 audit script** に固定する。

- **docstring が検証内容の SoT** (verdict・gate 構成・chain of trust を script 自身に書く。 index 側 doc は pointer のみ = 復唱しない)。
- **ALL PASS gate を merge / pull ごとに再測** (前回の compile / audit 結果を流用しない — 共著 live 編集は push に巻き込まれる)。
- **主張文の隣に machine pointer comment** を置く (`% machine-verified: <script> <check-id>` の類) — 読者 (含む未来の自分) が「この文は検査済みか」を文の場所で判別できる。
- **散文の exactness 主張 (terminates / vanishes / to all orders / unique) は display 化してから anchor** — prose は隠す、式と機械は暴く (実例: 「一方の側の展開は終端する」という偽主張が、display 化 → 実計算の要求で即座に露呈した。 [`paper-audit.md#relocation-rebinding-sweep`](../../claude-config/conventions/paper-audit.md#relocation-rebinding-sweep) class (e))。
- <a id="identifier-anchor-coverage"></a>**anchor の coverage は式・数値だけでなく identifier (人名・引用 ID・記号) にも張る** — 生成された identifier は流暢で、 SoT と突合されない限り権威を偽装する。 実測: ある派生文書の parity gate が式と数値だけを anchor していた時、 事故は un-anchored の class で起きた (名指しの誤帰属 / 引用 ID の取り違え / SoT に存在しない記号)。 帰属主張の一般則 = [`actor-attribution.md#claim-target-attribution`](../../claude-config/conventions/actor-attribution.md#claim-target-attribution)。
- <a id="operator-identity-on-jets"></a>**作用素の恒等式 (二乗した作用素の分解、 交換子が曲率を与える式) は、 曲がった背景の jet に両辺を当てた多項式恒等式として確かめる** — 幾何 (vierbein・接続・Christoffel) は正規座標の vierbein から script の中で導き、 転記しない。 外場は点のまわりで記号の 1 次まで展開する。 両辺は作用を受ける場について線形なので、 基底の jet (単項式 × 成分) での一致は記号の場の jet での一致と同値になる。 作用素が k 階なら、 k 次までの単項式の jet で残差の微分作用素の係数が全部見える。 曲率は乱数の代数的曲率テンソル (Bianchi 込み) を 2 つ以上使う。 次元で入りうる項が限られる量 (次元 2 の endomorphism に曲率の微分は入らない、 など) は、 確かめた次数で形が尽きる理由を docstring に書く。 spinor の代数は行列でなく Clifford 代数の基底 (単項式と符号表、 符号表は行列表現から読んで閉包を検査) で回すと実の環で済み、 入力のテンソルを整数倍すれば係数を整数に保てる。 接続の積は背景ごとに 1 回作り、 jet ごとに作り直さない。 道具 = [`scripts/clifford_jets.py`](../scripts/clifford_jets.py) (作用素の恒等式を多項式恒等式で) / [`scripts/exact_jets.py`](../scripts/exact_jets.py) (1 点で決まる微分幾何の恒等式を有理数の jet で)。

**なぜ**: 検査は書いた瞬間の正しさでなく**将来の編集に対する正しさ**を守る。数ヶ月運用の実績 (audit 数十本): 共著ノートからの転記誤り (符号と向き) を初稿レビューで即捕捉 / 印字した最終恒等式が丸ごと −1 倍 (添字の順の入れ替え) を機械が検出 / 人間と AI が両方誤った符号論争を独立な probe が裁定。

## <a id="foil-negative-control"></a>3. Foil (negative control) — 「検査に歯があること」を検査する

**ルール:** audit には**わざと壊した variant (foil)** を同梱し、foil が FAIL することを PASS 条件に含める。 sign foil (符号を反転して通らないこと) / swap foil (脚順・bracket 順を入れ替えて通らないこと) / 非不変 foil (対称性を破る入力で不変量検査が落ちること) / 正解を 1 箇所書き換えて検出されること。

**同伴する双子 = membership check (2026-09)**: foil は「間違った入力で落ちるか」 を見る。 対になる問いは **「紙面が実際に使う配位が、 検査した族に入っているか」**。 実例: ある場のパラメータ化を数十の検査で守っていた audit が、 群の関係だけを検査し、 パラメータを 1 通りしか sample していなかったため、 **論文が展開に使う背景そのものがその族に入らない** (符号の条件が行列式の符号を反転させる) ことを一度も試していなかった。 検査は全 PASS、 死角は無傷。 → anchor には「この族に、 本文が使う具体配位が属する」 を 1 行の gate として入れる。

<a id="global-flip-foil"></a>**全体反転 foil と fleet invariance (2026-09)**: 1 箇所を壊す foil とは別に、 **fleet 全体が不変な変換**を入力に施した版も要る。 有効作用の全体反転 Γ → −Γ、 全体規格化、 因子 i、 Levi-Civita の向き、 ε の規約は、 恒等式・比・channel 分解・同一辞書の校正のどれにも見えない。 手順: (1) 主張ごとに fleet が不変な変換を列挙する。 (2) その変換を**入力 (原稿) に**施した版 (現稿への一括置換、 または誤っていた過去版) で fleet を回す。 (3) 1 本も落ちなければ、 その量は unverified。 外部の絶対量 (教科書の真空エネルギー・遮蔽の向き・β 関数・正定値性) に結ぶ audit を足し、 反転版で落ちることを PASS 条件に入れる。 parse した変数を script 内で反転する foil は parse の取り違えを見ないので代わりにならない。 foil が例外で落ちたのは歯ではない (assertion で落ちること)。 実測 (2026-09): 有効作用の全体符号が逆の原稿と正しい原稿で、 既存の検査は全部同じ結果だった。 原稿 file を開くのは 1 本 (頂点の表示を parse、 辞書は読まない) だけで、 残りは印字の転記か note 側の計算。 落ちたのは原稿を parse して外部の絶対量に結ぶ anchor だけだった → [`paper-audit.md#absolute-sign-external-anchor`](../../claude-config/conventions/paper-audit.md#absolute-sign-external-anchor)。 機械 = [`scripts/check-sign-anchors.py`](../scripts/check-sign-anchors.py) (`--run` = 登録した anchor の歯を end-to-end で、 `--fleet-scan` = どの検査が変換を見分けるか、 `--readers` = どの検査が原稿 file をそもそも開くか)。 開くかどうかは実行時に数える (audit hook): source を file 名で grep すると docstring・コメントの言及まで拾って過大になる (grep で数えた本数は、 実行時に開いた本数の十倍以上だった)。

<a id="scratch-foil-not-bundled"></a>**scratch で回した foil は同梱ではない (2026-09-13)**: audit の写しを一時 file で書き換えて foil を回し、 FAIL を確かめた結果を索引に「foil で FAIL」 と書いたが、 audit 本体には foil の入口が無かった (次に回す人は foil を再現できず、 索引の記述だけが残る)。 索引や note に foil の結果を書く前に、 audit の中の入口 (`--foil` flag か selftest の case) を grep する。 形の例 = 規格化の係数を 1 箇所だけ変えて呼び、 検査が FAIL することを exit 0 の条件にする `--foil`。 同じ foil を selftest に持つ汎用版 = [`scripts/torsion_irreducible.py`](../scripts/torsion_irreducible.py) (torsion の既約分解と Einstein–Cartan + Holst の二次形式)。

<a id="foil-teeth-per-fix-part"></a>**foil の歯は、 修正の一部だけを外した版で 1 本ずつ確かめ、 foil どうしに状態を共有させない (2026-09-14)**: 修正を 3 箇所入れて foil を 4 本足したとき、 「全部外した版で 4 本とも落ちる」 は、 どの foil がどの修正を見ているかを示さない。 確かめ方は、 修正の一部だけを外した版 (mutant) ごとに「落ちるはずの check が落ち、 **残るはずの check が PASS のまま**」 を見ること。 後半が foil の独立性の検査になる: selftest の中で foil が file などの状態を共有していると、 後ろの foil は前の foil の失敗が残した状態で落ちる (見かけ上は歯があるが、 見ている修正は別)。 実測 (道具の selftest、 mutant 6 本): (1) 前の foil が落ちたときだけ連鎖して落ちる foil を 1 本、 mutant で見つけた (読んで同じ形と分かったものがあと 2 本)。 3 本とも、 foil の前に状態を戻す形に直した。 (2) 「2 回以上一致したら拒否」 というラベルの foil が、 fixture に 2 回一致する入力を持たず、 実際は別の検査 (token 境界) で落ちていた = 一致数の検査を外した mutant でも落ちなかった。 ラベルの付いた検査がどの修正を守っているかは、 その修正を外すまで分からない。 (3) 外した guard が手前の別の guard に覆われていても歯は無い (実測: fixture の終日の予定は時刻を持たず、 手前の「時刻が読めない予定は数えない」 で落ちるので、 「終日を数えない」 を外した mutant でも何も変わらなかった) = その guard だけが止める入力 (別の書き出し元の形など) を fixture に足す。 (4) 検査が対象を位置 (何番目) で引いていると、 mutant で件数が変わったときに隣の検査が巻き込まれる (`[UNEXPECTED]`) = 対象は名前で引く。 (5) 待つ code (polling・見張り) の selftest は、 その check の呼び出しにも短い上限を渡す: 待ちを終える条件を外した mutant では、 check が FAIL で終わらずに既定の上限 (実測では 30 分) まで待ち続け、 歯の検査が全体の timeout で止まる (実測) = 上限を短くすれば、 同じ mutant は数秒で `FAIL` になる。 (6) check の条件が値の在否を確かめずに呼び出し・属性・index を評価していると、 mutant の下で error を投げて selftest がそこで止まり、 後ろの check に届かない (実測: 3 本の spec で、 落ちるはずの check が後ろにあって `[UNEXPECTED]` と出た。 うち 1 本は手元では通り、 CI の Linux でだけ error になった)。 check の条件は在否を先に見る形 (`x and x["k"]`・`s in out and out.index(s) < …`) にし、 呼び出しが投げうる error は check の中で受けて、 その check の `FAIL` にする (unittest で error の版を FAIL と数えないのと同じ理由 = claude-config の `check-foil-teeth.py` 冒頭)。 直しに足した新しい check にも同じ形を当てる (実測: 直しを外す mutant で、 足したばかりの check が同じ形で止まった)。 規律: mutant は scratch で作らず spec として同梱し ([#scratch-foil-not-bundled](#scratch-foil-not-bundled))、 基準 (mutant なし) が緑であること、 期待するラベルが基準の出力に実在すること、 mutant の書換えが対象に正確に 1 回当たることを先に検査する (修正の行が書き換わって mutant が当たらないのを「歯が無い」 と取り違えない)。 逆向きに、 **mutant の対象の code を書き換える commit は、 同じ commit で spec を回し、 書き換えた式から同じ部品を外す形に `old` を直す** — `old` は対象の文字列を逐語で持つので、 式を書き換えると当たりが 0 回になり、 検査は spec error で落ちる (実測: 別の agent が判定の式を書き換えて spec を回さず、 CI が spec error で赤のまま続いた)。 **書き換えで判定が別の関数に移り、 古い関数が呼ばれないまま残ると、 `old` は 1 回当たり続けて spec error にならず、 その mutant は `[UNEXPECTED]` (落ちるはずの check が落ちない) になる** (実測: 判定を共通の関数に寄せた後、 呼び手の無くなった古い関数の行を外す mutant が残った) = 当て直す先は、 今その判定をしている行 (check が呼ぶ入口から呼び手を辿る) で、 残った古い行ではない。 残った古い関数は、 呼び手を数えて消すか、 試験だけの部品と印を付ける。 **spec を置いた repo の検査の runner が、 その spec を回すかも確かめる** — runner に foil の歯の段が無い repo では、 spec は手で回すまでだれも回さず、 対象の code の書き換えで黙って外れる (実測: 別の repo の runner を写した runner がこの段だけを持たず、 外れた歯が書き換えの後も見つからなかった)。 **正規表現の選択肢の 1 つを外す mutant は、 その語を消さずに、 何にも当たらない語に置き換える** — 消すと前後の `|` が並んで空の選択肢が残り、 その正規表現が何にでも当たる。 外した部分と関係の無い check まで落ち、 歯も独立も測れない (実測: 選択肢を 1 つ消した mutant で、 `expect_pass` の check が軒並み落ちた)。 機械 = claude-config の [`scripts/check-foil-teeth.py`](../../claude-config/scripts/check-foil-teeth.py) (`<script>.mutants.json` を読み、 run-all-checks から毎回回す。 最初の spec = `apply-text-pairs.mutants.json`)。

<a id="words-admit-a-family"></a>**言葉で定義した装置は族を許す — 主張は族全体で回し、 状態は文章の手順で作る (2026-09)**: 装置や操作を行列でなく性質で定義した文章 (説明文・図の注・手順書) では、 その性質を満たすものが一つに決まらないことが多い。 検査 script は代表を 1 つ選んで約束として固定するので、 その約束で PASS した主張が「文章の定義から従う」 のか「約束を足して初めて従う」 のかを区別できない。 手順: (1) 文章の定義を満たすものを族として書き出す (残るパラメータで表す)。 (2) 主張ごとに族全体で回し、 族によらない主張と、 族の中で値が動く主張に分ける。 動く主張は、 約束を文章に足すか、 族によらない言い方に直すか、 外す。 (3) 約束の定数を 1 つずつ差し替える mutant ([#foil-teeth-per-fix-part](#foil-teeth-per-fix-part) の spec) では、 族によらないはずの主張を `expect_pass` に書く。 どの文が約束に依るかが機械で残る。 **あわせて、 結果の状態を式で直接書かず、 文章が述べる手順で作った状態を検査する**。 直接書いた状態は約束の差し替えに反応しないので、 族を回しても動く主張が PASS のまま隠れる ([#global-flip-foil](#global-flip-foil) で、 script 内で変数を反転する foil が代わりにならないのと同じ形)。 合成例: 二準位系で「どちらの基底状態を入れても出口が半々になり、 二回通すと元に戻る」 装置を性質だけで定義すると、 z 軸まわりの角 θ が一つ残る。 一つの系の統計は θ によらない。 しかし、 この装置と制御反転で作った相関状態を、 二つの系とも同じ装置に通して比べると、 結果が一致する確率は (1+cos θ)/2 で、 θ = π/2 では相関の無い混合と区別できない。 実測: 代表 1 つで全 PASS だった検査で、 合成系の主張だけが、 手順で作り直して族を回すと動いた。

<a id="family-covers-every-device"></a>**族は、 文章に出てくる装置すべてについて書き出す — 最初に気づいた一つの角で止めない (2026-09)**: 族を回して動く主張を見つけた後、 原因を最初に気づいたパラメータ一つに帰して直し方を決めると、 その直し方の検証が、 残りのパラメータの既定値に黙って依存する。 手順: (1) 文章に出てくる装置・操作を一つずつ挙げ、 それぞれについて、 性質の定義が許す自由度を書く。 複数の系にまたがる操作 (「一つ目がこうのときだけ二つ目にこうする」) は、 枝ごとに付く位相も自由度に数える。 (2) 動く主張の値を、 それら全部の関数として出す。 どの組み合わせだけが効くかが分かる (一つの系の中で閉じた自由度は、 準備と測定に同じ装置を使うかぎり消える)。 (3) 直し方の候補は、 全部の自由度を無作為に振った上で検証する。 一つを固定して PASS しても、 他の既定値のおかげかもしれない。 (4) 一つの系だけでは観測できない自由度 (基底の位相の取り方で動くもの) は、 その系の装置の性質をいくら足しても決まらない。 決めるには、 またがる操作と局所の装置の関係を約束に足すか、 約束によらない言い方に直す。 約束によらない言い方の型は二つある。 「〜となる準備が存在する」 と性質で指定して作り方を言わない型と、 「つまみを回すと値が 0 から 1 まで動き、 相関の無い混合では動かない」 と動き方で言う型である。 合成例: 上の例で、 制御反転の中の反転の位相 χ と、 制御が立っている枝の位相 γ も自由にすると、 一致の確率は (1+cos(χ+γ−θ₂))/2 になり、 一つ目の系の角 θ₁ は消える。 反転を「装置 → 半周ずらし → 装置」 で作ると χ = θ₂ にできるが、 γ が残る。 「二つ目の系が装置の固有状態なら、 またがる操作はどちらの系も変えない」 を約束に足すと、 χ+γ−θ₂ = 0 に決まる。 実測: 一つの角だけを疑って出した直し方は、 残りの位相を振ると崩れた。

<a id="operator-definition-before-negative-claim"></a>**共役・2 乗・絶対値で定義した演算子も族を許す — 「恒等式が成り立たない」 と書く前に、 定義を並べて全部で回す**: 「共役との積」「2 乗」「絶対値」 のような操作で定義した演算子は、 どの変数を実とみなすかと、 操作が変数のどの部分に掛かるかで、 別の演算子になる。 1 つの取り方だけで回すと、 その取り方が対称性を壊しただけなのに、 方法そのものが恒等式を破るように見える。 手順: (1) 上の 2 段落と同じく、 族を書き出す。 ここで動くのは、 実とみなす変数の組と、 操作が掛かる部分。 (2) それぞれで、 **操作を掛けた後の**演算子が対称性の変換で相似に変わるかを、 先に手で見る。 相似に変わるなら、 固有値だけで決まる量 (行列式など) の恒等式は成り立つはずで、 計算が合わなければ計算を疑う。 元の演算子が相似に変わるだけでは足りない (合成例: 有限の行列 D を、 ユニタリでない S で S⁻¹DS に替えると、 D の固有値は変わらないが、 D†D の固有値は変わる)。 (3) 変換で共変に変わる変数に書き直した定義を、 必ず 1 つ入れる。 (4) 「成り立たない」「定まらない」 は、 どの定義でのことかを同じ文に書く。 実測: 計算も検査も全部 PASS で、 誤っていたのは、 1 つの取り方の結果を方法そのものの性質として書いた結論の文だけだった。

<a id="foil-discrimination-measured"></a>**foil の識別力は測る — 修正を外した版が主の量をほとんど動かさないことがある**: 補正項を外した版を foil にしても、 照合する主の量がその補正にほとんど反応しないことがある (実測: 補正を外した版で主の量は桁違いに小さくしか動かず、 同じ補正を外すと厳密な和則 〔全事象で足すと既知の値になる量〕 がはっきり破れ、 その量を入力にする下流の最小化の値も目に見えて動いた)。 foil を置く前に、 foil と正しい版の差を検査の許容誤差と比べ、 足りなければ和則・恒等式・下流の量を foil の対象にする。 あわせて、 **主張を定義として書いて表示するだけの script は検査ではない** (実測: 「X(d) = d·X(1) を確かめる」 と索引に書かれた script が、 X(d) を d·X(1) と定義して表示していた)。 独立な計算 (成分ごとの力ずくの積分など) と突き合わせる。

<a id="control-not-zero-equals-zero"></a>**「条件を入れると成り立ち、 外すと破れる」 の対照は、 成り立つ側の項が 0 でないことも合格の条件に入れる**: 条件を入れた側で式の項が全部 0 になっていると、 0 = 0 で成り立って見える (実測)。 残差だけでなく両辺の項の大きさを出力に出し、 0 でないことを述語に足す。 外した側が破れることだけでは、 この空の一致は見つからない。

<a id="specific-effect-by-subtraction"></a>**「この効果は X に固有」 と書く前に、 X を抜いた計算を同じ入力で回して、 差を取る**: ある項の中に X が入っていることと、 その項の大きさが X のおかげであることは別である。 X を抜いた計算 (量子の項なら、 同じ分布を持つ古典の粒子の計算) が同じ値の大部分を出すなら、 X に固有なのは差の分だけになる (実測: 項の大きさを固有の分の大きさと読み、 桁で違った)。 書くのは差の大きさと、 抜いた計算の仮定。 差が 0 と読めるときは、 差が効く極限を 1 つ選んで回し、 引き算そのものが働いていることを見る。

<a id="docstring-claims-match-checks"></a>**docstring・索引に書いた検査と foil は、 code の判定と 1 対 1 にする — 書いた foil が code に無い行と、 判定を前段の assert に預けて報告の行に定数の True を渡す行は、 歯の無い行**: 締めの照合で、 docstring が code の試していない foil (「頂点の符号を変えると較正が壊れる」) を挙げていた行と、 判定の本体を assert に置き、 報告の行には True を渡していた行が見つかった (実測)。 報告の行は測った量 (最大次数・成分数) を述語にし、 その値を出力に出す。 docstring の claim ごとに対応する check の出力行があるかを、 commit の前に 1 回突き合わせる。 上の [scratch で回した foil は同梱ではない](#scratch-foil-not-bundled) と同じ型 = 書かれた検査と走る検査のずれ。

<a id="test-the-property-not-the-expected-form"></a>**検査の述語は性質そのもので書く — 期待した形で書かない**: 例 = kernel が γ₅ を奇数個含む trace から来る (parity が奇) ことを、 添字について全反対称な ε^{abcμ}f_μ の形かで確かめると、 偽の FAIL になる。 γ を 6 個以上含む trace は、 運動量に添字が付いた ε の型 (p_a ε^{bcνρ}p_ν p′_ρ のような) も出すからである (実測 = 全反対称の形の検査が FAIL し、 鏡映の検査は PASS した)。 性質で書くなら、 1 軸の鏡映 (全部の添字と運動量でその成分の符号を反転) で kernel が符号を変える (擬テンソル) かを見る。 期待した形の FAIL は、 性質の破れか期待の誤りかを区別しない。 性質の述語にも foil を置く (parity が偶の演算子の kernel は擬テンソルでない、 で落ちること)。

**なぜ**: foil のない検査は「常に PASS する検査」と区別が付かない (= vacuous pass)。実例: parity 検査の初版が anchor 消失で **vacuous pass していた**のを anchor 死活検査の追加で発見 / 係数検査は commutator-sign foil・non-Lorentz foil を同梱して初めて「その次数を本当に見ている」と言える。

## <a id="verification-tier"></a>4. 検証 tier の宣言 — 転記と検証を混同しない

**ルール:** 外部資料 (論文・ノート・スライド・写真) から取り込んだ式・数値には tier を明示する: **🔧 machine-verified** (独立に計算して一致) / **👁 目視転記のみ** (見て写した、検証はしていない) / **📄 OCR** (機械抽出、誤読リスク別枠)。 tier 未宣言の転記を「検証済み」と扱わない。

**なぜ**: 転記は正しさを運ばない。実例: 外部論文 6 本の読解ノートで tier 区別を強制した結果、🔧 化の過程で初稿の literal-copy 誤り 1 件が即捕捉された (👁 のままなら残っていた)。数値検証の一般則は [`scientific-computing.md#verify-independent-derivation`](../../claude-config/conventions/scientific-computing.md#verify-independent-derivation) (= 一致合わせは検証でない) + [`#sympy-verify-transcript`](../../claude-config/conventions/scientific-computing.md#sympy-verify-transcript)。

## <a id="claim-states"></a>5. Claim の 3 状態 — 確かめられなかった項目を分かったことにしない

**ルール:** 検証作業の出力は **verified / refuted / unverified の 3 状態**で ledger に残す。 unverified を結論の根拠に使わない。 sweep・audit の完了報告は「検査した範囲 / NOT 検査した範囲 / 確信境界」を明示し、「✓ 全部 OK」で終わらせない。

**なぜ**: 「検査した」の暗黙 scope 拡大が、単一情報源 null の結論飛躍と同型の事故を作る。 refuted の記録も消さない (= 何が落ちたかは検査資産。 [`convention-design-principles.md#errata-on-preserved-records`](../../claude-config/docs/convention-design-principles.md#errata-on-preserved-records))。

<a id="convention-is-not-a-state"></a>**「規約差」 は第 4 の状態ではない (2026-09)**: 外部の値との符号・規格化の食い違いを「規約の違い」 で説明したら、 写像を式で書いて計算で一致させるまで **unverified** のまま carrier に載せる。 散文の「convention tracking 要」 は状態を closed に見せる。 起源事例では同じ Wick の符号が 3 か月で 3 回「規約」 として処理され、 原稿の有効作用の全体符号の誤りとして表に出た → [`paper-audit.md#convention-difference-closure`](../../claude-config/conventions/paper-audit.md#convention-difference-closure)。

**成果物の拡張 — 「確かめ直せる材料」も研究成果**: 論文と並んで、 検証 record (audit script・check 結果・出典・**失敗と未解決**・人が判断した理由) を「次の人 / AI が確かめ直して続きを始められる形」 で repo に残す。 判断理由の残し方 = [`convention-design-principles.md#design-snapshot-operation`](../../claude-config/docs/convention-design-principles.md#design-snapshot-operation) (DESIGN.md snapshot 運用)。

### <a id="claim-dependencies-and-observables"></a>局所的な一致・依存する前提・物理的な意味を分ける

検査対象を、式の内部整合性、導出の成立、適用範囲、物理的な解釈に分ける。
前段の導出や前提が成立していない場合、その後の関数を数値的に再現しても、
元の物理的主張への支持には加算しない。数値照合を消す必要はないが、台帳に
`verification_scope` と `upstream_obligations` を記し、必要なら `physical_evidence` を未成立として明示する。
各 item の verified と、依存関係を含む結論の verified を混同しない。

評価する成果の種類も先に固定する。平衡点の存在、非有界性、遷移率、時間発展は異なる主張であり、
一つを計算して別の成立・不成立を結論しない。依頼された成果が不安定性や過渡的挙動なら、
孤立した安定平衡点を勝手に成功条件へ追加しない。

変数の大きさやポテンシャルの形を物理的に読む前に、座標・ゲージ・単位・基準場への依存を調べる。
変数を変える時は測度、積分領域、境界条件、外部基準も一緒に変換する。
座標体積当たりの密度と不変な作用、成分の変化と不変な幾何量を別々に検査する。
正則化・有限 counterterm を変えた比較では、対応するパラメータの写像を明示する。

共通の道具は [`one_loop_vacuum.py`](../scripts/one_loop_vacuum.py)（有限積分と規格化）、
[`exterior_algebra.py`](../scripts/exterior_algebra.py)（外積・微分・余因子）、
[`arxiv-equation-inventory.py`](../scripts/arxiv-equation-inventory.py)（式の転記）を参照する。
共通 library へ整理した後も、独立性の証拠として保存した元の導出・検査は、
同じ library を呼ぶ二つの wrapper に置き換えない。独立検査の原本と再利用用コードの照合を別に残す。

## <a id="verify-to-learn"></a>6. Verify-to-learn — 外部論文の検証読み (名 = 日高氏講演。 手順自体は当方の検証読み運用が先行)

**ルール:** 外部論文を「使う」前提で読むときは、(1) 式・主張を item 化して抽出 → (2) 機械検査可能 (式・極限・数値・コード) と根拠追加が要る (散文主張) に分類 → (3) 機械検査可能分を 1 item ずつ独立導出で check → (4) 3 状態 ledger に記録、の順で読む。初回 run は**隔離した scratch ledger** で行い、本番の知識ベースへは verified のみ昇格させる。

- **他者の論文の誤り finding は default 非公開**: 検証で誤り (misprint・係数・式) を見つけたら、公開の前に (a) 自前の独立導出で refuted を確定 (b) 著者・管理元へ報告 (c) 先方の応答 / 訂正を経てから公開の順。 **(a) の「自前」 は人間を含む** — AI pass が何本一致しても (別 session・別ベンダー・機械 anchor 付きでも) それは「AI-refuted」 であって、 著者に伝える根拠にはならない。 owner が自分の手で反例・導出を確認して初めて (b) に進める (2026-09-06 owner 判断「自分で確認したわけじゃない、 AI のみ。 言うのは無理」 — 独立 3 pass で決着した定理レベルの finding に対して)。 **受領側 AI の独立再実装も「AI-refuted」 の側にある** (2026-09-06 同日 2 例目: requester 側の Claude が worker とは別 script で定理レベルの finding を最小反例まで追認したが、 owner 判断は「言わない。自分で理解してないんだもん」)。 gate は **owner 本人の理解**であって、 AI pass の本数・ベンダー数・requester 側の手追認では埋まらない。 ledger の status は refuted のままでよいが、 対外発信の gate は別 (= 人間の独立確認)。 実務: 人間が 10-30 分で追える形 (反例を 1 頁、 使う定理は標準のもの 1-2 個) に worker が整えておくと、 この gate を通す cost が下がる。実例: 標準的参照文献の式の誤りを機械検証 → 報告 → 管理元が承認し web 版修正、の全 flow が通った。引用・再利用する側の防御は「既知 misprint の SoT (RETRACTIONS 相当) を repo に持ち、その式を引く前に必読」。
- 読み方の多義で真理値が変わる主張 (「N 大なら補正小」型) は、読みを 1 つに決める前に候補読みを列挙して各々の帰結を分ける — 強い結論は全候補読みで確認できた時だけ ([`paper-audit.md#claim-strength-three-tests`](../../claude-config/conventions/paper-audit.md#claim-strength-three-tests) が自著側の同型)。
- <a id="read-in-the-sources-variable"></a>**原本の文を誤りの候補にする前に、原本の変数で読む** — 同じ名前の関数が変数で別物になる (実測: 付録が別の変数で書いた「Gauss」 を手元の変数の Gauss と読み、 成り立つ文を候補にした。 気づいたのは別 vendor の判定)。 反例の数値は、 途中で増える範囲を越えるまで延ばす (実測: 浅い範囲で増えていた量が、 深い所で減衰した)。
- <a id="per-case-uniformity-claims"></a>**「どの場合も同じ形」 の主張は場合ごとに代入する** — 場合分けした解 (断面の曲率の符号、 境界条件の種類など) について論文が「全ての場合で同じ形」 と書く量は、 場合ごとに別々に計算して確かめる。 場合に共通な部分 (例: 動径の関数) が同じでも、 場合ごとに違う構造 (例: 断面の内在曲率) が量に入るので、 1 つの場合の式を他の場合に写しただけのことがある (実測)。 解が方程式を満たすことの検査はこれを見ない = 解の検査と、 解について述べた性質 (不変量・正則性・極限) の検査は別 item にする。 差で定義する量 (保存量・エネルギー) は、 基準に取った配置そのものも場合ごとに検査する (想定した真空でないことがあり、 そのとき差の値は意味を失う)。

<a id="quoted-sentence-subject"></a>**論文の 1 文を根拠に引くときは、 その文が在る節の題と、 直前の式で、 主語を確かめる**: 語の検索で当たった文は、 目当ての対象について書いてあるように読める。 同じ論文が 2 つの対象 (粒子・状態・極限) を並べて扱うとき、 当たった文は隣の節のもう一方についての文でありうる (実測: 別の対象の節の文を、 目当ての対象の文として引いた。 2 人で議論しても、 同じ読み違いを共有して気づかなかった)。 引用の記録には、 文と頁に加えて節の番号と主語を書く。 検収する側は、 文が在るかだけでなく、 主語が合うかを原本で見る。

## <a id="independent-second-eye"></a>7. 独立した第二の目 — 自己検査は独立検証ではない

**ルール:** 重要な検証 (RCA・投稿前・誤り疑い) は**書いた pass と別の pass** に出す — 別 session の cold-eyes AI に、named error class + 反証 framing (「この主張を落とせ」) で渡す。書いた本人の self-check は同じ盲点を継ぐ (= 偽主張は書いた本人には毎回もっともらしく見える)。**相関した agent 同士の一致も独立検証ではない** (同 model class の 2 pass は誤りの相関を持ち得る — 独立性の最終保証は機械検査と人間)。

**なぜ**: 実測で、生成 pass が見落とした同 class エラーを、同じ model の directed sweep pass が同日 6 件捕捉した — 独立性は model を替えることより **pass を分けて検査対象を named にする**ことから先に効く。handoff の機構 (spawn / token / 返送 spine) は [`multi-session-coordination.md`](../../claude-config/conventions/multi-session-coordination.md)。 **別 session を立てただけでは目は冷えない** — 起票側の結論が cwd 祖先の CLAUDE.md・hook 注入・spec・原稿内の注記・repo 記録から流れ込む。 隔離の recipe = [`cold-eyes-isolation.md`](cold-eyes-isolation.md) (2026-09-02)。

<a id="conclusion-after-reconciliation"></a>**独立の検算の結果を owner に「結論」 として伝えるのは、 依頼した側の導出と照らした後にする**: 照らす前に伝えるとき (検算した側から依頼した側への知らせも同じ) は、 「照合の前」 と同じ文に書く。 食い違いのどちらが誤りかは、 照合で決まる。 検算の側が誤っていることもある (実測: 照合の前に結論として伝えた項目が、 照合で逆になった)。 隣の規則 = 委ねた先の報告は検証前の主張 ([`closing-sweep.md#collect-from-delegates`](../../claude-config/conventions/closing-sweep.md#collect-from-delegates))。

<a id="cross-vendor-red-team"></a>**Cross-vendor red-team (2026-08 実測)**: 「pass 分離が先」には上限もある — ある共同研究で、同 model の生成 + self-check を通過して配布 PDF まで達した致命的誤り 2 件 (比較条件の不公平・基準の取り違え 〔= 主観測量の大きな変化が artifact〕) を、**別ベンダーの独立運用 AI に repo 一式を渡した敵役 pass** が 2 回とも捕捉した (2/2、 いずれも撤回の直接契機。 当事者の教訓記録も、 外部 red-team が 2 回とも効き、 自力では見つけられなかった、 という趣旨)。 機能した protocol: (i) 散文の主張でなく **repo 一式を渡す** — 機械 anchor (#machine-anchor-per-claim) があるから敵役は「完全再現 → それから壊す」 の順に入れる / (ii) 敵役 memo は暫定 verdict + scope 限定 (「効果そのものの否定ではない」) + 人間による数式再確認の推奨を明記 / (iii) **受け手は敵役の code を走らせず一から独立再実装して確認** (= 一致合わせは検証でない、 #verification-tier) / (iv) 受け入れ後、 自分の返信・代替案にもう 1 周敵役を回す (= 実測でここから自己訂正が 1 件出た)。 位置づけ: 別ベンダー pass は同 model 盲点の安価な decorrelation であって、 機械検査と人間の代替ではない (n=2 の観察で、 fresh-eyes・反証 framing との交絡は分離できていない)。

<a id="originals-first-note-review"></a>**書かれたノートの独立の検収 — 原典を先に写す** (別の agent や人が残した、 原典の値の表・計算・「独立」 の主張を持つノートを、 残すか直すか決めるとき)。 値・計算・主張は別々の壊れ方をするので、 順に別々に確かめる:

1. **原典から先に写す** — ノートの数を伏せて ([`scripts/mask-numbers.py`](../scripts/mask-numbers.py)) どの原典のどの表かだけを拾い、 値・誤差・相関・版を原典から自分の file に写し終えてから、 ノートを開く。 値を先に見ると、 行・版・誤差の取り方をノートに合わせて選ぶ。 ノートの表を入力にした再計算は計算の確かめで、 入力の確かめにはならない
2. **書き手の code を読み込まずに計算し直す** — 印字された数を全部、 印字の桁で照らす (切り捨てた丸めはここで出る)。 ノートが名指す規約を 1 つずつ替え、 数がどれだけ動くかも出す
3. **独立・置き換え・共有の文を 1 つずつ拾い、 支える文を原典で引く** — 見る所 = 後の論文が前の値との関係を書いた段落 (置き換える・新しく取り直したデータ・平均を勧めない)、 評価機関の報告が装置を説明する段落、 一覧の脚注。 データは別でも補正の入力が共通、 という中間の形がある。 測った本人たちが平均を勧めていない組をノートが平均しているなら、 そのことを書かせる (実測)。 支える文が無ければ「原典で確かめられない」 と書く
4. **その project がもう持つ記録と照らす** — 同じデータの一覧が既に在るか、 値の版と採否の言い方が食い違わないか。 数の正しいノートが新しい候補に見え、 実は取り込み済みの行のことがある (実測)
5. **判定は「そのまま / 直す (どの文をどう) / 消す」** — 消すのは、 中身の誤りか、 足すものの無い重なりのとき。 食い違いは、 ノートの側・手元の記録の側・原典の側のどれかを分けて書く (原典の側の扱い = [#verify-to-learn](#verify-to-learn))。 検収の中では対象の file を変えず、 直しは別の依頼にする

<a id="agreeing-tools-share-the-reading"></a>**別々に書いた 2 本の道具の一致は、 決めごとそのものの抜けを見つけない**: 同じ決めごとから書いた道具が全部の行で合っても、 確かまるのは「決めごとに書いてある拾い方」 の実装までである (実測: 入力どうしの関係を、 ある印が在る行だけで拾う決まりを、 2 本とも同じに実装した。 全部の行で合ったが、 印の無い関係は、 元の文書を開いて初めて見つかった)。 だから、 (i) 決めごとの「拾う条件」 を 1 つずつ書き出し、 **条件に当たらなかった側**から抜き取って元の文書を開く。 (ii) 相手の道具から借りた部品 (入力の表・行の起こし方) を、 一致を報告する文と同じ所に書く = 借りた所は確かめていない。

<a id="check-tool-artifacts"></a>**食い違いが出たら、 検算の道具が作る見かけの食い違いを先に外す** (どれも実測): (a) 分布の山の数を格子の値の大小で数えると、 ほとんど重なった格子点が偽の山を作る = 傾きの符号の変わり目で数える。 (b) 理論の上で 0 になる散らばりが、 桁落ちで 0 でない小さい数になる = 0 とみなす幅を先に決める。 (c) 閾値とちょうど等しい量は、 丸めで側が替わる = 分数で計算して、 等号の側を決めごとの文で決める。 (d) 識別子を正規表現で拾うと、 珍しい形 (大文字だけの略号など) が黙って落ちる = 拾えなかった行の一覧を必ず出す。

<a id="counts-need-their-own-check"></a>**値の一覧が 2 つの計算で全部一致しても、 頁の数え上げと文は別に照らす** (実測: 一覧は 1 つ残らず一致し、 残った誤りは全部、 件数・内訳・範囲・中央値と、 その言い方に在った)。 数え上げの誤りの形 (どれも実測): (a) **求まらなかった物を、 端の階級か無限大に入れて中央値を出す** = 求まった物の値まで動く。 求まらなかった物は別の欄に数え、 「求まった物だけの値」 と書く。 (b) **区域の札に細かい区別を足した版で「札が変わった」 を数える** = 同じ区域の中の移動まで変化に数える。 数える前に、 主張の文が言う区域に札をまとめる。 (c) **範囲 (最小〜最大) を、 何の上の範囲かを言わずに書く** = 組ごとの最小値の範囲と、 全部の値の範囲は違う。 文に、 1 つの値が何 1 つ分か (組ごと・区域ごと・条件ごと) と、 固定した条件を書く。 (d) **計算の道具が止まった理由を、 対象の出来事の名で呼ぶ** (「消えた」「遠くへ去る」)。 見分け方の例 = [`scientific-computing.md#stopped-is-not-gone`](../../claude-config/conventions/scientific-computing.md#stopped-is-not-gone)。 数え上げの文は、 主張の 1 文ずつに、 数えた command か関数を結びつけ、 もう 1 人は一覧の file から、 文だけを読んで数え直す (数えた code を先に読まない)。

## <a id="rubric-before-run"></a>8. 評価基準は走らせる前に決める — 判定不能は判定不能と言う

**ルール:** 手法・対策の効果を主張したいなら、**評価基準 (指標・成功条件・判定不能条件) を実行前に事前登録**する。走らせた後に基準を選ぶと、どんな結果でも「効いた」ことにできる。基準を満たすデータが集まらない場合は「判定不能」と記録する — 記録の integrity (再現・保存一致) と手法の efficacy は別物で、前者の PASS を後者の証拠にしない (この峻別の評価 form = 日高氏講演の実演 2)。**成果物の存在も正しさの証拠にしない** — PDF ができたこと・審査を通ったことは物理・引用・新規性・再現性の証拠でない ([`convention-design-principles.md#acceptance-is-not-specification`](../../claude-config/docs/convention-design-principles.md#acceptance-is-not-specification))。改善が効くのは **AI 本体でなく手順と検査** — session を越えて persist するのはシステム改変のみ ([`convention-design-principles.md#agent-learning-illusion`](../../claude-config/docs/convention-design-principles.md#agent-learning-illusion))。

**なぜ**: 対策の多くは event が稀で統計が立たない (= 判定不能で終わる公算をあらかじめ書くのが誠実)。実例: 散文エラー対策の効果判定を「次の手術 event ≥2 回で捕捉半減、6 ヶ月で event <2 なら判定不能と記録」と事前登録した。記録を数えて率を出す解析で、決めた線を数より先に固定し、段ごとに開けていく手順 = claude-config [`paper-audit.md#blind-count-stages`](../../claude-config/conventions/paper-audit.md#blind-count-stages)。

<a id="efficacy-proxy-receiver-side"></a>**検証 campaign の efficacy proxy は受領側が記入する (2026-09)**: 対照実験 (同じ論文を手法なしで読む) は高価なので、最も安い proxy = 「**起票者が事前に知らなかった finding の数**」を ledger の field (例: `novel_to_requester: true|false`) で数える。**書いた側 (worker) には記入させない** — 書いた本人が「新しい」と申告すると integrity 指標 (check PASS / foil FAIL) が efficacy に化ける (= write-time 自己記入の循環)。受領時に起票側が refuted / 新結果 item ごとに判定して埋め、集計は機械 (git 由来の所要時間・items/commit と同じ表に並べる)。限界も事前に書く: 起票者の「知らなかった」は主観 + 事後判定なので、傾向指標であって効果の証拠ではない。同じ理由で **所要時間は自己申告させず git timestamp から機械算出**する (初回 campaign で「≈ 6 時間」の自己申告 vs git 64 分の食い違いを実測)。

## <a id="stop-when-no-grounds"></a>9. 止まる規律 — 根拠がない時は進めず人間に渡す (標語 = 日高氏講演)

検証で根拠が足りない・読みが複数残る・仮説が決めきれない時は、**分かったことにして進めず、判定不能のまま人間の判断に送って止まる**。自動化の価値は走り続けることでなく、止まるべき所で止まること (= 「根拠がない時に止まる」)。散文の不確実性は「不確実性を expose する操作 (display 化・機械 probe・1 query 検証) を先に回す」が第一手。

## <a id="cross-vendor-blind-verification"></a>10. Cross-vendor 盲検 — 同系統 AI の N 実装一致は独立性が本物でない (2026-09)

同一系統の AI (同 vendor の別 session・別 model tier) による複数実装の一致は、 系統的な共通バイアス (同じ学習分布・同じ公式の癖) を排除しない。 決定的にしたい数値主張には**別 vendor の AI に盲検で第 3 実装**をさせる。 recipe:

1. **盲検 spec を書く**: 物理の問題設定 (模型・規約・入力・観測値) だけを渡し、 **自分たちの実装も答えの数表も見せない** (clean directory で実行させ、 repo を読めなくする。 掲示板で頼むときも同じ = 対象は comment を剥がした写し、 判定する session は repo の外で起動 = [`cold-eyes-isolation.md#board-blind-variant`](cold-eyes-isolation.md#board-blind-variant))。 同 vendor の別 session でも同じ隔離が要り、 その流入口と sandbox の切り方は [`cold-eyes-isolation.md`](cold-eyes-isolation.md)。 どの vendor でも、 判定の窓は本人の app の一覧に出る形で起こす ([`#visible-judge-window`](cold-eyes-isolation.md#visible-judge-window))。
2. **最も不定性の大きい要素は指定せず自選させる**: 例 = horizon-matching 公式。 「標準公式を自分で選び、 出典と固有不定性を明記せよ」 と課すと、 公式選択の regime まで独立検証になる。
3. **一様 offset は物理でなく規約差の signature**: 突き合わせで全 scenario に共通の一定 offset が出たら、 差の値から規約の流儀差を同定する (例: (1/12)ln g_* = 0.39 の g_* 正規化差)。 同定できない offset だけが本物の不一致。
4. 検証者の「定式化への懸念」 も成果物として回収する — 盲検の第三者は依頼側の暗黙の前提 (例: 質量と potential の独立入力化) を独立に言い当てることがある。

§7 (独立した第二の目) の cross-vendor 深化。 起源 = 2026-09 private paper repo のある数値 finding (Claude 系 3 実装一致 → Codex 盲検で第 4 実装、 全点一致 + 規約差同定 + 暗黙前提の独立指摘)。

## <a id="approximation-tier-closure"></a>11. 近似階層の妥当性は判断でなく計算 — N 実装一致は「同じ理想化の中の一致」でしかない (2026-09)

複数の独立実装が一致しても、 全実装が**同じ近似階層** (leading order・同型の理想化・同じパッケージ公式) を共有していれば、 一致が保証するのは「その階層の中で正しい」 ことまで。 階層自体の誤差を「±N の係数不定性」 と仮置きして人間の判断に送る前に、 **理想化を 1 枚ずつ外した実装を 1 本作って誤差を計算に置換する**:

- 接続規約 (どこで phase を切り替えるか) → 系を通しで積分して規約自体を消す (物理連鎖から中間点が相殺する形に書く)
- 平均化仮定 (w̄ = const 等) → 平均前の系を解いて実効値を出力させる (仮定 → 計算値)
- パッケージ公式 → 保存則 (エントロピー等) の素の連鎖に展開する
- 摂動公式 → 高次項 + 少数点での exact 解 (mode 積分等) spot-check

近似を厳密解 (総当たり・厳密な分散関係) と突き合わせるときは、 次の 2 点も当てる:

- **落とした項が O(1) になる parameter を検証点に含める** — 落とした項が小さい領域で一致しても、 その項が効く領域の正しさは示せない。 先に落とした項の見積もりを式で書き、 それが 1 になる parameter で比べる (実測: 突き合わせた点では落とした 3 次の項がどれも 10⁻⁴ で、 一致が「近似は正しい」 と読まれ、 その項が O(1) になる領域の数 % のずれを物理の補正と読み違えていた)。
  <a id="uniform-limit-check"></a>小さい parameter の何次までかを記号で照合するときも同じで、 他の parameter を固定した展開は、 係数に大きい量 (エネルギー・時間) の冪が掛かる高次の項を見分けられない。 正しい式と O(1) ずれる式が、 同じ次数まで一致する (実測)。 展開せずに残す組み合わせを固定して大きい量を無限大に送る極限を取り、 その極限で、 何も展開しない積分と比べる。
  逆向きの罠もある: 縮尺した検証点では、 実際の値では小さい組み合わせが O(1) になり、 照合するつもりの近似と関係の無いずれを作る。 縮尺した点のずれを近似の性質と読む前に、 ずれが縮尺の大きくした組み合わせとともに scale するかを見るか、 実際の値で計算する (実測: 縮尺した点の数 % のずれは、 その組み合わせの 2 乗で決まっていた)。
- <a id="saddle-vs-expansion-point"></a>**展開点と停留点のずれ** — Gauss 積分・鞍点近似で落とした高次の項 (分散関係の 3 次の項など) は、 **積分全体の鞍点での局所の変数 (運動量など) が、 その因子を展開した点から離れているときだけ**効き、 効き方はずれの 2 乗に比例する。 展開点を 1 つの平均 (重みつきの中心の運動量など) に取った形も、 各因子を自分の中心のまわりで展開した形も、 鞍点がその点から離れる配置で同じように壊れる。 後者も、 積分全体の鞍点が因子どうしの中心の間に来る配置では壊れる (実測)。
  判定は、 積分全体の鞍点を求め、 因子ごとに展開点との差を見る。 差が 0 なら、 落とした項の上界 (積分の全域で位相 ≪ 1) が破れていても近似は保たれる = 全域の上界は十分条件で、 必要条件ではない (実測)。 妥当性の条件を書くときは、 上界でなく鞍点での差で書く。
- <a id="complex-saddle-not-real-axis"></a>**鞍点が複素のとき、 実軸の上の評価で近似を保証しない** — 被積分関数の因子が実軸の上で実でも緩やかでも、 複素の鞍点の上ではそうとは限らず、 鞍点が極に近づくと範囲の条件だけでは一様な保証にならない。 代数の一致とは別に、 鞍点の移動・Gauss の幅・極からの距離・展開の剰余を評価する。
- <a id="order-symbol-inventory"></a>**1 つの order 記号に大きさの違う項が混ざる** — 「+O(δ)」 は、 本当の展開の剰余・δ = 0 と置いて積分した印・使う点で恒等的に消える項・大きな因子が掛かって 1 の桁になる項を 1 つに書いていることがある。 展開の系統性を問われた監査の依頼では、 記号の出現ごとに項の種類と係数の上界を目録にさせ、 大きな因子が掛かる項は展開せずに残して比べる。
- <a id="accuracy-claim-grid"></a>**「範囲 R で X % 以内」 の精度の主張は、 範囲のすべての変数について端まで格子を取って確かめる** — 格子が 1 つの変数 (例: モードの指数) の端の列を欠くと、 端だけで崩れる主張が通る (実測)。 誤差は内部で最大になりうるので、 両端と内部の 1 点では押さえない = 走査して、 格子を記録に書く。 1 つの変数の穴を閉じたら、 他の変数を見る。 上限の無い端は道具の届く所まで計算して傾向を書き、 外挿には印を付ける。 範囲の少し外も計算して、 主張の余裕を示す。 主張の文にも、 その変数の範囲を書く。
- <a id="linear-validity-strongest-sector"></a>**線形の式・冪の外挿が成り立つ範囲は、 いちばん先に破れる所で見る** — 線形の発展方程式は、 問題の中のすべての共形因子が初めの場の値で 1 に近い間だけ成り立つ = 観測する部門だけでなく、 最も強く結合する部門の因子で確かめる。 後の時期の背景の変化 (加速膨張の始まり) は、 前の時期に冪で動く場を遅くする = 冪の外挿で今までの変化を出すと過大になる。 系を通しで積分して確かめる。

仮置きの ±N が計算後に 1 桁小さい値に潰れることは珍しくない (起源事例: e-fold 単位の仮置きが、 計算すると 1 桁小さい値になった)。 その場合、 残る softness は理論誤差から**入力の選択** (観測輪郭・データセット) に移動し、 人間 (共著者) の検証は「再導出」 から「物理設定の妥当性確認 + spot-check」 に軽量化される — これが検証依頼の縮小 ([`research-email.md #shrink-the-ask`](../../claude-config/conventions/research-email.md#shrink-the-ask)) の計算版。

## <a id="external-ai-referee-premise-verification"></a>12. 外部 AI 査読レポートの前提検証 pass — 鵜呑みも防衛反射もしない (2026-09)

別 AI (別 vendor 可) に blind の cold review を書かせるのは §10 の実装として有効だが、 **受け取った report をそのまま改稿計画にしない**。 findings は改稿前に author 側で 1 回**前提検証 pass** を通す。 起源事例 (2026-09-01、 private paper repo): 十数件の findings の検証で、 本物の新規 catch 2 件 (符号の誤植 / 候補項分類の反例 = audit fleet の coverage hole) と同時に、 過剰判定 (既存の qualifier を割り引かない refuted 判定) と blind ゆえの誤 unverified を検出した。

1. **Blind 査読の構造的盲点を知って読む**: 外部査読は原稿単体を読むため、 「紙面に根拠が無い」 (unverified) と 「主張が偽」 は正しく区別できても、 **author 側の機械 anchor (in-house で検証済みの事実) を知らない**。 unverified 判定の finding は 「主張を撤回する」 前に in-house anchor を確認する — 検証済みなら解は 「削除」 でなく 「掲載」 (起源事例: 対称性恒等式の全成分機械検証が in-house に既在し、 abstract の主張は真・紙面の提示だけが欠けていた)。
2. **診断カテゴリを混同しない**: 「枠組み・方程式の矛盾」 と 「叙述の過剰主張」 は別の病気で、 前者と誤診すると論文の再構成 (中心主張の変更) へ誘導される — 修正コストが桁で違う。 判定の問い = **「方程式を変えずに文だけ直して真になるか」**。 起源事例: ある項が作用に残ることを受けた 「構造的不整合」 診断が、 著者の一言 (= その項が残ることこそ前提の帰結) で 「叙述精密化」 に降格した。 検証 AI 自身もこの誤診をする (した) — 前提検証 pass は査読だけでなく**検証者の診断カテゴリ**も再判定の対象にする。
3. **前提検証は fan-out + verbatim 引用強制 + severity 再判定**: 1 finding = 1 agent で並列に、 (a) 原稿の該当箇所を **verbatim 引用**させる (report の行番号・要約を trust しない — 引用強制が 「premise が原稿に実在するか」 の機械的 gate になる。 <a id="quote-around-the-formula"></a>式についての指摘なら、 式の直前と直後の文まで引かせる: 条件 (「x が小さいとき」 など) は式のすぐ後の文に在ることが多く、 式と前の文だけを引くと 「条件が書いていない」 という指摘がそのまま通る。 条件が在れば、 残るのは同じ主張を条件なしで言っている別の場所だけなので、 そこを語で引いて挙げる = 実測) (b) 関連する in-house 機械 anchor・一次文献を読ませて counter-evidence を供給する (c) severity を fair / overstated / understated で**独立に再判定**させる。 disposition (受諾 / 部分受諾 / 却下) は検証結果を見て人間が決め、 finding ID で ledger に記録する (finding 本文の複製はしない)。

4. **自分が書いた handoff / spec も検証対象に入れる**: 前提検証 pass は「相手の主張」 を検証するよう設計されるので、 **検証者自身が実装者に渡した指示**が盲点になる。 実装者はそれを与件として読むため、 spec 内の誤りは原稿に直行する。 起源事例では handoff に書いた原則の 1 つが物理的に誤っており (既に作用に対応項があるものを「ループで初めて生成」 と分類していた)、 実装者が一次資料と自前 note から気付いて訂正した — つまり**検証の向きが偶然逆流したから助かった**。 spec を渡す前に、 spec 中の物理主張を自前の機械 anchor に 1 度当てる。

5. **Blind report を freeze してから履歴を開く**: 同じ検証者に過去査読・author response・内部 TODO を最初から渡すと、再発検出と既知事項の追認が混ざる。第一 pass は対象原稿 (comment と著者注を剥がした写し。 原本の先頭 comment に前回の結論が書いてあることがある = [`cold-eyes-isolation.md`](cold-eyes-isolation.md#contamination-channels) (d)) と一次資料だけで report を書き切り、hash と finding ID を固定する。第二 pass で raw の過去査読を照合して反復クラスターを作り、その後に内部 ledger を開いて provenance を分類する。起動規約などで先に内部情報が見えた場合は汚染を明記し、重要判定を fresh context で再現する。
6. **処置・確度・provenance を直交軸で持つ**: 一つの ✅/❌ に潰さず、(a) manuscript disposition = answered / partial / unanswered / withdrawn、(b) epistemic state = verified / refuted / unverified、(c) review provenance = strict-new payload / known / decisive extension、を別列にする。**withdrawn は answered ではない**。また in-house anchor で verified だが本文に証拠がない状態は、命題の refutation でなく manuscript-closure の欠落である。
7. **後日覆った finding は erratum で閉じる**: blind report の集計後に前提の飛躍や反例が見つかったら、元 report と上位 decision record の双方へ日付つき訂正を置く。監査証跡の番号や当時の件数を黙って書き換えず、「何を撤回し、どの finding に吸収し、何がなお残るか」を記録する。これで保存記録の再現性と current disposition を両立できる。
8. **決定的 finding は from-scratch の著者側 script で再導出してから採用する** (2026-09 実例): reviewer の script を再実行しても独立検証にならない。 別の近似で同じ結論 (線形成長が完了に必要な量に桁で届かない) が出た時点で採用し、 その script が書き直した主張の機械 anchor になる ([`scientific-computing.md#floquet-exact-background`](../../claude-config/conventions/scientific-computing.md#floquet-exact-background))。 採用後の書き換えは「閾値 = regime の終わり」 の型 ([`paper-audit.md#threshold-is-not-regime-onset`](../../claude-config/conventions/paper-audit.md#threshold-is-not-regime-onset))。
9. **撤回を採用したら、 その撤回が覆わない parameter 領域を同じ anchor script で 1 回走査する (advocate pass)** — 誤り探しの査読を反復すると最小の防御可能な主張に収束し、 計算で退けた regime と定義で退けた regime が同じ顔をする (実例: item 8 で「閾値の上は完了しない」 → 「模型外」 と書いた regime が、 scan 範囲を 1 行伸ばすと完了していた = 後日、 著者の一言で発覚)。 正本 = [`paper-audit.md#advocate-pass-after-retraction`](../../claude-config/conventions/paper-audit.md#advocate-pass-after-retraction)、 値札の符号奇偶 = [`#odd-coupling-sign-before-pricing`](../../claude-config/conventions/paper-audit.md#odd-coupling-sign-before-pricing)。
10. <a id="value-objection-defense-pass"></a>**AI の批判は、 「間違っている」 と「価値が無い」 に分けて処分する。** 価値への疑いには、 主題を変える前に、 新しい窓の AI (同じ model でもよい) に価値を守る側を受け持たせ、 著者が決める (正本 = [`value-defense.md`](value-defense.md))。

report 側の hygiene (hash-pinned reviewed_source / 行番号の有効範囲宣言 / findings の 3 状態 + 理由 tag / decision ledger の分離) は受け取る価値のある形式なので、 自分が review を書く側に回るときも踏襲する (§10 の記録規律と同じ)。

**第 2 ラウンド (同じ referee session に改訂稿を再査読させる) の finding triage (2026-09-08 追記)**: 受領した finding を 3 類に分ける — (a) **真** (前提検証で立つ、 原稿を直す) / (b) **誤読** (referee が脚注や規約を読み落とした反証。 例: 文献の規約を断った脚注を、 自分の規約で反証して ❌) / (c) **方針衝突の再提示** (第 1 ラウンドで著者判断済みの点を「一番弱い」 と再掲)。 (c) は finding でなく著者判断の再確認事項として ledger に「再提示」 と記録し、 本文は動かさない。 式 check は referee の script を起票側で再実行して同じ出力を得てから ✅ とする。 receipt = `review/rereview-<date>/receipt.md` に 3 類の仕分けと根拠 (2026-09-08 の研究 LaTeX project: 真 3 / 誤読 1 / 再提示 6)。

## <a id="definition-level-judge"></a>14. verify-to-learn の実測 kernel 追補 — 41 item campaign (2026-09) からの一般則

初回の本格 verify-to-learn (外部 2 論文 + 教科書応用の問い、 41 item = verified 31 / refuted 6 / unverified 4、 check 15 + foil 15。 実 instance は個人層の private 検証 repo) で、 §1-§9 に無かった kernel が 6 つ出た:

1. **定性判定は certificate、 量的値だけ solver** — 「間主観的か」 「極値か」 のような yes/no は、 局所 solver の最適値でなく、 **witness (非存在側は explicit dual certificate、 存在側は具体的構成) で判定**する。 solver に頼る量 (α の数値) と分け、 後者の外側 scan (状態 / 方向の格子) は evidence として confidence 境界に書く。 道具 = [`scripts/gpt_measurements.py`](../scripts/gpt_measurements.py)、 数値の recipe = [`scientific-computing.md#small-sdp-without-solver`](../../claude-config/conventions/scientific-computing.md#small-sdp-without-solver)。
2. **恒等式検査が見えない typo を正規化検査が拾う** — 定理の構成式に符号 typo があっても、 その定理が主張する恒等式 (domain 上の確率再現) は両符号で成立することがある (余分な項が domain 上で期待値 0)。 「構成が測定であること (Σ = 1、 PSD)」 を恒等式とは**別 item** で必ず検査する (統計だけを検査するとこの型の typo は見逃し、 Σ = 1 の sympy 検査なら捕まる)。
3. **有限次元の直観は無限次元で「supp → range」 に変わる** — 「共通下界なし ⇔ supp の交わり自明」 は有限次元では正しく、 無限次元では ran(a^{1/2}) の交わりに置き換わる (Cauchy–Schwarz + Douglas の易しい向き)。 supp は閉包なので、 値域が閉でない作用素の対で両者は食い違う。 反例は文献定理を引くより陽な構成で 🔧 化できることが多い。 無限次元版の item は有限次元 item と**別 tier**で扱い、 打ち切り (truncation) の数値を無限次元の evidence に使わない (compression の共通下界は元作用素の共通下界でない)。
4. **「問い」 の refuted と「論文の主張」 の refuted を集計で分ける** — 教科書側の問い (「この POVM は完全間主観的か」) が No に決着した item も ledger では refuted になる。 集計表と results の見出しで「論文の誤り N 件 / 問いの否定的決着 M 件」 と分けないと、 受け手が論文の誤り件数を誤読する。
5. **foil の前提も定理でなければならない** — 「decomposable な effect を使えば非 IS になるはず」 のような foil が、 実は定理でない前提に基づいていて UNEXPECTED PASS した (= foil が検査に歯が無いのではなく foil 自体が間違い)。 foil を書く時も「この壊し方で必ず落ちる」 の根拠を 1 行書く。 §3 の membership check の双子。
6. **証明の WLOG 分岐は機械で踏む** — LP が退化解 (λ, µ) = (1, 0) を返した瞬間に、 証明の「otherwise take λ = µ = ½」 が必要な分岐だと分かり、 その正当性 (max = 1 なら (½,½) も最大化点) を別 report 行で検査した。 「WLOG」 「明らかに」 の文は item 化して機械が通る経路にする。

第二の目 campaign (2 段階盲検、 無限次元 item 9 個、 62 分) で追加された kernel:

7. **定理の verdict は「読み」 ごとに出す** — 論文が未定義のまま使う語 (「supp」 = 閉値域か値域か) で定理の真偽が分かれるなら、 ledger の `readings` に読みを列挙し**各読みで 3 状態を別々に**書く (読みによって片方向の真偽が入れ替わることがある)。 そのときは「どの読みでも同値は成立しない」 のように全読みを並べた結論を書き、 一方の読みだけで refuted / verified と書かない (受け手が誤読する)。 論文自身の用法 (証明中の記号) が default 読みを決める。
8. **証明の gap と言明の偽を分けて閉じる** — 証明の 1 step が偽でも言明は真かもしれない (例: 射影束の meet は単調強極限と可換でない、 のような一般的な落とし穴を踏む step)。 「gap = item」 「言明 = 別 item」 「経由補題 = 別 item」 とし、 言明の反例は**証明が試みた構成が失敗する構造**を読んでから設計する。 反例の構成は outcome 数などで分岐することがある (例: 2 元は可換性で守られるが、 3 元以上では守られない)。
9. **打ち切りは反例を見せない — 機構の減衰 trend を anchor し、 plateau は未解決と書く** — 有限次元では定理が真なので truncation に反例は現れない。 check が固定できるのは (a) POVM 性・supp 重なりの exact な有限事実 (b) 共通下界の certified 上界 [‖a:b‖, 2‖a:b‖] が N とともに減衰すること、 まで。 減衰が plateau に入ったら「切断 artefact か数値か未解決」 と docstring に書き、 閾値を plateau に合わせて緩めない (= cell 埋め)。 **compression の罠**: 射影を切断空間に圧縮すると射影でなくなり (P_N(1−P_N) ≠ 0)、 補元と O(1) の偽の共通下界を持つ — 分解の方を切断する (圧縮のスペクトルを 1/2 で切った射影)。
10. **exact な有限主張でも double では certify できないことがある** — 正定値性の主張でも、 Gram 行列の λ_min が超指数減衰することがある (prolate 型、 N=16 で 1e-38 程度)。 float の固有値に 1e-12 閾値を当てると偽 FAIL になる。 → mpmath 100 桁で certify (丸め 1e-100 ≪ λ_min)。 「主張は真だが double では見えない」 を「主張が偽」 と読まない。
11. **solver 無しの sandwich = 並列和** — 最大共通下界ノルムは ‖a:b‖ ≤ max‖c‖ ≤ 2‖a:b‖ (a:b = (a⁻¹+b⁻¹)⁻¹ は共通下界、 任意の共通下界は c ≤ 2 a:b)。 SLSQP なしで証明付きの区間が出る、 [`scientific-computing.md#small-sdp-without-solver`](../../claude-config/conventions/scientific-computing.md#small-sdp-without-solver) 5。 固有値が 1e-8 を割る作用素は float の逆行列が壊れるので mpmath で。
12. **同じ note の heuristic を同 note の厳密事例で叩く** — 「離れていれば〜しない (plausibly)」 型の heuristic が、 同じ note の厳密結果と矛盾していた (並走 pass が指摘)。 heuristic を書く時は手元の exact case に当ててから書く。 正しい機構は、 見立てに使った量 (距離など) と別の量にあることがある。
13. **存在側の witness は明示構成で閉じる** — 共通元・共通下界の存在は、 解析的な構成 (例: 微分作用素と Stokes の定理で相殺を作る) で witness を与えて閉じ、 打ち切り数値はその構成が証明どおりに振る舞うかの anchor に留める。 構成が届かない一般の場合は unverified のまま残す (用途に不要なら深追いしない)。

同日の第二の目 campaign (新結果 1 件の盲検 → 攻撃、 6 item、 28 分) から 4 つ追加:

14. **連続主張の核心が有限次元の不等式なら、 それを機械 anchor にする** — 無限次元の証明に「打ち切り数値」 を evidence として付けると kernel 3 の罠 (compression の共通下界は元の共通下界でない) に落ちる。 代わりに証明の中で「任意の正作用素に対して成り立つ有限次元定理」 を切り出し、 それを打ち切り空間で solver の primal (feasibility 再検査済) と突合し、 極限で効く scaling と打ち切り収束を別行で検査する。 spec の「N_max を上げても〜か」 型の要求は有限 outcome では偽になり得るので、 連続主張の**有限 shadow を先に定式化**してから anchor を書く。 汎用 dual solver が緩い (≈ Tr X + Tr Y) 時は、 問題の構造から明示 dual を組む ([`scientific-computing.md#small-sdp-without-solver`](../../claude-config/conventions/scientific-computing.md#small-sdp-without-solver) 8)。
15. **独立な第二の目の価値は verdict の一致でなく方法の差** — 盲検 pass が元の証明と別の道具立てで同じ結論に達したことが独立性の傍証で、 一致した後の確信境界は「両証明が共有する暗黙前提」 (σ-加法族の取り方、 effect の有界性) を列挙して書く。 方法が同じで結論だけ一致した第二の目は §7 の「相関した agent の一致」 に近い。
16. **note 内の heuristic 文は同 note の厳密結果と突合する** — 「plausibly 〜しない」 型の見立てが、 同じ note の別 § で既に証明された事実と矛盾していた。 ledger item でない散文の見立ても、 反証 framing の pass では item 化して落としに行く (spec 外 id を足してよい)。 受領側はこの種の finding を並走 campaign へ申し送る (実測: 並走 pass が、 見立てと別の機構で証明する必要を先に知れた)。
17. **証明 note の省略は「埋まるか」 まで書く** — 攻撃 pass が「落ちない」 と判定した step でも、 一言で済まされた正当化 (可算稠密集合から全 vector への拡張 / 「Ĝ ≠ 0 ⇒ ĥ = 0」 は S′ で 1/Ĝ を掛けられない) は埋め方と出典 (定理番号) を ledger の note に残す。 「落ちない」 だけの verified は次の読者に同じ省略を読ませる。

**campaign 3 (sandbox 2 段階の第二の目) からの追補**:

18. **verdict に「証明が実際に使った仮定」 の棚卸しを添える** — statement の仮定と、 証明が本当に使った仮定 (可測性 / 第二可算 / σ-有限 / H の可分性 など) を分けて書く。 第二の目が別経路で閉じたとき、 両証明の仮定集合の**差**がそのまま「定理をどこまで弱められるか」 と「共有する暗黙前提」 の一覧になる (kernel 15 の続き)。 実測: 2 つの経路の一方は連続性を可測性まで落とす代わりに可分性を使い、 他方は連続性を本質的に使うが可分性を使わなかった — 「どちらが強い」 ではなく直交する。 ledger の note には「使った / 使わなかった」 を両方書く (spec が候補に挙げた追加仮定が、 どちらの経路でも不要と分かることもある)。 棚卸しには、 (a) 結合定数など定数の符号と 0 でないこと、 (b) 命題が既に在る記号を「:=」 で定義し直しているときの、 2 つの定義が同じ対象であること、 も入れる。 どちらも証明の中では段に見えないので、 正・単射・可逆を言う結論と、 後の命題がどちらの定義を使うかから逆にたどる (実測)。
19. **「同じ証明で一般化できる」 は局所 compact 性の暗黙使用を疑う** — ℝⁿ / ℂ で書かれた証明を一般の可分距離空間へ字面通り運ぶとき、 (a) 「有界 ⇒ μ-有限」 (b) 「有界集合上の一様連続性・sup の達成」 の 2 つは proper (有界閉 = compact) な空間の性質で、 一般には偽 (反例: 離散 ℕ + 数え上げ測度)。 「同じ証明で」 は verified と書かず、 転写の gap を item 化して修復 or 仮定 (proper) を明記する (実測: 転写に gap があり、 `readings` で ℝⁿ と一般の空間を分けた)。
20. **singleton 主張の solver 無し anchor = Dykstra 射影の一致検査 (heuristic と明記)** — 「JM(A,A) が 1 点」 型の主張は、 周辺条件 (affine 空間、 射影は閉形式) と PSD cone への交互射影 (Boyle–Dykstra) で、 ランダム start から canonical に落ちるかで叩ける。 落ちなければ非 canonical joint の存在 (foil: 平行 pair を挿入すると即座に落ちなくなる、 明示 joint = pair 内の label ランダム化)。 落ちても証明ではない (有限回・certificate なし) — ledger は 👁 のまま、 results に「heuristic」 と書く。 証明級の有限 witness は rank-one 有限 outcome なら pair ごとの値域交叉 (dim = rk a + rk b − rk[a|b] = 0)。 厳密 anchor は SDP (JM(A,A) 上の線形汎函数の最大化) で、 solver の使える環境で置換する。 道具 = `gpt_measurements.py` の `dykstra_self_joint` / `split_rank_one_effect` / `parallel_pair_joint`。
21. **note の定数・係数も item にして数値で叩く** — 証明 note の副次主張の係数は結論に効かないので誰も検算しない。 基底を 10 行ほど取った数値で、 係数の取り違えが出た。 結論不変でも、 その note が他 item の根拠なら「修正推奨」 の finding として ledger に残す (kernel 16 の heuristic 文、 kernel 17 の省略と同じ「散文の穴」 の第 3 型 = 定数)。

spec 側の教訓 (= 起票者向け): 環境の道具の欠落 (SDP solver 不在) と代替 (linprog / 手計算) を spec に書いておくと worker が最初の 1 時間を tooling に溶かさない (実測は約 1.5 時間 = 全体の 1/4)。 起票者の仮説を deny list で隔離した結果、 worker は問いに対して論文にない証明を出した — 独立性は verdict だけでなく **新規結果**も生む。

**並列 sub-worker + 2 段階第二の目の campaign (宇宙論の波動関数・時間平均の主張) からの追補** (道具 = [`scripts/cosmological_wavefunction.py`](../scripts/cosmological_wavefunction.py) / [`scripts/keldysh_oscillator_toy.py`](../scripts/keldysh_oscillator_toy.py)):

22. <a id="scheme-free-configuration"></a>**展開係数の 2 次の主張は、 scheme の自由度が無い配置で叩く** — 「slow roll の 2 次まで有効」 のような係数の主張は、 冪則インフレーション (ε 一定・η = 0) で確かめる。 そこでは aH·τ と Hankel 指数が厳密に決まり、 閉形式が on-shell 作用と厳密に一致するので、 ε² の係数に読みの余地が残らない。 η を含む 2 次係数は一般の slow roll で scheme 依存なので、 不一致は unverified に留める。 印字係数が合わないときは、 式の書き方を 1 箇所変えた版を同じ抽出器に通して印字値が出るかを見る — 出れば誤りの出所の候補で、 check に**陽性対照**として入れると抽出器の歯も同時に示せる (実測)。
23. <a id="dominant-region-validity"></a>**閉じた形の係数は、 積分を支配する領域で被積分関数の近似が成り立つかを先に見る** — 超ホライズン形 (kτ ≪ 1) の被積分関数で積分し、 同じ文で「上端 kτ ∼ 1 が支配的」 と書かれていたら、 支配領域で近似が破れている。 支配領域を数値で特定し、 厳密な mode 関数で係数を出し直す。 係数が cut の形に依存するときは、 対象が cut を指定しているかを確かめる (指定があればその cut で判定、 無ければ判定不能)。 対象自身が「≈」 と近似を明記している場合、 厳密値との差は refuted ではなく読みの割れとして unverified に置く (実測: 第二の目の攻撃でこの理由により refuted を下げた)。
24. <a id="gaussian-mode-measure"></a>**複素 Fourier mode の Gaussian 状態は、 測度の係数を自由にしたまま trace・purity・covariance を同時に課す** — ∫d²X の係数 (dζ_q dζ_{−q} → dRe dIm の Jacobian は 2)、 ρ の前因子、 交差項の係数、 Wigner 関数の指数の 1/V と 1/(2V) は、 一つずつ見るとそれぞれ別の規約で説明できてしまう。 三つを同時に課すと「どの単一の読みでも吸収できない定数」 として出る。 covariance は ρ から演算子モーメント (π は Wigner 変換の kernel から読む) で直接求め、 Wigner 関数の印字形から逆算しない。 観測量の共分散から組んだ Gaussian の「有効状態」 は det M ≥ 1/4 のときだけ密度行列になる (C ≥ 0、 purity ≤ 1) — 有効状態を coherence の指標に使う主張ではこの条件を確かめる。
25. <a id="momentum-frame-reading"></a>**時間平均した観測量の主張は、 共役運動量の規約を読みとして列挙する** — 作用に時間の全微分 d/dt(−B(t)ζ²) を足すと、 共役運動量は π → π − 2B(t)ζ とずれる。 各時刻の Wronskian (等時交換関係) は変わらないが、 時間平均は B(t) の時間依存を混ぜるので、 平均した交換関係と det M̄ は規約ごとに別の値を取り、 差は ζ が凍結した超ホライズンでも小さくならない。 対象が平均する π を明示していなければ、 境界項なしの π と、 同じ対象が他所 (波動関数係数・運動量の相関) で使う境界項込みの π の両方で確かめ、 割れたら unverified (実測: 片方の規約だけで verified になっていた item を、 第二の目が共有前提の棚卸しから崩した)。
26. <a id="sign-factor-toy-model"></a>**符号・因子 2・共役の主張は、 両辺を独立に計算できる小さな模型で固定する** — in-in の +− 振幅と波動関数係数の関係、 purity の欠損が実自由度あたり 2 Re F₊₋ か複素 mode で 4 Re F₊₋ か、 opposite-branch の vertex の符号は、 連続極限の計算では隠れる。 3 振動子 (時間依存周波数 + 3 次結合) なら Schrödinger 方程式の厳密発展と Fock 行列で両辺が出る。 有限格子に移すと系の脚が 2 本の追加項が出て格子サイズとともに消える — 無限体積の主張と比べる前にその項を分ける (実測)。 限界: 微分結合なし・超ホライズン階層なし (retarded ≪ Wightman を前提にする主張は叩けない)。 **引用先の規約と対象内の定義の衝突も読む** — 例: 引用した Keldysh 文献の G に付く −i が対象の定義 (相関関数) には無いと、 符号の不一致は誤りでなく規約の衝突になりうる。 その場合も規約に依らない部分 (「+ c.c.」 から来る因子 2 など) は独立に判定できる。

### <a id="state-discrimination-certificates"></a>状態識別・凸錐の検証で再利用する certificate

- **下界と等号条件を別々に導く**: 差を正作用素の積の trace の和に分解し、各項が 0 になる support 条件を取る。最小の対角例で max/min の交換を foil にする。偏った prior、ゼロ固有空間、常に同じ答えを返す最適測定も踏む。
- **双対が見るのは閉包**: 分離定理・最小分解の達成・compact base を使った箇所に閉性の仮定を対応させる。欠ける場合は literal な錐と閉包の読みを分ける。端点だけで値が 0/1 の線形汎関数と、全状態上で [0,1] に入る effect も区別する。
- **座標と量化を固定する**: 確率保存の座標変換でも ambient norm は変わり得る。固定埋め込みの性質 B(f) と ∃f[A(f)∧B(f)] を区別し、状態 inclusion A を独立に確認する。補助系の追加は座標変更ではなく対象 model の変更。

数式・証明・反例の一般形の正本 = [state-discrimination.md](../docs/state-discrimination.md)、実装 = [state_discrimination.py](../scripts/state_discrimination.py)。同 library は全状態錐への membership を標本だけから主張しない。論文を特定する判定・出典番号は private campaign の台帳に残す。

## <a id="campaign-tooling"></a>15. Verify-to-learn campaign の運用 kernel — ledger・2 段階第二の目・繰り越し・機械 gate (2026-09)

初回 campaign (外部論文 2 本、41 item、64 分、別 session worker) とその retro から。 **一般則はここ、 instance (campaign dir・check script・finding) は private repo に残置**。 道具の実体は層1 `scripts/`。

**A. ledger schema (1 item 1 entry、 3 状態)**: `id` / `source` (bibtex key + 論文内 label) / `statement` / `class` (machine | prose) / `tier` (🔧 | 👁 | 📄、 [§4](#verification-tier)) / `status` (verified | refuted | unverified、 [§5](#claim-states)) / `check` + foil の path / `readings` (読み多義の列挙、 [§6](#verify-to-learn)) / `note` / **`novel_to_requester`** (受領側記入、 [§8](#efficacy-proxy-receiver-side)) / **`second_eye`** (👁 が別 pass で閉じたら `"done <date> <where>"`)。 YAML の list で、 `- id:` を entry 先頭 key に (= 物理行数と parse 数を突合する gate に掛かる)。 状態の集計は機械 (`grep -c "status: unverified"`) で入口にする。

**B. 検証サイクルは未検証主張を生産する — 繰り越し台帳で「消えない・溜まらない」**: 自前導出 (👁) は machine anchor を持たないので、 campaign は verified と同時に「次に検証すべき主張」 を産む (初回: 13/41 が 👁、 うち 1 件は論文にない新結果)。 同 campaign 内で閉じようとすると再帰し、 放置すると消える。 → **`carryover.yaml` (生成物) = 全 campaign の 👁 ∧ 未 refuted ∧ `second_eye` 無し を集約し、 次 campaign の spec の C 群はここから引く**。 閉じたら元 ledger に `second_eye` を書いて消灯 (台帳は再生成)。 道具 = `scripts/verification-campaign-report.py --carryover --write`。

**C. 新結果の第二の目は 2 段階 (盲検 → 攻撃)**: 検証 pass 自身が出した新結果 (= 論文にない主張) を検証するとき、 第二の目に元の証明を先に読ませると同じ盲点を継ぐ ([§7](#independent-second-eye))。 → **stage 1 = statement だけ渡して自力導出、 commit してから stage 2 = 元の証明を開いて「落とせ」**。 stage 1 の commit が stage 2 より前にあることを rubric に入れる (= 盲検の証拠は git にある)。 spec には期待 verdict も「要注意 step」 も書かない ([`cold-eyes-isolation.md#spec-leakage`](cold-eyes-isolation.md#spec-leakage))。 cross-vendor pass ([§7 cross-vendor](#cross-vendor-red-team)) は同じ statement を別ベンダーに並走させ、 受領側が突合する。

**C′. 実測 (n=1、同日)**: 2 段階第二の目の worker が「deny list の file は開いていないが、 **auto-load 文脈** (個人層の projects 一覧 + 層1 kernel 追補) に verdict の方向が書かれていた」 と自己申告 — 証明の中身は盲検 (別経路の証明が出た)、 verdict は盲検でない。 → **検証 pass が産んだ新結果の第二の目は sandbox 方式** ([`cold-eyes-isolation.md#sealed-sandbox`](cold-eyes-isolation.md#sealed-sandbox)、 汚染経路 1 = cwd 祖先の CLAUDE.md は deny list で塞げない) + **進行中 campaign の verdict を projects 一覧・層1 追補に書かない** (書くのは受領・突合後)。 この経路は vendor でなく起動場所で開く: 入口の AGENTS.md が repo の CLAUDE.md・SESSION.md を読ませる形なら、 別ベンダーでも repo の中で起動した pass は同じ auto-load の口を持つ (実測: 初めの別ベンダー pass は、 入口が個人層 CLAUDE.md を読まない形でこの経路を持たなかった。 入口の形が変わった後、 掲示板経由で repo の中に起動した別ベンダーの受け手は CLAUDE.md・SESSION.md を読んだと申告した = [`cold-eyes-isolation.md`](cold-eyes-isolation.md#contamination-channels) (a))。 **n=2 (同日、 並走 worker)**: 許可 file に入れた層1 library の docstring 1 行 (前 campaign の finding を要約した「無限次元では ran(a^{1/2}) 交わりが判定条件」) が方向の示唆になった、 と worker が申告。 → **許可 file の docstring / README にも前 campaign の verdict を書かない** (書くなら受領後、 かつ第二の目の対象と分離)。 = 「深い知見を層1 に hoist する」 と「第二の目の盲検」 は同じ file を取り合う。 時間順で解く: hoist は受領・突合の**後**。

**D. 外部論文の検証読みでは sandbox でなく deny list で隔離が足りる** (= verdict が事前に存在しない場合に限る、 C′ 参照): 自著の盲検 ([`cold-eyes-isolation.md`](cold-eyes-isolation.md)) と違い、 汚染源は「起票者の仮説」 だけ。 spec に verdict を書かない + 起票者の note を deny list に入れる、 で実測は汚染 grep 0 hit、 worker は起票者の知らない結果を出した (n=1)。 再訪 trigger = 受領後の汚染 grep で hit。 **並走 worker は campaign dir を分ける** (= 同 repo の ledger / results の file race、 [`multi-session-coordination.md#file-path-race`](../../claude-config/conventions/multi-session-coordination.md#file-path-race))。

**E. 「item ごとに commit」 は機械 gate にする**: 散文規律は cold worker に効かず (41 item / 2 commit)、 desktop client では hook 出力が model に届かないことがある (2026-09-11: 少なくとも一部は root 限定の `disableAllHooks` が原因 = claude-config `conventions/hook-authoring.md#disableallhooks-kill-switch`) — **git の exit code は全 surface で確実に効く**。 → pre-commit で「1 commit の追加 entry ≤ N」 を refuse、 escape は env + 台帳隣の hygiene log に記録 (隠れない)。 道具 = `scripts/ledger-commit-cadence-gate.py` (repo 側は hooks/pre-commit から呼ぶ shim)。 output-cap 死 ([`output-cap-death-loop.md`](../../claude-config/conventions/output-cap-death-loop.md) 予防 3) の機械化。

**F. stats は git から、 efficacy proxy は受領側から** ([§8](#efficacy-proxy-receiver-side)): 所要 = 最初の commit → results.md 初出、 entries/commit、 👁 残、 novel_to_requester 数を `scripts/verification-campaign-report.py <dir> --write` が results.md の AUTO block に焼く。 自己申告の数字を results に書かせない。**生成物自身を commit した瞬間に commit 数が +1 stale になる自己参照を除く**ため、campaign work commit 数は AUTO block だけの refresh commit を除外し、`--write` 前に substantive な campaign dirty change があれば次の 1 commit を先取りして数える (selftest で write → commit → 再集計の不変性を固定)。同じ理由で AUTO block に実行日などの wall-clock 値を入れない — campaign 内容が不変なら翌日の rerun も byte-identical でなければならない。

**G. 受領手順 (起票側)**: 汚染 grep → 主要 finding の独立再実装 (受け手は worker の script を走らせない、 [§7](#independent-second-eye)) → refuted / 新結果に `novel_to_requester` 記入 → stats + carryover 再生成 → 完了 marker consume → 下流 (教科書 / 論文 note) へ verdict 反映 → retro → **昇格 station (L)**。board-native な依頼では [受領経路の接続規則](verification-cycle-ops.md#board-receipt-boundary) に従う。他者論文の誤り finding は default 非公開のまま ([§6](#verify-to-learn))、 著者報告は人間の判断。 受領側の独立再実装 script は campaign dir の `receipt/` に置く (worker の `checks/` と分離 = 「受け手は worker の script を走らせない」 の file 配置、 2026-09)。

<a id="cross-vendor-scope-not-bound-by-spec"></a>**H. 別ベンダー pass の scope は spec だけでは縛れない (実測)**: 「書くのは自分の campaign dir だけ、 promote は受領側」 と spec に書いても、 受け手の AGENTS 既定 (= 確定知見は owning project へ昇格) が勝ち、 別ベンダー worker が層1 library・規約・文献 SoT・repo の DESIGN へ直接 commit した。 中身は review で健全と判明し採用したが、 (i) 受領側が突合する前に SoT が動く (ii) 別 campaign の決着で即 stale になる (実測: 文献 note の「unverified」 が同夜 refuted に)。 → cross-vendor spec には **「promote 禁止、 提案は results.md に書く」 を AGENTS 既定より強い language で明記** し、 board の claim event を受領側が監視、 昇格は受領・突合の後に受領側が行う (C′ の「hoist は受領後」 と同じ時間順)。 repo の一般の規則 (「SESSION は進行に応じて更新」 など) も同じく spec の「自分の dir だけ」 より強く働く = 書かない file は手順書に名指す ([`cold-eyes-isolation.md#board-blind-receiver-scope`](cold-eyes-isolation.md#board-blind-receiver-scope))。

<a id="cross-vendor-repo-copy"></a>**H′. 別ベンダー pass を repo の写しで走らせるとき (sandbox を切らない非盲検の pass、 実測 3 点を 1 回で)**:
1. 写しを `git clone` で作ったら、 渡す前に `git remote remove origin`。 remote が手元の checkout を指したままだと、 (a) worker が検証対象より新しい版を fetch し、 2 つの版を判定してしまう (b) worker 側の完了 gate のうち「remote があれば HEAD と remote の先頭を比べ、 違えば push を求める」 種類が終了を 1 回差し戻すことがある。 push 禁止の仕事では満たせない条件なので worker は満たせない理由を述べて終わるが、 差し戻しの前に出した結果の要約が画面から流れて見えなくなる (層1 [`codex/hooks/session_touch.py`](../../claude-config/codex/hooks/session_touch.py) は、 remote が 0 本か、 push 先が手元の作業ツリーの checkout 中の branch で git が push を拒むときは比べない。 remote が GitHub などを指す写しでは差し戻す)。
2. 検証する commit を依頼の本文 (要約か完了条件) に書く。 結果を本体に持ち込む前に、 行き先に同じ名前の file が無いかを見る (共同研究の相手側が同じ検証を走らせて同名の回答 file を置いていることがある。 確かめずに checkout すると index の上で上書きする)。
3. model と推論量は、 所有者への説明でなく、 窓に貼る文面そのものに書く (文面に無いと、 窓にたまたま入っていた model で走り、 途中からやり直しになる)。

**I. 新結果の第二の目は sandbox を 1 コマンドで切る**: [`cold-eyes-isolation.md#sealed-sandbox`](cold-eyes-isolation.md#sealed-sandbox) の recipe を層1 [`scripts/make-review-sandbox.py`](../scripts/make-review-sandbox.py) (`create <slug> --spec … --include …` / 受領 `collect <slug> --into <campaign dir>`) にした。 `~/Claude` 配下を root にすると refuse (= 祖先 CLAUDE.md の auto-load を構造で断つ)。 C′ の n=2 が動機: 「安い方の選択肢が隔離されている」 状態にしないと deny list に流れる。 切った後の起こし方も同じ recipe が持ち、 `create` が最後に印字する (本人の app の一覧に出る窓 = [`#visible-judge-window`](cold-eyes-isolation.md#visible-judge-window))。

**J. hoist は受領側 1 session が直列に、 worker の書込みは自 dir に閉じる (機械 gate)**: 2 周目で 3 session (worker 2 + 別ベンダー) が同じ層1 file へ同時に hoist し、 受領側自身の file 単位 `git add` が他 session の未 commit hunk を 3 回巻き込んだ (HEAD に番号重複、 作業ツリーで selftest FAIL、 解消に cross-session 4 往復)。 → **worker spec に `export CAMPAIGN_WORKER_DIR=campaigns/<dir>` を必須行**とし、 [`scripts/ledger-commit-cadence-gate.py`](../scripts/ledger-commit-cadence-gate.py) `--worker-scope-env` がその dir 外の staged path を refuse。 受領側は `-a` / `-A` を使わず path 指定で add。 層1・文献 SoT・DESIGN への昇格は受領・突合後に**受領側 1 session だけ**が行う (H の別ベンダー、 C′ の時間順と同じ結論を機械で)。

**K. foil の exit 契約 + runner**: 4 campaign で foil の exit 規約が 3 通りに割れ (「検出したら exit 1」 / 「検出したら exit 0」 / assert で落とす)、 受領側の手書き loop の `$?` 取り違えが「foil に歯が無い」 の偽 finding を出した (再走で救済)。 → 契約 = **foil は check のテスト**: 壊した入力を check が弾いたら `FOIL-TEETH` を出力して exit 0、 弾かなければ `FOIL-BROKEN` で exit 1。 受領・完了時は [`scripts/verification-campaign-report.py`](../scripts/verification-campaign-report.py) `<dir> --run --write` が check (exit 0 期待) と foil (契約) を timeout 付きで走らせて AUTO block に焼く (legacy foil は語句で分類し `legacy` と表示)。 検査する側の道具も selftest を持つ (= 計測器の foil)。

**L. 昇格 station (受領 → retro の後、 終端は `hoisted`)**: worker が産んだ script・note・判断を捨てず、 再利用可能な関数は層1 library、 kernel は層1 規約、 文献 verdict は refs、 判断は DESIGN へ上げ、 retro front matter `hoist:` に記録するまで `--surface` が 📤 で押す。 手順と理由 = [`verification-cycle-ops.md#hoist-station`](verification-cycle-ops.md#hoist-station) (2026-09-06 owner 指示「作った script も含めて知見をできるだけ上層に、 毎度」)。

**G′. worker の repo 状態の自己報告は信じない**: 「あなたの hunk が残っている」 「私の 1 文があなたの commit に入った」 はどちらも事実と違った (2 周目)。 受領側は `git status` / `git show --stat` / `--run` で見る。 自己報告が正しいのは finding の中身 (数学) で、 それも独立再実装で確かめる ([§7](#independent-second-eye))。

<a id="campaign-rerun-lifecycle"></a>**再実行と版の境界**: 版を固定し、版間で番号が変わるときは item id を保ったまま source ごとの番号を併記する。出版版だけにある追加段落も独立 item にする。worker が受領側の field を書くことと、受領後にその field が存在することは別問題。runner は既存の `novel_to_requester` / `second_eye` を保ち、worker 完了時だけ必要なら `--worker` で未記入を検査する。機械検査を rerun しても受領 metadata を削除しない。

**K の失敗伝播**: standard foil は行頭の成功 marker **かつ exit 0** が必要で、失敗 marker との共存は失敗。marker のない crash を「歯がある」と推定しない。reporter の `--run` は失敗・不明・timeout を非ゼロ exit にし、`--write` 時も診断を保存した上で失敗を返す。caller の shell loop も `set -e` 等で終了値を伝播させる (一般則 = [batch-text-edits.md](../../claude-config/conventions/batch-text-edits.md))。成功数とは別に、campaign ごとの期待 item/check/foil inventory を検査する。

**M. 1 campaign 内の並列 sub-worker**: 論文を群に分け、 background の sub-worker (同 model・別 context・互いの file を読まない) に `notes/<群>-items.yaml` と check/foil を書かせ、 git は primary だけが触る (file race と cadence gate を 1 本に集める)。 primary は統合の前に sub-worker の check/foil を全部走らせ、 見出しの数値は自分で導き直してから、 cadence gate の枠内で統合する。 統合は raw text を保つ道具で ([`scripts/verification-ledger-tools.py`](../scripts/verification-ledger-tools.py) `merge`): 手書きの YAML dump が plain scalar の後に文書終端 `...` を出して台帳が黙って切れた (実測)。 式目録から item への対応表は同 `coverage` (「(4.7a,b)」 型・範囲表記を展開、 目録から落ちた番号は `--extra`)。 background agent はネットワーク切断や watchdog で止まるので、 brief に「item ごとに file へ書き足す」「1 応答 1 file」 を書いておくと、 同じ agent への message で再開して失うものが無い (実測: 複数回・複数本同時の停止から全件回収)。 同 model の sub-worker は互いに独立な第二の目ではない ([§7](#independent-second-eye)) — 並列化は速度の手段で、 検証の独立性は C の 2 段階 pass が担う。

**N. 2 段階第二の目の 2 段目は、 判定を上げるより下げる方向で効く**: stage 1 (盲検) が worker の refuted に一致したうえで、 stage 2 (worker の check を開いて攻撃) が (i) 対象が「≈」「∼」 と近似や丸めを明記している refuted を読みの割れとして unverified に下げ、 (ii) worker と stage 1 が**共有していた前提**を棚卸しして verified を崩し、 (iii) 台帳の文言が check より強い箇所を指摘した (実測)。 ∴ stage 2 の brief には「共有前提の列挙」 を必須項目にし、 受領側は下げられた item の `status_history` を台帳に残す (判定を上書きしない)。 同じ repo で盲検 pass を走らせるときは commit 件名も汚染経路になる ([`cold-eyes-isolation.md#contamination-channels`](cold-eyes-isolation.md#contamination-channels) (e))。

**正直な限界**: A-H は n=1〜2 (2 campaign + retro 2 回)。 I-K は 2 周目の事故からの機械化で、 効果は 3 周目で見る。 efficacy proxy は傾向指標。 cadence gate は「entries per commit」 しか見ない (時間・token は git に無い)。

## <a id="referee-side-kernels"></a>17. 盲検 reviewer 側の道具と kernel — sandbox review の受領後に reviewer session が hoist したもの (2026-09)

§12 は report を**受け取る側**の規律。 本節は sandbox で report を**書いた側** (= 別 session の reviewer) が、 受領後に owner の指示「知見を上層へ、 script も残す」 で hoist したもの (起源 = 2026-09、 private paper repo の 2 回目 blind review。 実 instance = 原稿・reviewer scratch 11 本・promotion note は private repo、 ここには一般化した道具と kernel だけ)。

**道具** (`scripts/`、 NumPy/SciPy のみ — `one_loop_pole.py` だけ sympy、 各 `--selftest`):

| 道具 | 何を機械化するか | 規律の正本 |
|---|---|---|
| [`hpd-credible-level.py`](../scripts/hpd-credible-level.py) | 観測論文の author repo の公開 chain (`.txt/.paramnames/.ranges`) から、 模型の点 / $\gamma$ 軌跡の各点が到達する最小 HPD 等高線 (信用水準) を境界反射 KDE で出す。 帯域 sweep (×0.7 / ×1.5)・Gaussian 近似の照合・2 dof $\Delta\chi^2$ を並記。 尾 (99% より外) の値は `--side-by-side` = 帯域 3 つ・標本の半分ずつ・GetDist を横に並べ、 重みで数えた分解能と、 軌跡ごとの最小を出す | tail を 0.01% 刻みで引用しない = [`paper-audit.md#box-test-vs-joint-posterior`](../../claude-config/conventions/paper-audit.md#box-test-vs-joint-posterior) |
| [`svg-contour-extract.py`](../scripts/svg-contour-extract.py) | chain が非公開の等高線を図 (`pdftocairo -svg`) の path から復元。 `<g>` と element の `matrix()` を合成し、 同じ図にある**公開等高線の bbox で affine を自己較正**、 2 本目で残差、 点内判定と固定 $y$ の隙間 | 精度は線幅 ≈ 0.001 / 距離は物理軸で = [`scientific-computing.md#figure-vector-extraction`](../../claude-config/conventions/scientific-computing.md#figure-vector-extraction) / [`#contour-distance-axis`](../../claude-config/conventions/scientific-computing.md#contour-distance-axis) |
| [`floquet-monodromy.py`](../scripts/floquet-monodromy.py) | Mathieu / gauge kinetic-function / conformal 再スケーリングの質量項の Floquet 指数を、 event で周期を取った**厳密**周期背景上の monodromy で。 selftest = 第 1 帯 $\mu=q/2$、 $a=0$ の縁 $q\simeq0.91$、 $k=0$ の marginality と線形化背景の偽成長 | [`scientific-computing.md#floquet-exact-background`](../../claude-config/conventions/scientific-computing.md#floquet-exact-background) |
| [`nstar-fixed-point.py`](../scripts/nstar-fixed-point.py) (2026-09-08、 第 3 回で 2 例目) | 「$T_\text{rh}$ → $N_*$ → $(n_s,r)$」 の chain を定義から: entropy 保存の定数 (61.49 for $H_0=67.4$)、 $A_s$ から $V_0$、 質量を rate に feedback する fixed point、 厳密背景の 2 次 Hubble-flow (Stewart–Lyth) の $(n_s,r)$、 parameter scan と 2 history の「固定 $r$ の $\Delta n_s$ / 固定 $n_s$ の $r$ 比」。 selftest = 定数・$\epsilon_V=1$ vs $\epsilon_H=1$ の終点・瞬時 vs 摂動の順序・LO と 2 次の一致 | [`paper-audit.md#threshold-is-not-regime-onset`](../../claude-config/conventions/paper-audit.md#threshold-is-not-regime-onset) (d)(e) |
| [`expanding-mode-growth.py`](../scripts/expanding-mode-growth.py) (同上) | 膨張背景 (slow roll → 振動) 上の線形 mode 成長を、 **真空を置く時刻** (`--start end|eps_V=1|x=<v>`) と sub-horizon 条件 (`--kmin`) を引数にして数振動ごとに $\max_k\ln n_k$ で出す。 selftest = 厳密 $\epsilon_H=1$ の終点、 結合 0 で成長なし、 結合単調 | [`scientific-computing.md#onset-is-eps-H-one`](../../claude-config/conventions/scientific-computing.md#onset-is-eps-H-one) |
| [`one_loop_pole.py`](../scripts/one_loop_pole.py) (2026-09-11、 第 4 回) | 印字された Feynman 則から 1-loop の 2 点関数・tadpole・混合振幅の $1/\epsilon$ 極を再計算する (2 propagator まで、 大運動量展開 + 共変平均、 厳密有理数、 Float 拒否)。 selftest = 単項式 rank 0–3 と Feynman parameter の閉形式、 QED 真空偏極 $\tfrac43(q^2\eta^{\mu\nu}-q^\mu q^\nu)$ | [`scientific-computing.md#exact-rational-pipelines`](../../claude-config/conventions/scientific-computing.md#exact-rational-pipelines) |
| [`dirac_algebra.py`](../scripts/dirac_algebra.py) (同上) | mostly-plus の $\gamma$・$\gamma_5$・$\varepsilon$・$\sigma$・trace 恒等式と軸性 torsion の辞書 ($S_dS^d=-6K_{abc}K^{abc}$ は Lorentzian、 Euclidean では符号が変わる) を全部 assert する | 辞書は 1 つの signature で訳す (下の kernel 10・12 の前提) |
| [`heat_kernel_a4.py`](../scripts/heat_kernel_a4.py) (同上) | 任意の $E,\Omega$ から Gilkey の $a_4$ を不変量 fit で出し、 種ごとに $1/\epsilon$ 極へ写す。 Dirac + 軸性ベクトル (一般 $\eta$)・QED・scalar を内蔵。 selftest = Vassilevich Table 1 の spin ½、 Dirac 真空エネルギーの符号、 log $m^2R$、 QED $Z_3$ (いずれも全体反転で落ちる) | 全体符号の外部 anchor = [`paper-audit.md#absolute-sign-external-anchor`](../../claude-config/conventions/paper-audit.md#absolute-sign-external-anchor)、 下の kernel 12 |
| [`check-rename-purity.py`](../scripts/check-rename-purity.py) (2026-09-12、 第 6 回) | 「機械的な置換だけ」 と主張する改稿の純粋性を、 new→old の**逆写像**を後版に当てて前版と diff することで検査する (= 畳まれずに残った行だけが非機械変更)。 旧綴りの残存 (orphan) を comment 内まで走査、 変更行の前後行番号を hunk 単位で列挙、 `--strict` で gate。 selftest = renamed 行の中に仕込んだ符号反転が残差に出ること (foil) | 下の kernel 17 |
| [`compare-tex-builds.py`](../scripts/compare-tex-builds.py) (同上) | 2 版の組版 gate: log の**折返しを復元**してから error / 未定義参照 / overfull を数えて後版の新規発生だけを名指し、 `.aux` の label→(番号, 頁) 写像の drift を出し、 配布 PDF を自分の build が再現するかを抽出 text で証明し、 build の道具を入れ替えた前後の頁画像の一致を見る (`--pixels`)。 selftest = 79 桁で折れた overfull が復元されること (foil)、 頁数同一で頁割りだけ動いた `.aux` 対 | 下の kernel 18・19、 [`edit-intent-record.md#build-gate`](edit-intent-record.md#build-gate) |
| [`pdf-locator-grep.py`](../scripts/pdf-locator-grep.py) | PDF の text 層を頁つきの regex で引いて頁と式番号を固定し (kernel 23)、 頁の印つき全文 (`--dump`)・頁の PNG (`--render`)・頁の矩形を拡大した PNG (`--crop`) を、 既存の file を置き換えずに書く。 写しの表紙などで印刷の頁と PDF の頁がずれるときは `--page-offset` で両方の番号を出し、 記録した写しかは `--sha256` で照らしてから読む。 selftest = 2 頁目だけの hit、 既存 file と入力 PDF への書き込みの拒否、 印刷の頁番号での描画と切り出しの大きさ、 sha256 の不一致で止まること | 下の kernel 23・24 |
| 同 `--phrase` | 引いた文のある頁を、 改行・行末のハイフン・合字を均して探し、 句ごとに頁を 1 行で出す (頁を記憶から書かない = 下の kernel 27)。 selftest = 行をまたぐ句が正規表現では落ち、 この形では当たること | 下の kernel 27 |
| [`check-paraphrase-places.py`](../../claude-config/scripts/check-paraphrase-places.py) (claude-config) | 要約で引いた文書の場所の印を確かめる: 探す語を URL か手元の file の頁に当てて頁を出し (原物は保存しない)、 別の頁にも在る語・印の無い要約・表に無い印・使っていない印を並べる。 selftest = 合字と行末のハイフン、 無い語 (陰性対照)、 2 つの頁に在る語 | 下の kernel 25 の [`#paraphrase-with-place`](#paraphrase-with-place) |
| [`measure-pdf-layout.py`](../../claude-config/scripts/measure-pdf-layout.py) `--overhang` (claude-config) | log の無い PDF で、 本文の枠を越える行・語間の開きすぎた行・番号だけの行の式番号を、 位置つきで数える。 枠は PDF 自身から取る | 数は目安 = claude-config [`latex.md#overhang-without-log`](../../claude-config/conventions/latex.md#overhang-without-log) |
| [`gaussian_exponent.py`](../scripts/gaussian_exponent.py) | 指数を関数として渡すと、 評価だけから定数・勾配・Hessian・鞍点・前係数 (平方根の枝つき) と、 一部の変数を積分した後の形を出す = 平方完成を何段も印字した付録を、 印字の順に追わずに照合する。 2 次でない指数と発散する積分は断る | 印字の順を追う検算は印字の誤りも追う = [`scientific-computing.md#verify-independent-derivation`](../../claude-config/conventions/scientific-computing.md#verify-independent-derivation) |
| [`helicity_bilinears.py`](../scripts/helicity_bilinears.py) | 与えた運動量で、 明示のスピノルから 2 つのカレントの縮約を 16 通りのヘリシティで出す (前方・高エネルギーの極限とヘリシティ反転の大きさの照合)。 selftest = スピンの和を跡 (trace) と閉じた式の 2 通りと照合 | 位相は規約に依る = 絶対値で比べるか、 文献の 2 成分を渡す |
| [`yukawa_eikonal.py`](../scripts/yukawa_eikonal.py) | 質量のある粒子 1 種の交換の eikonal の和を、 次数ごと・全次数で出し、 途中の次数で切ったときのずれを実部・虚部・絶対値に分けて印字する。 selftest = 積分の既知の値、 光学定理、 角度分布からの弾性断面積 | 全次数の主張の範囲 = claude-config [`paper-audit.md#all-orders-scope`](../../claude-config/conventions/paper-audit.md#all-orders-scope) |
| [`fetch-literature.py`](../scripts/fetch-literature.py) | 依頼が名指した一覧 (arXiv id か URL) を新しい dir に取り、 1 件ごとに URL・版の固定・HTTP の状態・`%PDF-` の印・大きさ・sha256 を manifest に書く。 既存 file を置き換えず、 1 件でも欠けたら非 0。 selftest = 手元の HTTP server で 200 の PDF・200 の HTML・404 を分ける | 下の kernel 25 |
| [`shelve-literature.py`](../scripts/shelve-literature.py) | 取った PDF の 1 頁目・押印・頁数を並べ (`inspect`)、 manifest の sha256・安全検査の結果・使ったノートに番号が書いてあるかを照らしてから、 名を付けて置き場と共有フォルダに置く (`place`、 既定は並べるだけ)。 1 つでも合わなければ 1 本も置かない | 下の kernel 25 |

**kernel** (reviewer 側で観測した一般則、 受領側の §12 と対):

1. **「閾値の上」 には完了予算を書く**: 共鳴が再加熱を完了するには占有数 $n_k\sim\rho/k^4$ (規格化によっては $e^{O(10)}$ 級) が要る。 線形成長の e-fold 数を膨張との競争 ($q\propto a^{-3/2}$ の減衰) で数え、 引用先の $q$ と $H/m$ の regime と照合する。 数 e-fold と必要な e-fold 数の差は非線形では埋まらない ([`paper-audit.md#threshold-is-not-regime-onset`](../../claude-config/conventions/paper-audit.md#threshold-is-not-regime-onset) の reviewer 側計算)。
2. **別実装との数 0.1% 差は手法差**: 同じ公開 chain (66k sample) でも KDE の実装で信用水準は動く — getdist 同士の設定差で 0.05–0.13%、 getdist と Scott 帯域の反射 KDE (`hpd-credible-level.py`) で同じ点の水準が 0.1–0.5% 程度動く (実測)。 順序と $\Delta\chi^2$ の桁は不変だが、 tail では $\Delta\chi^2$ も 2 以上動く。 差を「反証」 と書かず、 tail の桁を落とす (「$\gtrsim99.7\%$」 / 「$\Delta\chi^2\gtrsim10$」) 方を提案する。
3. **図の等高線は自己較正 + 2 本目で残差**: 目盛り読みより、 同図の公開等高線の bbox で affine を決める方が確実 (実測 1e-4)。 stroke path の transform を落とすと 2–3% ずれる。
4. **引用文献の verdict は refs の notes へ**: 引用先が扱う regime (結合の範囲、 和を取る種の範囲、 lattice の parameter) や data product の定義 (chain の likelihood 構成・pivot・prior) は review で確認した時点で文献 SoT の notes に書く。 次の review が同じ確認を繰り返さない。
5. **隔離は review 中だけ、 hoist は受領後**: reviewer session は review 中は sandbox と web しか読まないが、 受領後に owner が指示すれば同じ session が層1・refs・private repo へ昇格できる (= [`verification-cycle-ops.md#hoist-station`](verification-cycle-ops.md#hoist-station))。 その際も別 session の受領記録 (DESIGN / 規約追補) を先に読み、 重複しない項目だけ上げる。

第 3 回 (2026-09-08、 同 repo、 二段 spec = 原稿を開かない独立導出 → 査読) で追加:

6. **spectator 判定は pivot の質量でなく積算成長で** — 規律の正本は受領側が書いた [`scientific-computing.md#spectator-check-over-the-roll`](../../claude-config/conventions/scientific-computing.md#spectator-check-over-the-roll) (積算成長 $=$ Weyl 因子 $e^{\gamma\Delta\chi/2M_\text{P}}$、 末期の質量、 符号込みの範囲)。 reviewer 側の追加は、 それが**原稿を開く前**の Stage 1 で出た点 (下の 7) と、 積算成長の指数が $\int|m^2|/3H^2\,dN=\tfrac{\gamma}{2}\Delta\chi/M_\text{P}$ という恒等式 (slow-roll の $\Box\chi=-V'$ を入れると e-fold 積分が $d\chi$ 積分に化ける) で解析的に閉じること。
7. **原稿を開く前の独立導出 (Stage 1) は、 原稿の自己矛盾を最も安く見つける**: 同じ Lagrangian から自分で出した「末期の質量」 と「spectator の範囲」 を原稿の段落に当てると、 原稿が自分の式から導かれない主張 (表のある行の性格付けが式と合わない) をしていることが、 原稿の数値を再現する作業とは独立に出る。 二段 spec の Task を「原稿が主張しそうな量を、 原稿の変数で計算せよ」 の形に切る (rubric 事前登録の変種)。
8. **構成 (共形変換など) が課す関係は原稿の parameter 表に当てる**: 変換の因子から、 potential の因子は変換由来か元の potential 側かの二択になり、 前者なら潜在 parameter が 1 つ消える (全結合が共通なら全部消える)。 原稿がどちらか書いていなければ finding、 書いていれば表に「構成が決める点」 の行があるか確認する。
9. **worker の hoist packet は sandbox 内に書かせる** (`HANDOFF.md`、 [`cold-eyes-isolation.md#sealed-sandbox`](cold-eyes-isolation.md#sealed-sandbox) 4): 2 round 続けて reviewer 側 hoist が owner の事後指示で発生した = 密閉 sandbox には上層への経路が構造的に無い。 上げる材料を worker に列挙させ、 受領側の hoist station の入力にする。

第 4 回 (2026-09-11、 二段 spec = 原稿の主要な構造を、 原稿を開く前に導出 → 査読) で追加:

10. **Ward 恒等式は、 厳密に不変な汎関数の上で符号ごと検証してから loop の出力に当てる** — 背景場展開の恒等式では、 非斉次項の符号 ($\delta A=-\partial\theta$ か $+\partial\theta$ か) と tadpole 項の置き場を書き違えやすく、 変換則の印字の符号が共変性の要求と逆になっている公刊例も実在する。 導いた恒等式を、 まず厳密に不変な局所汎関数 (例: ゲージ不変な場の強さの二乗の積分) の 2 次変分と混合項に当て、 符号を反転すると落ちることを foil で確かめる ([#global-flip-foil](#global-flip-foil) と同じ型)。 これで loop 側との不一致を「恒等式の誤り」 と「loop の誤り」 に分けられる。
11. **「全 tensor 構造で残差なし」 は、 構造数えで自明になっていないか確かめる** — 平坦背景の 2 点関数を局所作用に合わせるとき、 Lorentz 共変な ansatz の構造数、 Bose 対称性、 恒等式ごとに残る数を数える (実例では、 最低次の構造は恒等式で 1 点関数に完全に固定され、 次の次数でも対称性と恒等式 1 本ごとに構造が減った)。 残る数が作用の operator 数と一致するなら「残差なし」 は構造上自動で、 情報は係数の値だけにある ([`paper-audit.md#claim-strength-three-tests`](../../claude-config/conventions/paper-audit.md#claim-strength-three-tests) の tautology 検査)。 ansatz に載るのに係数が 0 になる operator は、 恒等式から従う非自明な帰結として別 item にする。
12. **制限した背景・選んだ成分・制約の下での cross-check は、 そこで消える operator を検査できない** — 検算を特別な配置 (例: 発散のない場) だけで評価すると、 その配置で消える operator (例: 発散の二乗) の係数は決まらない。 <a id="restricted-block-reconstruction"></a>選んだ射影・変分の block (Hessian の 1 block など) から局所作用を組み直すときも同じで、 決まるのはその block で 2 階変分が 0 になる operator を法とした同値類までで、 他の block や高次の点関数は決まらない = 消える成分を調べ、 追加の情報で固定すべき部分を書く。 特定の parametrization から出る微分の制約 (ある場が別の場の微分で書ける、 など) も、 その parametrization を使う範囲でだけ成り立つ = 制約を満たす変数と独立な変数を分け、 制約の後に消える項を制約前の一般式から落とさない (独立な変数の脚では見える)。 その係数を別の量で決めると書く前に、 一般背景の共変計算が既に決めていないかを文献で確かめる。 cross-check を載せるときは評価した背景・block・制約の class を明示し、 一般背景で消えない項を落としていないか確かめる ([`paper-audit.md#cross-check-appendix-shape`](../../claude-config/conventions/paper-audit.md#cross-check-appendix-shape) の「射程」 1 文)。 道具 = [`heat_kernel_a4.py`](../scripts/heat_kernel_a4.py) (一般 $\eta$ の係数を selftest に固定)。
13. **Stückelberg (would-be NG) mode の「運動項」 の符号は物理でない** — ゲージ変換で消せる場の 2 次形式に負符号の運動項が出ても、 ghost と読まない。 unitary gauge ではそれは gauge 場の質量項で、 伝播 mode の議論は gauge 固定した結合 Hessian で行う。 査読では「独自の運動項を得た」 型の文を、 この読みで検査する。
14. **多添字の場の「横」「縦」 は、 どの添字に運動量を当てた分解かを書く** — 完全反対称な 3 添字場 $X_{ab\mu}=\epsilon_{ab\mu\nu}A^\nu$ では $q^\mu X_{ab\mu}=\epsilon_{ab\mu\nu}q^\mu A^\nu$ なので、 軸性ベクトルの縦成分 ($A\parallel q$) は form 添字 $\mu$ について横になる。 2 次形式でも、 Maxwell 項 $q^2A_\perp^2$ は form 添字について縦の構造に全部入り、 $(q\cdot A)^2$ は両方に跨る (実測)。 「縦波項がない」 型の文は分解の添字を書かないと逆の意味に読めるので、 査読ではどちらの分解かを本文から特定できるか確かめる。

対象が論文でなく**審査を受ける文書**だった回 (評定基準を同梱した単段 spec) で追加:

15. **同じ量を 2 つの engine で出したら、 一致を層1 の selftest に固定する** — 層1 に独立な計算経路が
    2 本あっても、 各々が別々の外部 anchor しか持たないと**互いを検査していない**。 実例: 軸性 torsion の
    1 loop は heat kernel 側 ([`heat_kernel_a4.py`](../scripts/heat_kernel_a4.py)) が Shapiro Eq. (3.15) を
    anchor に持ち、 Feynman rule 側 ([`one_loop_pole.py`](../scripts/one_loop_pole.py)) は QED の真空偏極
    (vector) しか持っていなかった。 別の reviewer が平坦背景の Feynman parameter で独立に出した
    軸性の極が両者と一致したので、 その値を Feynman rule 側の selftest に足した
    ($\tfrac43[(q^2\eta^{\mu\nu}-q^\mu q^\nu) + 6m^2\eta^{\mu\nu}]$、 質量項の係数を 1 つずらす foil で
    assertion 落ちを確認)。 **一致の記録を散文に書くだけでは次の改修で壊れても分からない** — 一致は
    assertion にして初めて regression guard になる。 kernel 12 の「射程を明示する」 の裏面で、
    射程の違う 2 経路が重なる領域は最も安く固定できる。
16. **調書 (研究計画) の盲検は、 論文の盲検と「何が検証可能か」 が違う** — 式と数値は論文と同じく
    独立再計算できるが、 調書には**未公開物を根拠にした主張** (投稿前の論文・準備中の共著・進行中の
    事業の成果) が構造的に混じる。 これは「反証された」 でも「確認された」 でもなく**検証手段が無い**
    ので、 3 状態の `unverified` に落として理由を「公開物に存在しない」 と書き分ける
    ([#claim-states](#claim-states))。 ⚠️ 逆に、 調書には論文に無い**公開の照合先**がある
    (助成事業の採択課題一覧・研究者 DB・課題 DB) ので、 経歴・業績・採択の主張は
    論文の査読より**強く**検証できる。 spec には評定基準の全文を同梱し、 絶対評価 (評定要素) と
    相対評価 (総合評点) を分けて出させる。 調書側の一般則は
    [`kakenhi-proposal.md#referee-simulation-kernels`](../../claude-config/conventions/kakenhi-proposal.md#referee-simulation-kernels)。

第 6 回 (2026-09-12、 同日 2 件目、 対象は主張でなく**原稿全体にわたる記法の一括改稿** — n 点関数の綴りを 1 つの scheme に統一した diff。 単段 spec の 4 軸 = 純粋性 / 整合性 / 印字からの再導出 / 組版) で追加。 この回は kernel 9 (worker に `HANDOFF.md` を書かせる) が入った後の最初の round で、 **hoist の材料が owner の事後指示でなく sandbox の中から出てきた** = 9 の想定どおりに機能した:

17. <a id="inverse-map-purity"></a>**「機械的な置換だけ」 と主張する改稿は、 読まずに逆写像して diff する** — renamed 行は「変わっていて当然」 に見えるので、 目視の棚卸しは行内に紛れた符号・添字・係数の変更を拾えない。 new→old の逆写像を後版に当てて前版と diff すると、 純粋な置換は前版に畳まれ、 **畳まれずに残った行だけ**が非機械変更の全部になる。 読む量が diff 全体から残差に落ち、 見落としが「見落とし」 でなく「残差」 として機械に出る。 実測: 85 変更行のうち 70 行が畳まれ、 残差 15 行は人手の hunk 単位棚卸しの結論と完全一致した (= 棚卸しの再実行可能な代替)。 副産物として**前版自身の綴り揺れ**が残差に出る (同じ量が箇所によって上付き先・下付き先だったため、 逆写像が 1 つの綴りしか作れない)。 道具 = [`check-rename-purity.py`](../scripts/check-rename-purity.py)。 `--forbid` で旧綴りの残存を **comment 行まで含めて**走査する (comment を後で復活させると orphan が表に出るため)。 foil = renamed 行の中に符号反転を仕込んだ版で残差に出ること。
18. <a id="reproduce-before-attributing"></a>**配布された成果物は、 自分の build がそれを再現することを証明してから観察を相手の source に帰属する** — 受け取った PDF と自分の build の抽出 text が差分 0 行で一致して初めて、 「この頁のこの箱が溢れている」 「ここが読めない」 を相手の原稿の性質として報告してよい。 一致しないなら、 見ているのは相手の版ではなく自分の pipeline の産物かもしれない (engine が黙って入れ替わる実例 = [`latex.md#latexmk-pdf-overrides-rc`](../../claude-config/conventions/latex.md#latexmk-pdf-overrides-rc))。 独立再実装 ([#verification-tier](#verification-tier)) の**前**に置く安い gate で、 「再現した → それから壊す」 ([#cross-vendor-red-team](#cross-vendor-red-team) の (i)) の第 0 歩。 道具 = [`compare-tex-builds.py`](../scripts/compare-tex-builds.py) `--reproduce`。 <a id="substitute-route-is-its-own-evidence"></a>**元の engine・道具が手元に無く代わりで組んだ・計算したときは、 代わりの log と結果を元の経路の証拠に数えない** (実測: はみ出しの警告の数が 2 つの engine で違った)。 元の経路は unverified のまま残し、 落ちた経路と代わりの経路を、 それぞれの実行条件 (道具と版・入力・許容) と一緒に並べて書く。
19. <a id="page-count-is-not-pagination"></a>**総頁数の一致は「組版が動いていない」 ことの証拠でなく、 頁数・頁割りが動くことも不具合でない** — 文を直せば頁数も頁割りも動く (それは結果 = [`edit-intent-record.md#page-count-not-a-gate`](edit-intent-record.md#page-count-not-a-gate))。 頁割りを見るのは、 頁を揃えて比べる検査 (頁ごとの画像・文字の比較) を使えるかを決めるため: 記号の幅が変わる一括置換では、 総頁数が同じまま**中の頁割り**だけが動き、 付録の開始頁・表・図の位置が変わる。 `.aux` の label→(番号, 頁) 写像を版間で比べると、 頁数一致のまま動いた label が名指しで出る (実測: 総頁数は不変のまま label 5 本が頁移動、 うち 1 本は後ろへ = 人手の頁 grep が取り落としていた)。 番号が動いた label は参照の意味が変わるので別扱いにする。 組版 warning の新規発生を数えるときは、 log の**折返しを復元してから**数える (79 桁で折れた警告は素の grep が取り落とす = 検査の 0 が「安全」 でなく「見ていない」 であり得る、 [`latex.md#math-guard-is-a-pair`](../../claude-config/conventions/latex.md#math-guard-is-a-pair) と同型)。 ⚠️ 本 kernel は新規発生を**報告する**であって、 改稿途中で**直す**ではない — overfull を pass 中の gate にしない規律は [`edit-intent-record.md#overfull-not-a-gate`](edit-intent-record.md#overfull-not-a-gate) のまま (報告先は投稿直前の final pass)。
20. <a id="pin-convention-by-sibling"></a>**未記載の規約は、 印字済みの兄弟結果を control にして pin する** — 恒等式の符号が運動量の向き (どの脚が $+q$ を運ぶか) に依存し、 原稿がそれを書いていないとき、 検証は止まらなくてよい: **同じ規約で導かれた別の印字済み恒等式**を control として同じ手順で再導出し、 その control を再現する向きを採用する。 そのうえで**誤った向きでも走らせ、 落ちることを確認する** (= 規約版の foil、 [#global-flip-foil](#global-flip-foil) と同型。 両方の向きで通るなら、 その検査は向きについて何も言っていない)。 これで「恒等式が内部整合」 と「規約が外部と整合」 を分離できる。 ⚠️ 内部整合が閉じても外部の絶対量に対する符号は**未検証のまま**なので、 3 状態の `unverified` に落として carrier に載せる ([#convention-is-not-a-state](#convention-is-not-a-state))。 kernel 10 の裏面 — あちらは恒等式の符号を厳密に不変な汎関数で検査し、 本 kernel は原稿が書いていない規約そのものを兄弟結果で固定する。
21. <a id="prose-in-a-mechanical-pass"></a>**機械的 pass に混じった散文 1 文が、 その pass で最も risk の高い hunk** — 記法統一のような機械 pass の diff で、 唯一の散文追加が**同定文** (「この量は～と同じものである」) だったら、 それは記法でなく主張であり、 記法 pass の名目で査読を素通りする。 逆写像の残差には散文行として必ず出るので、 残差を「散文だから無害」 と読み飛ばさない。 実測ではその 1 文が (a) 厳密には成り立たない強さで書かれ (全体と一部分の同一視)、 (b) 読者がそれを必要とする箇所より後ろに置かれていた。 [`edit-intent-record.md#discretion-is-explicit`](edit-intent-record.md#discretion-is-explicit) 「決定 ledger に無い変更はどんなに無害でも 裁量」 の機械 pass 版で、 **裁量枠に散文が 1 行でも載ったら、 それを最初に読む**。
22. <a id="typesetting-severity-calibration"></a>**draft の盲検で、 組版の見た目に severity を付けない** — 第 6 回の should-fix 6 件のうち 2 件 (長い式の番号が下の行に回る / 新規 overfull) は、 著者が「カノニカル」「draft では気にしない」 と据え置いた。 どちらも「見慣れない」 を「欠陥」 と読んだ reviewer 側の較正ミスで、 受領側に語順変更の提案まで誘発した。 規則の正本は受領側に既に在る ([`edit-intent-record.md#overfull-not-a-gate`](edit-intent-record.md#overfull-not-a-gate) / claude-config [`latex.md#align-split-tag-orphan`](../../claude-config/conventions/latex.md#align-split-tag-orphan) / spec の書き方 = [`cold-eyes-isolation.md#spec-leakage`](cold-eyes-isolation.md#spec-leakage) の表)。 reviewer 側の運用: 組版は**事実 (数・位置) だけ**を別表に出し、 findings の severity 表には入れない。 読めない・誤読を招く組版 (記号の衝突・行かぶり) は組版ではなく内容の finding として扱う。
23. <a id="printed-sign-three-routes"></a>**印字された式の符号を疑うときは、 独立な 3 経路で** — (i) その論文自身の前の式から導き直す (ii) 期待値を直接の数値求積で出す (iii) 規約に依る恒等式を明示的な行列で試す。 3 つが同じ向きを指してから finding にし、 式番号と読んだ版 (arXiv の v 番号) を添える。 式は e-print の source で読み、 頁と式番号は PDF の text 層から頁つきの regex 検索で固定する ([`scripts/pdf-locator-grep.py`](../scripts/pdf-locator-grep.py))。 図にしか無い値は「目視で読んだ、 読み取り誤差つき」 と flag する。 引いた論文の式番号は、 source から数えたか出版版で読んだかを書く (2 つは食い違いうる)。 他者の誤りの finding は既定で非公開 (本 doc 冒頭の規則)。
24. <a id="pdf-text-is-an-index"></a>**PDF の抽出 text は場所の索引で、 式の証拠ではない** — 抽出は項の順序を入れ替え、 括弧を割り、 上付き・下付きを落とし、 脚注と図表を頁をまたいで動かす。 抽出 text は頁の印つきで保存して位置を引くのに使い、 符号・括弧・添字・因子・読み順が判定に効くときは、 その頁の描画 (か e-print の source) で確かめてから finding にする。 抽出 text から書き起こした式で検算が落ちたら、 原稿の誤りと読む前に書き起こしを描画と並べる (実測: 検算の最初の不一致は、 書き起こしでの因子の括り違いだった)。 2 版の比較を抽出 text でするとき (source が無く PDF しか無いとき) は、 (i) 正規化する前の抽出も残す (ii) 正規化 (式番号の付け替え・記号の綴りの統一) は、 対象と語の境界を明示した規則だけにし、 規則の一覧を比較の出力に書く — 数字や部分文字列を一括で消す規則は定数の変更を隠し、 普通の語も壊す (実測: 最初の広い規則が普通の語に当たった) (iii) 差分は、 改頁・脚注・図表の移動によるものと記述の変化を、 両版の描画で分ける (iv) 正規化した後の一致は、 数式・意味の同値の証明ではない。 source のある版どうしは [`compare-tex-builds.py`](../scripts/compare-tex-builds.py) (`--reproduce`) と [`check-rename-purity.py`](../scripts/check-rename-purity.py) (kernel 17) を使う。 道具 = [`pdf-locator-grep.py`](../scripts/pdf-locator-grep.py) `--dump` / `--render` (1 行の式・添字は `--crop` で拡大して読む。 scan の写しの文字層は語を探すのにだけ使う)。 <a id="image-only-source-null"></a>文字の層が無い写し (画像だけの PDF) は、 語で引いて抜けを拾えない = 画像を 1 回通して読んだだけの「無い」「〜だけが書いている」 は、 仮の答えとして印を付け、 効く問いについては別の窓が同じ頁を 2 度めに読む。 論文の本文のほかに、 討論・著者の返事・脚注も問いごとに見る (実測: 全頁を画像で読んだ窓が、 討論の中の、 問いにいちばん効く 1 文を落とし、 2 度めの読みが見つけた)。 <a id="text-layer-cut-short"></a>文字の層が在る写しでも、 層が頁の途中 (脚注・図の下など) で切れていることがある = 「この文献には書いていない」 と記録する前に、 効く頁は画像でも読む (実測: 「この形は書いていない」 と記録してあった文献の脚注に、 その形が在った。 写しの文字の層は、 その脚注の途中で切れていた)。 正規化するのは原因を名指しした差だけ、 という一般則は claude-config [`script-layer-placement.md#migration-gate`](../../claude-config/conventions/script-layer-placement.md#migration-gate) (「正規化を広げて差を消さない」)、 表・多段組の抽出は [`office-automation.md#pdf-table-layout-aware-reading`](../../claude-config/conventions/office-automation.md#pdf-table-layout-aware-reading)、 画像から起こした式の検査は [`scientific-computing.md#sympy-verify-transcript`](../../claude-config/conventions/scientific-computing.md#sympy-verify-transcript)。
25. <a id="literature-fetch-and-reading-depth"></a>**文献は 1 件ずつ出所を記録して取り、 読んだ深さを文献ごとに書く** — 取得は依頼が名指した一覧から行い、 1 件ごとに識別子・答えた URL・版・HTTP の状態・file の種類の印 (`%PDF-`)・大きさ・sha256 を対応づける。 batch が終わったことは、 各件が取れたことではない (error の頁・確認画面・途中で切れた転送も file として残る)。 版を付けない arXiv の取得は取り直すと中身が変わりうるので、 版を固定するか digest を一緒に残す。 回収済みの証拠の上で取り直さない。 一覧に無い文献が読む途中で要ると分かったら、 止まらずに claude-config [`web-tools.md#arxiv-source-fetch`](../../claude-config/conventions/web-tools.md#arxiv-source-fetch) のとおりにする (arXiv の HTML 版で読み進め、 file が要るなら依頼元に 1 行で頼む)。 道具 = [`fetch-literature.py`](../scripts/fetch-literature.py) (既存 file を置き換えず、 1 件でも欠けたら非 0 で終わる)。 読む側では:
    - **読んだ深さ** (本文 / 要旨 / 二次資料 / 未取得) を文献ごとに書く (claude-config [`latex.md#doi-table-from-registry`](../../claude-config/conventions/latex.md#doi-table-from-registry) の最後の項と同じ区別)。 要旨が支えるのは要旨が述べたことだけ。 古い係数を集めた review は、 個々の原典を確かめたことにならない。 本文が取れない文献 (手元にも arXiv にも無く、 同じ節が指す取る順でも開けなかったもの) の中身についての主張は unverified ([§5](#claim-states)) に置き、 題や後年の review から推して埋めない。
    - **調べた範囲から網羅的な不存在を言わない** (「先行例は無い」「どの文献も扱っていない」)。 言えるのは調べた範囲のことで、 その範囲を書く (claude-config [`convention-design-principles.md#absence-channel-coverage`](../../claude-config/docs/convention-design-principles.md#absence-channel-coverage))。
    - <a id="paraphrase-with-place"></a>**原文を写せない文献は、 「要約」 の印と、 同じ文を後から探せる場所を、 文ごとに付けて引く** — 権利や窓の決まりで原文を写せない文献がある。 場所 = 文献と版・頁・節か段落・原文に在る 3 語ほどの並び。 (1) 「どの欄も原文どおりに」 と頼む依頼書は、 書く前に、 原文を写す出典 (手元に持つ写し・公有の文書) と要約で引く出典を分けて書く。 分けずに頼むと、 言い換えが引用符に入るか、 節の名だけを添えた要約が返る。 (2) 印は段落の終わりにまとめず、 文ごとに付ける。 まとめると、 どの文の根拠か分からない文が残る (実測)。 (3) 著者の言い方の強さを保つ: 「かもしれない」「示唆する」 は弱いまま書く。 著者が 2 つの事実を並べて書いただけの文を、 「理由として書いている」 に数えない = 分類の欄を「理由として書く」 と「事情だけを書く」 に分け、 書き終えた後に原文を開いて強さだけを読み直す (実測: 読み直しで、 並べただけの文が理由の側に数えられていた)。 (4) 分類した表には、 その分類の根拠が原文どおりの引用か要約かの欄を置く。 (5) 道具 = claude-config [`check-paraphrase-places.py`](../../claude-config/scripts/check-paraphrase-places.py) (場所の表と文書を渡すと、 探す語が頁に在るか・何頁か・別の頁にも在るか、 印の抜けと余りを出す)。 最初に当たった頁を写すと、 同じ語が別の頁にも在るときに頁を誤る (実測)。 語が在ることは要約が正しいことの証拠ではない = 強さと、 どの量の文かは人が読む。
    - <a id="compared-with-column"></a>**先行研究の図や数えを並べる表には、 行ごとに「何と比べているか」 と「開いた頁」 の欄を置く** — 見た目が同じ図 (測定の外れの大きさの分布など) でも、 比べる相手は文献ごとに違う = 後の値 / 同じ組の平均 / 前に採られた値 / 測定どうし / 書かれていない。 図の説明文は相手を言わないことがあり、 説明文だけで 1 つの型にまとめると、 相手の違う図が混じる (実測)。 相手は、 軸の量を定義した本文の文で決め、 本文にも無ければ「書かれていない」 と書く (推して埋めない)。 「開いた頁」 の欄は、 頁を画像で見た / 字だけ読んだ / 開いていない (依り所 = 別の窓の記録か二次の引用) に分ける。 別の文献がその図について書いた説明は、 元の図と違うことがある (実測) = 元を開くまで「二次」 と印を付ける。
    - **参照 1 件を 3 列で見る**: 参照番号・式番号が実在し、 指す先が合っているか (locator、 kernel 23) / 指す先がその文の主張を支えるか / 推論に、 参照先に無い前提を足す必要があるか。 複数の参照を併記した文は、 1 本ずつ定義・導出・解釈のどれを支えるかを分ける。 引用した文の中の表記と、 引用する側が自分で書いた文を分ける (引用の中の綴りの誤りを、 引用した側の誤りに数えない)。 「この式は文献 X のもの」 という引用は、 要旨でなく X の e-print の source の式と並べる: 食い違いは、 前係数と、 実数で書かれているか複素数で書かれているかに出やすい (実測)。 式が正しくて引用先に無いときは、 式の誤りでなく帰属の誤りとして書く。 著者側の同じ検査 = claude-config [`paper-audit.md`](../../claude-config/conventions/paper-audit.md) の cite の束縛検査と [`writing-discipline.md#earlier-work-by-contribution`](../../claude-config/conventions/writing-discipline.md#earlier-work-by-contribution)。
    - <a id="trace-an-adopted-value"></a>**評価・集成の表の採用値がどの測定から来たかは、 論文の版の表の注まで読む** (実測): 機械で読める表には出どころが無く、 論文の表の下の注にだけ書いてあることがある = 表だけを見て「分からない」 と決めない。 複数の測定を平均した論文では、 いちばん重い 1 件の装置と、 その論文が新しく取ったデータの装置が違うことがある = 表の誤差と、 その 1 件の元の論文を別々に読む。 1 つの研究所の長い系列では、 発表の系統 (後の値が前の値を置き換える) と装置の系統は別に追う。
    - <a id="old-apparatus-lookup-order"></a>**古い実験の装置が書誌から分からないときに当たる順**: 装置が動き始めた年 → 装置ごとに使えた条件の範囲 → 同じ組の速報 → 同じデータを借りた別の組の学位論文。 書誌の詳しい欄 (共同実験・実験の名・所属・公開の file) = claude-config [`lit-search.py`](../../claude-config/scripts/lit-search.py) `inspire 'recid:<番号>' --detail`、 著者の重なり = claude-config [`identity-in-config.md#author-overlap-by-record`](../../claude-config/conventions/identity-in-config.md#author-overlap-by-record)。
26. <a id="compare-through-operations"></a>**変数や出力の形が違う 2 つの結果は、 名前でなく操作の列で突き合わせる** — 比べる前に、 両者の元の汎関数・固定した変数・施した微分・変換・制限を並べ、 同じ情報の別表現か、 追加の情報を含むかを、 その列から決める (出力の名前・変数の名前・「量子化した / しない」 の呼び方では決めない)。 非線形の変数変換をはさんで Hessian を比べるときは、 勾配に比例する項まで含めて連鎖律を当て、 停留条件を使う前 (off-shell、 接触項が残る) と後を分ける。 微分を含む変数変換では、 作用する微分演算子と部分積分を明記する。 選んだ block や制約の下での一致を全体に広げない ([kernel 12](#restricted-block-reconstruction))。 <a id="dictionary-by-evaluation"></a>**2 つの記録の記号の対応表は、 両方の code に同じ入力を入れて、 出た量どうしの比で決める** — 名前と地の文から作ると、 同じ名の係数が別の項に付いている組や、 定義に入った定数 (½・位相の i) を取り違える (実測: 同じ名の係数が、 2 つの記録で別のカレントに掛かっていた)。 手順 = 係数を 1 つずつ 1 にして、 乱数の運動量で全成分を両方から出す → 比が全成分で同じ定数かを見る → 定数を表に書き、 合わせた後の残りの大きさを添える → 符号は、 係数を 2 つ入れた交差の項でも照らす (1 つずつの比べで取り違えた符号は、 交差の項に出る)。 <a id="derive-one-from-the-other"></a>**「計算の結果が文献で割れている」 と書く前に、 一方の論文の式 (状態・場) だけから、 他方の論文の結論の式を出してみる** — 出れば、 計算は同じで、 割れているのは扱い (何を数えるか・何と呼ぶか) の側である。 出なければ、 初めて食い違う段がそのまま割れている段になる。 結論の文の主語も揃える = 片方は「この場は自由の式をみたす」、 片方は「自由の場は無い」 と書き、 主語が別の組み合わせの場だったことがある (実測: 検収の 2 つの窓が「計算の段で割れている」 と読んだ組が、 この順で「計算は同じ、 扱いが割れている」 に直った)。 著者側の新規性の検査 (連鎖律の式、 不変な汎関数は WT 恒等式を係数に依らず満たすこと) = claude-config [`paper-audit.md#novelty-from-variables-or-identities`](../../claude-config/conventions/paper-audit.md#novelty-from-variables-or-identities)。

27. <a id="no-number-from-memory"></a>**頁・式番号・数え上げ・換算は、 記憶から書かずに引く** — 査読の報告は、 頁と番号と数の密な文書で、 記憶から書いた分がそのまま誤りになる (実測: 記憶から書いた頁・数え上げ・換算は、 引き直すと違っていることが繰り返しあった)。 長い走行では、 harness が文脈を何度も自動で圧縮する (実測) = 途中で見た数の記憶は要約の写しで、 書き手には区別が付かない。 頁 = [`pdf-locator-grep.py`](../scripts/pdf-locator-grep.py) `--phrase`、 番号 = `.aux`、 参考文献の数え上げ (同じ著者の割合など) = bib file、 換算 = script。 閉じる前に、 後ろの節と ledger の数を 1 つずつ出力の file と突き合わせる。 検査が 1 つ終わるたびに結果を file に足し、 導出のメモは別の file に置く = 中断や圧縮の後は、 思い出さずに file を読み直して続ける。
28. <a id="search-before-calling-it-missing"></a>**「触れていない」「名指していない」 と書く前に、 全文をその語と言い換えで引く** — 落とした効果・条件・文献の指摘は、 別の節や脚注で断ってあると誤った指摘になる。 見つかれば「断ってあるが、 使う所に無い」 に書き直す。
29. <a id="run-the-described-procedure"></a>**正しい式に付いた導き方の説明を、 そのとおりに 1 回実行する** — 式の検算が通っても、 書いてある手順をそのまま行うと別の式になることがある (途中で要る次数の項を説明が落としている、 など。 実測)。 指摘では、 印字の式に誤りが無いことを先に書き、 直す所として導き方の文を挙げる。 著者側の照合 script は正しい手順で計算しているので、 この型は通ってしまう。
30. <a id="figure-text-layer"></a>**図の file の中の文字を、 caption と別に取り出して比べる** — 凡例・軸・題の記法は図を作った script のもので、 本文の記法の変更が届いていないことがある。 図が vector の PDF なら文字は `pdftotext <図>.pdf -` で取れる。 曲線は、 主張に使われた点・水準・交点を計算と照らし、 全部の点を読み取ったのでなければそう書く。
31. <a id="reconstruct-undocumented-numbers"></a>**書かれていない設定で出た表の数を組み直す順** — (1) 規格化に依らず背景に敏感な量 (2 つの時期の値の比) で先に背景を決める。 (2) 再現が数 % の系統的なずれで外れたら、 離散の設定の選択 (初速・時期の終わりの定義・どちらの解を選ぶか) を総当たりし、 全項目を印字の桁まで再現する選択を「書かれていない選択」 として、 再現と一緒に報告する。 (3) 1 項目だけ再現しないなら、 (i) 別の上限が効いている (ii) 非線形の完全な式 (iii) 表の量の定義が違う、 の順に試し、 どの組で再現するかと、 その組が本文の述べた範囲からどれだけ外れるかを書く。 (4) 丸めた入力と表の出力は互いに再現できるはず = 出力から逆算した入力が本文の値と違えば、 逆算した値を書く。 (5) 本文が「未解明」 として残したずれは、 最も単純な接続の議論 (時期の変わり目での場とその対数の傾きの連続) で先に試してから未解明と認める (実測)。 [kernel 20](#pin-convention-by-sibling) の数値版。

## <a id="unbounded-moment-domain-audit"></a>18. 非有界な moment operator と有限観測窓の audit kernel

時間・位置・位相などの非有界な outcome を持つ POVM では、同じ「moment」や「variance」という語が別の数学的対象を指す。次の区別を ledger の別 item にしないと、一つの有限性から別の定義域を誤って推論する。

1. **測定の scalar moment と operator action を分ける**: $m_n(\psi)=\int t^n\,d\mu_\psi(t)$ が絶対収束しても、$\psi\in D(M_n)$ や $M_n\psi\in D(H)$ は自動ではない。scalar integral、quadratic form、represented vector、closed operator、operator product を別欄で判定する。混合状態では固有ベクトルごとの所属だけでなく、必要な第二 moment の加重和が有限かを確認する。
2. **$M_2$ と $M_1^2$ を分ける**: 測定分散は $\langle M_2\rangle-\langle M_1\rangle^2$、第一 moment operator の norm-form 分散は $\|M_1\psi\|^2-\langle M_1\rangle^2$。差 $\langle M_2-M_1^2\rangle$ は POVM noise で、一般にゼロでない。standard deviation には平方根、分散分解には各 standard deviation の二乗を書く。効果密度が結合 $g$ に一次なら、有限な measured second moment は $O(g)$ だが $M_1^2$ は $O(g^2)$ である。この代数の有限次元 anchor は [`povm_moment_variance.py`](../scripts/povm_moment_variance.py)。
3. **有限窓と全 outcome 軸を別の定理にする**: bounded seed $G$ と有限窓 $[a,b]$ なら $\|M_n\|\le\|G\|\int_a^b|t|^n dt$ で、全 moment は Hilbert 空間全体の有界作用素になる。一方、$H$ が非有界なら $[M_n,H]$ の積は $D(H)$ 等の明示領域を要する。窓を平行移動する共変性は endpoint density を生み、全軸の CCR をそのまま流用できない。符号と endpoint の anchor は [`covariant_moment_algebra.py`](../scripts/covariant_moment_algebra.py)。
4. **有限窓ごとの有限性と極限の一様性を分ける**: tail が $q(t)\sim C|t|^{-\alpha}$、$C>0$ なら absolute $n$th moment は $\alpha>n+1$ のときだけ有限。有限の正規化や有限平均の差し引きは、非負の centered second-moment tail を相殺しない。各有限窓で全 moment が有限でも、窓を広げた極限は対数または冪で発散し得る。distribution と平均の収束も second moment の収束を保証しない。
5. **statewise probability と operator positivity を分ける**: 一つの状態で $\langle I\rangle\ll1$ でも、no-detection effect $1-I$ が全 Hilbert 空間で正とは限らない。完全な POVM・Naimark dilation・全状態の結論には $I\le1$ が必要。状態制限だけで使う近似 response model と、positive effect operator を区別する。
6. **全軸の実現は必要なものだけ選ぶ**: zeroth moment は非負形式 $q_0[\psi]=\int\langle\psi,\Pi(t)\psi\rangle dt$ から始め、bounded positive seed なら Hilbert convergence に対する Fatou で closedness を示す。shell multiplication などの具体作用と associated positive operator を同定してから core を主張する。higher moments は invariant test space 上の represented symmetric operator とその minimum closure で足りる場合、maximum differential realization や全 closed extension の分類を完了条件にしない。
7. **unbounded conjugation の微分を membership だけで通さない**: $\psi\in D(H)$、$A\psi\in D(H)$、$H\psi\in D(A)$、$U(s)\psi\in D(A)$ の列挙だけでは、$A[U(-s)\psi-\psi]/s$ の収束を保証しない。invariant test space の seminorm continuity を示すか、polynomial covariance と $A$ の closability を用いて差分商の両極限を同定する。微分は各 test vector の Hilbert norm での strong derivative であり、operator-norm derivative ではない。陽な反例と weighted Green algebra は [`unbounded_operator_domains.py`](../scripts/unbounded_operator_domains.py)。
8. **weak identity の領域を勝手に広げない**: test space 上の vector identity と対称性から weak identity は直ちに従う。しかし、個別作用素の domain intersection 全体への拡張には endpoint trace、積分可能性、採用した minimum/maximum realization の確認が別に要る。広い weak identity が成立しても maximum realization が symmetric とは限らず、非実の expectation や Robertson inequality の失敗と両立する。不要なら verified test space に留める。
9. **conditional inverse は support だけで決めない**: $I^{-1/2}$ の domain は $\overline{\operatorname{Ran}I}$ という support より狭い。角度 kernel が compact な場合、滑らかな全 angular function が inverse domain に入るとは限らない。compact positive-energy support と有限個の spectral/angular channel の和は、inverse eigenvalue と必要な微分が有界になる稠密な候補である。検出器中心への gauge 変換後に channel を定義したなら、その gauge も domain 定義に含める。

**証明の依存順**は、scalar test integrability → dense closed zeroth form → concrete zeroth-operator identification → represented symmetric higher moments → invariant test space → covariance polynomial → strong difference quotient → CCR とする。この順序なら「core だから operator と一致」「operator と一致するから core」という循環を避けられる。機械 anchor は符号・係数・有限次元 algebra・反例を守るが、closed form、endpoint limit、infinite angular sum、選択した realization の定理を代替しない。

## <a id="prior-art-by-operation"></a>19. 自分が辿り着いた構造の先行研究照合 — 主張の語でなく「操作」で引く (2026-09)

自分の計算・議論で構造が見えた直後 (= 論文の主張にする前、講演で言う前) に、その構造が既出かを確かめる pass。
verify-to-learn ([#verify-to-learn](#verify-to-learn)) が「他人の論文を使うために読む」 のに対し、こちらは
**「自分が言おうとしていることを、誰がいつ、どの条件で書いたか」** を確かめる向き。

- **先に「操作」を分類してから引く**。同じ言い方が別の操作を指していると、文献が噛み合わない。起源事例では
  「補助場 A を先に積分する」 が (i) 可逆な背景で A を代数的に解いて閉じた作用を得る (ii) 着目する背景の 2 次形式で
  A を Lagrange 乗数として落とす、の 2 つを含んでいた。文献のほぼ全部が (i) で、(ii) は (i) の論文の極限の段落に 1 つあった。
  分類を先にしないと、(ii) を探しているのに (i) の論文を読んで「違う話だ」 と捨てる。
- **検索語は主張でなく操作**。「A を消す」「A を積分する」「A のない定式化」 のような**手つき**の語で引く。主張の語
  (結果の名前) で引くと、同じ操作を別の目的でやった系統が落ちる。
- **abstract では「必要条件」が読めない**。その構成に何が要るか (背景が非自明であること、パラメータが非ゼロであること、
  複素化の要否、真空に限るか) は本文の最初の数式に書いてある。**必要条件を確かめずに「既出」 とも「未踏」 とも言わない**。
  起源事例では、閉じた形は「定数 ≠ 0」 が必須で、自分が見ていた背景ではその閉じた形が定義できず、しかし摂動展開は正則
  — この区別は abstract には無い。
- **自分が数往復で辿り着いた構造は、先行研究の 1 段落に書かれていることがある**。結論が出た瞬間に、最も近い論文の
  **極限・特殊ケース・脚注**を開く (abstract と結論節には出ない場所)。起源事例では、こちらが 3 往復で辿った
  「閉じた形は特異だが経路積分は δ 汎関数になる」 が、当の論文の極限の段落そのものだった。
- **結果は 3 つに仕分けて書く**: **既出** (誰の何のどこ) / **未踏** (その組合せの論文が無い = 検索した範囲を明記) /
  **自分の外挿** (⚠️ 印 + 未検算と明記)。3 つを混ぜた文は、後から自分でも区別できなくなる。
- <a id="prior-art-verdict-words"></a>**この 3 つは検索の結果の仕分け。 原稿の主張の新規性を言う段では、 判定の語と表に移す**:
  既出 → 「印刷されている」 (同じ文がその頁に在るとき)。 未踏と、 既出に見えるが文が同じでないもの → 導出の段ごとの出どころと反例探しで
  「先行研究だけから出る」「我々の入力を足せば出る」「新しい考えが要る」「未判定」 のどれかに決める。 「先行の式から出る」 と書く前に、
  先行研究の仮定だけをみたす例で主張が偽になるか中身が空になるものを探す。 一般論が既知であることから、 具体的な構成が既出と言わない。
  規則・語の定義・表の雛形 = claude-config
  [`novelty-comparison.md`](../../claude-config/conventions/novelty-comparison.md)。
- <a id="prior-art-same-function"></a>**同じ関数は別の変数の下に隠れている**。語の検索に出ない先行が、積分の形では同じことがある
  (実測: 別の積分変数で書かれた閉じた形が、変数の読み替えだけで一致した)。被積分関数の構造 (極 × 窓、指数 × 窓) で引き、
  写像を書いて数値で確かめ、写像を崩した foil が外れるのを見る。**自分たちの前の論文を最初に開く** (最も近い先行が自著だった実測)。
  同じ関数が別分野の恒等式のときは、新しいのは式でなく読みだと書く。
- <a id="prior-art-delineation-table"></a>**既出だと言われた相手との線引きは、段階ごとの表で書く**。相手の式番号 / 自分の式番号 / 線
  (同じ・自分が先・相手が先) を、出発の式・積分の方法・残りの項・短い尺度・適用条件の段階ごとに並べる。**「相手が先」 の行も書く**
  (相手が保っていて自分が捨てた項は、審査でそのまま指摘になる)。条件の言い換えも数える: 相手の適用条件が自分の無次元量と同じ比なら、
  その比は新しくない。新しいのは条件が破れた側の振る舞い。
- <a id="path-dependent-pieces"></a>**積分路の分解は、切り方に依らない和で比べる**。同じ積分を端点・線・極に分けた各項は、
  重みと深さで大きさも意味も変わる (深くすると項どうしが発散して打ち消し合う実測)。先行の 1 項と自分の項を比べず、切り方に依らない和で比べる。
- **書誌は照合してから書く**。題・著者・誌名巻号・年は記憶で書かず、[`../scripts/inspire-bibliography.py`](../scripts/inspire-bibliography.py) 等で引く。
  用語がどちらの言い方で通っているかは [`../scripts/inspire-phrase-frequency.py`](../scripts/inspire-phrase-frequency.py)。
- 隣接: 自著側で構造の主張を書く前の検査 = layer 1
  [`paper-audit.md#invariant-structure-before-asymmetry-claim`](../../claude-config/conventions/paper-audit.md#invariant-structure-before-asymmetry-claim)
  (背景まわりの 2 次形式を先に書く) / 新規性を venue の型で測る =
  [`paper-audit.md#novelty-calibrated-to-venue`](../../claude-config/conventions/paper-audit.md#novelty-calibrated-to-venue)。

## <a id="action-equivalence-and-polynomiality"></a>20. 作用の等価性・多項式性を検証する kernel

作用を別の場・補助場・境界項で書き換えた主張は、印字された二つの密度を眺めるだけでは検証できない。
同じ作用は全微分だけ異なり得る一方、同じ背景に代入した値の一致は、その背景が両作用の差を消しているだけかもしれない。
次の順に、等価性・有限次数・使える摂動処方を別 item にする。

1. **密度でなく Euler 微分を比較する**: 「境界項を除いて等価」なら、compact support の変分に対する
   全場の Euler--Lagrange 微分が一致する。係数関数を一般のまま変分してから、背景・定数・線形関数へ特殊化する。
   先に背景値や係数を固定すると、変分すべき依存性を自分で消してしまう。定数係数が位相項・Bianchi divergence に
   落ちる模型では、**最初の非自明な係数** (しばしば線形関数) が最も安い discriminator になる。
2. **係数の梯子で主張を切る**: 定数 → 線形 → 二次 → 一般関数を順に試す。定数で一致しても、両辺がとも境界項なら
   情報はゼロ。線形で片方だけ bulk source を持てば、その一点で一般等価性は反証できる。修正候補の確認は、同じ
   discriminator と、より一般の係数を使う別の背景で行う。反例の成立と修正候補の一般証明を同じ status にしない。
3. **共変作用の必要条件には lapse を変分する**: FLRW などへ制限するときも
   (ds^2=N(t)^2dt^2-a(t)^2d\mathbf{x}^2) と lapse を残し、(N=1) は Euler 微分の後に置く。
   covariant な metric-null action なら任意の (N,a,\phi) 上で lapse/scale/scalar の制限変分もゼロでなければならない。
   これは必要条件であり、制限背景で三変分がゼロだけでは一般背景の十分性にならない。十分性は別の共変恒等式で閉じる。
4. **補助場の ambient polynomial と許容配置を分ける**: 補助場を含む表示が有限次数でも、
   (A\in\operatorname{Im}O[E]) のような場依存制約が付けば、独立変数の通常の多項式理論とは違う。
   自由背景の像条件を非線形に固定してよいかは、(E=E_0+t\Delta E) と (B\in\operatorname{Im}O[E_0]) を取り、
   (B\in\operatorname{Im}O[E]) の residual を exact に計算する。非零なら、有限な頂点表、BRST の独立場実現、
   functional measure を別の ledger item に保つ。
5. **homogeneity の no-go は表現を明記する**: 密度の重み (w\) に対し非零 Euler 微分が (w-1<0) なら、
   その変数と jet の有限多項式からは出ない。ただし補助場の消去は多項式を有理式へ変え得るので、これは
   「指定した変数・指定した補助場」の no-go であって、あらゆる場の再定義・追加補助場に対する不可能定理ではない。
6. **一様 scaling の blind spot を非等方 slice で破る**: conformal invariant な項は (E\mapsto zE) で分母が相殺し、
   逆行列式を持っていても多項式に見える。flat point を通る `diag(u,1,...)` のような非等方 slice で (1/u) や
   (\sqrt u) を露出させ、全 Taylor 係数または根の重複度で非多項式性を判定する。特定のゼロ場・定数場での終端を
   generic functional の終端と混同しない。
7. **signature と体積密度を次元ごとに点検する**: mostly-minus の実 coframe では
   (det g=(-1)^{d-1}(det e)^2)。任意次元の式に (sqrt{-g}) を使うなら偶奇を確認し、一般次元では
   (sqrt{|g|}) または向き付き密度として定義する。偶数次元の検査が奇数次元の real branch を保証しない。
8. **Euler 微分の道具そのものに正の対照を入れる** (受領側の再実装で実測): 場の不変量の対数 (\ln u) や係数関数の
   微分 (f^{(j)}(\phi)) を形式記号に置いて jet 空間で Euler 微分を取ると、全微分 (D) には chain rule を入れても、
   Euler--Lagrange の偏微分 (\partial L/\partial q^{(k)}) にその記号の jet 依存を戻し忘れやすい。指紋は「その記号が
   依る場の方程式だけが落ち、他の場の方程式は通る」。反証を探す検査では偽の不一致が finding に見え、修正候補まで
   誤りと判定しかねない。規約・曲率の anchor はその記号を通らないので捕まえない。→ 使う形式記号を**すべて**含む
   (F) で (E_q(DF)=0) (Euler 演算子は全微分を消す) を全場について確かめ、素朴な偏微分では同じ対照が落ちることも
   確かめる (対照の歯)。不一致を finding にする前に、この対照が通っていることを条件にする。

機械 anchor は [`density_frame_algebra.py`](../scripts/density_frame_algebra.py) (frame・接続・核・制限逆写像・動く像・
Fierz--Pauli からの自由 propagator) と [`covariant_action_audit.py`](../scripts/covariant_action_audit.py)
(任意 lapse の curvature・Euler 微分・解析的 null-kernel・非等方 slice)。これらは検査方法と公刊済みの標準恒等式を持ち、
個別論文の判定・式番号・誤り finding は持たない。

## <a id="sequential-integration-and-neutral-hypotheses"></a>21. 逐次の積分で落ちる項と、 対等な 2 仮説で渡す総当たり検算 (実測)

多変数の積分を 1 変数ずつ鞍点法・留数で処理した結果を検証するときの kernel。 検査方法だけを持ち、 個別論文の判定は持たない。

- **先に積分した変数の結果が、 後の変数にどう依るかを見る。** 1 段目 (他の変数を固定した積分) が厳密でも、 その結果は残りの変数の関数である。 2 段目でそれを定数として扱うと、 交差項と、 鞍点の 2 階微分への寄与が落ちる。 落とした項が小さい条件を、 落とした項と残した項の比として式で書く。 「ある極限で delta 関数になるから」 は大きさの評価ではない。
- **特異点が住んでいる変数で積分する。** 極や閾値の位置が複数の積分変数の組み合わせで決まるなら、 その組み合わせを 1 つの積分変数に取り直す。 残りの変数の積分は特異点を含まなくなり、 閉じた形で実行できることが多い。 逐次の近似を重ねた結果と、 取り直した変数での結果を比べる。
- **展開 parameter が 0 で幅が潰れる積分の順を避ける。** 小さい parameter δ = 0 で δ 関数になる変数を先に積分すると、 δ の負冪が出て Laurent 展開が要る。 別の変数から閉じるか、 全変数の連立の停留点で解くと、 特異性なしに δ の冪で展開できる。
- **Gauss の積は重みつき最小二乗として読む。** 当てはめた値・その誤差・当てはまりの良さに分かれ、 重みつき平均と残差は独立なので積分が因子に分かれる。 二次形式が重みつきなら、 直交分解もその重みの内積で取る。 重みなしで対角化すると、 本来は厳密な分離が近似に見える。
- **総当たりの検算には、 2 つの仮説を対等に渡す。** 検算役に「正しいと思う式」 だけを渡すと確認が返りやすい。 既存の式と新しい式を同じ形式・同じ重みで書いて渡し、 「どちらにも合わない所を全部報告する」 ことを依頼に含める。 対照として、 2 つの式が一致する特別な場合を必ず入れる (そこで両方が合わなければ検算側の誤り)。 定数は合わせ込まずに比べ、 合わせ込んだ場合は別の列にする。
- **測る量は仮説に依らない定義にする。** 切り替わりの位置や幅は、 どちらの式も使わずに数値から直接読む定義 (漸近形との比が半分になる点など) で測り、 そのあとで各仮説の予言と並べる。
- **低い次元の検算は、 周辺化と条件つきの区別を隠す。** 1 次元では行列の対角成分と逆行列の対角成分の逆数が一致するので、 どちらが効くかを区別できない。 非等方な設定を 2 次元以上で 1 つ入れる。 積分する変数と固定する変数の選び方、 分散の強さの領域ごとに、 効く組み合わせが変わりうる。
- **新しい式の限界も同じ検算で出す。** 新しい式が合わなくなる所を、 原因の候補 (止めた依存性、 捨てた極、 分散) ごとに分けて報告させ、 診断用の補正で誤差が消えるかを見る。 補正で消えない残差は「原因未特定」 として記録する。

## <a id="preregistered-comparison-receipt"></a>22. 事前登録した比較実験の受領

モデル・設定を比較する受領では、入力の同一性、意味の採点、集計規則、実際の採用を別々に記録する。
前提検証は [§12](#external-ai-referee-premise-verification)、隔離は
[cold-eyes-isolation](cold-eyes-isolation.md#sealed-sandbox) が持つ。本節はその比較実験への適用である。

1. **採点の答えは登録した版から読む。** working tree が更新されていても、登録した commit と path の
   blob を hash 照合して使う。最新版との不一致と登録版の欠落を区別する。登録規則を、受領時の常識で
   補正しない。仕様にある境界条件を試験点にして、規則の文と実装を対応づける。
2. **匿名の対応表は判定役を起こす前に固定する。** 対応表の hash、入力一覧、各入力の hash、匿名化の
   対象と変換を受領記録へ保存する。判定結果を受け取るときに同じものと照合する。採点原本を保持し、
   後からの補足・受領側の確認・集計を別 file にする。再実行で対応を振り直さない。
3. **数えられたことと正しく判定したことを分ける。** ケースの coverage、点数の和、根拠の file・行範囲、
   hash の一致は機械検査できる。行範囲が存在しても、そこで主張が立つとは限らない。汚染語の一致件数も
   汚染の意味判断とは別で、読む権限が無い文脈は未確認とする。
4. **複合した追加指摘は、前提の再現だけで丸ごと加点しない。** 比や数値を再現できても、そこに続く
   必要条件・実験との対応・修正要求まで確かめたことにはならない。確認した命題と未確認の命題を明示し、
   登録した加点単位に従う。部分点の規則が無いなら新設せず、未確認点を含む得点幅と規則への影響を別に示す。
5. **登録した判定規則は、良い成績ほど必ず選ばれる形とは限らない。** 「差が小さい場合」の枝は、
   その条件を満たすときだけ採る。どの枝にも当たらない結果は、そのまま報告する。
   規則の改善案や人の採用判断は、元の規則による結果と別に記録する。判定後の規則改訂を元の実験へ遡及しない。
   規則は、登録の前に、比べる 2 つを入れ替えて読み、同じ大きさの差が両側で同じ枝に落ちることを確かめる
   (実測: 両側に対称でない規則が、片方が大きく勝った結果を「どちらでもない」に落とした)。
6. **費用の代理量には、どの値をどう足したかを付ける。** assistant 行の usage の単純和、重複を除いた
   request 単位の token 数、請求量は別の量である。時刻から成果物の mtime までの差も作業時間の代理量で、
   実行中の時間とは限らない。main と子の範囲、欠損、重複の扱い、終了時点を明記し、自己申告で穴を埋めない。
7. **実験の原本と再利用用コードを分ける。** 回収した独立検算は保存し、共通 library の alias にして
   独立経路と数え続けない。一般手順だけを上げ、個別判定・未確認の導出・固有入力は呼び元に残す。
   再利用候補は実行契約・副作用・適用範囲を確認してから抽出する。
8. **次の比較に使う課題と、足す組の数え方も、先に決めておく。** 前の回で両方がほぼ満点だった課題は、差を測れないので
   次の比較に使わない。組を足すときは、同じ判定役に同じ数え方で当てさせ、前の組の判定は変えさせない。
   決めた組の数に届くまでは点だけを並べ、使い分けの勧めを書かない (実測: 途中で書いた勧めを、組を足した後に引っ込めた)。

## <a id="auxiliary-choice-independence"></a>23. 補助の選び方に依らない事を数で確かめる — 全部を一度に動かす 1 点と、 目盛の取り直し (実測)

質量殻の上の量が、 計算のために選んだ物 (ゲージの条件、 揺らぎの内積、 正則化の長さ) に依らない事を、 数で確かめるときの kernel。 検査方法だけを持ち、 個別の計算の結果は持たない。

- **結合を全部、 乱数の複素の値で一度に入れた 1 点を持つ。** 結合を 1 つずつ入れた検査は、 積の項 (結合 i × 結合 j、 3 次・4 次の積) を 1 つも見ない。 結合の数が多いと、 積の項を並べて試すこともできない。 答えは結合の多項式なので、 乱数の値を全部に入れた 1 点で補助の選び方だけを変えて差が 0 なら、 どの積の項もまとめて試したことになる。 複素の値を使うと、 実の値では打ち消し合う項も残る。 合わなかったときだけ、 1 つずつに分けて探す。
- **補助の選び方は、 1 点ごとに変える。** 当てはめに使う運動量の点のそれぞれに別の選び方を割り当て、 1 つの式に全部が乗るかを見れば、 当てはめと「依らない事」 の検査が同じ計算で済む。 式に乗らなかったときの原因はこれだけでは分かれないので、 同じ点で選び方だけを変えた比べも必ず 1 つ持つ。
- **補助の長さや質量を動かして残った差は、 「長さの単位の取り直し」 の形かを先に当てる。** 次元のある補助の量 μ を入れると、 質量殻の上でも、 全部の次元のある量 (質量、 基準の質量、 次元のある結合) が、 次元に比例して一緒に動く形の差が残りうる。 これは物理の違いではなく、 次元の無い比には残らない。 形は 1 つに決まる: 差 = 定数 × Σ (量の質量次元) × (量) × (その量での木の答えの微分)。 定数が 1 つで、 全部の点・全部の成分に効くかを見る。
- **その形を「木の答えに比例する」 と簡略しない。** 次元の無い結合だけなら木の答えの定数倍になることがあるが、 次元のある結合を足すと、 結合の次元の分だけ係数が変わる。 簡略した形で引くと、 答えと同じ桁の食い違いが残り、 「補助の選び方に依る」 と誤って読む (実測: 結合の次元を入れて引くと、 残りが 0.1 の桁から 1e-6 以下に落ちた)。
- <a id="corrected-units-on-the-input-side"></a>**輪で直した質量を単位にして「依り方が縮むか」 を見るときは、 答えだけでなく、 入力の側も同じ単位に替える。** 答えを直した質量で割るだけで、 切断・補助の長さ・次元のある結合を前の単位に止めると、 対数の中の比が選び方ごとに違い、 本物でない差が残る (実測)。 「全部の入力を直した単位に替えて流し、 答えを割る」 のと「元の行列から、 測る点で読んだ足し分を引いて流す」 のは同じ計算なので、 2 通りで流して一致を見れば、 替え忘れが見つかる。
- <a id="cancelled-by-construction"></a>**直した係数に入れて引いた分が消えるのは、 作り方からで、 結果ではない。** 差を、 (a) 測る点での値 = 引いた物そのもの、 (b) 測る点から答えの点までの対数、 (c) ほかの段、 に分け、 「縮んだ」 と書くのは (b) と (c) を見てからにする。 測る点は 2 通り以上で流す (答えの大きさの所に置いたときだけ縮むことがある。 時間的な側の答えでは、 空間的な点で測ると、 対数の虚部が残る)。 断りは、 同じ仕組みで消える行の全部に付ける (実測: 係数を全部直した行にだけ付け、 係数を 1 つだけ直した行の、 同じ理由で消える分に付け忘れて、 照らしで見つかった)。
- <a id="lowest-root-is-not-the-named-mode"></a>**「いちばん低い解」 の順で選んだ物が、 頼まれた種類の物かを、 0 の向き (固有ベクトル) の中身で確かめる。** 結合やシートを変えると、 順番は入れ替わり、 同じ量子数の別の成分の解が一番下に来る (実測)。 中身の割合を表の列に出し、 頼まれた種類の物が別に在れば両方を載せる。
- **依る量も 1 つ並べる。** 質量殻の外の値、 図ごとの値、 脚の留数が、 同じ変更で実際に動いているのを出力に出す。 全部が動かないなら、 選び方が計算に届いていない ([#foil-negative-control](#foil-negative-control) の対照)。
- **依らない事は、 正しい事の証明ではない。** 頂点の 1 つを、 対称性を保ったまま間違えても、 答えは選び方に依らない。 既知の量 1 つと、 別に組んだ頂点での計算を別に持つ ([#independent-second-eye](#independent-second-eye))。
- **照らした側が答えの表を先に読んでいたら、 そう記録する。** 計算の道が別でも、 値を知って組んだ計算は伏せた照らしではない。 合わせるのに使った自由度 (全体の符号、 結合の位相) を数えて書く。

## <a id="sibling-routing"></a>16. 隣接 doc への routing

自著の投稿前検査 = [`paper-audit.md`](../../claude-config/conventions/paper-audit.md) / ノートの書き方 = [`physics-notes.md`](../../claude-config/conventions/physics-notes.md) / 数値検証 kernel = [`scientific-computing.md`](../../claude-config/conventions/scientific-computing.md) / 審査側 = [`peer-review-workflow.md`](../../claude-config/conventions/peer-review-workflow.md) / 文脈手術時の散文 sweep = [`paper-audit.md#relocation-rebinding-sweep`](../../claude-config/conventions/paper-audit.md#relocation-rebinding-sweep) / 検出失敗 RCA の方法論 = [`convention-design-principles.md#detection-zero-location`](../../claude-config/docs/convention-design-principles.md#detection-zero-location) / 委譲・cold-eyes の機構 = [`multi-session-coordination.md`](../../claude-config/conventions/multi-session-coordination.md)。 **どう回し続けるか (導出 state・台帳 3 種・retro・無人層・fresh session の手順) = [`verification-cycle-ops.md`](verification-cycle-ops.md)**。 符号・全体規格化を持つ印字量の外部 anchor 登録簿と foil の歯 = [`scripts/check-sign-anchors.py`](../scripts/check-sign-anchors.py) ([§3 全体反転 foil](#global-flip-foil))。 campaign の道具 = 層1 [`scripts/ledger-commit-cadence-gate.py`](../scripts/ledger-commit-cadence-gate.py) + [`scripts/verification-campaign-report.py`](../scripts/verification-campaign-report.py) + [`scripts/gpt_measurements.py`](../scripts/gpt_measurements.py) (数学 library、 [§定義 level 判定](#definition-level-judge))。 **決定を AI が原稿に実装する pass の意図記録 (hunk → finding / decision / 裁量 / 削除 の sidecar + commit 前 gate `check-edit-intent.py`) = [`edit-intent-record.md`](edit-intent-record.md)** (= [§12](#external-ai-referee-premise-verification) の次の station、 2026-09-08)。
