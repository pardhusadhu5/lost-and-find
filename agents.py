"""The four Detective agents. Each is a simple function; app.py runs them in order."""
import os, re, json, urllib.request
from datetime import datetime
from PIL import Image

COLOURS = ["black","white","red","blue","green","grey","gray","brown","silver","gold","pink","yellow","orange","purple"]
BRANDS = ["samsung","apple","iphone","nike","adidas","fossil","casio","titan","skybags","wildcraft","puma","realme","oneplus","boat","hp","dell"]
CATEGORIES = {"wallet":"Wallet","phone":"Mobile Phone","mobile":"Mobile Phone","bag":"Backpack","backpack":"Backpack","watch":"Watch","bottle":"Bottle","laptop":"Laptop","keys":"Keys"}
QUESTIONS = {
 "Wallet": ["What hidden item or card is inside the wallet?","Is there any mark, tear or stitching on it? Describe.","What is the approximate cash or ID inside?"],
 "Mobile Phone": ["What is the lock screen or wallpaper?","Is there a crack, case or sticker? Describe.","What is the phone's storage or model detail?"],
 "Backpack": ["What items are inside the main compartment?","Which zip or pocket has a mark or keychain?","Describe any tag, patch or sticker on it."],
 "Watch": ["What is engraved or written on the back?","Describe the strap condition or scratches.","What is the dial colour and any special feature?"],
}
DEFAULT_Q = ["What special mark is present on your item?","Which sticker or tag is attached to it?","What hidden identifying feature does it have?"]

def gemini(prompt):
    """Ask Gemini. Returns None if no key or the call fails (callers then use local logic)."""
    key = os.getenv("GEMINI_API_KEY")
    if not key: return None
    try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{os.getenv('GEMINI_MODEL','gemini-2.0-flash')}:generateContent?key={key}"
        req = urllib.request.Request(url, json.dumps({"contents":[{"parts":[{"text":prompt}]}]}).encode(), {"Content-Type":"application/json"})
        return json.load(urllib.request.urlopen(req, timeout=10))["candidates"][0]["content"]["parts"][0]["text"]
    except Exception:
        return None

def words(text):
    return set(re.findall(r"[a-z0-9]+", (text or "").lower())) - {"the","a","an","of","near","at","in","on","and","with","is"}

# ---------- Agent 1: Item Analysis ----------
def analyze_item(text):
    """Find category, colour and brand in a description (Gemini first, keywords as fallback)."""
    out = {"category":"","colour":"","brand":""}
    reply = gemini('Return ONLY JSON {"category","colour","brand"} for this lost item: ' + text)
    if reply:
        try: return {**out, **json.loads(re.search(r"\{.*\}", reply, re.S).group())}
        except Exception: pass
    w = words(text)
    out["colour"] = next((c for c in COLOURS if c in w), "")
    out["brand"] = next((b for b in BRANDS if b in w), "")
    out["category"] = next((v for k, v in CATEGORIES.items() if k in w), "")
    return out

# ---------- Agent 2: Matching ----------
def image_similarity(path_a, path_b):
    """Compare two images by average pixel difference on a tiny 16x16 version (0 to 1)."""
    try:
        a = Image.open(path_a).convert("RGB").resize((16, 16)); b = Image.open(path_b).convert("RGB").resize((16, 16))
        diff = sum(abs(x - y) for pa, pb in zip(a.getdata(), b.getdata()) for x, y in zip(pa, pb))
        return 1 - diff / (16 * 16 * 3 * 255)
    except Exception:
        return None  # missing image = unknown, never a match

def jaccard(a, b):
    a, b = words(a), words(b)
    return len(a & b) / len(a | b) if a and b else None

def score_match(lost, found, upload_dir):
    """Weighted score 0-100. Missing factors are skipped and the remaining weights are rescaled."""
    parts, same, diff = {}, [], []
    img = image_similarity(os.path.join(upload_dir, lost["image"] or "x"), os.path.join(upload_dir, found["image"] or "y"))
    parts["Image"] = (25, img)
    parts["Description"] = (25, jaccard(f'{lost["name"]} {lost["description"]} {lost["features"]}', f'{found["name"]} {found["description"]} {found["features"]}'))
    parts["Category"] = (10, 1.0 if lost["category"] == found["category"] else 0.0)
    cb = []
    if lost["colour"] and found["colour"]: cb.append(1.0 if lost["colour"].lower() == found["colour"].lower() else 0.0)
    if lost["brand"] and found["brand"]: cb.append(1.0 if lost["brand"].lower() == found["brand"].lower() else 0.0)
    parts["Colour/Brand"] = (15, sum(cb) / len(cb) if cb else None)
    try:
        days = (datetime.fromisoformat(found["date"]) - datetime.fromisoformat(lost["date"])).days
        parts["Date"] = (10, 0.0 if days < 0 else 1.0 if days <= 1 else 0.7 if days <= 3 else 0.4 if days <= 7 else 0.1)
    except Exception:
        parts["Date"] = (10, None)
    parts["Location"] = (15, jaccard(lost["location"], found["location"]))
    known = {k: v for k, v in parts.items() if v[1] is not None}
    total_w = sum(w for w, _ in known.values())
    score = round(100 * sum(w * v for w, v in known.values()) / total_w) if total_w else 0
    for k, (w, v) in parts.items():
        if v is None: diff.append(f"{k}: not enough information to compare")
        elif v >= 0.6: same.append(f"{k} similar ({round(v*100)}%)")
        else: diff.append(f"{k} different ({round(v*100)}%)")
    label = "High potential match" if score >= 75 else "Possible match" if score >= 50 else "Low similarity"
    why = f"Compared {len(known)} of 6 factors. " + ("Matching: " + ", ".join(same) + ". " if same else "") + ("Not matching/unknown: " + ", ".join(diff) + "." if diff else "")
    return {"score": score, "label": label, "similar": same, "different": diff, "explanation": why + " A score is NOT proof of ownership."}

# ---------- Agent 3: Ownership Verification ----------
def make_questions(category):
    """3-5 questions about hidden details (Gemini first, templates as fallback)."""
    reply = gemini(f"Write 3 short ownership-verification questions for a lost {category}. One per line, no numbering, never reveal answers.")
    lines = [l.strip("-• ").strip() for l in (reply or "").splitlines() if l.strip()]
    return lines[:5] if len(lines) >= 3 else QUESTIONS.get(category, DEFAULT_Q)

def check_answers(answers, truth):
    """Compare claimant answers to the finder's private details. Returns (score, needs_review, note)."""
    truth_words = words(truth)
    scores = [len(words(a) & truth_words) / max(len(words(a)), 1) if a.strip() else 0 for a in answers]
    score = round(100 * sum(scores) / max(len(scores), 1))
    empty = sum(1 for a in answers if len(a.strip()) < 3)
    review = score < 60 or empty > 0
    note = "Answers are consistent with private details." if not review else "Answers are weak, empty or inconsistent. Manual review needed."
    return score, review, note

# ---------- Chat helper (used by Detective AI Chat) ----------
def ask_detective(question, cases):
    q = question.lower()
    if "report" in q: return "Use 'Report Lost' or 'Report Found' in the menu, fill in the details and upload a photo. I investigate automatically after you submit."
    if "match" in q or "found any" in q:
        if not cases: return "I have no cases for you yet. Report an item and I will start investigating."
        return "Your real cases: " + "; ".join(f'Case #{c["id"]} {c["lost"]} vs {c["found"]} = {c["score"]}% ({c["status"]})' for c in cases)
    if "work" in q or "ai" in q: return "I compare image, description, category, colour/brand, date and location with weights 25/25/10/15/10/15. Missing data is skipped, never counted as a match."
    if "after" in q or "next" in q: return "Open the case, start ownership verification, answer the questions, then request recovery. An admin approves the handover."
    return gemini("You are Detective AI for a lost and found site. Answer briefly. Never invent matches. Question: " + question) or "Try asking: how to report, my matches, how AI matching works, or what to do after a match."
