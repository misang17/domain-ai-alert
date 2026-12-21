import json
import os
import smtplib
from email.mime.text import MIMEText
from urllib.parse import urljoin, urlparse
import requests
from bs4 import BeautifulSoup
from openai import OpenAI

TARGET_URL = os.environ["TARGET_URL"]
ALLOWED_DOMAIN = urlparse(TARGET_URL).netloc
SEEN_FILE = "seen.json"

client = OpenAI(
    base_url="https://github.ai",
    api_key=os.environ["GH_MODELS_TOKEN"],
)


def load_seen():
    if not os.path.exists(SEEN_FILE):
        return set()
    with open(SEEN_FILE, "r", encoding="utf-8") as f:
        return set(json.load(f))


def save_seen(seen_set):
    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        json.dump(sorted(list(seen_set)), f, ensure_ascii=False, indent=2)


def get_domain_links(url):
    resp = requests.get(url, timeout=20, headers={"User-Agent": "Mozilla/5.0"})
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")
    links = {}
    for a in soup.find_all("a", href=True):
        full_url = urljoin(url, a["href"]).split("#")[0]
        title = " ".join(a.get_text().split())
        if urlparse(full_url).netloc == ALLOWED_DOMAIN and len(title) > 20:
            links[full_url] = title
    return links


def extract_page_text(url):
    resp = requests.get(url, timeout=20, headers={"User-Agent": "Mozilla/5.0"})
    soup = BeautifulSoup(resp.text, "html.parser")
    paragraphs = [p.get_text(" ", strip=True) for p in soup.find_all("p")]
    return "\n".join(paragraphs)[:4000]


def evaluate_with_ai(title, url, content):
    prompt = f"""
Bạn là AI lọc tin tự động. Hãy đánh giá bài viết sau theo tiêu chí của tôi.
TIÊU CHÍ QUAN TRỌNG CẦN ALERT:
{os.environ["FILTER_CRITERIA"]}

Tiêu đề: {title}
URL: {url}
Nội dung tóm tắt:
{content}

Trả về DUY NHẤT một JSON hợp lệ theo định dạng:
{{
  "is_alert": true hoặc false,
  "summary": "Tóm tắt 2-3 câu tiếng Việt nếu is_alert là true",
  "reason": "Lý do ngắn gọn"
}}
"""
    res = client.chat.completions.create(
        model="openai/gpt-4o-mini",
        messages=[{"role": "user", "content": prompt}],
        response_format={"type": "json_object"},
        temperature=0.1,
    )
    return json.loads(res.choices[0].message.content)


def send_email(subject, body):
    msg = MIMEText(body, "plain", "utf-8")
    msg["Subject"] = subject
    msg["From"] = os.environ["GMAIL_USER"]
    msg["To"] = os.environ["ALERT_TO_EMAIL"]

    with smtplib.SMTP_SSL("https://gmail.com", 465) as server:
        server.login(os.environ["GMAIL_USER"], os.environ["GMAIL_APP_PASSWORD"])
        server.send_message(msg)


def main():
    seen = load_seen()
    links = get_domain_links(TARGET_URL)
    new_urls = [u for u in links if u not in seen]

    alerts = []
    for url in new_urls[:10]:
        title = links[url]
        try:
            text = extract_page_text(url)
            result = evaluate_with_ai(title, url, text)
            if result.get("is_alert"):
                alerts.append(
                    f"- {title}\n  Link: {url}\n  Tóm tắt: {result.get('summary')}\n"
                )
        except Exception as e:
            print(f"Lỗi khi xử lý {url}: {e}")
        finally:
            seen.add(url)

    if alerts:
        body = "Các thông tin mới khớp tiêu chí trên domain:\n\n" + "\n".join(alerts)
        send_email(f"[AI Alert] {len(alerts)} tin mới từ {ALLOWED_DOMAIN}", body)
        print(f"Đã gửi email gồm {len(alerts)} alert.")
    else:
        print("Không có tin mới đạt điều kiện.")

    save_seen(seen)


if __name__ == "__main__":
    main()
