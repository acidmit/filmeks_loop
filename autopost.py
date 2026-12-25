import os
import re
import json
import time
import random
import hashlib
import requests
from bs4 import BeautifulSoup

SITE_BASE = "https://filmeks." + "ru"
BLOG_MAP_URL = f"{SITE_BASE}/karta-bloga/"
WP_API_POSTS = f"{SITE_BASE}/wp-json/wp/v2/posts"
SOURCE_CHANNEL = "filmeks"
STATE_FILE = "state.json"

TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"].strip()
CHAT_ID = os.environ["CHAT_ID"].strip()
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()

THREADS_ACCESS_TOKEN = os.environ.get("THREADS_ACCESS_TOKEN", "").strip()

VK_GROUP_ID = os.environ.get("VK_GROUP_ID", "").strip().lstrip("-")
VK_ACCESS_TOKEN = os.environ.get("VK_ACCESS_TOKEN", "").strip()

OK_GROUP_ID = os.environ.get("OK_GROUP_ID", "").strip()
OK_APP_KEY = os.environ.get("OK_APP_KEY", "").strip()
OK_SECRET_KEY = os.environ.get("OK_SECRET_KEY", "").strip()
OK_ACCESS_TOKEN = os.environ.get("OK_ACCESS_TOKEN", "").strip()

TG_API_BASE = "https://api." + "telegram.org/bot" + TELEGRAM_TOKEN
TG_WEB_BASE = "https://t." + "me/s/" + SOURCE_CHANNEL
GEMINI_API_HOST = "https://generativelanguage." + "googleapis.com"
AI_GATEWAY_URL = "https://text." + "pollinations.ai/"
THREADS_API_HOST = "https://graph." + "threads.net/v1.0"
VK_API_HOST = "https://api." + "vk.com"
OK_API_HOST = "https://api." + "ok.ru/fb.do"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json,*/*;q=0.8",
    "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
    "Referer": f"{SITE_BASE}/"
}

def normalize_url(url):
    return url.split("?")[0].split("#")[0].rstrip("/")

def text_to_hashtag(raw_text, cyrillic_only=False):
    words = re.findall(r"[А-Яа-яЁёA-Za-z0-9]+", raw_text.lower())
    snake = "_".join(words)
    if not snake or len(snake) <= 2:
        return ""
    if cyrillic_only and not re.search(r"[а-яё]", snake):
        return ""
    if cyrillic_only and re.search(r"[a-z]", snake):
        return ""
    return f"#{snake}"

def fix_telegram_html(text):
    text = re.sub(r"<(?!/?(?:b|i)\b)[^>]*>", "", text)
    if text.count("<b>") != text.count("</b>"):
        text = text.replace("<b>", "").replace("</b>", "")
    if text.count("<i>") != text.count("</i>"):
        text = text.replace("<i>", "").replace("</i>", "")
    return text

def sanitize_russian_text(text):
    text = re.sub(r"[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af\u0600-\u06ff]+", "", text)
    text = re.sub(r"([А-Яа-яЁё]+)[A-Za-z]+([А-Яа-яЁё]*)", r"\1\2", text)
    text = re.sub(r"([A-Za-z]+)([А-Яа-яЁё]+)", r"\2", text)

    allowed_latin = {"filmeks", "imax", "cgi", "3d", "vr", "ai", "tv", "hd", "netflix", "hbo"}
    cleaned_lines = []
    for line in text.splitlines():
        if line.strip().startswith("#"):
            cleaned_lines.append(line.strip())
            continue
        words = line.split(" ")
        new_words = []
        for w in words:
            pure = re.sub(r"[^\w]", "", w)
            if pure and re.fullmatch(r"[A-Za-z]+", pure) and pure.lower() not in allowed_latin:
                continue
            new_words.append(w)
        line_clean = re.sub(r"\s{2,}", " ", " ".join(new_words)).strip()
        line_clean = re.sub(r"\s+([,.!?:;])", r"\1", line_clean)
        cleaned_lines.append(line_clean)

    result = "\n".join(cleaned_lines)
    result = re.sub(r"\.{2,}|…", ".", result)
    result = re.sub(r",\.", ".", result)
    result = re.sub(r"\n{3,}", "\n\n", result).strip()
    return result

def ensure_formatted_header(text, title):
    lines = text.splitlines()
    if not lines:
        return f"🎬 <b>{title}</b>"
    first = lines[0].strip()
    first_plain = re.sub(r"<[^>]+>", "", first).strip()
    if not first_plain:
        lines[0] = f"🎬 <b>{title}</b>"
        return "\n".join(lines)

    has_emoji = bool(re.match(r"^[^\w\s«»\"'—–\-.,!?():;<>]", first_plain))
    prefix = "" if has_emoji else "🎬 "
    if "<b>" not in first:
        lines[0] = f"{prefix}<b>{first_plain}</b>"
    elif not has_emoji:
        lines[0] = f"🎬 {first}"
    return "\n".join(lines)

def cut_to_complete_sentences(text, max_chars):
    text = text.strip()
    if len(text) <= max_chars:
        return text

    candidate = text[:max_chars]
    last_end = max(candidate.rfind("."), candidate.rfind("!"), candidate.rfind("?"))
    if last_end > int(max_chars * 0.45):
        return candidate[:last_end + 1].strip()

    trimmed = candidate.rsplit(" ", 1)[0].rstrip(",;:-— ")
    return trimmed + "."

def extract_clean_post_text(msg_div):
    text_div = msg_div.find("div", class_="tgme_widget_message_text")
    if not text_div:
        return ""

    for br in text_div.find_all("br"):
        br.replace_with("\n")

    raw_text = text_div.get_text()
    lines = [line.strip().lstrip("\u2060") for line in raw_text.splitlines()]

    cleaned_lines = []
    for line in lines:
        if "filmeks.ru" in line.lower() or "читать статью" in line.lower() or "слушать" in line.lower():
            continue
        cleaned_lines.append(line)

    result = "\n".join(cleaned_lines).strip()
    result = re.sub(r"\n{3,}", "\n\n", result)
    return result

def scrape_channel_history(max_pages=150):
    posts_by_url = {}
    recent_urls = []
    before_id = None

    for page in range(max_pages):
        url = f"{TG_WEB_BASE}?before={before_id}" if before_id else TG_WEB_BASE
        try:
            resp = requests.get(url, headers=HEADERS, timeout=12)
            if not resp.ok:
                break
        except Exception:
            break

        soup = BeautifulSoup(resp.text, "html.parser")
        messages = soup.find_all("div", class_="tgme_widget_message")
        if not messages:
            break

        msg_ids = []
        for msg in messages:
            data_post = msg.get("data-post", "")
            if "/" in data_post:
                try:
                    msg_ids.append(int(data_post.split("/")[-1]))
                except ValueError:
                    pass

            post_text = extract_clean_post_text(msg)

            for a in msg.find_all("a", href=True):
                href = a["href"]
                if "filmeks.ru/" in href and "/karta-bloga" not in href:
                    clean = normalize_url(href)
                    if post_text and clean not in posts_by_url:
                        posts_by_url[clean] = post_text
                    elif clean not in posts_by_url:
                        posts_by_url[clean] = ""
                    if page == 0:
                        recent_urls.append(clean)

        if not msg_ids:
            break
        min_id = min(msg_ids)
        if min_id <= 1 or min_id == before_id:
            break
        before_id = min_id

    return posts_by_url, recent_urls

def load_state():
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            saved_posts = data.get("saved_posts", {})
            if saved_posts:
                return {
                    "initialized": True,
                    "used_categories": data.get("used_categories", []),
                    "posted_by_cat": data.get("posted_by_cat", {}),
                    "global_posted": data.get("global_posted", []),
                    "saved_posts": saved_posts
                }

    print(f"Сканируем архив канала-источника @{SOURCE_CHANNEL}...", flush=True)
    posts_by_url, _ = scrape_channel_history(max_pages=150)
    return {
        "initialized": True,
        "used_categories": [],
        "posted_by_cat": {},
        "global_posted": [],
        "saved_posts": posts_by_url
    }

def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)

def fetch_categories_and_articles():
    resp = requests.get(BLOG_MAP_URL, headers=HEADERS, timeout=20)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    categories = {}
    for li in soup.find_all("li"):
        strong = li.find("strong")
        if strong and "Рубрика:" in strong.get_text():
            cat_name = strong.get_text(strip=True).replace("Рубрика:", "").strip()
            sub_ul = li.find("ul")
            if not sub_ul:
                continue
            articles = []
            for a in sub_ul.find_all("a", href=True):
                articles.append({
                    "title": a.get_text(strip=True),
                    "url": normalize_url(a["href"])
                })
            if articles:
                categories[cat_name] = list(reversed(articles))

    return categories

def clean_paragraphs(soup_container):
    bad_phrases = [
        "гид по кинематографу",
        "все права защищены",
        "перейти к содержимому",
        "о проекте filmeks",
        "читать статью",
        "поделиться"
    ]
    cleaned = []
    for p in soup_container.find_all("p"):
        if p.find_parent(["h1", "h2", "h3", "h4", "h5", "h6", "header", "nav", "footer"]):
            continue
        txt = p.get_text(" ", strip=True)
        if len(txt) < 55:
            continue
        if any(bad in txt.lower() for bad in bad_phrases):
            continue
        strong_tag = p.find(["strong", "b"])
        if strong_tag and len(strong_tag.get_text(strip=True)) >= len(txt) - 2 and not txt.endswith((".", "!", "?")):
            continue
        cleaned.append(txt)
    return cleaned

def get_article_via_wp_api(url):
    slug = url.rstrip("/").split("/")[-1]
    if not slug:
        return None, "", [], []

    try:
        api_url = f"{WP_API_POSTS}?slug={slug}&_embed=1"
        resp = requests.get(api_url, headers=HEADERS, timeout=20)
        if not resp.ok:
            return None, "", [], []
        items = resp.json()
        if not items:
            return None, "", [], []

        post = items[0]
        image_url = None
        wp_tags = []

        embedded = post.get("_embedded", {})
        media_list = embedded.get("wp:featuredmedia", [])
        if media_list and isinstance(media_list, list):
            image_url = media_list[0].get("source_url")

        terms_groups = embedded.get("wp:term", [])
        for group in terms_groups:
            if isinstance(group, list):
                for term in group:
                    if term.get("taxonomy") == "post_tag" and term.get("name"):
                        tag_hash = text_to_hashtag(term["name"], cyrillic_only=True)
                        if tag_hash:
                            wp_tags.append(tag_hash)

        content_html = post.get("content", {}).get("rendered", "")
        soup = BeautifulSoup(content_html, "html.parser")

        if not image_url:
            img = soup.find("img", src=True)
            if img and not img["src"].startswith("data:"):
                image_url = img["src"]

        paragraphs = clean_paragraphs(soup)
        full_text = "\n\n".join(paragraphs)[:4000]
        return image_url, full_text, paragraphs, wp_tags
    except Exception:
        return None, "", [], []

def get_article_details(url):
    image_url, full_text, paragraphs, wp_tags = get_article_via_wp_api(url)
    if paragraphs:
        return image_url, full_text, paragraphs, wp_tags

    resp = requests.get(url, headers=HEADERS, timeout=20)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    if not image_url:
        og_img = soup.find("meta", property="og:image")
        if og_img and og_img.get("content"):
            image_url = og_img["content"]

    for a in soup.find_all("a", rel="tag"):
        tag_hash = text_to_hashtag(a.get_text(strip=True), cyrillic_only=True)
        if tag_hash and tag_hash not in wp_tags:
            wp_tags.append(tag_hash)

    content_area = (
        soup.find("div", class_=re.compile(r"entry-content|post-content|article-content|single-content"))
        or soup.find("article")
        or soup.find("main")
        or soup
    )

    if not image_url and content_area:
        for img in content_area.find_all("img", src=True):
            src = img["src"]
            if src.startswith("data:") or "mc.yandex" in src or "logo" in src.lower():
                continue
            image_url = src
            break

    paragraphs = clean_paragraphs(content_area)
    full_text = "\n\n".join(paragraphs)[:4000]
    return image_url, full_text, paragraphs, wp_tags

def polish_archived_text(archived_text, title):
    lines = [l.strip().lstrip("\u2060") for l in archived_text.splitlines() if l.strip()]
    body_lines = []
    title_clean = re.sub(r"[^\w\s]", "", title.lower()).strip()

    for line in lines:
        if line.startswith("#"):
            continue
        line_clean = re.sub(r"[^\w\s]", "", line.lower()).strip()
        if line_clean == title_clean:
            continue
        body_lines.append(line)

    body = "\n\n".join(body_lines)
    replacements = [
        (r"\bВ этом эпизоде\b", "В этой статье"),
        (r"\bв этом эпизоде\b", "в этой статье"),
        (r"\bЭпизод будет полезен\b", "Материал будет полезен"),
        (r"\bэпизод будет полезен\b", "материал будет полезен"),
        (r"\bВ выпуске\b", "В разборе"),
        (r"\bв выпуске\b", "в разборе"),
    ]
    for pattern, repl in replacements:
        body = re.sub(pattern, repl, body)

    body = sanitize_russian_text(body)
    if title.lower() not in body[:len(title) + 20].lower():
        return f"🎬 <b>{title}</b>\n\n{body}"
    return body

def extract_topic_tags_from_title(title):
    tags = []
    quoted = re.findall(r"«([^»]+)»", title)
    for q in quoted:
        h = text_to_hashtag(q, cyrillic_only=True)
        if h:
            tags.append(h)
    return tags

def build_hashtags_line(text, cat_name, wp_tags, title):
    cat_tag = text_to_hashtag(cat_name, cyrillic_only=True)
    mandatory = ["#filmeks"]
    if cat_tag:
        mandatory.append(cat_tag)

    lines = text.splitlines()
    ai_tags = []
    if lines and lines[-1].strip().startswith("#"):
        ai_tags = [t.lower() for t in lines[-1].strip().split() if t.startswith("#")]
        body = "\n".join(lines[:-1]).strip()
    else:
        body = text.strip()

    topic_candidates = wp_tags + ai_tags + extract_topic_tags_from_title(title)

    final_tags = list(mandatory)
    for t in topic_candidates:
        clean_t = re.sub(r"[^а-яё0-9_#]", "", t.lower())
        if len(clean_t) > 3 and re.search(r"[а-яё]", clean_t) and clean_t not in final_tags:
            final_tags.append(clean_t)
        if len(final_tags) >= 5:
            break

    return f"{body}\n\n{' '.join(final_tags)}"

def is_valid_ai_response(text):
    if not text or len(text) < 220:
        return False
    bad_markers = [
        "pollinations", "sponsor", "discord.gg", "error", "rate limit",
        "<!doctype", "<html", "502 bad", "504 gateway", "quota exceeded"
    ]
    lower = text.lower()
    if any(m in lower for m in bad_markers):
        return False
    cyrillic_count = len(re.findall(r"[А-Яа-яЁё]", text))
    return cyrillic_count >= 180

def get_available_gemini_models():
    fallback = ["gemini-3.5-flash", "gemini-3.5-flash-lite", "gemini-2.5-flash"]
    try:
        resp = requests.get(
            f"{GEMINI_API_HOST}/v1beta/models",
            headers={"x-goog-api-key": GEMINI_API_KEY},
            timeout=15
        )
        if resp.ok:
            models = []
            for m in resp.json().get("models", []):
                name = m.get("name", "").replace("models/", "")
                methods = m.get("supportedGenerationMethods", [])
                if "generateContent" in methods and "flash" in name.lower():
                    models.append(name)
            if models:
                models.sort(reverse=True)
                return models[:4]
    except Exception as e:
        print(f"Не удалось получить список моделей Gemini: {e}", flush=True)
    return fallback

def call_gemini(prompt):
    if not GEMINI_API_KEY:
        return None
    models_to_try = get_available_gemini_models()
    for model_name in models_to_try:
        for attempt in range(2):
            try:
                url = f"{GEMINI_API_HOST}/v1beta/models/{model_name}:generateContent"
                resp = requests.post(
                    url,
                    headers={
                        "Content-Type": "application/json",
                        "x-goog-api-key": GEMINI_API_KEY
                    },
                    json={
                        "contents": [{"parts": [{"text": prompt}]}],
                        "generationConfig": {
                            "temperature": 0.55,
                            "maxOutputTokens": 1100
                        }
                    },
                    timeout=25
                )
                if resp.ok:
                    data = resp.json()
                    candidates = data.get("candidates", [])
                    if candidates:
                        parts = candidates[0].get("content", {}).get("parts", [])
                        text = "".join(p.get("text", "") for p in parts).strip()
                        if is_valid_ai_response(text):
                            print(f"Текст сгенерирован через Google Gemini ({model_name}).", flush=True)
                            return text
                else:
                    print(f"Gemini ({model_name}) ответ {resp.status_code}: {resp.text[:200]}", flush=True)
            except Exception as e:
                print(f"Gemini ({model_name}) попытка #{attempt + 1} не удалась: {e}", flush=True)
            time.sleep(2)
    return None

def call_pollinations(prompt):
    for attempt in range(2):
        try:
            resp = requests.post(
                AI_GATEWAY_URL,
                headers={"Content-Type": "application/json"},
                json={
                    "messages": [{"role": "user", "content": prompt}],
                    "model": "openai",
                    "seed": random.randint(100, 999999)
                },
                timeout=30
            )
            if resp.ok:
                text = resp.text.strip()
                if is_valid_ai_response(text):
                    print("Текст сгенерирован через резервный Pollinations.", flush=True)
                    return text
        except Exception as e:
            print(f"Pollinations попытка #{attempt + 1} не удалась: {e}", flush=True)
        time.sleep(2)
    return None

def build_first_and_last_excerpt(paragraphs, fallback_text, max_chars=650):
    if len(paragraphs) >= 2:
        first_p = sanitize_russian_text(paragraphs[0])
        last_p = sanitize_russian_text(paragraphs[-1])
        combined = f"{first_p}\n\n{last_p}"
        if len(combined) <= max_chars:
            return combined
        half_limit = (max_chars - 2) // 2
        first_cut = cut_to_complete_sentences(first_p, half_limit)
        last_cut = cut_to_complete_sentences(last_p, max_chars - len(first_cut) - 2)
        return f"{first_cut}\n\n{last_cut}".strip()
    elif len(paragraphs) == 1:
        return cut_to_complete_sentences(sanitize_russian_text(paragraphs[0]), max_chars)
    else:
        return cut_to_complete_sentences(sanitize_russian_text(fallback_text[:650]), max_chars)

def generate_post(title, url, text, paragraphs, cat_name, saved_posts, wp_tags):
    cat_tag = text_to_hashtag(cat_name, cyrillic_only=True)
    tags_hint = ", ".join(wp_tags[:4]) if wp_tags else "названия фильмов, режиссёров и актёров кириллицей"
    prompt = (
        f"Ты опытный киножурналист и автор популярного Telegram-канала Filmeks. Напиши содержательный, яркий и конкретный анонс новой статьи без общих штампов.\n"
        f"Рубрика: {cat_name}\n"
        f"Заголовок статьи: {title}\n"
        f"Текст статьи:\n{text}\n\n"
        f"СТРОГИЕ ПРАВИЛА:\n"
        f"1. Пиши ИСКЛЮЧИТЕЛЬНО на чистом, грамотном русском языке с обязательным использованием буквы «ё» (ждёт, ещё, чёрный, съёмки). Запрещены английские слова, латиница и иероглифы.\n"
        f"2. Запрещены многоточия (...) и обрывы фраз — каждое предложение должно быть полностью законченным.\n"
        f"3. Первая строка: 1 подходящий тематический эмодзи + яркий заголовок в теге <b>...</b>.\n"
        f"4. Основной текст — 3 содержательных, плотных абзаца по 2–3 предложения. Обязательно назови 2–3 конкретных фильма, режиссёров, актёров или ярких детали из статьи.\n"
        f"5. В конце основного текста — 1 живой, конкретный вопрос читателям по фильму или теме.\n"
        f"6. Последняя строка: обязательные хэштеги #filmeks {cat_tag} и 2-3 узких тематических хэштега строго на русском языке кириллицей ({tags_hint}). Латиница в хэштегах строго запрещена.\n"
        f"7. Объём строго от 650 до 820 символов с пробелами.\n"
        f"8. Из HTML разрешены только теги <b> и <i>. Никакого Markdown и никаких ссылок."
    )

    for provider in (call_gemini, call_pollinations):
        raw_ai = provider(prompt)
        if raw_ai:
            clean_text = re.sub(r"\*\*(.*?)\*\*", r"<b>\1</b>", raw_ai)
            clean_text = sanitize_russian_text(clean_text)
            clean_text = fix_telegram_html(clean_text)
            clean_text = ensure_formatted_header(clean_text, title)
            return build_hashtags_line(clean_text, cat_name, wp_tags, title)

    archived_text = saved_posts.get(url, "").strip()
    if archived_text and len(archived_text) > 80:
        print("Используем очищенный пост из архива канала.", flush=True)
        polished = polish_archived_text(archived_text, title)
        polished = fix_telegram_html(polished)
        polished = ensure_formatted_header(polished, title)
        return build_hashtags_line(polished, cat_name, wp_tags, title)

    print("Используем первый и последний абзацы статьи.", flush=True)
    excerpt = build_first_and_last_excerpt(paragraphs, text, max_chars=650)
    base_post = f"🎬 <b>{title}</b>\n\n{excerpt}"
    base_post = fix_telegram_html(base_post)
    return build_hashtags_line(base_post, cat_name, wp_tags, title)

def trim_caption(text, link_footer, max_len=1015):
    available = max_len - len(link_footer)
    if len(text) <= available:
        return fix_telegram_html(text) + link_footer

    lines = text.splitlines()
    tags_line = ""
    if lines and lines[-1].strip().startswith("#"):
        tags_line = "\n\n" + lines[-1].strip()
        body = "\n".join(lines[:-1]).strip()
    else:
        body = text

    body_limit = available - len(tags_line)
    if body_limit > 120:
        trimmed_body = cut_to_complete_sentences(body, body_limit)
        return fix_telegram_html(trimmed_body) + tags_line + link_footer

    trimmed = cut_to_complete_sentences(text, available)
    return fix_telegram_html(trimmed) + link_footer

def html_to_plain_social_text(html_caption, article_url):
    plain = re.sub(r"<[^>]+>", "", html_caption).strip()
    return f"{plain}\n\n👉 Читать полностью на Filmeks.ru: {article_url}"

def send_to_telegram(caption, image_url):
    if image_url:
        tg_url = f"{TG_API_BASE}/sendPhoto"
        res = requests.post(
            tg_url,
            data={
                "chat_id": CHAT_ID,
                "photo": image_url,
                "caption": caption,
                "parse_mode": "HTML"
            },
            timeout=20
        )
        if res.ok:
            return

        try:
            img_resp = requests.get(image_url, headers=HEADERS, timeout=20)
            if img_resp.ok:
                files = {"photo": ("cover.jpg", img_resp.content)}
                res_file = requests.post(
                    tg_url,
                    data={
                        "chat_id": CHAT_ID,
                        "caption": caption,
                        "parse_mode": "HTML"
                    },
                    files=files,
                    timeout=30
                )
                if res_file.ok:
                    return
        except Exception:
            pass

    tg_msg_url = f"{TG_API_BASE}/sendMessage"
    res_msg = requests.post(
        tg_msg_url,
        data={
            "chat_id": CHAT_ID,
            "text": caption,
            "parse_mode": "HTML"
        },
        timeout=20
    )
    if not res_msg.ok:
        raise RuntimeError(f"Ошибка отправки в Telegram ({res_msg.status_code}): {res_msg.text}")

def refresh_threads_token(token):
    try:
        res = requests.get(
            f"{THREADS_API_HOST}/refresh_access_token",
            params={
                "grant_type": "th_refresh_token",
                "access_token": token
            },
            timeout=15
        )
        if res.ok:
            new_tok = res.json().get("access_token")
            if new_tok:
                return new_tok
    except Exception:
        pass
    return token

def build_threads_text(html_caption, article_url):
    """Готовит чистый текст для Threads без неработающих #хэштегов и строго до 500 символов."""
    plain = re.sub(r"<[^>]+>", "", html_caption).strip()
    lines = [l.strip() for l in plain.splitlines() if l.strip()]

    # Убираем строку с #хэштегами — в Threads теги передаются отдельным полем topic_tag без решётки
    if lines and lines[-1].startswith("#"):
        lines = lines[:-1]

    body = "\n\n".join(lines).strip()
    footer = f"\n\n👉 {article_url}"

    max_body_len = 490 - len(footer)
    short_body = cut_to_complete_sentences(body, max_body_len)
    return f"{short_body}{footer}"[:500]

def send_to_threads(html_caption, article_url, image_url, cat_name=""):
    if not THREADS_ACCESS_TOKEN:
        return

    token = refresh_threads_token(THREADS_ACCESS_TOKEN)
    post_text = build_threads_text(html_caption, article_url)

    # Формируем кликабельный топик-тег Threads без решётки и спецсимволов (максимум 50 символов)
    clean_topic = re.sub(r"[^\w\sА-Яа-яЁё-]", "", cat_name or "Кино").strip()[:50]

    try:
        creation_id = None
        c_res = {}
        if image_url:
            payload = {
                "media_type": "IMAGE",
                "image_url": image_url,
                "text": post_text,
                "access_token": token
            }
            if clean_topic:
                payload["topic_tag"] = clean_topic
            c_res = requests.post(
                f"{THREADS_API_HOST}/me/threads",
                data=payload,
                timeout=20
            ).json()
            creation_id = c_res.get("id")

        if not creation_id:
            payload = {
                "media_type": "TEXT",
                "text": post_text,
                "access_token": token
            }
            if clean_topic:
                payload["topic_tag"] = clean_topic
            c_res = requests.post(
                f"{THREADS_API_HOST}/me/threads",
                data=payload,
                timeout=20
            ).json()
            creation_id = c_res.get("id")

        if not creation_id:
            print(f"Ошибка создания контейнера Threads: {c_res}", flush=True)
            return

        time.sleep(5)

        pub_res = requests.post(
            f"{THREADS_API_HOST}/me/threads_publish",
            data={
                "creation_id": creation_id,
                "access_token": token
            },
            timeout=20
        ).json()

        if "id" in pub_res:
            print(f"Успешно опубликовано в Threads с топиком [{clean_topic}].", flush=True)
        else:
            print(f"Ошибка публикации Threads: {pub_res}", flush=True)
    except Exception as e:
        print(f"Сбой при отправке в Threads: {e}", flush=True)

def send_to_vk(plain_text, article_url, image_url):
    if not (VK_GROUP_ID and VK_ACCESS_TOKEN):
        return

    try:
        attachments = [article_url]

        if image_url:
            img_resp = requests.get(image_url, headers=HEADERS, timeout=20)
            if img_resp.ok:
                up_srv = requests.get(
                    f"{VK_API_HOST}/method/photos.getWallUploadServer",
                    params={
                        "group_id": VK_GROUP_ID,
                        "access_token": VK_ACCESS_TOKEN,
                        "v": "5.199"
                    },
                    timeout=15
                ).json()
                upload_url = up_srv.get("response", {}).get("upload_url")
                if upload_url:
                    up_res = requests.post(
                        upload_url,
                        files={"photo": ("cover.jpg", img_resp.content, "image/jpeg")},
                        timeout=25
                    ).json()
                    if up_res.get("photo"):
                        saved = requests.post(
                            f"{VK_API_HOST}/method/photos.saveWallPhoto",
                            data={
                                "group_id": VK_GROUP_ID,
                                "photo": up_res["photo"],
                                "server": up_res["server"],
                                "hash": up_res["hash"],
                                "access_token": VK_ACCESS_TOKEN,
                                "v": "5.199"
                            },
                            timeout=15
                        ).json()
                        items = saved.get("response", [])
                        if items:
                            photo_id = f"photo{items[0]['owner_id']}_{items[0]['id']}"
                            attachments.insert(0, photo_id)

        wall_res = requests.post(
            f"{VK_API_HOST}/method/wall.post",
            data={
                "owner_id": f"-{VK_GROUP_ID}",
                "from_group": 1,
                "message": plain_text,
                "attachments": ",".join(attachments),
                "access_token": VK_ACCESS_TOKEN,
                "v": "5.199"
            },
            timeout=20
        ).json()

        if "error" in wall_res:
            print(f"Ошибка ВК: {wall_res['error']}", flush=True)
        else:
            print("Успешно опубликовано в ВКонтакте со ссылкой.", flush=True)
    except Exception as e:
        print(f"Сбой при отправке в ВК: {e}", flush=True)

def send_to_ok(plain_text, article_url):
    if not (OK_GROUP_ID and OK_APP_KEY and OK_SECRET_KEY and OK_ACCESS_TOKEN):
        return

    try:
        attachment_payload = json.dumps({
            "media": [
                {"type": "text", "text": plain_text},
                {"type": "link", "url": article_url}
            ]
        }, ensure_ascii=False)

        params = {
            "application_key": OK_APP_KEY,
            "attachment": attachment_payload,
            "format": "json",
            "gid": OK_GROUP_ID,
            "method": "mediatopic.post",
            "type": "GROUP_THEME"
        }

        secret_session = hashlib.md5(f"{OK_ACCESS_TOKEN}{OK_SECRET_KEY}".encode("utf-8")).hexdigest()
        sorted_str = "".join(f"{k}={params[k]}" for k in sorted(params.keys()))
        sig = hashlib.md5(f"{sorted_str}{secret_session}".encode("utf-8")).hexdigest()

        params["access_token"] = OK_ACCESS_TOKEN
        params["sig"] = sig

        res = requests.post(OK_API_HOST, data=params, timeout=20).json()
        if isinstance(res, dict) and res.get("error_msg"):
            print(f"Ошибка Одноклассников: {res}", flush=True)
        else:
            print("Успешно опубликовано в Одноклассники со ссылкой.", flush=True)
    except Exception as e:
        print(f"Сбой при отправке в Одноклассники: {e}", flush=True)

def main():
    categories = fetch_categories_and_articles()
    if not categories:
        raise RuntimeError("Не удалось получить список рубрик с карты блога.")

    state = load_state()
    used_categories = state["used_categories"]
    posted_by_cat = state["posted_by_cat"]
    global_posted = set(state.get("global_posted", []))
    saved_posts = state.get("saved_posts", {})

    recent_posts, _ = scrape_channel_history(max_pages=2)
    for u, txt in recent_posts.items():
        if txt and u not in saved_posts:
            saved_posts[u] = txt

    all_cat_names = list(categories.keys())
    available_cats = [c for c in all_cat_names if c not in used_categories]

    if not available_cats:
        used_categories = []
        available_cats = all_cat_names

    selected_cat = available_cats[0]
    cat_articles = categories[selected_cat]
    cat_posted = set(posted_by_cat.get(selected_cat, []))

    unposted = [
        a for a in cat_articles
        if a["url"] not in cat_posted and a["url"] not in global_posted
    ]

    if not unposted:
        posted_by_cat[selected_cat] = []
        cat_urls = {a["url"] for a in cat_articles}
        global_posted -= cat_urls
        unposted = cat_articles

    article = unposted[0]
    print(f"Выбрана рубрика: [{selected_cat}] | Статья: {article['title']}", flush=True)

    image_url, full_text, paragraphs, wp_tags = get_article_details(article["url"])
    post_body = generate_post(
        article["title"], article["url"], full_text, paragraphs, selected_cat, saved_posts, wp_tags
    )
    post_body = fix_telegram_html(post_body)

    footer = f'\n\n👉 <a href="{article["url"]}">Читать статью на Filmeks.ru</a>'
    final_caption = trim_caption(post_body, footer)

    send_to_telegram(final_caption, image_url)
    send_to_threads(post_body, article["url"], image_url, selected_cat)

    social_text = html_to_plain_social_text(post_body, article["url"])
    send_to_vk(social_text, article["url"], image_url)
    send_to_ok(social_text, article["url"])

    used_categories.append(selected_cat)
    posted_by_cat.setdefault(selected_cat, []).append(article["url"])
    global_posted.add(article["url"])

    state["used_categories"] = used_categories
    state["posted_by_cat"] = posted_by_cat
    state["global_posted"] = list(global_posted)
    state["saved_posts"] = saved_posts
    save_state(state)
    print("Успешно опубликовано и сохранено.", flush=True)

if __name__ == "__main__":
    main()
