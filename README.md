# OpenWrt 用 Tailscale APK

OpenWrt 25.12.6（x86/64）向けに、Tailscale 1.106.3-r1 を GitHub Actions でビルドします。OpenWrt 公式 SDK と Go 1.27.4 を使用します。

このビルドはサブネットルーターや出口ノードとして使う構成です。Wake-on-LAN に対応する構成を維持し、容量削減のため Taildrive、アプライアンス展開用 CLI、内蔵パケットキャプチャ、Web 管理画面、Tailscale SSH、CLI の QR コード表示を除外しています。

## APK をビルドする

1. [GitHub Actions のワークフロー](https://github.com/nwada216/openwrt-tailscale/actions/workflows/build-tailscale.yml)を開き、**Run workflow** を選びます。
2. ブランチは `main`、`tailscale_version` は `1.106.3`、`use_upx` はオフで実行します。
3. 実行が成功したら、**Artifacts** の `tailscale-openwrt-25.12.6-x86_64` をダウンロードして展開します。GitHub へのログインが必要です。

ZIP には APK、`SHA256SUMS`、パッケージ検査結果、ビルド来歴が入っています。展開先で `sha256sum -c SHA256SUMS` を実行し、APK のハッシュを確認してください。

## OpenWrt にインストールする

同じ機能構成で過去に計測した展開後サイズは、`tailscaled` 本体が **26.19 MiB**、パッケージ全体が **26.20 MiB** です。更新時は、既存版がある状態で `df -h /` を実行し、新しい APK を展開するための空きを確認してください。`/overlay` がある機器では `df -h /overlay` でも確認できます。

既存機を更新する場合は、Tailscale の設定と状態ファイルを機器の外へバックアップし、LAN 側の SSH またはコンソールから作業します。ハッシュを確認した APK を `/tmp/` に転送してから、OpenWrt 側で実行します。

```sh
apk add --simulate --allow-untrusted /tmp/tailscale-1.106.3-r1.apk
```

試算に問題がなければインストールします。`--allow-untrusted` は、この自前ビルドの APK を入れる操作に限って指定します。

```sh
apk add --allow-untrusted /tmp/tailscale-1.106.3-r1.apk
/etc/init.d/tailscale status
tailscale status
```

起動後は、利用する端末からサブネット疎通、出口ノード経由の通信、Wake-on-LAN を確認してください。GitHub Actions での検証結果は[ビルドの実行記録](https://github.com/nwada216/openwrt-tailscale/actions/workflows/build-tailscale.yml)を参照してください。実機試験は未実施です。

## 構成ファイル

- [ワークフロー](.github/workflows/build-tailscale.yml) は SDK の署名とハッシュを確認し、固定したソースから APK をビルドします。
- [ロックファイル](.github/tailscale/build-tailscale.lock.json) は SDK、feeds、Tailscale、Go の固定値と署名鍵の指紋を記録します。
- [APK 検査スクリプト](.github/tailscale/inspect-tailscale-apk.py) は APK のバージョン、依存関係、収録ファイル、実行ファイルの形式などを検査します。
