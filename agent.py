import json
import os
import smtplib
from email.mime.text import MIMEText
from urllib.parse import urljoin, urlparse
from bs4 import BeautifulSoup
from openai import OpenAI
from playwright.sync_api import sync_playwright

TARGET_URLS = [u.strip() for u in os.environ["TARGET_URL"].splitlines() if u.strip()]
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

def is_property_listing(url):
    u = url.lower()
    if "domain.com.au" in u:
        return "-" in u and any(char.isdigit() for char in u.split("-")[-1])
    if "realestate.com.au" in u:
        return "/property-" in u
    return False

def scrape_listings(page, search_url):
    domain = urlparse(search_url).netloc
    print(f"Đang mở trang trên: {domain}")
    page.goto(search_url, wait_until="domcontentloaded", timeout=45000)
    page.wait_for_timeout(6000)
    
    page_title = page.title()
    soup = BeautifulSoup(page.content(), "html.parser")
    all_links = soup.find_all("a", href=True)
    print(f"-> Tiêu đề trang nhận được: '{page_title}' | Tổng số thẻ link: {len(all_links)}")

    listings = {}
    for a in all_links:
        full_url = urljoin(search_url, a["href"]).split("?")[0].split("#")[0]
        if urlparse(full_url).netloc == domain and is_property_listing(full_url):
            card = a.find_parent(["article", "li", "div"])
            snippet = " ".join(card.get_text(" ", strip=True).split()) if card else a.get_text(strip=True)
            if len(snippet) > len(listings.get(full_url, "")):
                listings[full_url] = snippet[:1500]
    print(f"-> Lọc được {len(listings)} link bất động sản trên {domain}")
    return listings

def evaluate_property(url, raw_info):
    prompt = f"""
Bạn là chuyên gia phân tích bất động sản đầu tư tại Melbourne, Úc. Hãy đánh giá tin đăng sau theo tiêu chí của tôi:
TIÊU CHÍ ĐẦU TƯ:
{os.environ["FILTER_CRITERIA"]}

Link: {url}
Thông tin thô từ trang web:
{raw_info}

Trả về DUY NHẤT một JSON hợp lệ:
{{
  "is_alert": true hoặc false,
  "address": "Địa chỉ căn nhà (nếu thấy)",
  "price": "Giá rao bán (nếu thấy)",
  "summary": "Tóm tắt 2-3 câu lý do căn này đáng đầu tư (số phòng, diện tích, điểm nổi bật)",
  "reason": "Lý do chọn hoặc loại"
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

    smtp_host = "smtp." + "gmail.com"
    with smtplib.SMTP_SSL(smtp_host, 465) as server:
        server.login(os.environ["GMAIL_USER"], os.environ["GMAIL_APP_PASSWORD"])
        server.send_message(msg)

def main():
    seen = load_seen()
    all_listings = {}

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=["--disable-blink-features=AutomationControlled"]
        )
        context = browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
            viewport={"width": 1366, "height": 768},
            locale="en-AU",
            timezone_id="Australia/Melbourne"
        )
        page = context.new_page()
        page.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
        
        for url in TARGET_URLS:
            try:
                found = scrape_listings(page, url)
                all_listings.update(found)
            except Exception as e:
                print(f"Lỗi khi mở trang tìm kiếm: {e}")
        browser.close()

    new_urls = [u for u in all_listings if u not in seen]
    print(f"Tổng cộng tìm thấy {len(new_urls)} tin BĐS mới.")

    alerts = []
    for url in new_urls[:12]:
        try:
            result = evaluate_property(url, all_listings[url])
            if result.get("is_alert"):
                alerts.append(
                    f"🏠 {result.get('address', 'BĐS mới')} | Giá: {result.get('price', 'Liên hệ')}\n"
                    f"🔗 Link: {url}\n"
                    f"💡 Đánh giá: {result.get('summary')}\n"
                )
        except Exception as e:
            print(f"Lỗi AI khi đọc {url}: {e}")
        finally:
            seen.add(url)

    if alerts:
        body = "Các bất động sản mới phù hợp tiêu chí đầu tư của bạn:\n\n" + "\n".join(alerts)
        send_email(f"[BĐS Alert] {len(alerts)} căn mới phù hợp tiêu chí", body)
        print(f"Đã gửi email gồm {len(alerts)} căn.")
    else:
        print("Không có căn mới nào đạt tiêu chí.")

    save_seen(seen)

if __name__ == "__main__":
    main()
