# The Lost & Found Detective
AI-powered lost & found platform (Flask + SQLite). Matching works fully offline; Gemini is optional.

## Setup
    pip install -r requirements.txt
    cp .env.example .env     # optional: add GEMINI_API_KEY
    python app.py            # opens http://127.0.0.1:5000 (demo data loads on first run)

Logins: riya@demo.com / demo123 (owner) · arjun@demo.com / demo123 (finder) · admin@demo.com / admin123

## Demo (black wallet near the library)
1. Login as Riya > Case Board: wallet case (real score from the matching engine) > Open case: evidence comparison.
2. Start ownership verification > answer the questions > (weak answers go to admin review).
3. Request recovery > login as admin > Approve recovery > "CASE CLOSED!". Check Notifications for each user.
Or report your own lost/found pair (different users) and watch a new case appear.

## Structure
`agents.py` four agents (analysis, matching, verification, chat) · `app.py` routes, DB, notification/recovery agent, workflow · `seed.py` demo data.
Scoring weights: image 25, description 25, category 10, colour/brand 15, date 10, location 15. Missing factors are skipped and weights rescaled.
