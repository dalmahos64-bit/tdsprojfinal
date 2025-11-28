# app.py
from flask import Flask, request, jsonify
from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError
import requests
import json
import time
import os
import traceback
from bs4 import BeautifulSoup
from openai import OpenAI
from typing import Optional, Tuple, Dict, Any, List

# ===== CONFIG =====
SECRET = "sohamumeshlad"
EMAIL = "23f2003561@ds.study.iitm.ac.in"
MAX_QUIZ_DURATION = 180
SMART_RETRY_WINDOW_SECONDS = 10
SUBMIT_ENDPOINT_FALLBACK = "https://tds-llm-analysis.s-anand.net/submit"

# ===== OPENAI CONFIG =====
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
if not OPENAI_API_KEY:
    print("ERROR: OPENAI_API_KEY is missing!")
else:
    print("DEBUG: OPENAI_API_KEY is set!")

client = OpenAI(api_key=OPENAI_API_KEY)

app = Flask(__name__)

# ===== Helper utils =====
def now_ts(): return time.time()
def elapsed_secs(start): return now_ts() - start
def remaining_secs(start): return max(0.0, MAX_QUIZ_DURATION - elapsed_secs(start))
def safe_json(resp):
    try:
        return resp.json()
    except Exception:
        return {"raw_text": resp.text}

# ===== HTML parsing =====
def extract_quiz_data_from_html(html: str) -> Tuple[List[str], Optional[str]]:
    try:
        soup = BeautifulSoup(html, "html.parser")
        pre = soup.find("pre")
        if not pre:
            return ["Unknown question"], None
        payload = json.loads(pre.get_text())
        questions = payload.get("questions", ["Unknown question"])
        url = payload.get("url")
        return questions, url
    except Exception:
        return ["Unknown question"], None

# ===== LLM =====
def generate_answer_with_llm(question: str, page_html_snippet=None, attempt=0) -> str:
    try:
        prompt = f"Answer concisely:\n{question}\n"
        if page_html_snippet:
            print("[DEBUG] HTML snippet (first 300 chars):")
            print(page_html_snippet[:300])  # Debug: show first 300 chars
            prompt += "\nHTML snippet:\n" + page_html_snippet[:2000]

        print(f"[DEBUG] Calling OpenAI LLM for attempt {attempt+1}...")
        resp = client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[{"role": "user", "content": prompt}],
            temperature=0.0 if attempt == 0 else 0.7,
            max_tokens=300,
        )
        answer = resp.choices[0].message["content"].strip()
        print(f"[DEBUG] Generated answer: {answer}")
        return answer

    except Exception as e:
        print("LLM error:", e)
        return "I don't know."

# ===== Submit helper =====
def post_submission(submit_url: str, quiz_page_url: str, answer: str):
    payload = {
        "email": EMAIL,
        "secret": SECRET,
        "url": quiz_page_url,
        "answer": answer
    }
    try:
        resp = requests.post(submit_url, json=payload, timeout=10)
        result = safe_json(resp)
        result.setdefault("raw_response_text", resp.text)
        return result
    except Exception as e:
        return {"error": str(e), "trace": traceback.format_exc()}

# ===== main solver =====
def solve_quiz_url_loop(initial_url: str, start_time: float):
    log = []
    current_url = initial_url

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            while current_url and elapsed_secs(start_time) < MAX_QUIZ_DURATION:
                entry = {"task_url": current_url, "started_at": now_ts(), "actions": []}
                print(f"[VISIT] {current_url}")

                # Load page
                html = ""
                try:
                    page = browser.new_page()
                    page.route("**/*",
                        lambda route: route.abort()
                        if route.request.resource_type in ["image", "font"]
                        else route.continue_()
                    )
                    page.goto(current_url, timeout=15000)
                    page.wait_for_selector("body", timeout=7000)
                    html = page.content()
                    page.close()
                except Exception as e:
                    print("[Playwright error]", e)

                questions, submit_url_from_page = extract_quiz_data_from_html(html)
                submit_url = submit_url_from_page or SUBMIT_ENDPOINT_FALLBACK

                question = questions[0]

                attempt = 0
                next_url_from_server = None
                answered_correctly = False

                while attempt < 2 and elapsed_secs(start_time) < MAX_QUIZ_DURATION:
                    ans = generate_answer_with_llm(question, html, attempt)
                    submit_res = post_submission(submit_url, current_url, ans)
                    entry["actions"].append({
                        "attempt": attempt + 1,
                        "generated_answer": ans,
                        "submission_result": submit_res
                    })

                    correct = submit_res.get("correct")
                    next_url_from_server = submit_res.get("url")

                    if correct is True:
                        answered_correctly = True
                        break

                    if attempt == 0 and elapsed_secs(start_time) < SMART_RETRY_WINDOW_SECONDS:
                        attempt += 1
                        continue
                    break

                entry["answered_correctly"] = answered_correctly
                entry["next_url_from_server"] = next_url_from_server
                log.append(entry)

                current_url = next_url_from_server

        finally:
            browser.close()

    return log

# ===== Routes =====
@app.route("/submit-answer", methods=["POST"])
def submit_answer_local():
    data = request.get_json(force=True)
    print("Received submission:", data)
    
    # Mark correct if answer matches expected
    correct_answers = {
        "What is 2 + 2?": "4",
        "What is the capital of France?": "Paris"
    }
    question = data.get("url_question", "")  # optional, you can pass question in payload
    answer = data.get("answer", "")
    
    # Simple correctness check
    correct = False
    for q, a in correct_answers.items():
        if answer.strip().lower() == a.lower():
            correct = True
            break
    
    return jsonify({
        "correct": correct,
        "url": None  # no next URL for local test
    })

@app.route("/", methods=["GET"])
def root():
    return jsonify({"status": "running", "message": "Quiz solver API online. Use /solve-quiz to POST JSON."})

@app.route("/solve-quiz", methods=["GET"])
def solve_get():
    return "POST {email,secret,url} to solve quiz"

@app.route("/solve-quiz", methods=["POST"])
def solve_post():
    data = request.get_json()
    if not data:
        return jsonify({"error": "Invalid JSON"}), 400

    if data.get("secret") != SECRET:
        return jsonify({"error": "Forbidden"}), 403

    quiz_url = data.get("url")
    if not quiz_url:
        return jsonify({"error": "Missing url"}), 400

    global EMAIL
    EMAIL = data.get("email") or EMAIL

    start = now_ts()
    try:
        results = solve_quiz_url_loop(quiz_url, start)
    except Exception as e:
        return jsonify({"error": "internal error", "trace": str(e)}), 500

    return jsonify({
        "status": "complete",
        "started_at": start,
        "ended_at": now_ts(),
        "elapsed": elapsed_secs(start),
        "results": results
    })


if __name__ == "__main__":
    port = int(os.getenv("PORT", "7860"))  # default 7860 for HF
    app.run(host="0.0.0.0", port=port)
