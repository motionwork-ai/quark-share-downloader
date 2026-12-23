#!/usr/bin/env python3
"""Quark share downloader, login-free.

Downloads a file from a Quark share link you provide, without asking for
Quark credentials or cookies. The H5 preview approach follows the public
qaiu/netdisk-fast-download PR #298; see NOTICE for attribution.

Flow:
  share id -> token + detail -> H5 rich_text/preview direct link
  -> anonymous Range probe -> 12 segments, 8 workers, resume
  -> ordered concat -> size + SHA256 -> ffprobe.

Notes, read before a live run:
  - The preview request uses fr=h5, Referer https://vt.quark.cn, no Cookie.
  - Bytes from a dl-c host are fetched with no Cookie and no Referer.
    A site Referer on that host returned 403 HTML in PR #298 live probes.
  - Only dl-c-*.drive.quark.cn is accepted. Anything else is an error.
  - The preview endpoint shape below is the one in references/pr298.md.
    If the live endpoint rejects it, stop and report the exact response
    instead of guessing a new shape.
  - No token, cookie, or password is written to a log or a file by this
    script. Pass a passcode only on the command line for that one run.
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

BASE = "https://drive.quark.cn/1/clouddrive"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"
DIRECT_HOST = re.compile(r"^dl-c-[A-Za-z0-9-]+\.drive\.quark\.cn$")
TEN_MIB = 10 * 1024 * 1024
__version__ = "0.1.0"


def extract_share_id(url):
    """Return the share id from a pan.quark.cn/s/<id> or vt.quark.cn link."""
    m = re.search(r"/s/([A-Za-z0-9]+)", url)
    if not m:
        raise ValueError("no /s/<share id> found in link: %s" % url)
    return m.group(1)


def safe_filename(name):
    """Return a basename safe to create inside the output directory."""
    cleaned = os.path.basename((name or "download").replace("\\", "/")).strip()
    cleaned = re.sub(r"[\x00-\x1f]", "_", cleaned)
    return cleaned or "download"


def validate_direct_url(url):
    """Accept only https dl-c-*.drive.quark.cn links, else raise."""
    p = urllib.parse.urlparse(url)
    if p.scheme != "https" or not DIRECT_HOST.match(p.netloc or ""):
        raise ValueError("rejected direct link host: %s" % (p.netloc or url))
    return url


def _request(url, method="GET", data=None, headers=None):
    req = urllib.request.Request(url, method=method, data=data, headers=headers or {})
    return urllib.request.urlopen(req, timeout=30)


def get_stoken(pwd_id, passcode=None):
    body = json.dumps({"pwd_id": pwd_id, "passcode": passcode or ""}).encode()
    headers = {"Content-Type": "application/json", "User-Agent": UA,
               "Referer": "https://pan.quark.cn"}
    with _request(BASE + "/share/sharepage/token", "POST", body, headers) as r:
        data = json.load(r)
    stoken = (data.get("data") or {}).get("stoken")
    if not stoken:
        raise RuntimeError("token call returned no stoken: %s" % str(data)[:200])
    return stoken


def get_detail(pwd_id, stoken, pdir_fid="0", page=1, size=50):
    qs = urllib.parse.urlencode({
        "pwd_id": pwd_id, "stoken": stoken, "pdir_fid": pdir_fid,
        "_page": page, "_size": size, "_sort": "file_type:asc,updated_at:desc",
    })
    headers = {"User-Agent": UA, "Referer": "https://pan.quark.cn"}
    with _request(BASE + "/share/sharepage/detail?" + qs, "GET", None, headers) as r:
        data = json.load(r)
    return data.get("data") or {}


def list_share_files(pwd_id, stoken, want_name=None):
    """Traverse the share and return [{file_name, size, fid, fid_token}]."""
    out = []
    stack = ["0"]
    while stack:
        pdir = stack.pop()
        detail = get_detail(pwd_id, stoken, pdir)
        for item in detail.get("list", []):
            if item.get("dir"):
                stack.append(item["fid"])
            else:
                out.append({
                    "file_name": item.get("file_name"),
                    "size": item.get("size"),
                    "fid": item.get("fid"),
                    "fid_token": item.get("share_fid_token"),
                })
    if want_name:
        out = [f for f in out if f["file_name"] == want_name]
    return out


def get_h5_preview_url(file_info, stoken, pwd_id):
    """H5 preview: fr=h5, Referer vt.quark.cn, no Cookie.

    Endpoint and parameters are the PR #298 implementation in
    QuarkFamilyDownloadPolicy.requestRichText, verified live 2026-12-12.
    Returns a validated dl-c direct link, preserving auth_key/sp/token
    and adding a percent-encoded filename parameter.
    """
    qs = urllib.parse.urlencode({
        "fid": file_info["fid"],
        "fid_token": file_info.get("fid_token") or "",
        "fr": "h5", "pr": "ucpro",
        "pwd_id": pwd_id, "stoken": stoken,
    })
    headers = {"User-Agent": UA,
               "Accept": "application/json, text/plain, */*",
               "Referer": "https://vt.quark.cn/",
               "Origin": "https://vt.quark.cn",
               "x-clouddrive-st": "null"}
    url = BASE + "/share/sharepage/rich_text/preview?" + qs
    with _request(url, "GET", None, headers) as r:
        data = json.load(r)
    if data.get("code") != 0:
        raise RuntimeError("preview failed code=%s message=%s"
                           % (data.get("code"), data.get("message")))
    url = (data.get("data") or {}).get("download_url") or ""
    if not url or ".m3u8" in url.lower():
        raise RuntimeError("preview returned no download_url")
    validate_direct_url(url)
    p = urllib.parse.urlparse(url)
    q = dict(urllib.parse.parse_qsl(p.query))
    q["filename"] = file_info["file_name"]
    return urllib.parse.urlunparse(p._replace(query=urllib.parse.urlencode(q)))


def probe_direct_url(url, size):
    """Anonymous Range probe. Returns True only on 206 with matching total."""
    headers = {"User-Agent": UA, "Range": "bytes=0-15"}
    req = urllib.request.Request(url, method="GET", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            if r.status != 206:
                return False
            cr = r.headers.get("Content-Range", "")
            m = re.match(r"bytes 0-15/(\d+)", cr)
            if not m or int(m.group(1)) != size:
                return False
            ctype = (r.headers.get("Content-Type") or "").lower()
            if "text/html" in ctype or "application/json" in ctype:
                return False
            body = r.read()
            return len(body) > 0
    except Exception:
        return False


def _download_range(url, start, end, part_path):
    headers = {"User-Agent": UA, "Range": "bytes=%d-%d" % (start, end)}
    req = urllib.request.Request(url, method="GET", headers=headers)
    with urllib.request.urlopen(req, timeout=60) as r:
        if r.status != 206:
            raise RuntimeError("segment %d-%d got HTTP %s" % (start, end, r.status))
        with open(part_path, "wb") as f:
            while True:
                chunk = r.read(1024 * 256)
                if not chunk:
                    break
                f.write(chunk)


def download_segments(url, size, out_path, segments=12, workers=8):
    """Parallel segmented download, one part file per segment, resumable."""
    part_dir = out_path + ".parts"
    os.makedirs(part_dir, exist_ok=True)
    bounds = []
    step = size // segments
    for i in range(segments):
        start = i * step
        end = size - 1 if i == segments - 1 else (i + 1) * step - 1
        bounds.append((i, start, end))
    jobs = []
    for i, start, end in bounds:
        part = os.path.join(part_dir, "part-%02d" % i)
        if os.path.exists(part) and os.path.getsize(part) == end - start + 1:
            continue
        jobs.append((url, start, end, part))
    with ThreadPoolExecutor(max_workers=workers) as ex:
        list(ex.map(lambda j: _download_range(*j), jobs))
    with open(out_path, "wb") as out:
        for i, start, end in bounds:
            part = os.path.join(part_dir, "part-%02d" % i)
            if os.path.getsize(part) != end - start + 1:
                raise RuntimeError("segment %d incomplete" % i)
            with open(part, "rb") as f:
                out.write(f.read())
    return out_path


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def ffprobe_file(path):
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-show_format",
                            "-show_streams", "-of", "json", path],
                           capture_output=True, text=True, timeout=60)
        return json.loads(r.stdout) if r.stdout.strip() else {"error": r.stderr[:200]}
    except FileNotFoundError:
        return {"error": "ffprobe not installed"}
    except Exception as e:
        return {"error": str(e)}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Quark share download, login-free")
    ap.add_argument("--url", help="Quark share link")
    ap.add_argument("--version", action="version", version="quark-share-downloader " + __version__)
    ap.add_argument("--dry-run", action="store_true", help="Parse the link and print the plan without any network request")
    ap.add_argument("--list-only", action="store_true", help="List files in the share and exit without downloading")
    ap.add_argument("--file", help="Target file name inside the share")
    ap.add_argument("--passcode", help="Share extraction code, if any")
    ap.add_argument("--out-dir", default=".", help="Output directory")
    ap.add_argument("--direct-url", help="Skip resolve, use this dl-c link")
    ap.add_argument("--size", type=int, help="Expected size, required with --direct-url")
    ap.add_argument("--segments", type=int, default=12)
    ap.add_argument("--concurrency", type=int, default=8)
    ap.add_argument("--max-retries", type=int, default=5)
    args = ap.parse_args(argv)
    if not args.url:
        ap.error("--url is required unless --help or --version is used")

    pwd_id = extract_share_id(args.url)
    if args.dry_run:
        print(json.dumps({
            "dry_run": True,
            "share_id": pwd_id,
            "file": args.file,
            "out_dir": args.out_dir,
            "segments": args.segments,
            "concurrency": args.concurrency,
            "network_requests": 0,
        }, ensure_ascii=False, indent=2))
        return 0
    if args.direct_url:
        if not args.size:
            ap.error("--size is required with --direct-url")
        validate_direct_url(args.direct_url)
        url, size, name = args.direct_url, args.size, args.file or "download"
    else:
        stoken = get_stoken(pwd_id, args.passcode)
        files = list_share_files(pwd_id, stoken, args.file)
        if args.list_only:
            print(json.dumps(files, ensure_ascii=False, indent=2))
            return 0
        if not files:
            print("no matching file in share", file=sys.stderr)
            return 1
        target = files[0]
        name, size = target["file_name"], target["size"]
        if size is None:
            print("missing size, cannot use H5 path", file=sys.stderr)
            return 1
        url = None
        for _ in range(args.max_retries):
            try:
                url = get_h5_preview_url(target, stoken, pwd_id)
                break
            except Exception as e:
                print("preview failed, retrying: %s" % e, file=sys.stderr)
        if not url:
            print("preview failed after retries", file=sys.stderr)
            return 1

    os.makedirs(args.out_dir, exist_ok=True)
    out_path = os.path.join(args.out_dir, safe_filename(name))
    probed = False
    for _ in range(args.max_retries):
        if probe_direct_url(url, size):
            probed = True
            break
        print("probe failed, refreshing link", file=sys.stderr)
        if not args.direct_url:
            try:
                url = get_h5_preview_url(target, stoken, pwd_id)
            except Exception as e:
                print("refresh failed: %s" % e, file=sys.stderr)
    if not probed:
        print("probe failed after retries", file=sys.stderr)
        return 1

    download_segments(url, size, out_path, args.segments, args.concurrency)
    if os.path.getsize(out_path) != size:
        print("size mismatch after download", file=sys.stderr)
        return 1
    result = {"path": out_path, "file_name": name, "size": size,
              "sha256": sha256_file(out_path), "ffprobe": ffprobe_file(out_path)}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
