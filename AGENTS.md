# AGENTS.md — Relca 実装規約

最初に `README.md`、`docs/README.md`、`fixtures/README.md` を読んでください。
構文は `docs/guide/dsl.md`、出力と保証の範囲は同じディレクトリのガイド、
動作例は `examples/invoice/` を参照します。

## 崩さない境界

- **Fail closed。**未対応の構文・制約・分布・バックエンド能力は `unsupported` / `invalid`。
  黙って省略せず、`satisfied` 以外で exit 0 にしない。
- **観測と潜在を分ける。**方策・業務判断の条件式から潜在値を読ませない。
- **Agency と O/F/P/J/U/E/L は宣言でなく分析出力。**Capability の操作契約と区別する。
- **Actor の種別名から意味を推測しない。**独立性は名前でなく根拠の系譜で判定する。
- **Silent Cut 禁止。**除外・保留を明示し、未宣言を警告する。
- **業務上の上限と計算上の切断を分ける。**計算の上限に達し、判定に必要な探索が残る性質は `inconclusive`。
  切断までに確定した違反があれば、全体の判定では `violated` が `inconclusive` より優先される。
  未完了案件を成功・失敗へ変換しない。
- **非決定性を一様乱数で埋めない。**シミュレーションを全スケジュールの検証と呼ばない。
- 確率未入力を一様分布、単価未設定を 0 円として扱わない。

## 検査

- 変更ごとに `./scripts/check.sh`。fmt、clippy (`-D warnings`)、workspace の試験、版つき節番号と受入表の照合を順に実行する。
  続いて `cargo build --quiet -p relca-cli` で現行の CLI をビルドし、確認用ページ、NFR の記録ツール、復旧・削除モデルの順で検査する。
  最初に失敗した段で停止する。同じソースでの合格は記録され、`--force` で再実行する。
- PATH 上に `cargo-nextest` があれば test は `cargo nextest run --workspace` の後に
  `cargo test --doc --workspace`。無ければ従来の `cargo test --workspace` で doctest も含めて実行する。
  選択はログに出す。`.config/nextest.toml` で同時16試験、再試行なし、時間切れによる打切りなしとし、
  標準の非最適化 build を使う。nextest の失敗を fallback で隠さない。
- job を並列に実行する大きな試験は16枠中4枠を予約し、試験内の worker も最大4。
  共通比較器の self-test は `fixtures` の `fixture_match` と `conflicts` の `wire` に各1写しを残し、
  異なる試験名と照合内容を保つ。
- 版つき節参照の照合は、既存の来歴番号に限る。番号の実在は `docs/design-sections.txt` で照合する。
  新しい説明は `docs/guide/` や実在する fixture を参照する。
  この索引は本文や機能の実装済み範囲を示すものではない。
- 意味論は fixture の手計算と独立参照で検証する。
  壊した対が落ちることも確認する。
- stdout/stderr/exit の現行 golden は完全一致の回帰検査。
  更新は `CARGO_NET_OFFLINE=true TMPDIR=.tmp ./scripts/update-snapshots.sh`。
  過去 build の byte 互換は要求しない。
  snapshot 一致を意味論の正しさや全範囲の証明にしない。
- 検査結果は実行条件と未確認事項を分けて報告する。

不具合報告や提案は [Issues](https://github.com/CAPHTECH/relca/issues) で受け付けます。プルリクエストを提出できるのはリポジトリのコラボレーターのみです。取り込み前の権利確認と検査は `CONTRIBUTING.md` を参照してください。
