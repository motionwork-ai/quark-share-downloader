# Quark Share Downloader

A small Python CLI for downloading a file from a Quark share link you provide, without Quark login, cookies, or third-party dependencies.

**中文简介：** 一个零依赖 Python 命令行工具，用于下载你自己提供的夸克分享链接中的文件。无需登录夸克、无需 Cookie；支持先列出分享内容、并行分段下载、断点续传、文件大小校验和 SHA256 输出。

> Use this tool only for shares you are authorized to access and files you have the right to download. Quark can change its share endpoints at any time; when a link cannot be verified, this tool fails closed instead of saving an HTML or preview page as if it were the file.

## Features

- Parses `pan.quark.cn/s/...` and `vt.quark.cn/s/...` share links
- Optional extraction passcode support
- `--list-only` mode to inspect a share before downloading
- `--dry-run` mode that parses locally and makes zero network requests
- H5 preview direct-link resolution with strict `dl-c-*.drive.quark.cn` host validation
- Anonymous Range probe before download
- 12 parallel segments with 8 workers by default
- Per-segment resume files
- Final size verification and SHA256 report
- Optional `ffprobe` metadata when FFmpeg is installed
- No cookies, account credentials, analytics, or external Python packages

## Requirements

- Python 3.10 or newer
- Optional: `ffprobe` from FFmpeg for media metadata

Install nothing; the CLI uses only the Python standard library.

## Usage

Show help:

```bash
python3 src/quark_download.py --help
```

Dry-run a link without touching the network:

```bash
python3 src/quark_download.py \
  --url "https://pan.quark.cn/s/YOUR_SHARE_ID" \
  --dry-run
```

List files in a share:

```bash
python3 src/quark_download.py \
  --url "https://pan.quark.cn/s/YOUR_SHARE_ID" \
  --list-only
```

Download a named file:

```bash
python3 src/quark_download.py \
  --url "https://pan.quark.cn/s/YOUR_SHARE_ID" \
  --file "example.mp4" \
  --out-dir ./downloads
```

If the share has an extraction code:

```bash
python3 src/quark_download.py \
  --url "https://pan.quark.cn/s/YOUR_SHARE_ID" \
  --passcode "YOUR_CODE" \
  --out-dir ./downloads
```

Tune parallelism when needed:

```bash
python3 src/quark_download.py \
  --url "https://pan.quark.cn/s/YOUR_SHARE_ID" \
  --segments 12 \
  --concurrency 8
```

## How it works

1. Extract the share ID from the URL.
2. Exchange it for a share token and traverse the share detail tree.
3. Request the H5 `rich_text/preview` endpoint without cookies.
4. Accept only an HTTPS direct link on a `dl-c-*.drive.quark.cn` host.
5. Probe the link with an anonymous `Range: bytes=0-15` request and require HTTP 206 plus a matching total size.
6. Download segments in parallel, concatenate them in order, verify size, and print SHA256 plus optional `ffprobe` JSON.

HTML, JSON, playlists, preview pages, and login-only hosts are treated as errors.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

The test suite covers share-ID parsing, direct-host validation, filename sanitization, and dry-run behavior. It does not contact Quark.

## Attribution and license

The H5 preview approach follows the public discussion and implementation direction in [qaiu/netdisk-fast-download PR #298](https://github.com/qaiu/netdisk-fast-download/pull/298). That upstream project is MIT licensed; required attribution is preserved in [NOTICE](NOTICE). This repository's code is distributed under the MIT License in [LICENSE](LICENSE).

This is an independent CLI, not an official Quark or qaiu project.
