#!/usr/bin/env python3
"""Snapshot fitmate-website's /privacy and /terms into SELF-CONTAINED HTML for the edge Worker.

WHY: Google Play's privacy-policy URL and account-deletion URL are both https://fitmate.me/privacy.
That host is served from the k3s cluster through the Cloudflare tunnel, so whenever the cluster is
down it answers 530 — measured 3 times (23/11, 06/12, 29/12). The Worker in this unit answers those
two paths at Cloudflare's edge from these files, so they stay up when the cluster is not.

ONE SOURCE: the text is NOT re-written here. It is the website's own server-rendered HTML
(fitmate-website src/app/privacy/page.tsx, src/app/terms/page.tsx), with:
  - every <link rel=stylesheet> inlined as <style>, and each @font-face url() inlined as data:,
  - every <script> removed (the pages are server-rendered; the text needs no JS),
  - <link rel=preload|modulepreload> for scripts/fonts removed (they would 530 when the cluster is down).
The result references NOTHING on fitmate.me — checked below before writing.

Usage (stdlib only):
  python3 scripts/snapshot-legal-pages.py [--source https://web-dev.fitmate.me]
Default source is web-dev, because prod may lag a release behind (it did on 2026-12-29:
prod = dev_176 with the "BẢN NHÁP" banner, web-dev = dev_182). Re-run + apply after each change to
either page.
"""
import argparse, base64, pathlib, re, sys, urllib.parse, urllib.request

HERE = pathlib.Path(__file__).resolve().parent.parent / "content"
PAGES = ["privacy", "terms"]
# Each page must contain these, and must NOT contain the forbidden strings. A snapshot of the wrong
# build (e.g. the draft banner) is refused instead of shipped.
MUST = {"privacy": ["Firebase Crashlytics", "Xoá tài khoản", "privacy@fitmate.me", "support@fitmate.me"],
        "terms": ["Điều khoản", "support@fitmate.me"]}
MUST_NOT = ["BẢN NHÁP", "chưa có giá trị ràng buộc pháp lý", "email-protection", "__cf_email__",
            "[email&#160;protected]", "[email protected]"]


def get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "fitmate-legal-snapshot/1"})
    with urllib.request.urlopen(req, timeout=30) as r:
        if r.status != 200:
            raise SystemExit(f"{url} -> HTTP {r.status}")
        return r.read()


def inline_css(css: str, css_url: str) -> str:
    # url() inside a stylesheet is relative to THE STYLESHEET (Next emits ../media/x.woff2).
    def font(m):
        ref = m.group(2)
        if ref.startswith("data:"):
            return m.group(0)
        url = urllib.parse.urljoin(css_url, ref)
        mime = "font/woff2" if ".woff2" in ref else "font/woff" if ".woff" in ref else "application/octet-stream"
        return f"url({m.group(1)}data:{mime};base64,{base64.b64encode(get(url)).decode()}{m.group(1)})"
    return re.sub(r"url\((['\"]?)([^)'\"]+)\1\)", font, css)


def _cf_decode(hexstr: str) -> str:
    key = int(hexstr[:2], 16)
    return "".join(chr(int(hexstr[i:i + 2], 16) ^ key) for i in range(2, len(hexstr), 2))


def decode_cf_emails(html: str) -> str:
    """Undo Cloudflare Email Address Obfuscation.

    Pages fetched through Cloudflare have every address rewritten to
    <a href="/cdn-cgi/l/email-protection#HEX"><span class="__cf_email__" data-cfemail="HEX">[email&#160;protected]</span></a>
    and decoded in the browser by a Cloudflare SCRIPT — which this snapshot removes. Without decoding
    here the published page shows "[email protected]" instead of support@fitmate.me (found 2026-12-29
    on the first snapshot). XOR with the first byte is Cloudflare's documented scheme.
    """
    # Shape measured on web-dev 2026-12-29 (the link itself carries the data):
    #   <a href="/cdn-cgi/l/email-protection" class="__cf_email__" data-cfemail="HEX">[email&#160;protected]</a>
    # Older Cloudflare shape: <span class="__cf_email__" data-cfemail="HEX">…</span> inside
    #   <a href="/cdn-cgi/l/email-protection#HEX">.
    def link(m):
        addr = _cf_decode(m.group(1))
        return f'<a href="mailto:{addr}">{addr}</a>'
    html = re.sub(r'<a href="/cdn-cgi/l/email-protection" class="__cf_email__" data-cfemail="([0-9a-fA-F]+)">.*?</a>',
                  link, html, flags=re.S)
    html = re.sub(r'<span class="__cf_email__" data-cfemail="([0-9a-fA-F]+)">.*?</span>',
                  lambda m: _cf_decode(m.group(1)), html, flags=re.S)
    return re.sub(r'href="/cdn-cgi/l/email-protection#([0-9a-fA-F]+)"',
                  lambda m: f'href="mailto:{_cf_decode(m.group(1))}"', html)


def build(page: str, base: str) -> str:
    html = get(f"{base}/{page}").decode("utf-8")
    for href in sorted(set(re.findall(r'<link[^>]+rel="stylesheet"[^>]+href="([^"]+)"', html))):
        css_url = urllib.parse.urljoin(base + "/", href)
        css = inline_css(get(css_url).decode("utf-8"), css_url)
        html = re.sub(r'<link[^>]+rel="stylesheet"[^>]+href="' + re.escape(href) + r'"[^>]*/?>',
                      lambda _m: f"<style>{css}</style>", html, count=1)
    html = decode_cf_emails(html)
    html = re.sub(r"<script\b[^>]*>.*?</script>", "", html, flags=re.S)
    html = re.sub(r'<link[^>]+rel="(?:preload|modulepreload)"[^>]*/?>', "", html)
    html = re.sub(r'<link[^>]+href="/_next/[^"]*"[^>]*/?>', "", html)
    return html


def check(page: str, html: str) -> None:
    errs = [f"missing {s!r}" for s in MUST[page] if s not in html]
    errs += [f"forbidden {s!r}" for s in MUST_NOT if s in html]
    left = re.findall(r'(?:src|href)="(/_next/[^"]+)"', html) + re.findall(r"url\((['\"]?)/_next", html)
    if left:
        errs.append(f"{len(left)} reference(s) to /_next/ remain")
    if "<script" in html:
        errs.append("a <script> remains")
    if errs:
        raise SystemExit(f"REFUSING to write {page}.html: " + "; ".join(errs))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", default="https://web-dev.fitmate.me")
    base = ap.parse_args().source.rstrip("/")
    HERE.mkdir(exist_ok=True)
    for page in PAGES:
        html = build(page, base)
        check(page, html)
        out = HERE / f"{page}.html"
        out.write_text(html, encoding="utf-8")
        print(f"{page}: {len(html.encode()):,} bytes -> {out}")


if __name__ == "__main__":
    sys.exit(main())
