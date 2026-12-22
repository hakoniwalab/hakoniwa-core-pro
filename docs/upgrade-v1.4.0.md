# v1.4.0 アップグレードガイド

対象は `hakoniwa-core-pro` v1.3.0 から v1.4.0 への更新です。

## 1. 主な変更点

### 共有メモリと異常時の復旧

- Core の共有メモリと file lock の状態を検査し、不整合や lock owner の異常終了を検出した場合に fail-stop するようになりました。
- `hako-cmd ls` などは master の生存を確認してから処理を行い、実行中の lock 待機も既定で3秒に制限します。
- `hako-cmd check` で状態をJSONとして取得し、全関連プロセスが停止した状態で `hako-cmd recover` による明示的な復旧が可能になりました。
- C API 境界でC++例外を捕捉し、`hako_runtime_last_error_status()` と `hako_runtime_last_error()` で診断情報を取得できます。Python の `RuntimeError` には `hako_status` と `hako_status_code` が追加されました。

関連PR・資料 — [#97](https://github.com/hakoniwalab/hakoniwa-core-pro/pull/97)、[#100](https://github.com/hakoniwalab/hakoniwa-core-pro/pull/100)、[#101](https://github.com/hakoniwalab/hakoniwa-core-pro/pull/101)、[runtime error contract](runtime-error-contract.md)。

### RPC サービス

- START/STOP/RESET を繰り返す場合に、サービス登録を保持したまま run ごとの要求・応答状態を初期化するようになりました。
- 要求・応答の送受信はシミュレーションが RUNNING の間に行います。STOP 時には処理中の要求を破棄し、前の run の非同期処理が次の run に応答を書き込まないようにしてください。
- BUSY や処理進捗の途中応答を扱うプロトコルを修正しました。終端応答まで要求を継続して管理します。
- 有効で整合性のある PDU メタデータの `total_size` を使って実際の使用範囲だけをコピーするようになりました。メタデータが無効または不整合の場合は従来の全バッファコピーを使用します。

関連Issue・PR・資料 — [#109](https://github.com/hakoniwalab/hakoniwa-core-pro/issues/109)、[#113](https://github.com/hakoniwalab/hakoniwa-core-pro/pull/113)、[#123](https://github.com/hakoniwalab/hakoniwa-core-pro/pull/123)、[#134](https://github.com/hakoniwalab/hakoniwa-core-pro/pull/134)、[サービスAPIの利用例](../examples/service_polling/README.md)。

### アセット API と実行性能

- callback アセットで共有メモリのPDU情報を読み込む `hako_asset_load_pdu_data()` と、シミュレーション状態を取得する `hako_asset_simulation_state()` を利用できます。
- Python からも `hakopy.min_asset_time()` で登録済みアセットの最小時刻を取得できるようになりました。
- Conductor の時刻進行待ちで CPU を譲るようになりました。実時間に合わせて進行を制御する構成では、必要に応じて `HAKO_CONDUCTOR_IDLE_SLEEP_USEC` と `HAKO_ASSET_IDLE_SLEEP_USEC` で待機中のスリープ時間（usec）を指定できます。
- `hakoniwa_measurement` により、run 単位の測定結果を収集・出力できます。

関連PR・資料 — [#83](https://github.com/hakoniwalab/hakoniwa-core-pro/pull/83)、[#85](https://github.com/hakoniwalab/hakoniwa-core-pro/pull/85)、[#91](https://github.com/hakoniwalab/hakoniwa-core-pro/pull/91)、[#105](https://github.com/hakoniwalab/hakoniwa-core-pro/pull/105)、[#117](https://github.com/hakoniwalab/hakoniwa-core-pro/pull/117)、[#121](https://github.com/hakoniwalab/hakoniwa-core-pro/pull/121)、[測定ライブラリ](measurement-library.md)。

### ビルドと Python バインディング

- Python 3.12 以上（推奨3.14）が必要です。`tools/hako.py` と `hakoniwa-build.yaml` を使うビルドが標準になりました。マニフェストで共有メモリの上限値、Pythonバインディングの形式、テストの有効化を管理できます。
- `hakopy` の既定形式は CPython 3.12 を下限にした Stable ABI (`abi3`) です。macOS/Linuxでは `hakopy.abi3.so`、Windowsでは `hakopy.pyd` が生成され、通常のCPython 3.12以降で利用できます。従来の形式が必要な環境では `soabi` または `legacy` を明示します。free-threaded Python は abi3 の対象外です。
- `hako.py install` が成果物の配置と Component Receipt を管理します。明示した install prefix に対する標準の `hakopy` 配置先は `share/hakoniwa/python` です。`CMAKE_PREFIX_PATH` でインストール済みの CMake package を利用できます。
- Windows では `features.core_shared` と `features.callback_assets_shared` によるDLLの構成を実験的に選択できます。これらの設定を有効にする場合、Coreと依存する全コンポーネントを同じ構成で再ビルドしてください。

関連PR・資料 — [#74](https://github.com/hakoniwalab/hakoniwa-core-pro/pull/74)、[#75](https://github.com/hakoniwalab/hakoniwa-core-pro/pull/75)、[#76](https://github.com/hakoniwalab/hakoniwa-core-pro/pull/76)、[#77](https://github.com/hakoniwalab/hakoniwa-core-pro/pull/77)、[#89](https://github.com/hakoniwalab/hakoniwa-core-pro/pull/89)、[#95](https://github.com/hakoniwalab/hakoniwa-core-pro/pull/95)、[#130](https://github.com/hakoniwalab/hakoniwa-core-pro/pull/130)、[#132](https://github.com/hakoniwalab/hakoniwa-core-pro/pull/132)、[ビルド・インストール手順](../README.md#ビルド方法)。

## 2. サブモジュールと PDU の変更

| サブモジュール | v1.3.0 | v1.4.0 |
| --- | --- | --- |
| `hakoniwa-core-cpp` | [`91119b2`](https://github.com/hakoniwalab/hakoniwa-core-cpp/commit/91119b2e6da9e8a1f8eef38c61c8e72ac5076ee3) | [`8f93d90`](https://github.com/hakoniwalab/hakoniwa-core-cpp/commit/8f93d903aab6a1fb884c86212b77403260a0a4f1) |
| `hakoniwa-pdu-registry` | [`2e09c97`](https://github.com/hakoniwalab/hakoniwa-pdu-registry/commit/2e09c978bb6c2aeb4ba42349a450b4633d5e0f2f) | [`adb19a7`](https://github.com/hakoniwalab/hakoniwa-pdu-registry/commit/adb19a722a295fef6167217beaa6b2ec014e1380) |

Registry には RenderCamera/RenderCameraFrame、LightState/SetLight、PersonStep/AckermannStep、外部時刻同期関連サービス、Action 関連メッセージなどが追加されました。`AckermannStep` の `tire_friction` は0以下で現在の値を維持します。v1.3.0のRegistryにあった固定部定義にも `sensor_msgs/Range` の `variance` の追加や、`std_msgs/Empty` のダミーフィールドの追加があります。Registryを参照する各コンポーネントの生成コード、PDU設定、サービス設定を更新してください。

[Registry の差分](https://github.com/hakoniwalab/hakoniwa-pdu-registry/compare/2e09c978bb6c2aeb4ba42349a450b4633d5e0f2f...adb19a722a295fef6167217beaa6b2ec014e1380) も確認してください。

### 8バイトアラインメントの修正

Registry [Issue #48](https://github.com/hakoniwalab/hakoniwa-pdu-registry/issues/48) / [PR #49](https://github.com/hakoniwalab/hakoniwa-pdu-registry/pull/49) の修正を取り込みました。Python、JavaScript、C# v2、Ruby、Elixir、Godot C++ の生成エンコーダーで、64ビット環境のC/C++と同じPDUバイナリ配置になるよう、固定部末尾とヒープ全体の末尾をそれぞれ8バイト境界までゼロ埋めします。

例えば `ServiceRequestHeader` の固定フィールドは268バイトで、Registryの固定部サイズは272バイトです。メタデータ24バイトを加えた正しい `heap_off` は296です。固定部の末尾を埋めることで、空のサービス要求パケットも従来の293バイトから296バイトに修正されます。

Registryの直前の参照先 `428115b` と今回の参照先 `adb19a7` の比較では、Coreが使うC/C++の型定義、オフセット、PDUサイズ表、型ハッシュの一致を確認しています。他の言語の生成コードも更新し、Pythonで `hakoniwa-pdu-python` 内のコピーを利用する環境では [PR #75](https://github.com/hakoniwalab/hakoniwa-pdu-python/pull/75) の修正を含む版を使用してください。

**RPC のバッファ設定に注意してください。** `24 + baseSize + heapSize` で領域を確保する構成では、要求・応答それぞれの最大ヒープサイズを8バイト単位に切り上げて指定します。`hakoniwa-pdu-rpc` の設定を生成する際の `bufferHeap.requestSize` と `bufferHeap.responseSize` も同様です。例として `baseSize=272`、ヒープ実データが1バイトの場合、`heapSize=8` として304バイトを確保します。空のヒープは0で指定できます。

詳細は [PDUバイナリ仕様](https://github.com/hakoniwalab/hakoniwa-pdu-registry/blob/adb19a722a295fef6167217beaa6b2ec014e1380/docs/specs/pdu-binary-format.md) を参照してください。

## 3. アップグレード手順

### 事前準備

1. Launcherからシミュレーションを停止し、master、Conductor、アセット、外部クライアントなど、対象環境に接続する全箱庭プロセスの終了を確認します。
2. 既存の `cpp_core_config.json`、PDU/サービス設定、ビルド時のマニフェストや容量上限を控えます。異常が発生した環境では、復旧前にログと診断情報を保存してください。
3. 接続するすべてのCoreバイナリ、Coreをリンクするアセット・Endpoint・RPC等を同じバージョンと互換性のあるビルド上限で揃え、必要に応じて再ビルドします。新旧Coreの同一 `core_mmap_path` への接続はサポート対象外です。

### ソース取得とビルド

新規チェックアウトの場合は、タグとサブモジュールを一緒に取得します。

```sh
git clone --branch v1.4.0 --recurse-submodules https://github.com/hakoniwalab/hakoniwa-core-pro.git
cd hakoniwa-core-pro
```

すでにclone済みの場合は作業中の変更を保存してから次を実行します。

```sh
git fetch --tags
git switch --detach v1.4.0
git submodule update --init --recursive
git submodule status
```

Python 3.12以上、CMake、C/C++コンパイラ、GTestなどを用意します。以下は専用prefixにビルド・インストールする例です。既存環境の設定を使う場合は、必要に応じて `--config` とインストール先の各オプションを変更します。

```sh
python3 tools/hako.py doctor
python3 tools/hako.py build --install-dir ./install-v1.4.0 --core-config-dir ./install-v1.4.0/etc/hakoniwa --core-mmap-dir ./install-v1.4.0/mmap
python3 tools/hako.py install --install-dir ./install-v1.4.0
```

WindowsではPowerShellで `python3` を `python` に読み替えて同じbuild/install手順を利用できます。Windowsのビルド方法は [README](../README.md#windows)、GTestなどの導入例は [CIのビルド手順](../.github/workflows/build-manifest.yml) を参照してください。

新規の専用prefixを利用する場合は mmap 用ディレクトリを作成し、各プロセスが同じインストール先と設定を参照するように環境変数を設定します。

```sh
mkdir -p ./install-v1.4.0/mmap
export PATH="$PWD/install-v1.4.0/bin:$PATH"
export PYTHONPATH="$PWD/install-v1.4.0/share/hakoniwa/python${PYTHONPATH:+:$PYTHONPATH}"
export HAKO_CONFIG_PATH="$PWD/install-v1.4.0/etc/hakoniwa/cpp_core_config.json"
```

Windows (PowerShell) の場合は以下の設定になります。

```powershell
New-Item -ItemType Directory -Force .\install-v1.4.0\mmap
$env:PATH = "$PWD\install-v1.4.0\bin;$env:PATH"
$env:PYTHONPATH = "$PWD\install-v1.4.0\share\hakoniwa\python;$env:PYTHONPATH"
$env:HAKO_CONFIG_PATH = "$PWD\install-v1.4.0\etc\hakoniwa\cpp_core_config.json"
```

### 共有メモリの移行と再起動

既存の `core_mmap_path` を引き続き利用する場合、全関連プロセスの停止と全コンポーネントの更新後に、対象の設定ファイルを `HAKO_CONFIG_PATH` で指定して新しい `hako-cmd` を実行します。`hako-cmd`、ライブラリ、`hakopy` の参照先は更新したインストール先に揃えてください。

```sh
hako-cmd --version
hako-cmd recover
```

`--version` で1.4.0と共有メモリのレイアウト・構造体サイズを確認できます。`recover` は設定された `core_mmap_path` の既知のruntimeファイルを削除します。生存プロセスやlock競合などが検出された場合、復旧を拒否します。その際は診断を確認してから関連プロセスを停止し、再試行してください。

復旧結果の終了コードが0であることを確認した後、関連プロセスを再起動し、`hako-cmd check` と `hako-cmd ls` で状態を確認します。`check` は `0=OK`、`2=ABORT`、`3=UNKNOWN`（一般エラーは1）を返します。`ABORT` または `UNKNOWN` の場合はシミュレーションを停止し、診断内容を確認してください。

## 4. 回帰試験

標準マニフェスト（`validation.tests: true`）でビルド後、Coreのテストを実行できます。

```sh
python3 -m unittest discover -s tests -p "test_*.py"
ctest --test-dir cmake-build --output-on-failure
```

Windowsでは `python` と `ctest --test-dir build-win -C Release --output-on-failure` を使用します。

Registryの固定部・ヒープのアラインメントと他言語とのバイナリ互換性は、Registryの [テスト手順](https://github.com/hakoniwalab/hakoniwa-pdu-registry/blob/adb19a722a295fef6167217beaa6b2ec014e1380/README.md#godot-test-quickstart) に従って確認できます。

```sh
cd hakoniwa-pdu-registry
python3 -m unittest tests.test_pdu_wire_alignment
```

GitHub Actions の `Build manifest` では、Linux/macOS/Windowsのそれぞれで標準・alternateマニフェストを検証します。

### リリース前の検証結果

macOS (arm64) で以下の検証を実施しました。

| 対象 | 結果 |
| --- | --- |
| Core PRO の標準マニフェストでのビルド、専用prefixへのインストール | 成功 |
| Core PRO のPythonテスト | 78/78 成功 |
| Core PRO のネイティブ・統合テスト（STOP/RESET/START、fail-stop、復旧、RPC途中応答、使用サイズ） | 44/44 成功 |
| インストール済み `hakopy.abi3.so` のimport | CPython 3.12、3.14で成功 |
| RegistryのC++回帰試験 | 41/41 成功 |
| Registryのアラインメント試験（6言語、11共通ケースと空サービス要求） | 8/8 成功 |
| Endpoint [#81](https://github.com/hakoniwalab/hakoniwa-pdu-endpoint/pull/81) のネイティブテスト | 5/5 成功 |
| PDU-RPC [#98](https://github.com/hakoniwalab/hakoniwa-pdu-rpc/pull/98) のネイティブ・SHM・TCPブリッジ統合テスト | 40/40 成功 |
| PDU-RPC のPython SHM実通信 | 成功（加算RPCの結果42） |

EndpointとPDU-RPCはそれぞれマージ済みの [`881d9ae`](https://github.com/hakoniwalab/hakoniwa-pdu-endpoint/commit/881d9aeec63ba67d44f8dfadcef85228da16d96d)、[`ed48313`](https://github.com/hakoniwalab/hakoniwa-pdu-rpc/commit/ed48313a858de321c6a02a1425cce3451228d089) の内容を、今回のCoreインストール先に対してビルドしました。TCPブリッジでは1ポートで4サービスを多重化する構成、従来の4ポート構成、4ポートのmux構成の通信を検証しました。

PDU-RPC のPython試験を更新後のRegistryに対して実行すると、55件中54件が成功し、`test_loads_fibonacci_action_wire_from_registry_layout` が旧エンコーダーの `heap_off=52` を期待して失敗しました。Registryの固定部サイズ32バイトに従って `heap_off` は56になります。C++コンバーターとPythonコンバーターの `FibonacciActionResponse`（要素数3のヒープを含む）を全72バイト照合した結果は一致しました。検証用のテストコピーで正しい期待値とC++出力との比較を行い、55/55件の成功を確認しました。PDU-RPC側のRegistry参照先を更新する際には、このテストの期待値も更新する必要があります。

## 5. 変更履歴

全コミットの一覧は [v1.3.0...v1.4.0](https://github.com/hakoniwalab/hakoniwa-core-pro/compare/v1.3.0...v1.4.0) を参照してください。
