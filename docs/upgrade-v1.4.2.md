# v1.4.2 アップグレードガイド

対象は `hakoniwa-core-pro` v1.4.0 または v1.4.1 から v1.4.2 への更新です。v1.3.0 以前から更新する場合は、先に [v1.4.0 アップグレードガイド](upgrade-v1.4.0.md) の変更点と注意点を確認してください。

v1.4.1 はタグだけの版で、専用のガイドはありません。`hako-cmd --version` と Component Receipt の `version` は 1.4.0 のままです。v1.4.1 の変更もこのガイドにまとめます。

## 1. 主な変更点

### v1.4.2：Windows で日本語などを含む `core_mmap_path` に対応

v1.4.1 では master とアセットが起動するようになりましたが、`hako-cmd` の一部は、UTF-8 のパスを Windows の ANSI コードページとして読んでいました。

| コマンド | v1.4.1 まで | v1.4.2 |
| --- | --- | --- |
| `start`、`stop`、`reset`、`status`、`ls`、`pmeta`、`plog`、`dump`、`restore`、`real_cid` | master が動いていても `Hakoniwa master memory was not found` で終了する | 動作する |
| `jmeta` | ファイルを開けずに終了する | 動作する |
| `recover` | 復旧できない | 動作する。結果の JSON のパスは UTF-8 |

あわせて、次の点も修正しました。

- `recover` でファイルを削除できなかったとき、理由の文字列が ASCII 以外（日本語版 Windows のエラーメッセージなど）なら、`system error <番号>` を JSON に出します。これまでの文字列は UTF-8 とは限らず、JSON に変換できないことがありました。
- `jmeta` で、長い `core_mmap_path` のファイル名が途中で切れないようにしました。

### v1.4.1：`hakoniwa-core-cpp` の更新

| 変更 | 対象 | 関連PR |
| --- | --- | --- |
| まだ一度も起動していない環境や `recover` の直後の `hako-cmd check` は、`UNKNOWN`（終了コード3）ではなく `OK`・状態 `ABSENT`（終了コード0）を返します。 | 全OS | [core-cpp #78](https://github.com/toppers/hakoniwa-core-cpp/pull/78) |
| `core_mmap_path` に日本語などが含まれていても、master とアセットを起動できます。 | Windows | [core-cpp #80](https://github.com/toppers/hakoniwa-core-cpp/pull/80) |
| 長い `core_mmap_path` で、mmap ファイルのパスが途中で切れる問題を修正しました。 | 全OS | [core-cpp #82](https://github.com/toppers/hakoniwa-core-cpp/pull/82) |

`ABSENT` になるのは、`core_mmap_path` のディレクトリがあり、`flock.bin` もほかの runtime ファイル（`mmap-0x*.bin`、`pdu_init.lock`、`pro_init.lock`）もない場合だけです。`flock.bin` だけがなくなった場合は、これまでどおり `UNKNOWN` です。

関連PR — [#141](https://github.com/hakoniwalab/hakoniwa-core-pro/pull/141)

## 2. サブモジュール

| サブモジュール | v1.4.0 | v1.4.1・v1.4.2 |
| --- | --- | --- |
| `hakoniwa-core-cpp` | [`8f93d90`](https://github.com/toppers/hakoniwa-core-cpp/commit/8f93d903aab6a1fb884c86212b77403260a0a4f1) | [`7ac5d40`](https://github.com/toppers/hakoniwa-core-cpp/commit/7ac5d407fc77e94c3a5d771471944d84a94a4c56) |
| `hakoniwa-pdu-registry` | `adb19a7` | 変更なし |

## 3. 互換性と注意点

- 共有メモリのレイアウト（`HAKO_SHM_LAYOUT_VERSION=2`）、C API、PDU の定義、ビルド時の上限値の既定値は v1.4.0 と同じです。
- `hako-cmd check` の結果を読むスクリプトでは、`state` に `ABSENT` が加わったことに注意してください。
- `ABSENT` は点検した時点で runtime ファイルがないことを示すもので、動作中のプロセスがないことの証明ではありません。
- Core のライブラリをリンクするアセット、Endpoint、RPC などは v1.4.2 に対して再ビルドしてください。

### 既知の制限（Windows）

- 環境変数 `HAKO_CONFIG_PATH` で指定する設定ファイルのパスは、対象外です。Windows の ANSI コードページで表せない文字を含むと開けません。
- コンソールのコードページが UTF-8 でない場合、メッセージの中の日本語のパスが文字化けして見えることがあります。動作には影響しません。

## 4. アップグレード手順

すべての箱庭プロセスを停止してから、ソースを更新します。

```sh
git fetch --tags
git switch --detach v1.4.2
git submodule update --init --recursive
```

以下は専用prefixにビルド・インストールする例です。Windows では `python3` を `python` に読み替えます。

```sh
python3 tools/hako.py doctor
python3 tools/hako.py build --install-dir ./install-v1.4.2 --core-config-dir ./install-v1.4.2/etc/hakoniwa --core-mmap-dir ./install-v1.4.2/mmap
python3 tools/hako.py install --install-dir ./install-v1.4.2
```

環境変数の設定と、既存の `core_mmap_path` を使い続ける場合の手順は、[v1.4.0 アップグレードガイド](upgrade-v1.4.0.md) の「3. アップグレード手順」と同じです。`install-v1.4.0` を `install-v1.4.2` に読み替えてください。更新後は `hako-cmd --version` で 1.4.2 と表示されることを確認します。

## 5. リリース前の検証結果

| 環境 | マニフェスト | Pythonテスト | ネイティブ・統合テスト |
| --- | --- | --- | --- |
| macOS arm64 | 標準 | 78/78 成功 | 47/47 成功 |
| Linux arm64（Docker） | 標準 | 78/78 成功 | 47/47 成功 |
| Linux arm64（Docker） | alternate | 78/78 成功 | 47/47 成功 |

日本語のディレクトリを使うテストを3件追加しました（`RuntimeProbeTest.FindsMasterMemoryUnderNonAsciiPath`、`RuntimeRecoveryTest.RecoversUnderNonAsciiRuntimePath`、`HakoCommandNonAsciiPath`）。`HakoCommandNonAsciiPath` は、master を起動した状態で `check`、`ls`、`status`、`jmeta` を、停止後に `recover` を実行します。

Windows は、GitHub Actions の `Build manifest` で標準・alternate の両マニフェストを検証します。

## 6. 変更履歴

全コミットの一覧は [v1.4.0...v1.4.2](https://github.com/hakoniwalab/hakoniwa-core-pro/compare/v1.4.0...v1.4.2) を参照してください。
