"""Developer-only campaign data downloads. Never imported by the game runtime."""

import gzip
import json
import re
import ssl
import time
from urllib.error import HTTPError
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


def _download(url, headers=None):
    request = Request(url, headers={"User-Agent": "GameTool/2", **(headers or {})})
    for attempt in range(3):
        try:
            with urlopen(
                request, timeout=30, context=ssl.create_default_context(cafile=certifi.where())
            ) as response:
                body = response.read()
                if response.headers.get("Content-Encoding") == "gzip":
                    body = gzip.decompress(body)
                return body.decode(), response.headers.get("ETag")
        except OSError as error:
            if attempt == 2 or isinstance(error, HTTPError) and error.code == 304:
                raise
            time.sleep(1 + attempt)


def fetch(url, headers=None):
    return _download(url, headers)[0]


def stageguidehub(previous):
    headers = {"Accept-Encoding": "gzip"}
    if previous.get("etag"):
        headers["If-None-Match"] = previous["etag"]
    try:
        body, etag = _download("https://stageguidehub.com/data/campaign.json", headers)
    except HTTPError as error:
        if error.code == 304 and previous.get("etag"):
            return previous
        raise
    data = json.loads(body)
    if not data["characters"] or not data["stages"]:
        raise ValueError("Empty StageGuideHub catalog")
    return {
        "etag": etag,
        "characters": data["characters"],
        "stages": data["stages"],
        "campaignRangeStages": data["campaignRangeStages"],
        "members": previous.get("members", {}),
    }


def _member_pages(stage):
    page, seen = 1, set()
    while True:
        query = urlencode({"stage": "campaign/" + stage.replace("-", "/"), "page": page})
        time.sleep(0.5)
        result = json.loads(fetch("https://stageguidehub.com/api/lineups?" + query))
        items = result["lineups"]
        if (
            result["page"] != page
            or result["offset"] != len(seen)
            or not isinstance(result["hasNext"], bool)
            or not isinstance(items, list)
            or (not items and result["hasNext"])
        ):
            raise ValueError(f"Incomplete StageGuideHub page for {stage}")
        for item in items:
            if not item["id"] or item["id"] in seen:
                raise ValueError(f"Repeated StageGuideHub lineup for {stage}")
            seen.add(item["id"])
            # References already come from campaign.json. Don't snapshot player profiles.
            if item["evidence"] == "member":
                fields = ("id", "board", "reviewedBoard", "level", "rows", "columns", "date")
                row = {key: item[key] for key in fields if key in item}
                if item.get("screenshot"):
                    row["screenshot"] = True
                yield row
        if not result["hasNext"]:
            return
        page += 1


def stageguide_members(stages, checkpoint=None):
    """Only checkpoint complete stages so a failed page can be retried safely."""
    done = {}
    if checkpoint and checkpoint.exists():
        done = json.loads(checkpoint.read_text(encoding="utf-8"))

    def save():
        draft = checkpoint.with_suffix(".tmp")
        draft.write_text(json.dumps(done), encoding="utf-8")
        draft.replace(checkpoint)

    try:
        for number, stage in enumerate(stages, 1):
            if stage not in done:
                done[stage] = list(_member_pages(stage))
                if checkpoint and number % 25 == 0:
                    save()
                    print(f"StageGuideHub API {number}/{len(stages)}", flush=True)
    finally:
        if checkpoint:
            save()
    return done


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
