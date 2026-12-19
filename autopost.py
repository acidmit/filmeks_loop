import os
import re
import json
import time
import requests
from bs4 import BeautifulSoup

SITE_BASE = "https://filmeks." + "ru"
BLOG_MAP_URL = f"{SITE_BASE}/karta-bloga/"
WP_API_POSTS = f"{SITE_BASE}/wp-json/wp/v2/posts"
SOURCE_CHANNEL = "filmeks"
STATE_FILE = "state.json"

TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"].strip()
CHAT_ID = os.environ["CHAT_ID"].strip()

TG_API_BASE = "https://api." + "telegram.org/bot" + TELEGRAM_TOKEN
TG_WEB_BASE = "https://t." + "me/s/" + SOURCE_CHANNEL
AI_GATEWAY_URL = "https://text." + "pollinations.ai/"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json,*/*;q=0.8",
    "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
    "Referer": f"{SITE_BASE}/"
}


def normalize_url(url):
    return url.split("?")[0].split("#")[0].rstrip("/")


def category_to_hashtag(cat_name):
    words = re.findall(r"[А-Яа-яЁёA-Za-z0-9]+", cat_name.lower())
    snake = "_".join(words)
    return f"#{snake}" if snake else ""


def extract_clean_post_text(msg_div):
    text_div = msg_div.find("div", class_="tgme_widget_message_text")
    if not text_div:
        return ""

    for br in text_div.find_all("br"):
        br.replace_with("\n")

    raw_text = text_div.get_text()
    lines = [line.strip() for line in raw_text.splitlines()]

    cleaned_lines = []
    for line in lines:
        if "filmeks.ru" in line.lower() or "читать статью" in line.lower():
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
            resp = requests.get(url, headers=HEADERS, timeout=10)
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
    print(f"Найдено уникальных статей в @{SOURCE_CHANNEL}: {len(posts_by_url)}", flush=True)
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
    print(f"Загружаем карту блога: {BLOG_MAP_URL}", flush=True)
    resp = requests.get(BLOG_MAP_URL, headers=HEADERS, timeout=15)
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

    print(f"Найдено рубрик на сайте: {len(categories)}", flush=True)
    return categories


def clean_paragraphs(raw_paragraphs):
    bad_phrases = [
        "гид по кинематографу",
        "все права защищены",
        "перейти к содержимому",
        "о проекте filmeks"
    ]
    cleaned = []
    for p in raw_paragraphs:
        txt = p.strip()
        if len(txt) < 55:
            continue
        if any(bad in txt.lower() for bad in bad_phrases):
            continue
        cleaned.append(txt)
    return cleaned


def get_article_via_wp_api(url):
    slug = url.rstrip("/").split("/")[-1]
    if not slug:
        return None, "", []

    try:
        api_url = f"{WP_API_POSTS}?slug={slug}&_embed=1"
        resp = requests.get(api_url, headers=HEADERS, timeout=15)
        if not resp.ok:
            return None, "", []
        items = resp.json()
        if not items:
            return None, "", []

        post = items[0]
        image_url = None

        embedded = post.get("_embedded", {})
        media_list = embedded.get("wp:featuredmedia", [])
        if media_list and isinstance(media_list, list):
            image_url = media_list[0].get("source_url")

        content_html = post.get("content", {}).get("rendered", "")
        soup = BeautifulSoup(content_html, "html.parser")

        if not image_url:
            img = soup.find("img", src=True)
            if img and not img["src"].startswith("data:"):
                image_url = img["src"]

        raw_p = [p.get_text(" ", strip=True) for p in soup.find_all("p")]
        paragraphs = clean_paragraphs(raw_p)
        full_text = "\n\n".join(paragraphs)[:3500]
        if paragraphs:
            print("Данные статьи получены через WordPress API.", flush=True)
        return image_url, full_text, paragraphs
    except Exception as e:
        print(f"WP API недоступен ({e}), парсим HTML...", flush=True)
        return None, "", []


def get_article_details(url):
    image_url, full_text, paragraphs = get_article_via_wp_api(url)
    if paragraphs:
        print(f"Картинка статьи (API): {image_url}", flush=True)
        return image_url, full_text, paragraphs

    resp = requests.get(url, headers=HEADERS, timeout=15)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    if not image_url:
        og_img = soup.find("meta", property="og:image")
        if og_img and og_img.get("content"):
            image_url = og_img["content"]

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

    raw_p = [p.get_text(" ", strip=True) for p in content_area.find_all("p")]
    paragraphs = clean_paragraphs(raw_p)
    full_text = "\n\n".join(paragraphs)[:3500]
    print(f"Картинка статьи (HTML): {image_url}", flush=True)
    return image_url, full_text, paragraphs


def ensure_mandatory_hashtags(text, cat_name):
    cat_tag = category_to_hashtag(cat_name)
    mandatory = ["#filmeks"]
    if cat_tag:
        mandatory.append(cat_tag)

    missing = [tag for tag in mandatory if tag not in text.lower()]
    if not missing:
        return text

    prefix = " ".join(missing)
    lines = text.splitlines()
    if lines and lines[-1].strip().startswith("#"):
        lines[-1] = f"{prefix} {lines[-1].strip()}"
        return "\n".join(lines)

    return f"{text}\n\n{prefix}"


def is_valid_ai_response(text):
    if not text or len(text) < 120:
        return False
    bad_markers = ["pollinations", "sponsor", "discord.gg", "error", "rate limit", "<!doctype", "<html"]
    lower = text.lower()
    return not any(m in lower for m in bad_markers)


def generate_post(title, url, text, paragraphs, cat_name, saved_posts):
    cat_tag = category_to_hashtag(cat_name)
    prompt = (
        f"Ты автор Telegram-канала о кино Filmeks. Напиши живую, увлекательную подводку к статье.\n"
        f"Рубрика: {cat_name}\n"
        f"Заголовок: {title}\n"
        f"Текст статьи:\n{text}\n\n"
        f"Требования:\n"
        f"1. Первая строка: цепляющий заголовок с 1 подходящим эмодзи в теге <b>...</b>.\n"
        f"2. Далее 2 коротких динамичных абзаца без спойлеров.\n"
        f"3. В конце 1 короткий вопрос читателям по теме поста.\n"
        f"4. Последняя строка: обязательные хэштеги #filmeks {cat_tag} и еще 2-3 тематических хэштега на русском (фильм, режиссер, жанр).\n"
        f"5. Длина строго от 450 до 650 символов с пробелами.\n"
        f"6. Используй только HTML-теги <b> и <i>, никакого Markdown.\n"
        f"7. Не добавляй ссылку на сайт — она прикрепится автоматически."
    )

    # Уровень 1: Бесплатный AI-шлюз (жесткий тайм-аут 12 секунд, чтобы не виснуть)
    try:
        print("Запрашиваем AI-шлюз...", flush=True)
        response = requests.post(
            AI_GATEWAY_URL,
            headers={"Content-Type": "application/json"},
            json={
                "messages": [{"role": "user", "content": prompt}],
                "model": "openai",
                "seed": 42
            },
            timeout=12
        )
        if response.ok:
            clean_text = response.text.strip()
            if is_valid_ai_response(clean_text):
                clean_text = re.sub(r"\*\*(.*?)\*\*", r"<b>\1</b>", clean_text)
                print("Текст сгенерирован через AI-шлюз.", flush=True)
                return ensure_mandatory_hashtags(clean_text, cat_name)
            else:
                print("AI-шлюз вернул некорректный ответ, берем резерв.", flush=True)
    except Exception as e:
        print(f"AI-шлюз не ответил за 12 сек ({e}), берем резерв...", flush=True)

    # Уровень 2: Готовый текст поста из канала @filmeks
    archived_text = saved_posts.get(url, "").strip()
    if archived_text and len(archived_text) > 80:
        print(f"Найден готовый текст поста в архиве @{SOURCE_CHANNEL}, используем его.", flush=True)
        return ensure_mandatory_hashtags(archived_text, cat_name)

    # Уровень 3: Первые два абзаца со страницы статьи
    print("Поста в архиве нет, берем первые абзацы статьи.", flush=True)
    excerpt = "\n\n".join(paragraphs[:2]) if paragraphs else text[:550]
    if len(excerpt) > 620:
        excerpt = excerpt[:617].rsplit(" ", 1)[0] + "..."
    base_post = f"🎬 <b>{title}</b>\n\n{excerpt}"
    return ensure_mandatory_hashtags(base_post, cat_name)


def trim_caption(text, link_footer, max_len=1020):
    available = max_len - len(link_footer)
    if len(text) <= available:
        return text + link_footer

    lines = text.splitlines()
    tags_line = ""
    if lines and lines[-1].strip().startswith("#"):
        tags_line = "\n\n" + lines[-1].strip()
        body = "\n".join(lines[:-1]).strip()
    else:
        body = text

    body_limit = available - len(tags_line) - 3
    if body_limit > 100:
        trimmed_body = body[:body_limit].rsplit(" ", 1)[0] + "..."
        return trimmed_body + tags_line + link_footer

    trimmed = text[:available - 3].rsplit(" ", 1)[0] + "..."
    return trimmed + link_footer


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
            timeout=15
        )
        if res.ok:
            print("Фото с подписью отправлено по прямой ссылке.", flush=True)
            return
        print(f"Отправка фото по ссылке не удалась ({res.status_code}), загружаем файлом...", flush=True)

        try:
            img_resp = requests.get(image_url, headers=HEADERS, timeout=15)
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
                    timeout=25
                )
                if res_file.ok:
                    print("Фото с подписью успешно загружено файлом.", flush=True)
                    return
        except Exception as e:
            print(f"Ошибка скачивания картинки: {e}", flush=True)

    tg_msg_url = f"{TG_API_BASE}/sendMessage"
    res_msg = requests.post(
        tg_msg_url,
        data={
            "chat_id": CHAT_ID,
            "text": caption,
            "parse_mode": "HTML"
        },
        timeout=15
    )
    if not res_msg.ok:
        raise RuntimeError(f"Ошибка отправки в Telegram ({res_msg.status_code}): {res_msg.text}")
    print("Текстовый пост отправлен в Telegram.", flush=True)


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
        print("Все рубрики прошли круг. Сбрасываем очередь разделов.", flush=True)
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
        print(f"В рубрике '{selected_cat}' все статьи уже выходили. Начинаем раздел с начала.", flush=True)
        posted_by_cat[selected_cat] = []
        cat_urls = {a["url"] for a in cat_articles}
        global_posted -= cat_urls
        unposted = cat_articles

    article = unposted[0]
    print(f"Выбрана рубрика: [{selected_cat}] | Статья: {article['title']}", flush=True)

    image_url, full_text, paragraphs = get_article_details(article["url"])
    post_body = generate_post(
        article["title"], article["url"], full_text, paragraphs, selected_cat, saved_posts
    )

    footer = f'\n\n👉 <a href="{article["url"]}">Читать статью на Filmeks.ru</a>'
    final_caption = trim_caption(post_body, footer)

    send_to_telegram(final_caption, image_url)

    used_categories.append(selected_cat)
    posted_by_cat.setdefault(selected_cat, []).append(article["url"])
    global_posted.add(article["url"])

    state["used_categories"] = used_categories
    state["posted_by_cat"] = posted_by_cat
    state["global_posted"] = list(global_posted)
    state["saved_posts"] = saved_posts
    save_state(state)
    print("Успешно опубликовано и сохранено в state.json.", flush=True)


if __name__ == "__main__":
    main()
