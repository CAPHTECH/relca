# Relca

Relca は、業務の流れを小さなモデルに書き、起こりうる進み方を上限の範囲ですべて調べるツールです。
モデルには、誰が何をどの順で行うか、どの資源を使うかを書きます。
承認漏れ、職務分離の破れ、期限超過、資源の取り合い、デッドロックを、再生できる反例つきで見つけます。
変更案を同じ条件で並べて、時間、費用、品質、人の負荷を比べることもできます。

人、AI、サービス、文書、規則、台帳、外部の当事者を、どれも Actor として同じ形で書きます。
調べる対象は入力したモデルです。実際の業務や外部システムが正しいと認定するものではありません。

[v0.1.0 リリースノート](RELEASE_NOTES.md)

## 使い始める

Rust 1.88 以降と Cargo が必要です(edition 2024)。検査のスクリプトには Python 3 と bash も使います。
この節のコマンドはリポジトリのルートで実行します。

```sh
cargo build --locked --release
./target/release/relca check fixtures/exec-separation/model.relca
```

この[職務分離モデル](fixtures/exec-separation/model.relca)では、入力を `c1`、承認を `a1` が担当します。標準出力に出る JSON の最上位の `verdict` は `satisfied`、終了コードは 0 です。

### 同じ人が入力と承認を行える場合

[違反を再現するモデル](fixtures/exec-separation.broken-shared-approver/model.relca)では、承認の実行者に `c1` を加えています。

```sh
./target/release/relca check fixtures/exec-separation.broken-shared-approver/model.relca
```

最上位の `verdict` は `violated` です。`properties[]` の `id` と `verdict` を見ると、資源の容量制約 `safety no_resource_overcommit` は `satisfied`、職務分離の契約 `contract Controls #1 separation` は `violated` です。

反例を見るには、次のコマンドを単独で実行します。違反例の `check` と `explain` はどちらも、違反を検出した結果として終了コード 1 を返します。

```sh
./target/release/relca explain fixtures/exec-separation.broken-shared-approver/model.relca
```

`explanation.counterexamples[].steps` に反例の手順が入ります。入力と承認の開始・終了の段（`kind` が `start` または `finish`）では、時刻、Actor、操作、実行者、ソース上の位置を確認できます。

| 時刻 | 出来事 |
|---|---|
| 0min | `c1` が入力を始める |
| 1min | `c1` が入力を終え、続けて承認を始める |
| 2min | `c1` が承認を終える。ここで職務分離の契約が破れる |

充足例と違反例はどちらも、分析の対象範囲を示す Cut を宣言していないため、標準エラーと JSON の `diagnostics[]` に警告 `W-CUT-0` が出ます。この警告は判定や終了コードに影響しません。

モデルを調べるときは release build を使ってください。最適化しない debug build(`cargo build`)は、大きなモデルで数倍遅くなります。
自分のモデルを書くときは [DSL の書き方](docs/guide/dsl.md) を参照してください。

## できること

| やりたいこと | コマンド |
|---|---|
| 1 つの業務モデルで、規則の破れや詰まりを網羅的に探す | `check`、`explain` |
| 指摘がある場合だけ修正し、修正後の値か元の値を後続へ渡す | 値を返す `if`。`check`、`explain`、`simulate` |
| 差し戻しや再確認を、初回を含む上限回数つきの `repeat` で書く。本体に `fork` と `join all` を置ける | `check`、`explain`、`simulate`、`compare`、`diff`、`sensitivity`。`mutate` は一部の種類だけ |
| 判定に必要な根拠源を `evidence_basis` で求め、読取りの削除を検出する | `check`、`explain`、`mutate`、`compare`、`diff`、`sensitivity` |
| 同じ人が前の操作で根拠源を読み、後の操作では生成物だけを見る形を区別する | `check`、`explain`、`simulate` の段ごとの観測と責務。読取りの削除は `mutate` |
| 知識を記録へ登録し、後の読取りへ由来を引き継ぐ | `registers [Notes]` と `reads [Notes]`。`check`、`explain`、`simulate`、`mutate`、`compare`、`diff`、`sensitivity` |
| 確かめた値と使う値が同じ版であることを `same_version` で求める | `check`、`explain`、`mutate`、`compare`、`diff`、`sensitivity`。`simulate` は標本中の違反だけ |
| 契約を適用する構成を `applies_to` と理由で明示し、範囲外を未検査として残す | `check`、`explain`、`simulate`、`compare`、`diff`、`mutate`、`sensitivity`、`conform` |
| 判断の所在や行使回数の導出に使う計算量を増やす | `check`、`simulate`、`explain` の `--agency-limit-scale N`(既定1、最大1000) |
| 時間、費用、品質、人の負荷を標本で見積もる。複数の案件が同じ時刻に重なる負荷も、順序が結果に効かないと確かめられれば評価する | `simulate` |
| 経過時間・作業・費用の期待値を `metric mean.…` で求め、`verify metric` や `compare` の必須条件・目的に使う | `check`、`explain`、`compare`。`simulate` は標本の平均だけ |
| 基準案との優劣が変わる点や、容量を増やしても時間が縮まらない点を探す | [費用と所要時間の例](examples/compare-series.md)で `compare --mode exhaustive --baseline NAME` |
| 現行と変更案など、複数の構成を同じ条件で並べる | `compare`、`diff` |
| 相手ごとに変更理由を書き、能力の差し替えで説明できる差分をまとめる | `intent from A to B`、`replace X.c with Y.d`。照合は `diff` |
| 到着量や所要時間などの前提を変えて、結論が変わるかを見る | `sensitivity` |
| 検査そのものが誤りを捕まえるかを確かめる | `mutate` |
| 実際の業務ログが、モデルの契約に沿っているかを照合する | `conform` |

## 結果の読み方

exit は次のとおりです。

| exit | 判定 | 意味 |
|---|---|---|
| 0 | `satisfied` | 上限の範囲で、すべての性質が成り立った |
| 1 | `violated` | 成り立たない性質があった |
| 2 | `inconclusive` | 計算の上限に達したなどの理由で、判定できなかった |
| 3 | `invalid` | 入力が誤っている |
| 4 | `unsupported` | 未対応の構文や機能を含む |
| 5 | `vacuous` | 性質の前件が一度も起きず、検査として働いていない |

終了コードとあわせて、JSON の `verdict` と `properties[]` で全体と性質ごとの判定を確認してください。`assumptions` には分析の前提が入ります。未検査事項は `unchecked`、Agency の導出で扱えなかった項目は `agency.unchecked` に記録されます。出力される欄はコマンドや入力によって異なります。
判定は、次の区別を守ります。

- **計算の切断と業務の打切りを分ける。** 計算の上限に達し、判定に必要な探索が残る性質は `inconclusive` です。切断までに確定した違反があれば、全体の判定では `violated` が `inconclusive` より優先されます。終わっていない案件を、成功にも失敗にも数えません。
- **網羅探索と標本推定を分ける。** `simulate` の結果を、すべての進み方で安全だという保証として扱いません。
- **観測できる値と、本当の値(潜在の値)を分ける。** 業務の判断が潜在の値を読むモデルは、静的なエラーにします。
- **黙って省略しない。** 未対応の機能は `unsupported` にします。確率が書かれていなければ一様分布、単価が書かれていなければ 0 円、とは扱いません。

詳しくは [結果の読み方](docs/guide/results.md) と [保証の範囲](docs/guide/guarantees.md) を参照してください。

## コマンド

| コマンド | 対象と限界 |
|---|---|
| `check <path> [--agency-limit-scale N]` | 有限モデルの網羅探索。切断に関わる性質は判定を保留する。倍率はAgency導出だけに使い、状態探索の予算は変えない |
| `explain <path> [--configuration NAME] [--scenario NAME] [--agency-limit-scale N]` | check と同じ解析に、契約・安全性・デッドロックの反例と位置を加える。再生できない反例は採用しない |
| `simulate <path> [--agency-limit-scale N]` | 宣言した反復数と seed による標本推定。解決されていない非決定に出会ったら拒否する |
| `compare <path> --plans A,B[,C...] --mode exhaustive\|simulation [--scenario NAME] [--baseline NAME]` | 同じ条件の構成を並べる。宣言した必須条件と目的は、性質の検査と分けて評価する。`--baseline` は網羅モードで基準案との差と優劣の逆転を示す |
| `diff <path> --from A --to B` | 構成、契約、Agency(判断の主体)の差分。計算していない種類は `unchecked` に残す |
| `mutate <path> [--set bpr-default] [--configuration NAME] [--scenario NAME] [--mutant-limit N] [--kinds k1,k2] [--sites ID1,ID2]` | 変更を生成し、検査が差を捕まえるかを調べる。受理した計算上限は既定128、最大4096。選外は明示。未対応種があれば実行0件でもexit4。未対応が無く実行0件ならvacuous/exit5 |
| `sensitivity <manifest.json> --mode exhaustive\|simulation` | 指定した有限の点だけを分析する。網羅モードでは[期待値の範囲](docs/guide/results.md#平均の感度分析)も集計する |
| `conform <spec> --log <events.jsonl> --scope event-contracts\|approval-burden` | 観測ログの照合。欠けた記録を成功に置き換えない |
| `estimate <model> --log <events.jsonl> --spec <estimate-spec.json> [--configuration NAME]` | ログから確率・所要時間の候補と出所を出す。モデルは書き換えない |
| `verify <path>` | 外部の検証エンジンにはまだ接続していない。`unsupported`、exit 4 |

## 文書と例

- [DSL の書き方](docs/guide/dsl.md): 最小モデルと主な構文
- [根拠源を求める例](examples/evidence-basis.relca): 引数を通じた根拠と直接の読取り。[上流の読取りを外した対](examples/evidence-basis-missing.relca)は違反になる
- [段ごとの観測の例](examples/stage-observation.relca): 入力時には請求書を読むが、確認時には入力結果だけを受け取る。確認の段に W-RESP-3 が出るが、警告だけで exit は変わらない
- [知識を記録へ登録する例](examples/record-provenance.relca): 最後に正常終了した登録の由来を引き継ぐ。記録経由の到達は、原本を直接読んだことや独立した根拠源の追加とは区別する
- [確かめた版を承認する例](examples/same-version.relca): 正常終了した最後の確認の引数と照合する。[別の呼出しの結果を承認する対](examples/same-version-reused.relca)は、値が同じでも違反になる
- [構成ごとに契約を選ぶ例](examples/configuration-contracts.relca): Old は1分、New は2分で終了。承認の契約は New だけに適用し、Old の範囲外の契約を満たしたとは数えない
- [相手ごとに差し替えの理由を書く例](examples/capability-replacement.relca): A→B と C→B の各10行をそれぞれの宣言で説明する。compare は理由を照合せず、未検査に残す
- [結果の読み方](docs/guide/results.md): 判定、exit、JSON の主な欄
- [保証の範囲](docs/guide/guarantees.md): 分析モード、上限、検査していない事項
- 業務要件の出所、担当、証拠、判断の履歴を記録する手順は [業務要件と証拠を記録する](docs/guide/requirements.md) を参照してください。
- 復旧時間や保存下限、削除完了の期限をモデルで検査する手順は [復旧と保存・削除の合成例](examples/invoice/operational/README.md) を参照してください。
- [請求書の例](examples/invoice/README.md): 入力、手計算、実行コマンドと境界
- [fixture の索引](fixtures/README.md): 正しい例と、わざと壊した対、手計算の読み方
- [受入対応表](docs/guide/acceptance.md): 受入の 39 項目と根拠の所在
- [モデル記述の補助資料](skills/README.md): 構文の早見表と確認用ページ

## 開発

| path | 中身 |
|---|---|
| `crates/relca-core` | Parser、型検査、状態展開、参照実行、確率、品質、構成比較 |
| `crates/relca-cli` | CLI と、JSON 出力の照合試験 |
| `crates/relca-test-support` | 試験専用の共有比較器。通常の build の依存には含めない |
| `fixtures/` | モデル、手計算、期待する JSON、呼出し条件 |
| `examples/invoice/` | 請求書のモデルと検算 |
| `docs/guide/` | 利用ガイドと受入対応表 |
| `scripts/` | 検査と snapshot の更新 |

変更したら `./scripts/check.sh` を通してください。fmt、clippy (警告をエラーとして扱う)、workspace の試験、節参照、Phase 1 の39行対応表を順に検査します。
続いて `cargo build --quiet -p relca-cli` で現行の CLI をビルドし、確認用ページ、NFR の記録ツール、復旧・削除モデルの順で検査します。
最初に失敗した段で停止します。
`cargo-nextest` が PATH にあれば、`cargo nextest run --workspace` で unit/integration test を並列実行し、続けて `cargo test --doc --workspace` で doctest を実行します。
設定は `.config/nextest.toml` にあり、通常の試験は1枠、job を並列実行する大きな試験は4枠を使い、全体を16枠に収めます。試験内の job worker は最大4です。失敗時の再試行や時間切れによる打切りはせず、最適化しない標準の test build を使います。
nextest が無ければ、従来どおり `cargo test --workspace` で doctest も含めて実行します。選んだ実行方法はログに表示し、nextest 自体のエラーを fallback で隠すことはしません。
共通比較器の self-test は、既存の `fixture_match` と `wire` の名前を保ち、`fixtures` と `conflicts` の各試験 binary に1写しずつ置きます。他の試験は同じ比較器を共有するため、その self-test を重複して取り込みません。
同じソースで一度合格すると記録され、`--force` を付けると回し直します。
一時ファイルはソース木の中に置きます。既定は `.tmp` で、`TMPDIR` がソース木の中を指す場合はその場所を使います。
オフラインで回すときは、Cargo の依存ライブラリを先にキャッシュしてください。

stdout、stderr、exit は、現行の golden と完全に一致するかで回帰を検査します。
出力を意図して変えたときは、`CARGO_NET_OFFLINE=true TMPDIR=.tmp ./scripts/update-snapshots.sh` で更新します。
snapshot の一致は、手計算や独立した参照実装の代わりにはなりません。

## ライセンスと貢献

Apache-2.0([LICENSE](LICENSE))。Copyright 2026 CAPH TECH Inc.
公開先は <https://github.com/CAPHTECH/relca> です。crates.io には公開しません。
不具合報告や提案は [Issues](https://github.com/CAPHTECH/relca/issues) で受け付けます。プルリクエストを提出できるのはリポジトリのコラボレーターのみです。取り込み前の権利確認と検査は [CONTRIBUTING.md](CONTRIBUTING.md) を参照してください。
バイナリを再配布するときは、LICENSE と NOTICE を添え、同梱する依存ライブラリのライセンス条件と、必要な表示も確認してください。
