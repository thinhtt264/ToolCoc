"""Developer-only campaign data downloads. Never imported by the game runtime."""

import json
import re
import ssl
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import certifi

ASSET_PATTERN = re.compile(r'src="(/assets/index-[\w-]+\.js)"')
PUBLIC_CLIENT_PATTERN = re.compile(
    r"(https://[a-z0-9]+\.supabase\.co)\x60,\x60(sb_publishable_[\w-]+)"
)
CHAPTER_PATTERN = re.compile(r'href="/chapter/(\d+)/"')
ARTICLE_PATTERN = re.compile(r'<article class="stage"[^>]*>.*?</article>', re.DOTALL)
CELL_PATTERN = re.compile(r'<div class="cell(?: occupied)?"[^>]*>(.*?)</div>', re.DOTALL)
SPRITE_PATTERN = re.compile(r'src="/sprites/([^"/]+)\.png"')
LEVEL_PATTERN = re.compile(r'<span class="level"[^>]*>([^<]*)')
STAGES_PATTERN = re.compile(r'data-stages="([\d,]+)"')
ID_PATTERN = re.compile(r' id="([^"]+)"')


def fetch(url, headers=None):
    request = Request(url, headers={"User-Agent": "GameTool/2", **(headers or {})})
    for attempt in range(3):
        try:
            with urlopen(
                request, timeout=30, context=ssl.create_default_context(cafile=certifi.where())
            ) as response:
                return response.read().decode()
        except OSError:
            if attempt == 2:
                raise
            time.sleep(1 + attempt)


def tatatool():
    site = "https://tatatoolvn.com"
    asset = ASSET_PATTERN.search(fetch(site + "/vuot-ai"))
    if not asset:
        raise ValueError("TaTaTool asset missing")
    client = PUBLIC_CLIENT_PATTERN.search(fetch(site + asset[1]))
    if not client:
        raise ValueError("TaTaTool public catalog unavailable")

    def read(table, **query):
        url = client[1] + "/rest/v1/" + table + "?" + urlencode(query)
        return json.loads(fetch(url, {"apikey": client[2]}))

    def pages(table, **query):
        items = []
        while True:
            page = read(table, **query, limit=1000, offset=len(items))
            items.extend(page)
            if len(page) < 1000:
                return items

    return {
        "coverage": read("rpc/stage_coverage"),
        "tatari": pages(
            "tatari",
            select="id,name,element,tier,family,variant",
            hidden="eq.false",
            order="sort,id",
        ),
        "formations": pages(
            "formations",
            select="id,chapter,stages,level,cells,tatatool,sort",
            mode="eq.stage",
            hidden="eq.false",
            order="chapter,sort,created_at,id",
        ),
    }


def parse_chapter(chapter, html):
    articles = ARTICLE_PATTERN.findall(html)
    if not articles and 'class="empty-chapter"' not in html:
        raise ValueError(f"Missing Critter chapter {chapter}")
    if len(articles) != html.count('<article class="stage"'):
        raise ValueError(f"Incomplete Critter chapter {chapter}")
    for article in articles:
        if f'data-chapter="{chapter}"' not in article:
            raise ValueError("Unexpected Critter chapter")
        stages = [int(s) for s in STAGES_PATTERN.search(article)[1].split(",")]
        level = LEVEL_PATTERN.search(article)
        cells = CELL_PATTERN.findall(article)
        if len(cells) != 25:
            raise ValueError("Invalid Critter board")
        board = []
        for cell in cells:
            sprite = SPRITE_PATTERN.search(cell)
            if cell.strip() and not sprite:
                raise ValueError("Unknown Critter sprite")
            board.append(sprite[1] if sprite else None)
        yield [chapter, stages, ID_PATTERN.search(article)[1], level[1] if level else None, board]


def critter():
    site = "https://critterformations.com"
    chapters = sorted({int(i) for i in CHAPTER_PATTERN.findall(fetch(site + "/"))})
    if not chapters or chapters != list(range(1, max(chapters) + 1)):
        raise ValueError("Incomplete Critter chapter index")
    rows = []
    for chapter in chapters:
        time.sleep(0.5)
        rows.extend(parse_chapter(chapter, fetch(f"{site}/chapter/{chapter}/")))
    return {"chapters": chapters, "formations": rows}
