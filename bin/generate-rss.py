#!/usr/bin/env python3

from datetime import timezone
from email.utils import format_datetime
from html import escape
from pathlib import Path
import re
from urllib.parse import urljoin

import frontmatter

BASE_URL = "https://takashiidobe.com"


def cdata(value):
    return f"<![CDATA[{value.replace(']]>', ']]]]><![CDATA[>')}]]>"


def absolutize_urls(html, page_url):
    def replace(match):
        attr, quote, url = match.groups()
        if url.startswith(("#", "http://", "https://", "mailto:", "data:")):
            return match.group(0)
        return f"{attr}={quote}{urljoin(page_url, url)}{quote}"

    return re.sub(r'(href|src)=(["\'])([^"\']*)\2', replace, html)


def main():
    posts = []
    for path in Path("posts").iterdir():
        metadata, _ = frontmatter.parse(path.read_text())
        if metadata.get("draft") is False:
            posts.append((metadata["date"], path, metadata.get("title", path.stem)))
    posts.sort(key=lambda item: item[0], reverse=True)

    items = []
    for date, path, title in posts:
        page = Path("site/gen", path.stem + ".html").read_text()
        match = re.search(r"<article>\s*(.*?)\s*</article>", page, re.DOTALL)
        if match is None:
            raise ValueError(f"Could not find article in {path.stem}.html")
        # PyYAML parses offset ISO timestamps into naive UTC datetimes;
        # calling astimezone() on a naive datetime assumes local time.
        if date.tzinfo is None:
            date = date.replace(tzinfo=timezone.utc)
        else:
            date = date.astimezone(timezone.utc)
        pub_date = format_datetime(date)
        url = f"{BASE_URL}/gen/{path.stem}.html"
        description = absolutize_urls(match.group(1), url)
        items.append(
            "<item>\n"
            f"<title>{escape(str(title))}</title>\n"
            f"<link>{escape(url)}</link>\n"
            f"<pubDate>{pub_date}</pubDate>\n"
            f"<guid>{escape(url)}</guid>\n"
            f"<description>{cdata(description)}</description>\n"
            "</item>"
        )

    print('<?xml version="1.0" encoding="UTF-8" ?>')
    print('<?xml-stylesheet href="./assets/rss.xsl" type="text/xsl"?>')
    print('<rss version="2.0">\n<channel>')
    print("<title>Takashi Idobe</title>")
    print(f"<link>{BASE_URL}</link>")
    print("<description>Thoughts on Programming</description>")
    print("\n".join(items))
    print("</channel>\n</rss>")


if __name__ == "__main__":
    main()
