# 基準案との費用・所要時間の比較

## Local の精度と期待費用

Cloud は1案件を10円で完了します。Local は初回に6円かかり、失敗した場合は20円で必ず修復します。業務の終了条件は両案で同じです。初回成功確率を `p` とすると、Local の期待費用は `6 + 20(1 - p)` 円です。最小化目的 `mean.Cost` について、差は各点の費用から比較先の費用を引いた値です。

| 案 | 初回成功率 | 期待費用（円） | Cloud との差（円） | 前点との差（円） |
|---|---:|---:|---:|---:|
| Cloud | 100% | 10 | 基準 | |
| Local79 | 79% | 51/5 | +1/5 | |
| Local80 | 80% | 10 | 0 | −1/5 |
| Local81 | 81% | 49/5 | −1/5 | −1/5 |

79%で Cloud が安く、80%で同額、81%で Local が安くなります。比較に使う精度・単価は例示の仮定です。所要時間の差、再修復、運用の固定費は費用の判断に含めていません。

`--baseline Cloud` で Cloud を基準に指定すると、JSON の `evaluation.series` に `mean.Cost` の比較が出ます。`points` は `--plans` の順に Local79、Local80、Local81 となり、`relation` は順に `worse`、`equal`、`better` です。同額を挟んで優劣が変わるので、Local81 で `reversal: true` になります。

```console
relca compare examples/compare-cost-series.relca --plans Cloud,Local79,Local80,Local81 --mode exhaustive --baseline Cloud
```

## 前処理容量と平均所要時間

1案件につき4分の前処理を3本行います。同時に後工程の準備を始め、準備に8分かかります。前処理3本と準備がすべて終わると、後工程の完了処理に2分かかります。容量を `c` とすると、完了時刻は `max(4 × ⌈3/c⌉, 8) + 2` 分です。この例では1案件なので、最小化目的 `mean.Lead` の値も同じです。

| 案 | 前処理の完了（分） | 平均所要時間（分） | Capacity1 との差（分） | 前点との差（分） |
|---|---:|---:|---:|---:|
| Capacity1 | 12 | 14 | 基準 | |
| Capacity2 | 8 | 10 | −4 | |
| Capacity3 | 4 | 10 | −4 | 0 |

容量を1から2に増やすと4分短縮します。容量を3に増やしても8分の準備が終わるまで完了処理は始まらないため、平均所要時間は10分のままです。複数案件が重なる場合の効果はこの例の範囲外です。

```console
relca compare examples/compare-capacity-series.relca --plans Capacity1,Capacity2,Capacity3 --mode exhaustive --baseline Capacity1
```

`--baseline Capacity1` では、`evaluation.series` の `mean.Lead` に Capacity2、Capacity3 が並びます。どちらも `relation: "better"` です。Capacity3 の `delta_from_previous` は `"0"` で、両点の `reversal` は `false` です。先頭点には前点がないため、両例とも `delta_from_previous` は `null` です。

両例とも、選んだ構成から他案の専用操作が呼ばれないため、標準エラーに `W-UNREACH-0` が出ます。
