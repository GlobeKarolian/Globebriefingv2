import os, sys, json, datetime as dt
from pathlib import Path
from zoneinfo import ZoneInfo

import feedparser, requests, yaml
from bs4 import BeautifulSoup
from readability import Document
import trafilatura
from rapidfuzz import fuzz, process

# =========================
# Env / constants
# =========================
ELEVEN_API_KEY  = os.getenv("ELEVEN_API_KEY", "").strip()
ELEVEN_VOICE_ID = os.getenv("ELEVEN_VOICE_ID", "").strip()
PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "").strip()
OPENAI_API_KEY  = os.getenv("OPENAI_API_KEY", "").strip()
OPENAI_MODEL    = os.getenv("OPENAI_MODEL", "gpt-4o").strip()  # <- start with gpt-4o to verify
MAX_ITEMS       = int(os.getenv("MAX_ITEMS", "12"))

PUBLIC_DIR = Path("public")
EP_DIR     = PUBLIC_DIR / "episodes"
SH_NOTES   = PUBLIC_DIR / "shownotes"
for d in (PUBLIC_DIR, EP_DIR, SH_NOTES):
    d.mkdir(parents=True, exist_ok=True)

DIAG = {
    "time": dt.datetime.now(ZoneInfo("America/New_York")).isoformat(),
    "env": {
        "has_OPENAI_API_KEY": bool(OPENAI_API_KEY),
        "OPENAI_MODEL": OPENAI_MODEL,
        "has_ELEVEN_API_KEY": bool(ELEVEN_API_KEY),
        "has_ELEVEN_VOICE_ID": bool(ELEVEN_VOICE_ID),
        "PUBLIC_BASE_URL": PUBLIC_BASE_URL,
        "MAX_ITEMS": MAX_ITEMS,
    },
    "counts": {},
    "errors": [],
    "openai": {"used_model": None, "error": None},
    "flow": [],
}

def log(msg):
    print(msg, flush=True)
    DIAG["flow"].append(msg)

# =========================
# Feed config
# =========================
with open("feeds.yml","r",encoding="utf-8") as f:
    feeds_cfg = yaml.safe_load(f) or {}
SOURCES    = feeds_cfg.get("sources", [])
EXCLUDE    = set(str(k).lower() for k in feeds_cfg.get("exclude_keywords", []))
LIMIT_PER  = int(feeds_cfg.get("daily_limit_per_source", 6))

# =========================
# Helpers
# =========================
def is_newsworthy(title: str) -> bool:
    t = (title or "").lower()
    return t and not any(k in t for k in EXCLUDE)

def fetch_items():
    items = []
    for src in SOURCES:
        name, rss = src.get("name","Unknown"), src.get("rss","")
        if not rss:
            continue
        try:
            fp = feedparser.parse(rss)
            count = 0
            for e in fp.entries:
                if count >= LIMIT_PER: break
                title = (e.get("title") or "").strip()
                link  = (e.get("link") or "").strip()
                if not title or not link: continue
                if not is_newsworthy(title): continue
                items.append({"source": name, "title": title, "link": link})
                count += 1
        except Exception as ex:
            DIAG["errors"].append(f"feed error {name}: {ex}")
    return items

def dedupe(items, threshold=90):
    kept, seen = [], []
    for it in items:
        title = it["title"]
        if not seen:
            kept.append(it); seen.append(title); continue
        match = process.extractOne(title, seen, scorer=fuzz.token_set_ratio)
        if not match or match[1] < threshold:
            kept.append(it); seen.append(title)
    return kept

def extract_text(url: str) -> str:
    # 1) trafilatura
    try:
        downloaded = trafilatura.fetch_url(url, timeout=20)
        if downloaded:
            extracted = trafilatura.extract(downloaded, include_comments=False, include_tables=False)
            if extracted and len(extracted.split()) > 40:
                return extracted
    except Exception:
        pass
    # 2) readability
    try:
        html = requests.get(url, timeout=20, headers={"User-Agent":"Mozilla/5.0"}).text
        doc = Document(html)
        cleaned = doc.summary()
        text = BeautifulSoup(cleaned, "html.parser").get_text("\n")
        lines = [l.strip() for l in text.splitlines() if l.strip()]
        lines = [l for l in lines if len(l.split()) > 4]
        return "\n".join(lines)
    except Exception:
        return ""

def first_sentence(text: str) -> str:
    text = " ".join(text.split())
    for sep in [". ", " — ", " – ", " • "]:
        if sep in text:
            cand = text.split(sep)[0]
            if len(cand.split()) >= 8:
                return cand.strip(".•–— ")
    return text[:240].rsplit(" ",1)[0]

def build_notes(items):
    notes = []
    used = 0
    for it in items:
        if used >= MAX_ITEMS: break
        txt = extract_text(it["link"])
        if not txt:
            continue
        sent = first_sentence(txt)
        if len(sent.split()) < 6:
            continue
        notes.append(f"{it['source']}: {sent}  (link: {it['link']})")
        used += 1
    return notes

def boston_now():
    now = dt.datetime.now(ZoneInfo("America/New_York"))
    hour = now.hour
    if 5 <= hour < 12:
        tod = "morning"
    elif 12 <= hour < 18:
        tod = "afternoon"
    else:
        tod = "evening"
    pretty_date = now.strftime("%A, %B ") + str(int(now.strftime("%d"))) + now.strftime(", %Y")
    return now, tod, pretty_date

# =========================
# OpenAI
# =========================
try:
    from openai import OpenAI
    _client = OpenAI(api_key=OPENAI_API_KEY) if OPENAI_API_KEY else None
except Exception as e:
    DIAG["errors"].append(f"openai import failed: {e}")
    _client = None

def rewrite_with_openai(prompt_text: str, notes: list[str]) -> str | None:
    if not _client or not OPENAI_API_KEY:
        DIAG["openai"]["error"] = "No OpenAI client or API key"
        return None

    now, tod, pretty_date = boston_now()
    control = (
        "HARD CONSTRAINTS (do not violate):\n"
        f"- Time-of-day greeting MUST be: 'Good {tod}, it’s {pretty_date}.'\n"
        "- Lead with the most important news; do NOT lead with sports unless it is indisputably the top story.\n"
        "- Absolutely no editorializing, sympathy, or sentiment.\n"
        "- Attribute sources naturally (The Globe reports…, Boston.com says…, B-Side notes…).\n"
        "- 5–8 items; smooth transitions; end with quick weather + notable events; include internal-beta disclosure.\n"
    )
    user_block = "STORIES (verbatim notes):\n" + "\n\n".join(notes)
    # Try requested model first, then a safe fallback
    for model in [OPENAI_MODEL, "gpt-4o"]:
        try:
            DIAG["openai"]["used_model"] = model
            log(f"[openai] requesting model={model}")
            resp = _client.chat.completions.create(
                model=model,
                messages=[
                    {"role": "system", "content": control},
                    {"role": "user", "content": f"{prompt_text.strip()}\n\n{user_block}"},
                ],
                temperature=0.35,
                max_tokens=1200,
            )
            text = resp.choices[0].message.content.strip()
            if text:
                return text
        except Exception as e:
            DIAG["openai"]["error"] = f"{type(e).__name__}: {e}"
            log(f"[openai] error on {model}: {e}")
    return None

# =========================
# ElevenLabs
# =========================
def tts_elevenlabs(text: str) -> bytes | None:
    if not ELEVEN_API_KEY or not ELEVEN_VOICE_ID or not text.strip():
        DIAG["errors"].append("Skipping TTS (missing key/voice or empty text)")
        return None
    url = f"https://api.elevenlabs.io/v1/text-to-speech/{ELEVEN_VOICE_ID}"
    payload = {
        "text": text,
        "voice_settings": {
            "stability": 0.55,
            "similarity_boost": 0.85,
            "style": 0.40,
            "use_speaker_boost": True
        },
        "voice_speed": 1.05,
        "model_id": "eleven_multilingual_v2"
    }
    headers = {
        "xi-api-key": ELEVEN_API_KEY,
        "accept": "audio/mpeg",
        "content-type": "application/json"
    }
    r = requests.post(url, headers=headers, data=json.dumps(payload), timeout=120)
    r.raise_for_status()
    return r.content

# =========================
# Output helpers
# =========================
def write_shownotes(date_str, items):
    html = ["<html><head><meta charset='utf-8'><title>Boston Briefing – Sources</title></head><body>"]
    html.append(f"<h2>Boston Briefing – {date_str}</h2>")
    html.append("<ol>")
    take = 0
    for it in items:
        if take >= MAX_ITEMS: break
        html.append(f"<li><a href='{it['link']}' target='_blank' rel='noopener'>{it['title']}</a> – {it['source']}</li>")
        take += 1
    html.append("</ol></body></html>")
    (SH_NOTES / f"{date_str}.html").write_text("\n".join(html), encoding="utf-8")

def write_index():
    url = f"{PUBLIC_BASE_URL}/feed.xml" if PUBLIC_BASE_URL else "feed.xml"
    html = f"""<html><head><meta charset='utf-8'><title>Boston Briefing</title></head>
<body>
  <h1>Boston Briefing</h1>
  <p>Podcast RSS: <a href="{url}">{url}</a></p>
  <p>Shownotes: <a href="{(PUBLIC_BASE_URL or '.').rstrip('/')}/shownotes/">Open folder</a></p>
</body></html>"""
    (PUBLIC_DIR / "index.html").write_text(html, encoding="utf-8")

def build_feed(episode_url: str, filesize: int):
    title = "Boston Briefing"
    desc  = "A short, factual Boston news briefing."
    link  = PUBLIC_BASE_URL or ""
    last_build = dt.datetime.now().astimezone().strftime("%a, %d %b %Y %H:%M:%S %z")
    item_title = dt.datetime.now().strftime("Boston Briefing – %Y-%m-%d")
    guid = episode_url or item_title
    enclosure = f'<enclosure url="{episode_url}" length="{filesize}" type="audio/mpeg"/>' if episode_url else ""
    feed = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd">',
        '  <channel>',
        f'    <title>{title}</title>',
        f'    <link>{link}</link>',
        '    <language>en-us</language>',
        f'    <description>{desc}</description>',
        '    <itunes:author>Boston Briefing</itunes:author>',
        '    <itunes:explicit>false</itunes:explicit>',
        f'    <lastBuildDate>{last_build}</lastBuildDate>',
        '    <item>',
        f'      <title>{item_title}</title>',
        f'      <description>{desc}</description>',
        f'      <link>{episode_url}</link>',
        f'      <guid isPermaLink="false">{guid}</guid>',
        f'      <pubDate>{last_build}</pubDate>',
        f'      {enclosure}',
        '    </item>',
        '  </channel>',
        '</rss>',
        ''
    ]
    (PUBLIC_DIR / "feed.xml").write_text("\n".join(feed), encoding="utf-8")

def save_debug():
    try:
        (PUBLIC_DIR / "debug.json").write_text(json.dumps(DIAG, indent=2), encoding="utf-8")
    except Exception as e:
        print(f"[warn] failed to write debug.json: {e}")

# =========================
# Main
# =========================
def main():
    # Load prompt
    prompt_text = Path("prompt.txt").read_text(encoding="utf-8") if Path("prompt.txt").exists() else ""
    if not prompt_text.strip():
        DIAG["errors"].append("prompt.txt missing or empty")

    # Feeds
    items = dedupe(fetch_items())
    notes = build_notes(items)
    DIAG["counts"]["sources"] = len(SOURCES)
    DIAG["counts"]["items_fetched"] = len(items)
    DIAG["counts"]["notes_built"] = len(notes)

    log(f"[diag] sources={len(SOURCES)} items={len(items)} notes={len(notes)} model={OPENAI_MODEL}")

    # GPT rewrite (only if we have some notes)
    gpt_script = None
    if notes and prompt_text.strip():
        gpt_script = rewrite_with_openai(prompt_text, notes)
    elif not notes:
        DIAG["errors"].append("No notes built from feeds (nothing to send to OpenAI)")

    # Fallback if needed
    if gpt_script and len(gpt_script.split()) > 20:
        final_script = gpt_script
    else:
        reason = DIAG["openai"]["error"] or ("empty script" if gpt_script is not None else "no attempt")
        DIAG["errors"].append(f"Using fallback audio. Reason: {reason}")
        final_script = (
            "Ooops, something went wrong. Sorry about that. "
            "Why don't you email Matt Karolian so I can fix it."
        )

    # Log script
    print("\n--- SCRIPT TO READ ---\n")
    print(final_script.strip())
    print("\n--- END SCRIPT ---\n")

    # Write site + shownotes
    today = dt.datetime.now(ZoneInfo("America/New_York"))
    date_str = today.strftime("%Y-%m-%d")
    write_shownotes(date_str, items)
    write_index()

    # TTS + feed
    mp3_bytes = None
    try:
        mp3_bytes = tts_elevenlabs(final_script)
    except Exception as ex:
        DIAG["errors"].append(f"ElevenLabs error: {ex}")

    ep_url = ""
    filesize = 0
    if mp3_bytes:
        ep_name = f"boston-briefing-{date_str}.mp3"
        ep_path = EP_DIR / ep_name
        ep_path.write_bytes(mp3_bytes)
        filesize = len(mp3_bytes)
        if PUBLIC_BASE_URL:
            ep_url = f"{PUBLIC_BASE_URL}/episodes/{ep_name}"

    build_feed(ep_url, filesize)
    save_debug()

if __name__ == "__main__":
    main()
