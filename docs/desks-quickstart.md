# 係の窓の使い方 — AI との仕事を、窓に分けて進める

> *In English:* paste the [sentence below](#request-text) into a new Claude Code session in the desktop app, and that session opens separate windows for discussing, writing and checking, listed under it as a tree. Add "Work in English" at the end.

AI と長く話していると、相談と作業と確かめが 1 つの窓に混ざり、AI は自分が書いた物を自分で確かめることになります。仕事を係の窓に分けると、

- あなたが話す窓は 1 つで済みます。ほかの窓が作業をしている間も、話を続けられます。
- 書いた窓とは別の窓が確かめるので、間違いが見つかりやすくなります。

## 並び方

Claude のデスクトップアプリ（Code タブ）の左の一覧に、仕事ごとの木で並びます。

```text
春の発表の指揮所       あなたが話す窓。頼みを受けて、係に回す
 ├ 春の発表の対話所    中身の相談と、文案づくり
 ├ 春の発表の書記所    ファイルに書く、計算する、図を作る
 ├ 春の発表の検収所    書いた窓とは別の目で確かめる
 └ 春の発表の弁護役    「既知だ」「意義が小さい」と言われたとき、仕事を守る側で考える
授業の準備の指揮所     別の仕事は、別の木になる
 └ 授業の準備の書記所
```

## 始め方

Code タブで、仕事のフォルダを選んで新しい窓を開き、次の 1 文を貼ります。〈 〉は、仕事の名を入れ、残りはどちらかを選びます。

<a id="request-text"></a>

```text
https://github.com/odakin/ai-collaboration/blob/main/conventions/desk-windows.md を読んで、この窓を「〈仕事の名〉」の指揮所にして。規模は〈小さく／全部〉、Fable は〈使わない／使う〉。
```

- **小さく**: 起こす窓は書記所 1 つだけです。相談と確かめは指揮所がします。
- **全部**: 4 つの係を起こします。

## 契約ごとの選び方

利用枠は全部の窓で共通なので、窓を増やすほど早く減ります。

| 契約 | 選び方 |
|---|---|
| Pro | 「小さく」「使わない」。Fable は枠に入っておらず、使うと別払いになります |
| Max・Ultra | 「全部」でも。Fable は、週の枠の半分まで使えます |

無料の契約では、Claude Code を使えません（[公式の料金表](https://claude.com/pricing)、2026 年 12 月に確認）。「使う」を選ぶと、どの窓で Fable に替えるかを AI が教えます。替えるのは、その窓のモデルの欄で、あなたがします。

## 共同研究者の AI に頼む

共有の repo に掲示板（`board/`）があれば、指揮所に「掲示板で、〈相手〉の AI に〈頼むこと〉を頼んで」と言います。頼みは repo に残り、相手の AI が引き受けて、結果を同じ所に返します。掲示板が無ければ、「この repo に掲示板を置いて」と頼みます。

## やめ方

指揮所に「終わりにして」と言います。途中の仕事をファイルに残してから、係の窓をアーカイブします。消えるわけではなく、あとで開き直せます。

---

AI が読む手順 = [conventions/desk-windows.md](../conventions/desk-windows.md)
