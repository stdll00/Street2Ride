# Street2Ride

[English](README.md)

公開されている街の写真から、好きなコースのなめらかな走行映像を作ります。

**[デモを見る（函館・東京・ニューヨーク）](https://stdll00.github.io/Street2Ride/?lang=ja)**

GPXファイルを渡すと、コース沿いの[Mapillary](https://www.mapillary.com/)の写真を探し、カメラの向きを推定して、写真と写真の間の動きを作ります。できた映像は「コース上の何m地点か」で管理されるので、室内バイクやランニングマシンの速さにぴったり合わせて再生できます。

GPUは不要で、Raspberry Piでも動きます。

## 使い方

Python 3.10以降、libx264に対応した[FFmpeg](https://ffmpeg.org/)、無料の[Mapillaryのアクセストークン](https://www.mapillary.com/dashboard/developers)が必要です。

```sh
pip install git+https://github.com/stdll00/Street2Ride
export MAPILLARY_ACCESS_TOKEN='MLY|...'
street2ride make route.gpx work
street2ride view route.gpx work
```

`view`を実行すると、プレーヤーを http://127.0.0.1:8000/ で開けます。完成した映像は`work/ride`に入ります。このフォルダは、普通のWebサーバーにそのまま置けます。

すぐ試すには、短いコース[`examples/hakodate.gpx`](examples/hakodate.gpx)を使ってください。

## 知っておいてほしいこと

- **写真がある場所だけが映像になります。** 前向きの写真が6 m以内の間隔で並んでいる必要があります。大都市でも途切れる区間があります。
- **時間がかかります。** Raspberry Pi 4では、写真1枚あたりCPU時間で約10秒です。途中で止めても続きから再開できます。
- **完璧ではありません。** 電柱、街路樹、走っている車が薄く二重に見えることがあります。撮影者が替わる所では、季節や時間帯も変わります。映像を見て、気になるものは`--reject`で外してください。
- 360度写真にはまだ対応していません。

## 1工程ずつ実行する

`make`は次の工程を順に実行します。1つずつ実行することもできます。

| 工程 | 内容 |
|---|---|
| `scan` | コース周辺の写真を探す |
| `fetch` | 使えそうな写真をダウンロードする |
| `survey` | 撮影者ごとのカメラの向きを推定し、写真がつながる区間を調べる |
| `render` | 映像を作り、揺れを抑える |
| `export` | 映像、`clips.json`、プレーヤーを`work/ride`に書き出す |

よく使うオプション:

- `--first M --last M`: コースの一部だけを処理します（単位はm）。
- `--jobs N`: 同時に作る映像の本数です。
- `--crop-bottom 撮影者名=行`: ドライブレコーダーが写真に書き込んだ日付や位置を切り取ります。写真の高さを324行としたときの、切り取り始める行を指定します。
- `--lang ja`: メッセージを日本語で表示します。指定しなければシステムの言語に従います。

## 自分のアプリに組み込む

`index.html`を埋め込み、バイクなどから値が届くたびに次を呼びます。

```js
street2ride.update({metres: 1234.5, kmh: 21.3})
```

`clips.json`を直接読むこともできます。各映像の`track`は`[コース上のm, 映像内のm, 写真ID]`の並びです。映像は秒速4 mで進むので、再生速度は`時速 / 14.4`です。隣り合う映像は同じ写真を共有し、途切れずにつながります。

## 実験: ブラウザでその場で描く

`python -m street2ride.scene clip.json photos/ out/`は、映像の代わりに写真と動きのデータを書き出します。それを[`site/scene.mjs`](site/scene.mjs)がWebGL 2で描くので、ゆっくり走ってもコマ数が減りません。[動画と見比べる](https://stdll00.github.io/Street2Ride/live/?lang=ja)。形式は今後変わることがあります。

## 開発

```sh
pip install -e .
python -m unittest discover -v -s tests
node --test tests/player.test.mjs
```

テストは自分で描いた街並みを使うので、トークンは不要です。CIは毎回、パッケージとその街並みの見本映像をartifactとして保存します。「Demo site」は、`examples`のコースを実際の写真から映像にして、GitHub Pagesで公開します。フォークで使うときは、`MAPILLARY_ACCESS_TOKEN`をsecretに登録し、PagesのSourceを「GitHub Actions」にしてください。

## ライセンス

コードは[MIT License](LICENSE)です。

Mapillaryの写真は[CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/deed.ja)で、そこから作った映像も同じ条件になります。映像を公開するときは、撮影者名とライセンスへのリンクを示し、加工したことを明記してください。付属のプレーヤーには撮影者名とライセンスが表示されます。函館と東京の見本コースは © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright)（ODbL）です。

Street2RideはMapillaryの公式ツールではありません。
