---
name: design
description: Use before planning a large piece of work that needs judgment (a new feature, a PoC, a refactoring, a fix across modules; "設計を考えて", "方針を立てて"), to settle whether it is a short PoC or a product and design to fit. Judging a finished change is the `reviewer` agent's job.
---

# Design

判断を伴う大きな作業の方針を立てる前に、目的(PoC か製品化か)と見積りを決め、目的に合った手順で設計する。

## 目的と見積りを決める

1. タスクの見積り(工数・期限)と目的を、タスクの記述と依頼から確かめる
2. 短期・小規模でコンセプトを試すなら PoC、続けて使い保守するものなら製品化に決める。決めきれなければユーザーに確かめる(PoC を製品化と同じ前提で設計すると、見積りを大きく超えるため)
3. PoC なら`references/poc.md`、製品化なら`references/product.md`に従う

## 返すもの

- 選んだ目的(PoC / 製品化)と根拠(見積り・期限・示したいこと)
- 選んだ目的のファイルの返すもの
