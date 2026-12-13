# Relca v0.1.0

初回のソース配布版です。業務の担当者、操作順、資源、契約をモデルに記述し、承認漏れや職務分離違反、期限超過、資源の競合、デッドロックを調べられます。`check` で検査し、`explain` で反例の手順とモデル上の位置を確認できます。構成案の比較、標本による時間・費用・品質・負荷の推定、前提を変えた感度分析、観測ログとの照合にも対応します。

## ソースから試す

Rust 1.88 以降と Cargo が必要です。ソースのルートでビルドし、職務分離の充足例と違反例を実行します。

```sh
cargo build --locked --release
./target/release/relca check fixtures/exec-separation/model.relca
./target/release/relca check fixtures/exec-separation.broken-shared-approver/model.relca
```

充足例は JSON の `verdict` が `satisfied` で終了コード 0、違反例は `violated` で終了コード 1 です。違反例を `explain` で実行すると、同じ人が入力と承認を行う反例を確認できます。詳しい手順は [README](README.md) を参照してください。

## 保証範囲と制約

- 網羅探索で確認できるのは、入力した有限モデルと宣言した前提、上限の範囲です。実際の業務や外部システムの正しさは認定しません。
- 計算の上限で探索が切断されると、判定に必要な探索が残る性質は `inconclusive` になります。確定した違反があれば、全体の判定では `violated` が優先されます。
- `simulate` の結果は標本による推定です。外部検証エンジンには未接続で、`verify` は `unsupported`（終了コード 4）を返します。

詳しくは [保証の範囲](docs/guide/guarantees.md) を参照してください。

## 出力台帳とライセンス

従来の開発版 `0.0.0` から、結論台帳の `producer.version` と、適用時に記録する組み込みバックエンドの版が `0.1.0` になります。台帳スキーマは引き続き `relca-conclusion-ledger/v1` です。

ライセンスは [Apache-2.0](LICENSE) です。
