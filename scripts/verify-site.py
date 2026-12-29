#!/usr/bin/env python3
"""Post-deploy / local site guardrail suite for https://www.ericzma.com/.

Verifies SEO metadata, JSON-LD, Atom feed, sitemap, robots.txt, Google
Programmable Search, 404 search form, TOC, dark mode, Rouge styles, and zero-ads guarantee.

Usage:
    python3 scripts/verify-site.py
    python3 scripts/verify-site.py --base-url http://127.0.0.1:4000
"""
import argparse
import json
import re
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

JSONLD_RE = re.compile(
    r'<script\s+type=["\']?application/ld\+json["\']?>(.*?)</script>',
    re.S | re.I,
)
META_DESC_RE = re.compile(
    r'<meta\s+name=["\']?description["\']?\s+content=["\']([^"\']*)["\']',
    re.I,
)
CANONICAL_RE = re.compile(
    r'<link\s+rel=["\']?canonical["\']?\s+href=["\']([^"\']*)["\']',
    re.I,
)


def fetch(url, timeout=15):
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "EricSite-Guardrail/1.0"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", errors="replace")


def extract_jsonld(html):
    objs = []
    for m in JSONLD_RE.finditer(html):
        objs.append(json.loads(m.group(1)))
    return objs


def assert_no_ads(html, path):
    for needle in ("adsbygoogle", "googlesyndication", "doubleclick"):
        assert needle not in html, f"{path} unexpectedly contains ad reference {needle!r}"


class GuardrailRunner:
    def __init__(self, base_url):
        self.base = base_url.rstrip("/")
        self.passed = 0
        self.failed = 0

    def check(self, name, fn):
        try:
            detail = fn()
            self.passed += 1
            suffix = f" ({detail})" if detail else ""
            print(f"[PASS] {name}{suffix}")
        except AssertionError as e:
            self.failed += 1
            print(f"[FAIL] {name}: {e}")
        except Exception as e:
            self.failed += 1
            print(f"[FAIL] {name}: {type(e).__name__}: {e}")

    def get(self, path, expected_status=200):
        status, body = fetch(f"{self.base}{path}")
        assert status == expected_status, (
            f"{path} returned HTTP {status}, expected {expected_status}"
        )
        return body

    def run_all(self):
        def test_home():
            html = self.get("/")
            for label in ("Posts", "Contact", "Search"):
                assert label in html, f"missing nav link {label}"
            assert re.search(r'<link\s+rel=["\']?icon["\']?', html, re.I), "missing favicon link"
            assert re.search(r"application/atom\+xml", html, re.I), "missing Atom autodiscovery"
            assert re.search(r"/assets/css/style\.css\?v=\d+", html), "missing versioned stylesheet"
            cm = CANONICAL_RE.search(html)
            assert cm and cm.group(1) == "https://www.ericzma.com/", f"bad canonical: {cm and cm.group(1)!r}"
            assert "zma@ericzma.com" not in html, "raw email leaked in HTML"
            assert "email-contact" in html, "missing obfuscated email container"
            lds = extract_jsonld(html)
            ws = [o for o in lds if o.get("@type") == "WebSite"]
            assert ws, "missing WebSite JSON-LD"
            assert ws[0].get("potentialAction", {}).get("@type") == "SearchAction", "missing SearchAction"
            assert_no_ads(html, "/")
            return "nav, CSS, icon, canonical, WebSite JSON-LD, no ads"

        def test_css_and_favicon():
            css = self.get("/assets/css/style.css?v=2")
            assert "prefers-color-scheme: dark" in css, "missing dark mode"
            assert ".highlight .k" in css, "missing Rouge syntax highlighting"
            assert ".copy-btn" in css, "missing copy-btn styles"
            assert "details.toc" in css, "missing TOC styles"
            assert ".ad-slot" not in css, "ad styles should not be present"
            svg = self.get("/favicon.svg")
            assert "<svg" in svg, "invalid favicon.svg"
            return f"{len(css)} bytes CSS + SVG favicon"

        def test_feed():
            xml_txt = self.get("/feed.xml")
            assert xml_txt.lstrip().startswith("<?xml "), f"bad XML declaration: {xml_txt[:40]!r}"
            root = ET.fromstring(xml_txt)
            entries = root.findall("{http://www.w3.org/2005/Atom}entry")
            assert len(entries) >= 10, f"expected >=10 Atom entries, got {len(entries)}"
            feed_id = root.findtext("{http://www.w3.org/2005/Atom}id") or ""
            assert feed_id.startswith("https://www.ericzma.com/"), f"feed id not absolute: {feed_id!r}"
            return f"{len(entries)} valid Atom entries"

        def test_sitemap_and_robots():
            sm = self.get("/sitemap.xml")
            root = ET.fromstring(sm)
            locs = [el.text for el in root.findall(".//{http://www.sitemaps.org/schemas/sitemap/0.9}loc")]
            assert len(locs) >= 15, f"expected >=15 sitemap URLs, got {len(locs)}"
            assert all(u.startswith("https://www.ericzma.com/") for u in locs), "non-absolute URL in sitemap"
            assert not any(u.endswith("/404.html") or u.endswith("/search/") for u in locs), (
                "404 or search leaked into sitemap"
            )
            rb = self.get("/robots.txt")
            assert "User-agent: *" in rb and "Sitemap: https://www.ericzma.com/sitemap.xml" in rb, (
                f"unexpected robots.txt: {rb!r}"
            )
            return f"{len(locs)} absolute URLs"

        def test_search():
            html = self.get("/search/")
            assert re.search(r'name=["\']?robots["\']?\s+content=["\']?noindex', html, re.I), "/search/ missing noindex"
            assert "cse.google.com/cse.js?cx=003350445629016838803:zlbpw34xoz4" in html, "/search/ missing Google CSE"
            assert 'class="gcse-search"' in html, "/search/ missing gcse-search element"
            assert 'data-queryParameterName="q"' in html, "/search/ missing ?q= query parameter wiring"
            assert 'data-autoSearchOnLoad="true"' in html, "/search/ should auto-run ?q= on load"
            assert 'data-enableHistory="false"' in html, "/search/ should disable CSE history"
            assert "pagefind" not in html.lower(), "/search/ still references Pagefind"
            assert_no_ads(html, "/search/")
            return "noindex, Google CSE, no Pagefind, no ads"

        def test_404():
            not_found = self.get("/this-page-should-404-guardrail/", expected_status=404)
            assert "<h1" in not_found, "404 missing <h1>"
            assert re.search(r'name=["\']?robots["\']?\s+content=["\']?noindex', not_found, re.I), "404 missing noindex"
            assert 'action="/search/"' in not_found, "404 missing site search form"
            assert_no_ads(not_found, "/404.html")
            return "noindex, site search form, no ads"

        def test_posts():
            long_path = "/the-art-of-engineering-team-leadership-building-productive-high-performing-teams/"
            html = self.get(long_path)
            dm = META_DESC_RE.search(html)
            assert dm and "engineering team lead" in dm.group(1).lower(), (
                f"missing excerpt meta description: {dm and dm.group(1)!r}"
            )
            assert 'property="og:type" content="article"' in html, "missing og:type=article"
            assert '<details class="toc">' in html, "long post missing collapsible TOC"
            toc_h2_count = html.count('class="toc-h2"')
            assert toc_h2_count >= 3, f"expected >=3 TOC h2 items, got {toc_h2_count}"
            assert 'class="keep-reading"' in html, "post missing Keep reading section"
            assert "copy-btn" in html, "post missing copy-code script"
            lds = extract_jsonld(html)
            types = [g.get("@type") for o in lds for g in o.get("@graph", [])]
            assert "BlogPosting" in types and "BreadcrumbList" in types, f"missing JSON-LD types: {types}"
            assert_no_ads(html, long_path)

            short_path = "/designing-scientific-presentations/"
            short_html = self.get(short_path)
            assert '<details class="toc">' not in short_html, "short post should not have TOC"
            assert extract_jsonld(short_html), "short post missing JSON-LD"
            assert_no_ads(short_html, short_path)

            cjk_path = "/%E5%A5%BD%E6%9C%89%E9%81%93%E7%90%86%E7%9A%84%E4%B8%80%E5%8F%A5%E8%AF%9D/"
            cjk_html = self.get(cjk_path)
            assert extract_jsonld(cjk_html), "CJK post JSON-LD invalid or missing"
            return f"long post TOC ({toc_h2_count} items), JSON-LD, excerpts, CJK, no ads"

        def test_static_pages():
            for path in ("/posts/", "/contact/", "/terms/"):
                html = self.get(path)
                assert "<h1" in html, f"{path} missing <h1>"
                assert_no_ads(html, path)
            return "/posts/, /contact/, /terms/"

        self.check("Home page & base metadata", test_home)
        self.check("Stylesheet, dark mode, Rouge & favicon", test_css_and_favicon)
        self.check("Atom feed (/feed.xml)", test_feed)
        self.check("Sitemap & robots.txt", test_sitemap_and_robots)
        self.check("Search page (Google CSE)", test_search)
        self.check("404 page", test_404)
        self.check("Blog posts (TOC, JSON-LD, excerpts)", test_posts)
        self.check("Static pages", test_static_pages)

        print(f"\nSummary: {self.passed} passed, {self.failed} failed")
        return 0 if self.failed == 0 else 1


def main():
    parser = argparse.ArgumentParser(description="Verify Eric's Site deployment.")
    parser.add_argument(
        "--base-url",
        default="https://www.ericzma.com",
        help="Base URL to test (default: https://www.ericzma.com)",
    )
    args = parser.parse_args()
    sys.exit(GuardrailRunner(args.base_url).run_all())


if __name__ == "__main__":
    main()
