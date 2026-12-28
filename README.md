[![Ask DeepWiki](https://deepwiki.com/badge.svg)](https://deepwiki.com/hakoniwalab/hakoniwa-core-pro)

# hakoniwa-core-pro

hakoniwa-core-pro は、箱庭シミュレーションフレームワーク **hakoniwa-core-cpp** を同梱し、
その上にイベント駆動型の API、RPC サービス、C/Python 向けアセット連携機能を追加した
ライブラリ群です。

箱庭の中核は `hakoniwa-core-cpp` です。`hakoniwa-core-cpp` は **シミュレーションハブの本体**
となるコアライブラリで、共有メモリ上の master data / PDU buffer を使って、アセット間の高速な
PDU データ通信とシミュレーション時刻同期を実現します。`hakoniwa-core-pro` はこの基盤を使い、
C/C++/Python で記述されたアセットから、ロボット制御やセンサシミュレーションなどの
開発・検証を行いやすくするための拡張レイヤです。

`hakoniwa-core-cpp` の詳細は以下も参照してください。

- [hakoniwa-core-cpp README](hakoniwa-core-cpp/README.md)
- [API Specification](hakoniwa-core-cpp/API_SPEC.md)
- [Shared Memory Layout](hakoniwa-core-cpp/SHARED_MEMORY_SPEC.md)

## アーキテクチャ

hakoniwa-core-pro は、`hakoniwa-core-cpp` のシミュレーションハブを基盤として、
pro 側のライブラリとコマンドを組み合わせる構成です。

```mermaid
graph TD
    subgraph User Application
        A[Asset: C/C++/Python]
    end

    subgraph hakoniwa-core-pro
        B(hako-conductor)
        C(hako-cmd)
        D[libhako.a]
    end

    subgraph hakoniwa-core-cpp
        E[hako-master]
    end

    A -- interacts with --> D
    B -- controls --> E
    C -- inspects/controls --> E
    D -- communicates with --> E
```

- **hako-master**: `hakoniwa-core-cpp` のコアコンポーネント。シミュレーション全体の時間管理やアセット間のデータ同期を担います。
- **libhako.a**: `hakoniwa-core-pro` のコアライブラリ。データ受信イベントやRPCサービスなどの機能を提供し、アセットからのAPI呼び出しを処理します。
- **hako-conductor**: シミュレーションの実行を制御するプログラム。`hako-master` と連携し、シミュレーションの開始、停止、ステップ実行などを管理します。
- **Asset**: ユーザが作成するシミュレーション参加要素。`libhako.a` が提供するAPIを利用して、他のアセットとのデータ送受信や、RPCサービスの利用が可能です。
- **hako-cmd**: シミュレーションの状態を外部から確認したり、操作したりするためのコマンドラインツールです。

### hako-cmd の非起動・ロック待機

`hako-cmd` はコマンド実行前に、mmap master dataの互換性と記録されたmaster PIDの生存を
ロックなしで確認します。箱庭が起動していない場合や、終了済みプロセスのmmapファイルだけが
残っている場合は、共有ロックを待たずにエラー終了します。

箱庭の実行中にfile lockが競合した場合も、`hako-cmd`からの待機だけは既定で3秒に制限されます。
既存のライブラリ・アセット・Conductorのロック動作は変更されません。待機時間は必要に応じて
変更できます。

```sh
hako-cmd ls --lock-timeout-ms 1000
```

ロック待機中の`SIGINT`/`SIGTERM`は待機を中断し、`hako-cmd`を終了させます。`jmeta`は停止後の
mmap調査にも利用するため、このmaster PID生存確認の対象外です。

### 異常検出と明示的な復旧

`hako-cmd` では、master lockのowner PID・process start token・状態を
論理lockを取得せずに検査できます。通常の検査はOS file lockを一度だけ試し、
待ちません。

```sh
hako-cmd check
```

結果はJSONで、`status`は次のいずれかです。

- `OK`: metadataとcounterが整合し、lock ownerが存在するかunlock済み
- `ABORT`: lock ownerの終了またはPID再利用を検出したため、実行継続禁止
- `UNKNOWN`: 旧形式、破損、OS lock競合などにより安全性を証明できない

JSON契約の`schema_version`は`1`です。`checks`は将来の検査追加に備えた
配列で、各要素は最低限`name`、`status`、`reason`を持ちます。

```json
{
  "schema_version": 1,
  "status": "OK",
  "reason": "master lock is unlocked",
  "checks": [
    {
      "name": "master_lock",
      "status": "OK",
      "reason": "master lock is unlocked",
      "owner_pid": 0
    }
  ]
}
```

`check`の終了コードは、`0=OK`、`2=ABORT`、`3=UNKNOWN`です。
コマンド構文などの一般エラーは`1`です。`recover`は成功時`0`、拒否または
部分失敗時`4`を返します。

同じ異常を`hakopy.asset_register()`または`hakopy.init_for_external()`の
20ms待機中に検出した場合、待機を
継続したりPython processを異常終了させたりせず、理由を含む`RuntimeError`
としてPython側へ通知します。

OS file lockの解放を限定時間だけ待って再検査する場合に限り、明示的に
`--force-wait`を付けます。

```sh
hako-cmd check --force-wait --lock-timeout-ms 1000
```

`ABORT`や`UNKNOWN`を自動修復する処理はありません。関連プロセスをすべて
停止し、診断ファイルを確認した後、operatorが明示的に次を実行します。

```sh
hako-cmd recover
```

`recover`は、記録されているmaster/asset PIDが生存中、flock ownerが生存中、
OS file lockが競合中、または生存確認が不確実な場合には拒否します。実行前に
Launcher、master、asset、external clientを含む全Hakoniwaプロセスを停止して
ください。

削除対象は設定された`core_mmap_path`内の既知runtimeファイル
（`mmap-0x*.bin`、`pdu_init.lock`、`pro_init.lock`、`flock.bin`）だけで、
旧形式の`flock.bin`と、古いCoreが作ったmaster memory（別のlayout version、またはlayout headerを持たない旧形式）も明示的な復旧対象です。旧形式のmaster memoryからはプロセス表を読めないため、全プロセスが停止していることが前提です（現行layoutなのに短い・不整合なファイルは拒否します）。所有権の証拠である`flock.bin`は
必ず最後に削除します。途中の削除に失敗した場合はそこで停止し、JSONの
`removed`、`remaining`、`failures`に部分復旧結果を保持します。空の
`core_mmap_path`に対する`recover`も成功します。

同じ`core_mmap_path`で新旧Coreを混在させる運用はサポートしません。更新時は
全プロセス停止、全Core componentの更新、`hako-cmd recover`、再起動の順に
実行してください。Coreは自動移行を行いません。

### 基本的なシミュレーションの流れ

`hakoniwa-core-cpp` の基本フローは、master が共有メモリ上の管理領域を作成し、asset が登録と
PDU チャネル定義を行い、シミュレーション開始後に各 asset が PDU を読み書きする、という流れです。

```mermaid
sequenceDiagram
    actor Cmd as HakoCommand
    participant Master as HakoMaster
    participant Asset as HakoAsset
    participant MasterData as "Master Data"
    participant PduData as "PDU Data"

    Cmd->>Master: hako::init()
    Master->>MasterData: create()
    note over Master,MasterData: Master データ領域を確保

    Asset->>Master: asset_register()
    Master->>MasterData: アセット情報を登録
    Asset->>MasterData: create_pdu_lchannel()
    note left of Asset: PDU チャネルを定義

    Cmd->>Master: start()
    note right of Master: シミュレーションを Runnable 状態へ
    Master->>MasterData: create_pdu_data()
    MasterData->>PduData: create()
    note over MasterData,PduData: PDU データ領域を確保

    loop シミュレーション実行中
        Asset-->>PduData: read_pdu() / write_pdu()
    end

    Cmd->>Master: stop()
    note right of Master: シミュレーションを停止
```

## 主な機能

### C API (Polling)

新しいC向けAPIは `include/hakoniwa_asset_polling.h` に集約しています。
戻り値は `0=成功 / 非0=失敗` です（`is_*` 系は `1=true / 0=false`）。

```c
#include "hakoniwa_asset_polling.h"

int main(void)
{
    if (hakoniwa_asset_init() != 0) {
        return 1;
    }
    if (hakoniwa_asset_register_polling("asset") != 0) {
        return 1;
    }
    for (;;) {
        int event = hakoniwa_asset_get_event("asset");
        if (event < 0) {
            break;
        }
        /* handle event */
    }
    return 0;
}
```

#### 旧APIからの移行

旧 `include/hako_capi.h` は互換性のため残していますが、将来的に削除予定です。
移行時は以下の置き換えを行ってください。

- `hako_*` -> `hakoniwa_*` にリネーム
- 戻り値を `bool` から `int` に変更（`0=成功 / 非0=失敗`）
- `is_*` 系の戻り値は `1/0` で判定

### データ受信イベント

hakoniwa-core-pro では、PDU チャンネルのデータ受信を検知する
"データ受信イベント" 機能を提供しています。アセットは
`hako_asset_register_data_recv_event()` を用いることで特定の論理
チャンネルに対する受信イベントを登録でき、データが書き込まれた
タイミングでコールバックが呼び出されます。コールバックを指定し
ない場合はフラグ方式となり、`hako_asset_check_data_recv_event()` で
受信の有無を確認できます。詳細な使い方は
`examples/pdu_communication` 以下のサンプルを参考にしてください。

#### pending/resume（通知ゲート）

受信イベントの登録は維持したまま、通知だけを抑止/再開する
pending/resume を提供しています。pending 中は `recv_flag` を保持し、
resume 後の最初の通知で 1 回だけイベントが上がります。

- **callback API（event_id ベース）**
    - `hako_asset_set_data_recv_event_pending(recv_event_id)`
    - `hako_asset_set_data_recv_event_resume(recv_event_id)`
- **polling API（robo_name + lchannel ベース）**
    - `hakoniwa_asset_set_data_recv_event_pending(robo_name, lchannel)`
    - `hakoniwa_asset_set_data_recv_event_resume(robo_name, lchannel)`
- **Python binding（event_id ベース）**
    - `set_data_recv_event_pending(event_id)`
    - `set_data_recv_event_resume(event_id)`

#### ユースケース

- **センサデータの非同期受信**: カメラやLiDARなどのセンサデータを、データが到着したタイミングで即座に処理したい場合に利用します。これにより、ポーリングによる無駄なCPU消費を抑えることができます。
- **アセット間の状態同期**: あるアセットの状態が変化したことを、他のアセットに即座に通知し、連携した動作を実現します。
- **外部システムとの連携**: シミュレーション外部のシステムからデータを受信し、それをトリガとしてシミュレーション内のアセットを動作させることができます。

#### 主要API

- `hako_asset_register_data_recv_event(robo_name, lchannel, callback)`
    - **説明:** 指定したPDUチャンネルにデータ受信時のコールバック関数を登録します。
    - **引数:**
        - `robo_name`: 監視対象ロボット名。
        - `lchannel`: 監視対象の論理チャンネルID。
        - `callback`: データ受信時に呼び出されるコールバック関数へのポインタ。
    - **戻り値:** 成功すれば `HAKO_SUCCESS` 、失敗すればエラーコードを返します。

- `hako_asset_check_data_recv_event(robo_name, lchannel)`
    - **説明:** (コールバックを登録しない場合) 指定したPDUチャンネルでデータ受信があったかどうかを確認します（フラグ方式）。
    - **引数:**
        - `robo_name`: 監視対象ロボット名。
        - `lchannel`: 確認対象の論理チャンネルID。
    - **戻り値:** データ受信があれば `true` 、なければ `false` を返します。

### 時刻取得API

- `hako_asset_simulation_time()`
    - **説明:** シミュレーションのワールド時間（usec）を返します。
- `hako_asset_current_time()`
    - **説明:** アセットの内部時間（usec）を返します（`hako_asset_instance.current_usec`）。
- `hako_asset_min_asset_time()`
    - **説明:** 登録済みアセットが報告したシミュレーション時刻の最小値（usec）を返します。
- **Python binding**
    - `simulation_time()`
    - `asset_current_time()`
    - `min_asset_time()`

### シミュレーション状態取得API

- `hako_asset_simulation_state()`
    - **説明:** 現在のシミュレーション状態（`HAKO_ASSET_SIM_STATE_*`）を返します。アセットの登録前や取得に失敗したときは負の値を返します。
- **Python binding**
    - `simulation_state()`
    - 状態は `hakopy.HAKO_ASSET_SIM_STATE_RUNNING` などの定数と比較できます。アセットの登録前は `-1` を返し、箱庭の実行時エラーのときは他のAPIと同じく `RuntimeError` を送出します。

### Python測定ライブラリ

`hakoniwa_measurement`は、箱庭アセットへ組み込める1 run単位の測定部品を提供します。
詳細は[`docs/measurement-library.md`](docs/measurement-library.md)を参照してください。

### RPCサービス

hakoniwa-core-pro では、PDU を介したリクエスト／レスポンス通信を実現する
"RPC サービス" 機能を提供しています。サービス定義を
`hako_asset_service_initialize()` で読み込み、サーバは
`hako_asset_service_server_create()` によりサービスを登録します。
クライアントは `hako_asset_service_client_create()` を呼び出して接続し、
`hako_asset_service_client_get_request_buffer()` でリクエストを準備して
`hako_asset_service_client_call_request()` で送信します。サーバ側では
`hako_asset_service_server_poll()` でリクエスト到着を検知し、
`hako_asset_service_server_get_request()` でデータを取得したのち、
`hako_asset_service_server_get_response_buffer()` と
`hako_asset_service_server_put_response()` を用いて応答を返します。
クライアントは `hako_asset_service_client_poll()` で応答を確認し、
`hako_asset_service_client_get_response()` から結果を取得できます。
詳細な使い方は `examples/service` 以下のサンプルを参照してください。

#### ユースケース

- **ロボットへの動作指令**: 制御ノードからロボットアームや移動ロボットに対して、「アームをこの角度に動かせ」「この座標に移動しろ」といった具体的な動作を指令し、その完了を待ち合わせるような場合に利用します。
- **シミュレーション環境からの情報取得**: アセットがシミュレーション環境（例：物理エンジン）に対して、「現在の自己位置を取得したい」「障害物との距離を知りたい」といった情報を要求し、結果を取得します。
- **パラメータ設定**: シミュレーション実行中に、外部ツールからアセットのパラメータ（例：ゲイン、閾値など）を動的に変更する場合に利用します。

#### 主要API (クライアント側)

- `hako_asset_service_client_create(service_name)`
    - **説明:** RPCサービスのクライアントを作成し、サーバに接続します。
    - **引数:** `service_name`: 接続するサービス名。
    - **戻り値:** 成功すればクライアントハンドル、失敗すれば `NULL` を返します。

- `hako_asset_service_client_call_request(client, request, size)`
    - **説明:** サーバにリクエストを送信します。
    - **引数:**
        - `client`: クライアントハンドル。
        - `request`: 送信するリクエストデータへのポインタ。
        - `size`: リクエストデータのサイズ。
    - **戻り値:** 成功すれば `HAKO_SUCCESS` 、失敗すればエラーコードを返します。

- `hako_asset_service_client_poll(client)`
    - **説明:** サーバからのレスポンスが到着したかを確認します。
    - **引数:** `client`: クライアントハンドル。
    - **戻り値:** レスポンスがあれば `true` 、なければ `false` を返します。

#### 主要API (サーバ側)

- `hako_asset_service_server_create(service_name, pdu_size)`
    - **説明:** RPCサービスを登録し、サーバとして待機します。
    - **引数:**
        - `service_name`: 公開するサービス名。
        - `pdu_size`: このサービスで送受信するPDUの最大サイズ。
    - **戻り値:** 成功すればサーバハンドル、失敗すれば `NULL` を返します。

- `hako_asset_service_server_poll(server)`
    - **説明:** クライアントからのリクエストが到着したかを確認します。
    - **引数:** `server`: サーバハンドル。
    - **戻り値:** リクエストがあれば `true` 、なければ `false` を返します。

- `hako_asset_service_server_put_response(server, response, size)`
    - **説明:** 処理結果をクライアントに返します。
    - **引数:**
        - `server`: サーバハンドル。
        - `response`: 返信するレスポンスデータへのポインタ。
        - `size`: レスポンスデータのサイズ。
    - **戻り値:** 成功すれば `HAKO_SUCCESS` 、失敗すればエラーコードを返します。

## ディレクトリ構成

- `sources/`: コアライブラリおよびアセット用モジュール
    - `core/`: 静的ライブラリ `libhako.a` のソースコード。データ受信イベントやRPCサービスなどのコア機能を提供します。
    - `assets/`: アセットが利用する共有ライブラリ `libasset.so` のソースコード。
    - `conductor/`: シミュレーション実行を制御する `hako-conductor` のソースコード。
    - `command/`: コマンドラインツール `hako-cmd` のソースコード。
- `examples/`: サンプルプログラム
- `tests/`: Python 版バインディングのテストコード
- `tests/cpp/`: GTest ベースの C++ テストコード（root プロジェクト）

## コアライブラリの設計 (`sources/core`)

`sources/core` ディレクトリには、`libhako.a` 静的ライブラリを構成するコアなソースコードが含まれています。このライブラリは、`hakoniwa-core-cpp` の基本機能の上に、より高度なイベント駆動の仕組みとサービス指向の通信機能を提供します。

## Lock Order

`hakoniwa-core-pro` では、共有メモリ上のメタデータ更新時に複数の排他手段を使います。fleet のように複数プロセスが同時起動する構成では、lock の用途を混ぜるとデッドロックや `buffer overflow` の原因になります。

### 基本方針

- `master_lock` は既存の `flock.bin` を使う coarse-grained なプロセス間排他です。
- `init.flock` 系は、共有メモリ create/load/reset の初期化帯域を守るための局所 lock です。
- lock order は `master_lock -> init.flock` とします。
- `init.flock` の内側から `master_lock` を取る実装は禁止します。

### 現在の運用ルール

- `initialize_service()` は `master_lock` で直列化します。
  - 対象: service channel の `create_lchannel()` 群
- callback 系 asset 初期化では、`asset_register_polling()` の後に行う `create_pdu_lchannel()` ループだけを `master_lock` で直列化します。
  - `asset_register_polling()` 自体は lock 外で実行します。
- `pro_init.lock` / `pdu_init.lock` は当面残します。
  - 対象: `on_pdu_data_create/load()`、`PDU create/load/reset()` の初期化帯域
  - ここは既存 `master_lock` に単純置換すると、shared-memory lock とのネストで自己デッドロックする可能性があります。

### 禁止事項

- `asset_register_polling()` を `master_lock` の内側で呼ばない
  - `alloc_asset()` が内部で `master_lock` を使うため、再入で詰まる可能性があります。
- `init.flock` の内側から `master_lock` を取得しない
- `PDU create/load/reset()` や `on_pdu_data_create/load()` の lock 変更は、`master_lock -> init.flock` の順序を壊さないことを前提に行う

### 将来の検討事項

- `pro_init.lock` / `pdu_init.lock` を既存 flock に統合する場合は、lock 順序の再設計が必要です。
- 必要なら `master_lock` の recursive 化も検討対象ですが、別 issue として扱います。

### 主要コンポーネント

*   **`HakoProData`**:
    *   `hakoniwa-core-cpp` の `HakoMasterData` を拡張し、共有メモリを介してサービスやイベントに関する情報を管理する中心的なクラスです。
    *   `IHakoMasterExtension` インターフェースを実装し、Hakoniwa のマスターライフサイクル（PDUの生成、読み込み、リセットなど）と連携して動作します。

*   **サービス (RPC) フレームワーク**:
    *   アセット間の非同期なリクエスト/レスポンス型通信を実現するためのフレームワークです。
    *   **インターフェース**:
        *   `IHakoServiceClient`: サービスを利用するクライアントが実装すべき純粋仮想ベースクラスです。
        *   `IHakoServiceServer`: サービスを提供するサーバーが実装すべき純粋仮想ベースクラスです。
    *   **プロトコル実装**:
        *   `HakoServiceClientProtocol`: `IHakoServiceClient` をラップし、リクエスト送信、レスポンス受信、タイムアウト処理、状態管理（`IDLE`, `DOING`, `CANCELING`）などのクライアント側プロトコルを実装します。
        *   `HakoServiceServerProtocol`: `IHakoServiceServer` をラップし、リクエスト受信、レスポンス返信、状態管理などのサーバー側プロトコルを実装します。
    *   **通信プロトコル**:
        *   `hako_service_protocol.hpp` にて、操作コード (`REQUEST`, `CANCEL`)、ステータス (`DOING`, `DONE`)、リザルトコード (`OK`, `ERROR`) が定義されており、これらを用いて通信を制御します。

*   **データ受信イベント**:
    *   `HakoProData` は、特定のPDUチャネルへのデータ書き込みを検知し、登録されたコールバック関数を呼び出すイベント機能を提供します。
    *   イベント情報は `HakoRecvEventTableType` という共有メモリ上のテーブルで管理されます。

## ビルド方法

### 標準ビルド（推奨）

Python 3.12 以上（推奨 3.14）から、リポジトリ直下の
[`hakoniwa-build.yaml`](hakoniwa-build.yaml) を指定してビルドします。
`--config` を省略した場合は、実行時のカレントディレクトリにかかわらず、
このリポジトリ直下のファイルが使用されます。明示指定した相対パスは、
カレントディレクトリを基準に解決されます。

```sh
python3 tools/hako.py doctor
python3 tools/hako.py build
```

別の構成を使う場合は、各サブコマンドの `--config` にマニフェストを指定します。

```sh
python3 tools/hako.py doctor --config tests/fixtures/alternate-build.yaml
python3 tools/hako.py build --config tests/fixtures/alternate-build.yaml
```

ローカルFoundationなど、Python native bindingを特定のvenvと組み合わせる場合は、
venvを作成したinterpreter実体を`--python-executable`で明示できます。

```sh
python3 tools/hako.py build \
  --python-executable /path/to/foundation/python/bin/python
```

未指定時は従来どおりのPython探索を維持します。

`--install-dir`を指定したbuildでは、`hakopy`の配置先は既定で
`<install-dir>/share/hakoniwa/python`になります（Component Receiptが記録する場所）。
interpreterのsite-packagesなどprefixの外へは配置しません。別の場所が必要な場合だけ
`--python-install-dir`で明示します。`hako.py install`は`cmake --install`の前に
buildの配置先を確認し、`hakopy`の配置先が`<install-dir>/share/hakoniwa/python`と
異なるbuildはエラーにします（何も書き込みません）。Core設定ファイルの配置先
（`--core-config-dir`、未指定時は`/etc/hakoniwa`）がprefixの外にある場合は警告します。

インストールした`hakopy`、ライブラリ、`hako-cmd`には、自分の場所からの相対の
ライブラリ探索パス（Linux: `$ORIGIN`、macOS: `@loader_path`）が入ります。絶対パスは
入れないため、prefixを移動しても動作し、`LD_LIBRARY_PATH`／`DYLD_LIBRARY_PATH`が
無い場合でもシステムに残った古い`libassets`／`libconductor`を読みません。
これらの環境変数を設定した場合はそちらが優先されます。Debianパッケージの
build（`CMAKE_SKIP_RPATH=ON`）では入りません。

マニフェストは次の7項目をすべて正整数で指定します。未知の項目、項目の不足、
`version: 1` 以外のバージョンはエラーになります。

| マニフェスト項目 | CMake／ネイティブ設定 | 既定値 | 用途 |
| --- | --- | ---: | --- |
| `limits.asset_num` | `HAKO_DATA_MAX_ASSET_NUM` | 16 | アセット数の上限 |
| `limits.pdu_channel_max` | `HAKO_PDU_CHANNEL_MAX` | 8192 | PDUチャネル数の上限 |
| `limits.recv_event_max` | `HAKO_RECV_EVENT_MAX` | 4096 | 受信イベント数の上限 |
| `limits.service_client_max` | `HAKO_SERVICE_CLIENT_MAX` | 256 | サービスクライアント数の上限 |
| `limits.service_max` | `HAKO_SERVICE_MAX` | 1024 | サービス数の上限 |
| `limits.client_name_len_max` | `HAKO_CLIENT_NAMELEN_MAX` | 64 | クライアント名の最大長 |
| `limits.service_name_len_max` | `HAKO_SERVICE_NAMELEN_MAX` | 128 | サービス名の最大長 |

Python bindingの成果物形式は、任意の`python`セクションで指定します。

```yaml
python:
  binding_mode: abi3
```

| マニフェスト項目 | CMake設定 | 既定値 | 用途 |
| --- | --- | --- | --- |
| `python.binding_mode` | `HAKO_PYTHON_BINDING_MODE` | `abi3` | `abi3`、`soabi`、`legacy`から成果物形式を選ぶ |

各modeの意味は次のとおりです。

| mode | 成果物名の例 | 対応するPython |
| --- | --- | --- |
| `abi3` | macOS／Linux: `hakopy.abi3.so`、Windows: `hakopy.pyd` | buildに使用したCPython 3.12だけでなく、CPython 3.12以降（3.13、3.14など） |
| `soabi` | `hakopy.cpython-312-*.so`、`hakopy.cp312-*.pyd` | buildに使用したCPython ABI |
| `legacy` | `hakopy.so`、`hakopy.pyd` | 従来互換のuntagged形式 |

既定の`abi3`はStable ABIの下限を3.12としてbuildします。どのmodeでもPython側の
利用方法は変わらず、`import hakopy`でimportします。abi3のファイル名は古いPython
からも探索されるため、hakopy自身が実行中のversionを確認し、Python 3.12未満では
明確な`ImportError`を返します。free-threaded版Pythonはabi3の対象外です。

旧設定`python.soabi: true|false`も互換入力として受け付け、`true`は`soabi`、
`false`は`legacy`へ変換してdeprecation noteを表示します。
`python.binding_mode`と`python.soabi`の同時指定はエラーです。直接CMakeを呼ぶ場合も
旧`HAKO_PYTHON_WITH_SOABI=ON|OFF`を同じ対応で利用できますが、
`HAKO_PYTHON_BINDING_MODE`との同時指定はエラーです。

`hako.py install`はinstall先にある別modeの`hakopy` extensionをstale artifactとして
削除し、常に1ファイルだけを残します。同じ通常のPython import pathへabi3、SOABI、
legacyの成果物を手作業で混在させないでください。`doctor`は選択したinterpreterの
`sys.path`または`HAKO_PYTHON_INSTALL_DIR`に複数の`hakopy`が見える場合に警告します。

Component testのbuildは、任意の`validation`セクションで指定します。

```yaml
validation:
  tests: true
```

| マニフェスト項目 | CMake設定 | 既定値 | 用途 |
| --- | --- | --- | --- |
| `validation.tests` | `HAKO_ENABLE_GTEST` | `true` | GTestを使用するCore PROのComponent testをbuildする |

直接利用向けの標準manifestは、従来どおり厚い検証構成としてtestsを有効にします。
Foundationなど、Component testを必要としない管理buildは、生成するComponent
manifestで`validation.tests: false`を明示できます。`doctor`はtestsが有効な場合だけ
GTestのCMake discoveryを確認し、無効な場合はGTestをhost prerequisiteとしません。

#### Windows向けの実験的opt-in（`features`）

```yaml
features:
  callback_assets_shared: false
  core_shared: false
```

| マニフェスト項目 | CMake設定 | 既定値 | 用途 |
| --- | --- | --- | --- |
| `features.callback_assets_shared` | `HAKO_CALLBACK_ASSETS_SHARED` | `false` | Windowsでcallback `assets`をDLL（`assets.dll`）としてbuildする（#92） |
| `features.core_shared` | `HAKO_CORE_SHARED` | `false` | WindowsでCoreライブラリ`hako`を1つのDLL（`hako.dll`）としてbuildする |

どちらもWindows専用で、Linux/macOSでは無視されます（CMakeのbuild graphは変わりません）。
既定値`false`では従来どおりのstatic libraryをbuildします。

`core_shared`を有効にする理由: Coreはプロセス内グローバル状態（PRO data、master
data、asset/simevent controllerなど。例: `sources/core/src/hako_pro.cpp`の
`pro_data_ptr`）を持ちます。Windowsでは従来`hako`がstatic libraryのため、
`assets.dll`、`shakoc.dll`、`hakopy.pyd`などのモジュールごとにCoreのコピーが
埋め込まれ、同じプロセス内でもCore状態が分かれていました。例えば
`assets.dll`側でservice登録したPRO dataを、`hakopy.pyd`内の別コピーから
参照して`Failed to get pro data`となります（#64、#90、#92）。
`core_shared: true`では`hako.dll`だけがCore状態を持ち、`conductor`、
`assets`（callback/polling）、`shakoc`、`hakopy`、`hako-cmd`はすべて
`hako.dll`をimportします。`shakoc`もCore sourceを直接compileせず`hako`をlinkします。
`hako.dll`は他のDLLと同じ`bin`に、import library `hako.lib`は`lib`に
installされます。DLL境界をまたぐcallback Endpointなどでは
`callback_assets_shared: true`と併用してください。

Component Receiptの`capabilities.core_shared`は、Windowsでは実際にbuildした
`hako`のlinkage（`CMakeCache.txt`の`HAKO_CORE_SHARED`）を、Linux/macOSでは
`true`を記録します。Business Pack Foundation doctorはこの値でrecipeの要求を
検証できます。既存のWindows Foundationで有効化した場合は、`hako.lib`の意味が
static libraryからimport libraryに変わるため、Core PROとそれをlinkする
Component（`hakoniwa-pdu-endpoint`、`hakoniwa-pdu-bridge-core`など）を再buildしてください。

`soabi` modeのWindows版CPythonでは`sysconfig.get_config_var("SOABI")`が空でも、標準の
`EXT_SUFFIX`が`.cp312-win_amd64.pyd`のようなABIタグ付き名称を返す場合が
あります。この場合、`hako.py`は`EXT_SUFFIX`から`cp312-win_amd64`を導出し、
resolved manifestとReceiptのSOABI欄へ正規化して記録します。SOABIと
ABIタグ付き`EXT_SUFFIX`のどちらからもABIを特定できない場合、
`python.binding_mode: soabi`のbuild/installはエラーになり、untagged artifactへは
fallbackしません。

`hako.py` は検証済みの内容を
`.hako/hako_build_defaults.conf` に既存ビルドスクリプト互換の形式で生成し、
解決結果を `.hako/resolved-build.yaml` に記録します。これらは生成物であり、
Gitの管理対象ではありません。

ビルド成功後のresolved manifestには、CMakeが実際に選択したPython実体、
Python version、ABI、extension suffixおよびartifact名も記録されます。abi3では
`binding_mode: abi3`、`abi: abi3`、`abi_floor: "3.12"`も記録されます。
`hako.py install`は同じ情報と実際に配置した`hakopy`への相対pathをComponent
Receiptへ保存します。

設定の優先順位は、Windowsの明示的なスクリプト引数、従来の環境変数、
選択したマニフェストの順です。ただし `ASSET_NUM` は従来どおり、
マニフェストの値より大きい場合だけ環境変数の値が採用されます。

これらの上限は共有メモリのレイアウトやサイズに影響するコンパイル時設定です。
同じ箱庭環境に接続する Core Pro と関連プロセスは、互換性のある同一設定で
ビルドしてください。設定を変更した場合は関連バイナリを再ビルドし、実行中の
プロセスと以前の設定で作成された共有メモリを終了・解放してから起動します。

### 従来の直接ビルド

次の手順も引き続き利用できます。この場合はマニフェストを経由せず、
従来どおり `cmake/hako_build_defaults.conf` が既定値になります。

### Linux / macOS

```sh
./build.bash
```

### Windows

PowerShell から以下を実行します。

```powershell
.\win-build.ps1
```

Generatorを指定しない場合は、インストール済みのVisual StudioをCMakeが自動検出します。
固定する必要がある場合だけ、`-Generator` または `CMAKE_GENERATOR` を指定してください。

中間成果物はデフォルトで `build-win` に生成されます。
POSIX 版と同様に、以下の環境変数でビルドパラメータを調整できます。

- `ASSET_NUM`
- `SERVICE_MAX`
- `RECV_EVENT_MAX`
- `SERVICE_CLIENT_MAX`
- `CLIENT_NAMELEN_MAX`
- `SERVICE_NAMELEN_MAX`
- `CHANNEL_MAX`
- `ENABLE_HAKO_TIME_MEASURE_FLAG`
- `BUILD_C_FLAGS`
- `HAKO_CALLBACK_ASSETS_SHARED`（`-CallbackAssetsShared ON`）
- `HAKO_CORE_SHARED`（`-CoreShared ON`、`hako.dll`をbuildする実験的opt-in）

ビルドディレクトリを削除したい場合は以下を実行します。

```powershell
.\win-build.ps1 -Clean
```

#### Visual Studioを使わないbuild（Zig）

[Zig](https://ziglang.org)（0.17.1で確認）とNinjaを`PATH`に置き、manifestで選びます。

```yaml
build:
  toolchain: zig

validation:
  tests: false
```

```powershell
python tools/hako.py doctor --config my-build.yaml
python tools/hako.py build --config my-build.yaml --install-dir C:/hakoniwa
python tools/hako.py install --config my-build.yaml --install-dir C:/hakoniwa
```

- `validation.tests: true`にするには、Zigでbuildした GTest が必要です。
- できたDLLとEXEは、Visual StudioやGCCのruntime DLLを必要としません。
- ZigのC++ライブラリは、Visual StudioやGCCでbuildしたC++ライブラリとは混ぜられません。C++のAPIを使う側もZigでbuildしてください。
- CMakeのtoolchainファイルは`share/hakoniwa/cmake/zig`にinstallされ、Coreを使う側のbuildでも使えます。

## テスト

### C++ (GTest)

GTest テストを有効にしてビルドし、`ctest` を実行します。

```sh
cmake -S . -B cmake-build -DHAKO_ENABLE_GTEST=ON
cmake --build cmake-build
ctest --test-dir cmake-build --verbose
```

デフォルトでは `cmake-build` 配下にビルド成果物が生成されます。初回のみ
`git submodule update --init --recursive` を実行してサブモジュールを取得してください。

## インストール

### Linux / macOS

ビルドが完了した後、以下のスクリプトを実行することで、Hakoniwaのライブラリと実行ファイルをシステムにインストールできます。

```sh
./install.bash
```

このスクリプトは、デフォルトでは `/usr/local/hakoniwa` を prefix として、`/usr/local/hakoniwa/bin` や `/usr/local/hakoniwa/lib` などにファイルをコピーします。設定ファイルは `/etc/hakoniwa`、mmap 用ディレクトリは `/var/lib/hakoniwa/mmap` に配置されます。管理者権限が必要なため、実行中に `sudo` のパスワードを求められることがあります。

`install.bash` は既存の `cmake-build` がある場合、そのCMake cacheに記録された
ビルド上限、Python/SOABI、設定ファイルおよびmmapの構成を維持してインストール
します。build treeがない場合だけ、同じディレクトリとinstall prefixを指定して
`build.bash` を先に実行します。ビルド先とinstall先は次のように上書きできます。

```sh
HAKO_BUILD_DIR=/path/to/build \
HAKO_INSTALL_PREFIX=/path/to/install \
./install.bash
```

リポジトリを手元に clone せずにインストールする場合は、installer だけを取得して実行できます。installer は一時ディレクトリに `git clone --recurse-submodules` し、その中でビルドとインストールを実行します。

この方式では、実行環境に `git`, `cmake`, C/C++ コンパイラなどのビルドツールが必要です。

```sh
curl -fsSL https://raw.githubusercontent.com/hakoniwalab/hakoniwa-core-pro/main/install-hakoniwa.bash | bash
```

安定版タグとインストール先を指定する場合は以下のように実行します。
v1.4.0・v1.4.1からの更新は [v1.4.2アップグレードガイド](docs/upgrade-v1.4.2.md)、v1.3.0以前からの更新は、あわせて [v1.4.0アップグレードガイド](docs/upgrade-v1.4.0.md) を参照してください。

```sh
curl -fsSL https://raw.githubusercontent.com/hakoniwalab/hakoniwa-core-pro/v1.4.2/install-hakoniwa.bash | bash -s -- --version v1.4.2 --prefix /usr/local/hakoniwa
```

アンインストールも同じ installer から実行できます。

```sh
curl -fsSL https://raw.githubusercontent.com/hakoniwalab/hakoniwa-core-pro/main/install-hakoniwa.bash | bash -s -- uninstall
```

開発ブランチや fork からインストールする場合は、`--ref` や `--repo` を指定できます。

```sh
curl -fsSL https://raw.githubusercontent.com/hakoniwalab/hakoniwa-core-pro/main/install-hakoniwa.bash | bash -s -- --repo https://github.com/hakoniwalab/hakoniwa-core-pro.git --ref main
```

インストール後は `/usr/local/hakoniwa/env.bash` が生成されます。

インストール後、コマンド実行や外部プロジェクトからの利用のために、必要に応じて以下の環境変数を設定してください。

```sh
export HAKONIWA_HOME=/usr/local/hakoniwa
export PATH="${HAKONIWA_HOME}/bin:${PATH}"
export CMAKE_PREFIX_PATH="${HAKONIWA_HOME}:${CMAKE_PREFIX_PATH:-}"
export PKG_CONFIG_PATH="${HAKONIWA_HOME}/lib/pkgconfig:${PKG_CONFIG_PATH:-}"
```

インストール済みの共有ライブラリを直接利用する実行ファイルを動かす場合は、OS に応じてライブラリ検索パスも設定します。

```sh
# Linux
export LD_LIBRARY_PATH="${HAKONIWA_HOME}/lib:${LD_LIBRARY_PATH:-}"

# macOS
export DYLD_LIBRARY_PATH="${HAKONIWA_HOME}/lib:${DYLD_LIBRARY_PATH:-}"
```

箱庭コア設定ファイルは通常 `/etc/hakoniwa/cpp_core_config.json` を参照するため、デフォルト構成では追加設定は不要です。別の設定ファイルを使う場合だけ、以下を指定してください。

```sh
export HAKO_CONFIG_PATH=/path/to/cpp_core_config.json
```

installer を使った場合は、以下でも同じ環境変数を読み込めます。

```sh
source /usr/local/hakoniwa/env.bash
```

なお、Pythonのサンプルコードを実行する場合は、以下のコマンドを実行して、Pythonライブラリをインストールしてください。

```sh
pip install hakoniwa-pdu
```

### Windows

Windows では PowerShell から以下を実行します。

```powershell
.\win-build-install.ps1 -InstallPrefix .\install
```

これにより、指定した prefix 配下に以下のような構成でインストールされます。

- `include/hakoniwa`
- `lib`
- `bin`
- `share/hakoniwa/offset`
- `lib/pkgconfig`
- `lib/cmake/hakoniwa-core`

設定ファイルは CMake の install 定義上、prefix ではなく `/etc/hakoniwa` に配置されます。

`OutputDir` も互換引数として利用できます。

```powershell
.\win-build-install.ps1 -OutputDir .\install
```

Windows 版も POSIX 版と同様に、`ASSET_NUM` などの環境変数を利用できます。

インストール後、PowerShell でコマンド実行や外部プロジェクトから利用する場合は、必要に応じて以下を設定してください。

```powershell
$env:HAKONIWA_HOME = (Resolve-Path .\install).Path
$env:Path = "$env:HAKONIWA_HOME\bin;$env:Path"
$env:CMAKE_PREFIX_PATH = "$env:HAKONIWA_HOME;$env:CMAKE_PREFIX_PATH"
$env:PKG_CONFIG_PATH = "$env:HAKONIWA_HOME\lib\pkgconfig;$env:PKG_CONFIG_PATH"
```

### アンインストール

インストールされた Hakoniwa をシステムから削除するには、以下のスクリプトを実行します。

```sh
./uninstall.bash
```

このスクリプトは、`install.bash` によって作成されたディレクトリとファイルをすべて削除します。安全のため、実行前に削除対象のディレクトリ一覧を表示し、確認を求めます。

### インストール状況の確認

以下のスクリプトを実行すると、Hakoniwaが正しくインストールされているかを確認できます。

```sh
./check-install.bash
```

このツールは、必要なファイルやディレクトリがすべて揃っているかをチェックし、結果を報告します。不足している項目がある場合は、その一覧が表示されます。

## Debianパッケージのビルド

### 1. ビルド環境のセットアップ

Debianパッケージをビルドするには、ビルド依存関係を満たすパッケージが必要です。
`debian/control`の`Build-Depends`に記載されているパッケージを、以下のコマンドなどを用いてインストールしてください。

```sh
sudo apt-get update
sudo apt-get install build-essential devscripts debhelper-compat cmake dh-exec help2man dh-sequence-python3 python3-dev
```

### 2. ビルドの実行

リポジトリのルートディレクトリで以下のコマンドを実行します。

```sh
debuild -us -uc -b
```

### 3. 成果物

ビルドが成功すると、親ディレクトリ（一つ上の階層）に`.deb`ファイル群が生成されます。

## 実行方法

ビルド後、サンプルを以下のように実行できます。

```sh
./run-example.bash ./cmake-build/examples/hello_world/hello_world
```

詳細な手順は `examples/hello_world/README.md` など各サンプルの README を参照してください。

## 外部プロジェクトからの利用

install 済みの成果物は、CMake package として利用できます。

```cmake
find_package(hakoniwa-core CONFIG REQUIRED)
target_link_libraries(my_app PRIVATE hakoniwa-core::hako hakoniwa-core::assets)
```

`pkg-config` を使う場合は `hakoniwa-core.pc` もインストールされます。


## 作成されるライブラリ/コマンド内訳

|分類|名前| 説明| 利用者|
|---|---|---|---|
|ライブラリ|assets| 箱庭アセット用ライブラリ(callback)| C++ 開発者|
|ライブラリ|conductor| 箱庭コンダクタ用ライブラリ| C++ 開発者|
|ライブラリ|shakoc| 箱庭アセット用ライブラリ(polling)| Unity 開発者|
|ライブラリ|hakopy| Python バインディング| Python 開発者|
|コマンド|hako-cmd|箱庭コマンドラインツール| C/C++/Python 開発者|

ファイル名は、OSによって異なります。

- Windows: <ライブラリ名>.dll, <コマンド名>.exe
- Linux: <ライブラリ名>.so, <コマンド名>
- MacOs: <ライブラリ名>.dylib, <コマンド名>

## Linux/MacOSの場合の内部開発向けファイル配置場所

`install.bash` のデフォルト prefix は `/usr/local/hakoniwa` です。

|分類|リポジトリ内|インストール先| 説明| 利用者|
|---|---|---|---|---|
|ヘッダファイル|include|/usr/local/hakoniwa/include/hakoniwa|箱庭APIのヘッダファイル| C/C++ 開発者|
|ヘッダファイル|hakoniwa-pdu-registry/pdu/types|/usr/local/hakoniwa/include/hakoniwa/pdu|箱庭PDUバイナリ変換APIのヘッダファイル| C/C++ 開発者|
|実行時参照ファイル|hakoniwa-pdu-registry/pdu/offset|/usr/local/hakoniwa/share/hakoniwa/offset|箱庭PDUバイナリ変換用オフセットファイル| C/C++ 開発者|
|MMAPファイル|なし|/var/lib/hakoniwa/mmap|MMAPファイルを配置するディレクトリ| 箱庭ライブラリ利用者|
|設定ファイル|hakoniwa-core-cpp/cpp_core_config.json|/etc/hakoniwa/cpp_core_config.json|箱庭コアの設定ファイル| 箱庭ライブラリ利用者|
|ライブラリ|cmake-build/sources/core|/usr/local/hakoniwa/lib|箱庭コアライブラリ| C++ 開発者|
|ライブラリ|cmake-build/sources/assets/callback|/usr/local/hakoniwa/lib|箱庭アセット用ライブラリ(callback)| C++ 開発者|
|ライブラリ|cmake-build/sources/conductor|/usr/local/hakoniwa/lib|箱庭コンダクタ用ライブラリ| C++ 開発者|
|ライブラリ|cmake-build/sources/assets/polling|/usr/local/hakoniwa/lib|箱庭アセット用ライブラリ(polling)| Unity 開発者|
|ライブラリ|cmake-build/sources/assets/bindings/python|Python の site-packages|Python バインディング| Python 開発者|
|CMake package|cmake-build|/usr/local/hakoniwa/lib/cmake/hakoniwa-core|`find_package(hakoniwa-core CONFIG REQUIRED)` 用ファイル| C/C++ 開発者|
|pkg-config|cmake-build/hakoniwa-core.pc|/usr/local/hakoniwa/lib/pkgconfig|`pkg-config` 用ファイル| C/C++ 開発者|
|コマンド|cmake-build/sources/command/hako-cmd|/usr/local/hakoniwa/bin|箱庭コマンドラインツール| C/C++/Python 開発者|



## ライセンス

このプロジェクトは MIT License の下で公開されています。詳しくは `LICENSE` ファイルを参照してください。

# 参考

## apt公開を見据えたDebianパッケージ版hakoniwa-core-proのバージョン管理まとめ

---

### 1. バージョン番号の構成

```
[Upstreamバージョン] - [Debianリビジョン] ~ [PPAビルド番号]
```

例： `1.0.0-1~ppa1`

* **Upstreamバージョン（1.0.0）**
  → ソフトそのものの機能や仕様が変わった時に上げる（コード変更）
* **Debianリビジョン（-1）**
  → パッケージの作り方や構成を変えた時に上げる（配置・依存・ビルド方法など）
* **PPAビルド番号（\~ppa1）**
  → PPA内での世代番号。テスト配布や小修正時に上げる
  `~` があることで、公式版が出ると自動でそちらに置き換わる

---

### 2. Debianリビジョンを上げる具体例

* **インストール先の変更**

  * `/usr/local/lib` → `/usr/lib/<multiarch>`
  * 設定ファイルのパス変更
* **依存関係の追加・削除**

  * `Depends: libfoo1` → `Depends: libfoo2`
  * 不要な依存を削除
* **パッケージの分割・統合**

  * `-dev` とランタイムパッケージの分離
* **ビルドオプションの変更**

  * 最適化レベル変更、特定アーキ用最適化
* **パッチ適用**

  * バグ修正、セキュリティパッチ
* **メタデータ修正**

  * 説明文、Maintainer、Homepageの更新

---

### 3. 運用方針例

* **初期配布（PPAのみ）**

  * `1.0.0-0~ppa1` から開始（公式化前はDebianリビジョン0）
* **PPAでの小修正**

  * `1.0.0-0~ppa2` → `1.0.0-0~ppa3`
* **公式リリース時**

  * `1.0.0-1` に昇格（PPAの数字は消える）
* **公式版のDebianリビジョン更新**

  * パッケージ構成を修正したら `1.0.0-2`

---

### 4. hakoniwa-core-pro のapt化で最初に決めること

1. **パッケージ名**

   * `hakoniwa-core`（統合） or `hakoniwa-core` + `hakoniwa-core-dev`（分割）
2. **インストールするもの**

   * `.so`（SONAMEリンク付き）
   * ヘッダ
   * 設定ファイル
   * コマンド
   * 必要なら`hakopy`
3. **配置場所**

   * `/usr/lib/<multiarch>`（ライブラリ）
   * `/usr/include/hakoniwa`（ヘッダ）
   * `/etc/hakoniwa`（設定）
   * `/usr/bin`（コマンド）
4. **初期バージョン**

   * 公式化前：`X.Y.Z-0~ppa1`
   * 公式化後：`X.Y.Z-1`

---

💡 このルールを最初に決めておくと、**apt公開・PPA配布・ローカルテスト**の全部に対応できる。


## Separate generated build state

`tools/hako.py` accepts `--state-dir <directory>` on each operation. Without
this option, generated state stays in `<repository>/.hako` for compatibility.
An explicit path may be outside the repository; relative paths use the calling
shell's current directory, and `~` and symlinks are resolved.

Use the same state directory for every operation in a build/install sequence.
Resolved configuration and the configuration copied into the Component Receipt
come from that directory. Existing repository-local state is not moved or deleted.
Build and install directories remain separate options/manifest settings and must
also be distinct when sharing sources between environments.

Business Pack supplies `<HAKONIWA_WORK_DIR>/foundation/state/<component>` explicitly;
standalone invocations should supply their own `--state-dir`.

Core also writes `hako_build_defaults.conf` into the selected state directory
and passes that file to the native build driver.
