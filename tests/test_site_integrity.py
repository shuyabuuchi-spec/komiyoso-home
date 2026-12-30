"""komiyoso-home 静的サイト整合性監査テスト（標準ライブラリのみ）。"""

from __future__ import annotations

import json
import pathlib
import re
import unittest
import xml.etree.ElementTree as ET
from html.parser import HTMLParser


ROOT = pathlib.Path(__file__).resolve().parent.parent
EXPECTED_ADSENSE_CLIENT = "ca-pub-1386705825630450"
EXPECTED_OG_IMAGE = "https://komiyoso.com/komiyoso_icon.png"
EXPECTED_OFUSE_URL = "https://ofuse.me/komiyoso"

FORBIDDEN_INTERNAL_PATTERNS = (
    "park-wait-tdland-sea",
    "park-wait-usj",
    "park-wait-legoland",
    "東京ディズニー",
    "USJ",
    "レゴランド",
)


class _TagCollector(HTMLParser):
    """HTML から ins / a / meta / script(ld+json) タグを抽出する軽量パーサー。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.ins_tags: list[dict[str, str]] = []
        self.anchor_tags: list[dict[str, str]] = []
        self.meta_tags: list[dict[str, str]] = []
        self.ld_json_blocks: list[str] = []
        self._in_ld_json = False
        self._buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        t = tag.lower()
        if t == "ins":
            self.ins_tags.append(attr_map)
        elif t == "a":
            self.anchor_tags.append(attr_map)
        elif t == "meta":
            self.meta_tags.append(attr_map)
        elif t == "script" and attr_map.get("type", "").lower() == "application/ld+json":
            self._in_ld_json = True
            self._buf = []

    def handle_data(self, data: str) -> None:
        if self._in_ld_json:
            self._buf.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "script" and self._in_ld_json:
            self.ld_json_blocks.append("".join(self._buf).strip())
            self._in_ld_json = False
            self._buf = []


def _parse_html(path: pathlib.Path) -> tuple[str, _TagCollector]:
    text = path.read_text(encoding="utf-8")
    parser = _TagCollector()
    parser.feed(text)
    return text, parser


def _all_html_files() -> list[pathlib.Path]:
    # 404.html は AdSense・OFUSE 非配置の軽量エラーページのため通常ページ検査対象から除外
    return sorted(
        [p for p in ROOT.glob("*.html") if p.name != "404.html"]
        + list((ROOT / "guides").glob("*.html"))
    )


def _guide_html_files() -> list[pathlib.Path]:
    return sorted((ROOT / "guides").glob("*.html"))


class TestSiteIntegrity(unittest.TestCase):
    def test_html_file_count(self) -> None:
        self.assertEqual(len(_all_html_files()), 12)
        self.assertEqual(len(_guide_html_files()), 8)

    def test_config_files_exist_and_valid(self) -> None:
        # robots.txt
        robots = (ROOT / "robots.txt").read_text(encoding="utf-8")
        self.assertIn("Allow: /", robots)
        self.assertIn("Sitemap: https://komiyoso.com/sitemap.xml", robots)
        self.assertNotIn("Disallow: /", robots)

        # _headers（X-Robots-Tag を含めない）
        headers = (ROOT / "_headers").read_text(encoding="utf-8")
        self.assertIn("X-Content-Type-Options: nosniff", headers)
        self.assertIn("Referrer-Policy: strict-origin-when-cross-origin", headers)
        self.assertNotIn("X-Robots-Tag", headers)

        # ads.txt
        ads_txt = (ROOT / "ads.txt").read_text(encoding="utf-8")
        self.assertIn("pub-1386705825630450", ads_txt)

        # 404.html（noindex, nofollow とトップ戻り導線）
        not_found = ROOT / "404.html"
        self.assertTrue(not_found.exists(), "404.html missing")
        _, nf_parsed = _parse_html(not_found)
        robots_meta = [
            m.get("content", "").lower()
            for m in nf_parsed.meta_tags
            if m.get("name", "").lower() == "robots"
        ]
        self.assertTrue(
            any("noindex" in c and "nofollow" in c for c in robots_meta),
            "404.html: robots noindex, nofollow missing",
        )
        nf_hrefs = {a.get("href", "") for a in nf_parsed.anchor_tags}
        self.assertIn("https://komiyoso.com/", nf_hrefs)

        # sitemap.xml
        sitemap_path = ROOT / "sitemap.xml"
        tree = ET.parse(sitemap_path)
        ns = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}
        urls = tree.getroot().findall("sm:url", ns)
        self.assertEqual(len(urls), 12)

    def test_adsense_and_meta_on_all_html(self) -> None:
        for path in _all_html_files():
            rel = path.relative_to(ROOT).as_posix()
            text, parsed = _parse_html(path)

            # AdSense アカウント meta と自動広告スクリプト保護
            adsense_meta = [
                m
                for m in parsed.meta_tags
                if m.get("name") == "google-adsense-account"
                and m.get("content") == EXPECTED_ADSENSE_CLIENT
            ]
            self.assertEqual(len(adsense_meta), 1, f"{rel}: AdSense meta missing")
            self.assertIn(
                f"adsbygoogle.js?client={EXPECTED_ADSENSE_CLIENT}",
                text,
                f"{rel}: adsbygoogle.js missing",
            )

            # data-ad-slot 未設定の空 <ins class="adsbygoogle"> 残存 0 件
            for ins in parsed.ins_tags:
                classes = ins.get("class", "").split()
                if "adsbygoogle" in classes:
                    self.assertTrue(
                        ins.get("data-ad-slot", "").strip(),
                        f"{rel}: adsbygoogle <ins> without data-ad-slot found",
                    )

            # 空見出し「スポンサーリンク」残存 0 件
            self.assertNotIn("スポンサーリンク", text, f"{rel}: スポンサーリンク residue found")

            # OGP / Twitter Card
            og_img = [
                m
                for m in parsed.meta_tags
                if m.get("property") == "og:image" and m.get("content") == EXPECTED_OG_IMAGE
            ]
            self.assertEqual(len(og_img), 1, f"{rel}: og:image missing or mismatch")

            tw_card = [
                m
                for m in parsed.meta_tags
                if m.get("name") == "twitter:card" and m.get("content") == "summary"
            ]
            self.assertEqual(len(tw_card), 1, f"{rel}: twitter:card missing or mismatch")

            # OFUSE 応援リンク保護
            ofuse_links = [
                a for a in parsed.anchor_tags if a.get("href", "") == EXPECTED_OFUSE_URL
            ]
            self.assertGreaterEqual(len(ofuse_links), 1, f"{rel}: OFUSE link missing")

    def test_no_internal_only_site_references(self) -> None:
        for path in _all_html_files():
            rel = path.relative_to(ROOT).as_posix()
            text = path.read_text(encoding="utf-8")
            for pattern in FORBIDDEN_INTERNAL_PATTERNS:
                self.assertNotIn(
                    pattern,
                    text,
                    f"{rel}: forbidden internal reference found: {pattern}",
                )

    def test_rakuten_pr_links_integrity(self) -> None:
        total_pr = 0
        for path in _all_html_files():
            rel = path.relative_to(ROOT).as_posix()
            _, parsed = _parse_html(path)
            for a in parsed.anchor_tags:
                href = a.get("href", "")
                if "hb.afl.rakuten.co.jp" in href or "data-aff-id" in a:
                    total_pr += 1
                    self.assertIn(
                        "hb.afl.rakuten.co.jp",
                        href,
                        f"{rel}: PR link does not use hb.afl.rakuten.co.jp",
                    )
                    self.assertEqual(
                        a.get("rel", ""),
                        "nofollow sponsored noopener",
                        f"{rel}: PR link rel mismatch",
                    )
        self.assertEqual(total_pr, 8, "Expected exactly 8 Rakuten PR links")

    def test_themeparks_credit_and_protected_texts(self) -> None:
        for rel in ("index.html", "about.html", "guides/fujiq-guide.html"):
            text = (ROOT / rel).read_text(encoding="utf-8")
            self.assertRegex(
                text,
                r"Powered by\s+<a[^>]+href=\"https://themeparks\.wiki/\"[^>]*>ThemeParks\.wiki</a>",
                f"{rel}: ThemeParks.wiki credit link missing",
            )
            self.assertIn("気象庁", text, f"{rel}: JMA attribution missing")

        # privacy.html 第5条保護
        privacy_text = (ROOT / "privacy.html").read_text(encoding="utf-8")
        self.assertIn('id="sec-5">5. アフィリエイトプログラムについて', privacy_text)

        # index.html に大ゴッホ展 第2期反映
        index_text, index_parsed = _parse_html(ROOT / "index.html")
        desc = next(m["content"] for m in index_parsed.meta_tags if m.get("name") == "description")
        og_desc = next(
            m["content"] for m in index_parsed.meta_tags if m.get("property") == "og:description"
        )
        self.assertIn("大ゴッホ展 第2期", desc)
        self.assertIn("大ゴッホ展 第2期", og_desc)
        self.assertIn("大ゴッホ展 第2期", index_text)

        # about.html にテーマパーク3施設・大ゴッホ展 第2期反映
        about_text = (ROOT / "about.html").read_text(encoding="utf-8")
        for kw in ("よみうりランド", "サンリオピューロランド", "富士急ハイランド", "大ゴッホ展 第2期"):
            self.assertIn(kw, about_text, f"about.html: missing {kw}")

    def test_json_ld_valid_and_guides_unified(self) -> None:
        sitemap = ET.parse(ROOT / "sitemap.xml").getroot()
        ns = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}
        lastmod_map = {
            u.find("sm:loc", ns).text.strip(): u.find("sm:lastmod", ns).text.strip()
            for u in sitemap.findall("sm:url", ns)
        }

        # 全 HTML の JSON-LD が有効な JSON であること
        for path in _all_html_files():
            rel = path.relative_to(ROOT).as_posix()
            _, parsed = _parse_html(path)
            for idx, block in enumerate(parsed.ld_json_blocks):
                try:
                    json.loads(block)
                except json.JSONDecodeError as exc:
                    self.fail(f"{rel}: invalid JSON-LD block #{idx}: {exc}")

        # index.html WebSite JSON-LD に大ゴッホ展 第2期
        _, idx_parsed = _parse_html(ROOT / "index.html")
        website_objs = [json.loads(b) for b in idx_parsed.ld_json_blocks]
        self.assertTrue(
            any(o.get("@type") == "WebSite" and "大ゴッホ展 第2期" in o.get("description", "") for o in website_objs),
            "index.html: WebSite JSON-LD missing 大ゴッホ展 第2期",
        )

        # privacy.html lastmod と最終更新日一致
        privacy_text = (ROOT / "privacy.html").read_text(encoding="utf-8")
        m = re.search(r'<time datetime="(\d{4}-\d{2}-\d{2})">最終更新日', privacy_text)
        self.assertIsNotNone(m)
        self.assertEqual(lastmod_map["https://komiyoso.com/privacy"], m.group(1))

        # ガイド全 8 記事の Article / BreadcrumbList 3 階層 / sitemap lastmod 一致
        for path in _guide_html_files():
            rel = path.relative_to(ROOT).as_posix()
            url = f"https://komiyoso.com/guides/{path.stem}"
            _, parsed = _parse_html(path)
            objs = [json.loads(b) for b in parsed.ld_json_blocks]

            articles = [o for o in objs if o.get("@type") == "Article"]
            self.assertEqual(len(articles), 1, f"{rel}: Article JSON-LD missing or duplicated")
            self.assertEqual(
                lastmod_map.get(url),
                articles[0].get("dateModified"),
                f"{rel}: sitemap lastmod does not match Article dateModified",
            )

            breadcrumbs = [o for o in objs if o.get("@type") == "BreadcrumbList"]
            self.assertEqual(len(breadcrumbs), 1, f"{rel}: BreadcrumbList missing")
            items = breadcrumbs[0].get("itemListElement", [])
            self.assertEqual(len(items), 3, f"{rel}: BreadcrumbList should have 3 items")
            self.assertEqual(items[0].get("name"), "ホーム")
            self.assertEqual(items[0].get("item"), "https://komiyoso.com/")
            self.assertEqual(items[1].get("name"), "攻略ガイド")
            self.assertEqual(items[1].get("item"), "https://komiyoso.com/#guides")
            self.assertEqual(items[2].get("item"), url)

    def test_tobikan_map_url_and_fujiq_table(self) -> None:
        # Cloudflare Pages Pretty URLs により /map.html は /map へ 308 転送されるため拡張子なしで統一
        for rel in (
            "index.html",
            "guides/museum-crowd-tips.html",
            "guides/news-202612-map.html",
            "guides/orsay-guide.html",
            "guides/tobikan-guide.html",
        ):
            text = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIn("https://orsay.komiyoso.com/map", text, f"{rel}: /map link missing")
            self.assertNotIn(
                "https://orsay.komiyoso.com/map.html",
                text,
                f"{rel}: /map.html link remains",
            )

        fujiq_text = (ROOT / "guides" / "fujiq-guide.html").read_text(encoding="utf-8")
        self.assertIn('<table class="guide-table">', fujiq_text)
        self.assertIn('scope="col"', fujiq_text)
        self.assertIn('scope="row"', fujiq_text)
        for lv in ("is-lv1", "is-lv2", "is-lv3", "is-lv4"):
            self.assertIn(f"level-tag {lv}", fujiq_text)


if __name__ == "__main__":
    unittest.main()
