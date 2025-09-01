#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
NEETPrep scraper (pagination + "Attempt Now - Practice Mode")

What it does (end-to-end):
- Prompts for phone and OTP (entered by you at runtime).
- Logs into neetprep.com with the phone OTP flow.
- Visits the papers list URL with filters (?type=fullLength&source=NEET).
- Iterates through pagination (1..N) on the listing page.
- For each card, extracts metadata and clicks "Attempt Now - Practice Mode".
- On the practice page, captures the full HTML and saves it under ./data/practice_pages/<test_key>.html
- Writes a CSV + JSONL with all items and paths to saved files.

Dependencies:
  pip install playwright
  playwright install

Run:
  python neetprep_scraper.py --headless 1
  (You will be prompted for Phone and OTP)

Notes:
- This script only automates up to visiting the Practice page and saving its HTML.
- It does not parse individual questions yet.
- Update selectors if the site changes its structure.
"""

import argparse
import getpass
import json
import os
import re
import sys
import time
from datetime import datetime
from urllib.parse import urljoin
from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError
from bs4 import BeautifulSoup, Tag, NavigableString

BASE = "https://www.neetprep.com"
LIST_URL = BASE + "/papers-test-series/?type=fullLength&source=NEET"

CARD_SELECTOR = ".row.row-cols-1 .col-md-4 .card"
TITLE_SELECTOR = "h3.card-header strong"
META_ROW_SELECTOR = ".d-flex.flex-column div"  # contains "Question :" and "Time :"
PAGINATION_LINKS = ".pagination .page-link"
PRACTICE_BUTTON_SELECTOR = "a.btn.btn-md.btn-info.btn-block:has-text('Practice Mode')"

def safe_text(el):
    try:
        return el.inner_text().strip()
    except Exception:
        return ""

def derive_year(title):
    m = re.search(r"(20\d{2})", title or "")
    return int(m.group(1)) if m else None

def derive_location(title):
    # e.g., "NEET 2024 Exam Paper - Jhajjar (180 Q)"
    if not title:
        return None
    m = re.search(r"-\s*([A-Za-z ]+)(?:\s*\(|$)", title)
    if m:
        loc = m.group(1).strip()
        if loc.lower() not in ["exam paper"]:
            return loc
    return None

def derive_variant(title):
    v = []
    low = (title or "").lower()
    if "180 q" in low:
        v.append("180Q")
    if "reneet" in low:
        v.append("RENEET")
    return ", ".join(v) if v else None

def extract_test_key_from_urls(practice_url, test_url):
    # Prefer practice URL's testId param
    if practice_url and "testId=" in practice_url:
        return practice_url.split("testId=", 1)[1]
    # Fallback to the last path segment from test_url
    if test_url:
        return test_url.rstrip("/").split("/")[-1]
    return None

def click_signup_login(page):
    """
    Click any visible "Signup | Login" trigger in header/side.
    """
    # There are multiple places per provided HTML; try a few strategies.
    candidates = [
        "text=Signup | Login",
        "a:has-text('Signup | Login')",
        ".logo-right-button .theme-btn:has-text('Signup | Login')",
        "a[href='/login']",
    ]
    for sel in candidates:
        try:
            page.locator(sel).first.click(timeout=1500)
            return True
        except PlaywrightTimeoutError:
            continue
        except Exception:
            continue
    return False

def send_otp(page, country_code, phone):
    """
    Execute the phone login flow on the modal/sheet containing #phoneLoginForm.
    """
    # Ensure the login modal/page is open
    if not click_signup_login(page):
        # sometimes it's already open; proceed
        pass

    # Select country code, fill phone, and send OTP
    try:
        page.wait_for_selector("#phoneLoginForm", timeout=8000)
    except PlaywrightTimeoutError:
        raise RuntimeError("Phone login form not found; site flow may have changed.")

    # Country select
    try:
        page.select_option("#country", value=country_code)
    except Exception:
        # fallback: try setting by label
        try:
            page.select_option("#country", label="India (+91)")
        except Exception:
            pass

    page.fill("#number", phone)

    # Press the same button that triggers sending OTP (or verifying if already sent)
    page.click("#otp_button", timeout=8000)

    return True

def login_with_phone_and_otp(page, country_code, phone, otp):
    """
    Execute the phone login flow on the modal/sheet containing #phoneLoginForm.
    """
    # Ensure the login modal/page is open
    if not click_signup_login(page):
        # sometimes it's already open; proceed
        pass

    # Select country code, fill phone, and enter OTP
    try:
        page.wait_for_selector("#phoneLoginForm", timeout=8000)
    except PlaywrightTimeoutError:
        raise RuntimeError("Phone login form not found; site flow may have changed.")

    # Country select
    try:
        page.select_option("#country", value=country_code)
    except Exception:
        # fallback: try setting by label
        try:
            page.select_option("#country", label="India (+91)")
        except Exception:
            pass

    page.fill("#number", phone)

    # Press the same button that triggers sending OTP (or verifying if already sent)
    page.click("#otp_button", timeout=8000)

    # Fill OTP and verify
    page.fill("#code", otp)
    page.click("#otp_button", timeout=8000)

    # optional: wait for login to complete
    # A simple heuristic: the login modal disappears OR we see user menu.
    page.wait_for_timeout(1500)
    return True

def parse_options(block):
    options = []
    opts = block.locator(".option-btn-new").all()

    for idx, opt in enumerate(opts):
        try:
            # Only auto-click first option if it's not already selected
            input_el = opt.locator("input")
            is_disabled = input_el.get_attribute("disabled") is not None
            if idx == 0 and not is_disabled:
                label_el = opt.locator("label")
                label_el.click(timeout=2000)
                opt.page.wait_for_timeout(200)  # let DOM update
                # refresh classes after click
                is_disabled = input_el.get_attribute("disabled") is not None
        except Exception as e:
            print(f"⚠️ Could not click label: {e}")

    # for opt in block.locator(".option-btn-new").all():
    #     # ✅ First, click the input inside this option (simulate user selection)
    #     try:
    #         input_el = opt.locator("input[type='checkbox'], input[type='radio']")
    #         if input_el.count() > 0:
    #             # You can choose specific values to click (1,2,3,4) if needed
    #             val = input_el.get_attribute("value")
    #             if val in ["1", "2", "3", "4"]:
    #                 input_el.click(timeout=2000)
    #                 # give some time for DOM updates
    #                 opt.page.wait_for_timeout(200)
    #     except Exception as e:
    #         print(f"⚠️ Could not click option: {e}")

        # ✅ Now extract text/classes after the click
        try:
            text = opt.locator("label").inner_text().strip()
        except:
            text = ""
            
        classes = opt.get_attribute("class") or ""
        percentage = ""
        if "%" in text:
            # Extract vote percentage from label
            if "(" in text:
                parts = text.split("(")
                text = parts[0].strip()
                percentage = parts[1].replace(")", "").strip()
        if "_2kqr" in classes:
            return text
        else:
            pass
    #     options.append({
    #         "text": text,
    #         "percentage": percentage,
    #         "is_correct": "_2kqr" in classes,
    #         "is_selected": "_34AR" in classes
    #     })
    # return options



def process_math_in_html(html_fragment):
    soup = BeautifulSoup(html_fragment, "html.parser")
    for math_span in soup.select("span.math-tex"):
        script = math_span.find("script", {"type": "math/tex"})
        if script and script.string:
            latex_code = script.string.strip()
            latex_html = f"<p><span class=\"math-tex\">\\({latex_code}\\)</span></p>"
            math_span.replace_with(BeautifulSoup(latex_html, "html.parser"))
        else:
            inner_html = "".join(str(c) for c in math_span.contents).strip()
            latex_html = f"<p><span class=\"math-tex\">\\({inner_html}\\)</span></p>"
            math_span.replace_with(BeautifulSoup(latex_html, "html.parser"))
    inner_html = "".join(str(c) for c in soup.contents).strip()
    if not inner_html.startswith("<p>"):
        inner_html = f"<p>{inner_html}</p>"
    return inner_html

def extract_question_and_options_html(html_content):
    soup = BeautifulSoup(html_content, "html.parser")

    tables = soup.find_all("table")
    if len(tables) >= 2:
        # Two or more tables present: 
        # - First table (or tables before last) part of question
        # - Last table contains options

        # Compose question HTML as everything before last table plus the prior tables except last one
        question_parts = []
        for elem in soup.contents:
            if elem == tables[-1]:
                break
            question_parts.append(str(elem))
        question_html = "".join(question_parts).strip()

        options_table = tables[-1]

        options = []
        for row in options_table.find_all("tr"):
            tds = row.find_all("td")
            # Usually options in 2nd td: idx=1, but to be safe check all tds ignoring label tds
            for idx in range(1, len(tds)):
                opt_html = process_math_in_html(str(tds[idx]))
                options.append({"option": opt_html})

        return question_html, options

    elif len(tables) == 1:
        # Single table present (fallback to existing logic)
        table = tables[0]
        question_html = ""
        for elem in soup.contents:
            if elem == table:
                break
            question_html += str(elem)
        question_html = question_html.strip()

        options = []
        for row in table.find_all("tr"):
            tds = row.find_all("td")
            for idx in [1, 3]:
                if idx < len(tds):
                    opt_html = process_math_in_html(str(tds[idx]))
                    options.append({"option": opt_html})
        return question_html, options

    else:
        # No table: fallback original handling for inline numbered options
        question_parts = []
        options = []
        option_started = False

        for elem in soup.contents:
            text_preview = ""
            if isinstance(elem, NavigableString):
                text_preview = str(elem).strip()
            elif isinstance(elem, Tag):
                text_preview = elem.get_text(strip=True)

            if re.match(r"^\s*1\.", text_preview) or (option_started and re.match(r"^\s*\d+\.", text_preview)):
                option_started = True
                opt_html = process_math_in_html(str(elem))
                options.append({"option": opt_html})
            else:
                if not option_started:
                    question_parts.append(str(elem))
                else:
                    opt_html = process_math_in_html(str(elem))
                    options[-1]["option"] += opt_html

        question_html = "".join(question_parts).strip()
        return question_html, options


def extract_question_and_options(html_content):
    soup = BeautifulSoup(html_content, "html.parser")
    # Remove option tables or elements temporarily or find them
    options = []

    # Try to find a table of options
    table = soup.find("table")
    if table:
        # Extract each option text from table cells by number order
        for row in table.find_all("tr"):
            # Each row has pairs (number cell + option cell)
            cells = row.find_all("td")
            row_options = []
            for cell in cells:
                text = cell.get_text(separator=" ", strip=True)
                row_options.append(text)
            if len(row_options) >= 2:
                # Usually paired as number and option
                options.append(row_options[1])
        # Question text is everything before table
        question_part = soup.get_text(separator="\n").split(table.get_text(separator="\n"))[0].strip()
    else:
        # For inline options, look for lines starting with numbers + dot
        lines = soup.get_text(separator="\n").split("\n")
        question_lines = []
        for line in lines:
            if re.match(r"^\s*\d+\.", line):
                options.append(line.strip())
            else:
                question_lines.append(line.strip())
        question_part = "\n".join(question_lines).strip()

    return question_part, options

def scrape_test(page, test_title, out_dir="tests_data"):

    results = []
    page_index = 1

    # ✅ If modal popup is blocking, close it
    if page.locator("#ouibounce-modal").is_visible():
        try:
            page.locator("#ouibounce-modal button.close-custom.close").click(timeout=2000)
            page.wait_for_timeout(500)  # allow to disappear
            print("✅ Closed ouibounce modal")
        except Exception as e:
            print("⚠️ Modal present but could not close:", e)
    

    while True:
        page.wait_for_selector(".mt-1", timeout=6000)
        blocks = page.locator(".mt-1").all()
        print(f"📄 Page {page_index}: {len(blocks)} questions")

        for idx, block in enumerate(blocks, 1):
            # if idx==2:
            #     break
            # Question text
            try:
                q_text = block.locator("span[id^='questionUXVlc3Rpb246']").inner_text().strip()
                q_html = block.locator("span[id^='questionUXVlc3Rpb246']").inner_html()
                q_text, original_options_text = extract_question_and_options(q_html)
                q_text_html, original_options_html = extract_question_and_options_html(q_html)
            except:
                q_text = block.inner_text().split("\n")[0].strip()
                

            correct_option = parse_options(block)

            explanation = ""
            try:
                explanation = block.locator(".solution-body").inner_text().strip()
            except:
                pass

            results.append({
                "page": page_index,
                "question_number": idx,
                # "question_text": q_text,
                # "option_text":original_options_text,
                "question":q_text_html,
                "options":original_options_html,
                "correct_answer": correct_option,
                # "explanation": explanation
            })

        # Pagination → check if "Next ›" enabled
        next_btn = page.locator(".pagination li a.page-link", has_text="›")
        if next_btn.count() == 0:
            print("Reached last page of questions.")
            break
        parent_classes = next_btn.first.evaluate("el => el.parentElement.className")
        if "disabled" in (parent_classes or ""):
            break

        # Ensure the container exists
        page.wait_for_selector(".container-ques-cont")

        # Capture current page marker (e.g., current active page number)
        current_page_num = page.locator(".pagination li.active").first.inner_text().strip()

        # Click next
        next_btn.first.click()

        # Wait until the active page number changes
        page.wait_for_function(
            """(oldNum) => {
                const active = document.querySelector('.pagination li.active span');
                return active && active.innerText.trim() !== oldNum;
            }""",
            arg=current_page_num,
            timeout=10000
        )


        page_index += 1

    # Save JSON
    os.makedirs(out_dir, exist_ok=True)
    fname = os.path.join(out_dir, f"{test_title.replace(' ', '_')}.json")
    with open(fname, "w", encoding="utf-8") as f:
        json.dump({"test_title": test_title, "questions": results}, f, indent=2, ensure_ascii=False)

    print(f"✅ Saved {len(results)} questions for {test_title} → {fname}")

def collect_cards_on_page(page, page_index, out_dir):
    """
    Read all cards on the current list page. For each, open Practice Mode
    in a new tab, save the landing page HTML, then close the tab.
    """
    page.wait_for_selector(CARD_SELECTOR, timeout=15000)
    cards = page.locator(CARD_SELECTOR)
    n = cards.count()
    results = []

    for i in range(n):
        if page_index==1 and i<=3:
            continue
        card = cards.nth(i)
        title = safe_text(card.locator(TITLE_SELECTOR))

        # Extract question/time meta
        metas = card.locator(META_ROW_SELECTOR)
        q_count = None
        t_minutes = None
        for j in range(metas.count()):
            txt = safe_text(metas.nth(j))
            if "question" in txt.lower():
                m = re.search(r"(\d+)", txt)
                if m:
                    q_count = int(m.group(1))
            if "time" in txt.lower():
                m = re.search(r"(\d+)", txt)
                if m:
                    t_minutes = int(m.group(1))

        # Extract button hrefs
        practice_href = None
        test_href = None
        # pdf_href = None

        links = card.locator("a.btn")
        for k in range(links.count()):
            a = links.nth(k)
            label = safe_text(a).lower()
            href = a.get_attribute("href") or ""
            if "practice mode" in label:
                practice_href = href
            elif "test mode" in label:
                test_href = href
            # elif "download pdf" in label:
            #     pdf_href = href

        # Normalize URLs
        practice_url = urljoin(BASE, practice_href) if practice_href else None
        # test_url = urljoin(BASE, test_href) if test_href else None
        # pdf_url = pdf_href if (pdf_href or "").startswith("http") else (
        #     urljoin(BASE, pdf_href) if pdf_href else None
        # )

        # # Derive fields
        test_key = extract_test_key_from_urls(practice_href, test_href)
        # year = derive_year(title)
        # location = derive_location(title)
        # variant = derive_variant(title)

        # Open Practice Mode in a NEW TAB
        practice_html_path = None
        if practice_url:

            practice_page = page.context.new_page()

            practice_page.goto(practice_url, wait_until="domcontentloaded")
            # practice_page.wait_for_timeout(1500)  # allow client-side rendering
            

            # 4️⃣ Scrape questions inside this test
            scrape_test(practice_page, title)

            content = practice_page.content()

            safe_key = re.sub(
                r"[^a-zA-Z0-9_.-]+",
                "_",
                test_key or title or f"page{page_index}_card{i}",
            )
            practice_dir = os.path.join(out_dir, "practice_pages")
            os.makedirs(practice_dir, exist_ok=True)
            practice_html_path = os.path.join(practice_dir, f"{safe_key}.html")
            with open(practice_html_path, "w", encoding="utf-8") as f:
                f.write(content)

            practice_page.close()

        results.append({
            "title": title,
            # "year": year,
            # "location": location,
            # "variant": variant,
            "question_count": q_count,
            "time_minutes": t_minutes,
            "practice_url": practice_url,
            # "test_url": test_url,
            # "pdf_url": pdf_url,
            # "test_key": test_key,
            "source_page": page_index,
            "practice_page_html_path": practice_html_path,
            "scraped_at": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
        })

    return results



def iterate_pagination_and_collect(page, out_dir):
    """
    Walk through all pages in pagination.
    """
    all_rows = []
    current_index = 1

    while True:
        # Collect on current page
        rows = collect_cards_on_page(page, current_index, out_dir)
        all_rows.extend(rows)

        # Try clicking next page number (current_index + 1)
        next_label = str(current_index + 1)
        next_links = page.locator(PAGINATION_LINKS)
        found_next = False
        for i in range(next_links.count()):
            if safe_text(next_links.nth(i)) == next_label:
                next_links.nth(i).click()
                page.wait_for_load_state("domcontentloaded")
                found_next = True
                current_index += 1
                break

        if not found_next:
            break

    return all_rows
def block_profile_update(route, request):
    if "profileUpdate" in request.url or 'complete_details' in request.url:
        print("Blocked navigation/request to profileUpdate page")
        request.go_back()
        # route.abort()
    else:
        route.continue_()

def block_complete_details_route(route, request):
    if "complete_details" in request.url:
        print("Blocked navigation/request to complete_details page")
        route.abort()
    else:
        route.continue_()

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--headless", type=int, default=1, help="Run browser headless (1) or headed (0)")
    parser.add_argument("--country_code", default="+91", help="Phone country code, default +91")
    parser.add_argument("--out_dir", default="data", help="Output directory for saved HTML/CSV/JSONL")
    args = parser.parse_args()

    os.makedirs(args.out_dir, exist_ok=True)

    print("== NEETPrep login required ==")
    phone = input("Enter phone number (without country code): ").strip()
    if not phone:
        print("No phone provided.")
        sys.exit(1)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=bool(args.headless),args=[
        "--disable-blink-features=AutomationControlled",
        "--disable-dev-shm-usage",
        "--no-sandbox",
    ])

        # browser = p.chromium.launch(
        #     headless=bool(args.headless) is False,   # headed when --headless 0
        #     slow_mo=500,  # 500ms delay between actions (adjust as you like)
        #     devtools=True # opens DevTools in each window (optional)
        # )
        context = browser.new_context()

        # Block CleverTap and other 3rd party junk
        context.route("**clevertap-prod.com/**", lambda route: route.abort())
        context.route("**googletagmanager.com/**", lambda route: route.abort())
        context.route("**google-analytics.com/**", lambda route: route.abort())
        context.route("**/profileUpdate**", block_profile_update)
        
        # # Block the complete_details page navigation or request
        # context.route("**/complete_details**", block_complete_details_route)
        page = context.new_page()

        print("Opening list page...")
        page.goto(LIST_URL, wait_until="domcontentloaded")

        send_otp(page, args.country_code, phone)


        # Some OTP providers block paste; allow masked input if you prefer getpass
        otp = getpass.getpass("Enter OTP (input hidden): ").strip()
        if not otp:
            print("No OTP provided.")
            sys.exit(1)
            

        print("Opening login flow and verifying OTP...")
        login_with_phone_and_otp(page, args.country_code, phone, otp)

        print("Refreshing/going to list page post-login...")
        page.goto(LIST_URL, wait_until="domcontentloaded")

        print("Collecting across pagination...")
        rows = iterate_pagination_and_collect(page, args.out_dir)

        # Save outputs
        stamp = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
        csv_path = os.path.join(args.out_dir, f"neetprep_list_{stamp}.csv")
        jsonl_path = os.path.join(args.out_dir, f"neetprep_list_{stamp}.jsonl")

        # Write CSV
        if rows:
            import csv
            keys = list(rows[0].keys())
            with open(csv_path, "w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=keys)
                writer.writeheader()
                writer.writerows(rows)

            with open(jsonl_path, "w", encoding="utf-8") as f:
                for r in rows:
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")

            print(f"Saved {len(rows)} rows")
            print(f"CSV: {csv_path}")
            print(f"JSONL: {jsonl_path}")
        else:
            print("No rows collected.")

        context.close()
        browser.close()

if __name__ == "__main__":
    main()



