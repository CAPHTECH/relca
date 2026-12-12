# 業務要件と証拠を記録する

業務要件と判断の履歴を [relca-nfr/v1 スキーマ](relca-nfr-v1.schema.json) に沿って記録できます。ローカル処理には Python 3 の標準ライブラリを使います。請求書の[記入例](../../examples/invoice/nfr/requirements.json)は合成データです。

## 要件と確認方法

- `requirements` に安定した `id`、正の整数の `revision`、原文 `text`、担当者 `owner`、出所 `origin`、参照先 `source`、対象 `target`、確認方法 `methods` を記録します。出所は `customer`（顧客要求）、`expert`（専門家判断）、`derived`（導出）、`measured`（実測推定）、`placeholder`（仮置き）です。
- `goal` は数値で定義できた要件に記録します。開始、終了、分母、観測窓、期限と単位、比較演算、閾値、除外理由が揃うと記入できます。初版は指定した有限の到着列を全件数える `all_arrivals` と、到着ごとの整数分 `min` を扱います。閾値は `"19/20"` のような既約分数文字列です。端点は `"0"` と `"1"` を使います。
- INV-01 は `case.received` から `end.posted` への初到達を各案件で測ります。期限ちょうどを含め、差戻し、拒否、取消、確定した未登録も分母に含めます。この割合の期待値と、ある営業日に割合を達成する確率は別の量です。起点や分母が未確定なら `pending` に質問と担当者を記録します。保存期間など確認方法の未割当は `methods: []` のまま残ります。
- 承認前の登録禁止（INV-02）と同一案件の二重登録禁止（INV-03）にはそれぞれ確認方法を指定します。定性要件では `goal` を省略できます。

## 検証とモデル結果の取り込み

次のコマンドはリポジトリのルートで実行します。最初のコマンドで正規化した要件JSONを標準出力に書き出します。[分母を欠いた対照](../../examples/invoice/nfr/broken-missing-population.json)では exit 3 と `$.requirements[0].goal.population` が返ります。

```sh
python3 -B scripts/nfr.py validate examples/invoice/nfr/requirements.json
cargo build -p relca-cli
mkdir -p .tmp
status=0
target/debug/relca check examples/invoice/nfr/model.relca > .tmp/invoice-report.json || status=$?
python3 -B scripts/nfr.py record-model examples/invoice/nfr/requirements.json \
  --model examples/invoice/nfr/model.relca --report .tmp/invoice-report.json \
  --exit "$status" --build "sha256:$(sha256sum target/debug/relca | cut -d' ' -f1)" \
  --requirement INV-01 --id INV-MODEL-1 --artifact invoice-report.json \
  --kind cohort --reference OnTime > .tmp/invoice-evidence.json
python3 -B scripts/nfr.py export .tmp/invoice-evidence.json \
  --model examples/invoice/nfr/model.relca
```

`record-model` は既存の `check` と `explain` の網羅レポートを読みます。実行時の exit を `--exit` に、使用したビルドを識別できる情報を `--build` に記入します。同じモデル入力の SHA-256 と既存レポートの SHA-256 を記録します。入力の要件、モデル、レポートは読み取り専用です。書き出すJSONは別のファイルに保存してください。確認ページは `artifact` を書き出した要件JSONのディレクトリからの相対パスとして解決します。確認ページには `check` または `explain` の JSON 出力を `--check` で渡します。モデル証拠の成果物ハッシュが渡したレポートに一致する場合は、そのレポートをリンク先として優先します。

証拠の `model_evaluation` には、実効構成とシナリオ、上限、Cut と `loses`、仮定、未検査事項、参照行、実行版、レポート最上位の `verdict`、実際の `exit` を保存します。レポートから一意に得られる参照のソース位置、または位置が不明な理由も記録します。Cut の `undeclared` と `unresolved` は既存レポートの表記を保持します。値の撤回は `cut.defer_effects` と参照行の `null` や理由に残ります。[結果の読み方](results.md)にレポートの規則があります。

`evidence[].result` は参照した個別の判定です。定性要件では `--kind property --reference 'contract Controls #1 invariant'` のように性質のIDを選びます。割合目標では、期限付き性質を分子とする全流入 `cohort`、または同じ割合水準の全流入 `quantile` を使います。後者は比較演算が `>=` のとき、分位点と期限を比較します。端点を分数のまま比較するため、丸めによる合否の変化を避けられます。区間が閾値をまたぐ場合、値が撤回された場合、起点・終点・分母・除外条件が対応範囲に収まらない場合は判定を保留します。観測窓の記述とモデルの到着列や負荷との対応は、記録する人が確認します。レポートの最上位判定、個別の業務要件、実際の業務の結果は、それぞれ確認してください。

## 候補、採否、外部試験

同じ要求ID・版を参照して、候補ごとに `candidates` に操作条件と証拠IDを記録します。操作条件の `origin` と `source` は値の出所です。人の採否は `decisions` に時系列で追記します。`python3 -B scripts/nfr.py digest FILE --candidate INV-OPTION-A` で、その時点の要件と操作条件を結ぶ `subject_sha256` を取得します。値を変更した候補を採用する際は、更新した対象について判断を記録します。次の候補では、承認28分と登録2分で登録に至る案件の合計が30分です。試験の閾値として採用する操作だけを候補の `conditions` に書けます。

```json
{
  "id": "INV-OPTION-A",
  "requirement_id": "INV-01",
  "revision": 1,
  "conditions": [
    {"operation": "Ledger.post", "operator": "<=", "value": 2, "unit": "min",
     "origin": "derived", "source": "合成手計算と INV-MODEL-1"}
  ],
  "evidence_ids": ["INV-MODEL-1"]
}
```

```json
{
  "candidate_id": "INV-OPTION-A",
  "status": "adopted",
  "actor": "請求責任者",
  "at": "2026-01-02T10:00:00+09:00",
  "reason": "合成モデルで期限と独立した登録規則を確認した",
  "target_revision": 1,
  "subject_sha256": "a271e815bef9d17f24d67015d4e08c856cbff8235cc1b971dbecb2b244cd8cd5"
}
```

外部方法の実行後は `evidence` に証拠ID、`requirement_id`、`revision`、`method`、`input_sha256`、`artifact` と個別の `result`（`verdict` と `reason`）を追記します。成果物は再確認できる場所へ保存します。成果物自体のハッシュは `artifact_sha256` に記録できます。未実行の方法は証拠欄が空のままです。操作の試験結果や論理検証は、それぞれ用いた方法の証拠になります。

`export` の `document` に全記録が残ります。採用可能な数値条件として読む欄は `adopted_conditions` です。最新の判断が `adopted` で、対象ハッシュが現行の要件・操作条件と一致し、目標が確定し、出所が仮置き以外の候補を載せます。撤回時は `withdrawn` を追記します。 `model_evidence` には指定したモデルハッシュ・実効構成・実効シナリオと一致した証拠だけを `current` として個別判定付きで載せます。異なるものは `historical`、モデル未指定なら `unmatched` です。モデル結果から採否は決まりません。複数の方法を通算した合否の判定は利用者が根拠を照合して行います。

要求を改訂する際は、旧版の要件・候補・判断・証拠を、成果物への相対パスを保って版ごとに保存します。`validate` と `export` は、記録内に定義されていない要求版を参照する候補や証拠を拒否します。確認ページに異なる要求版の証拠を含む記録を渡すと、不整合を警告し、その証拠の行を旧版と表示します。方法や判定が未知の行では、要求版の照合より先に未解釈を表示します。

組み込みの検証はスキーマの構造に加え、ID、版、割当方法、参照先、既約分数、採否履歴、モデル最上位の判定と exit の整合を確認します。外部成果物の内容や出所、ビルド指定の正しさは、参照先で確認してください。
