"""The Lost & Found Detective - Flask app. Run: python app.py"""
import os, json, sqlite3
from datetime import datetime
from functools import wraps
from flask import Flask, render_template, request, redirect, session, flash, g, jsonify
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
from dotenv import load_dotenv
load_dotenv()
import agents

BASE = os.path.dirname(os.path.abspath(__file__))
UPLOADS = os.path.join(BASE, "static", "uploads")
os.makedirs(UPLOADS, exist_ok=True)
app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY", "dev-secret")
KINDS = {"lost": "lost_items", "found": "found_items"}
ITEM = """(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER REFERENCES users(id), name TEXT, category TEXT, image TEXT,
 description TEXT, colour TEXT, brand TEXT, features TEXT, private_detail TEXT, date TEXT, time TEXT, location TEXT, contact TEXT, created TEXT)"""
SCHEMA = f"""
CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, email TEXT UNIQUE, password TEXT, is_admin INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS lost_items {ITEM};
CREATE TABLE IF NOT EXISTS found_items {ITEM};
CREATE TABLE IF NOT EXISTS investigations (id INTEGER PRIMARY KEY AUTOINCREMENT, lost_id INTEGER REFERENCES lost_items(id), found_id INTEGER REFERENCES found_items(id),
 score INTEGER, label TEXT, status TEXT, evidence TEXT, history TEXT, review_note TEXT, created TEXT);
CREATE TABLE IF NOT EXISTS verification_questions (id INTEGER PRIMARY KEY AUTOINCREMENT, investigation_id INTEGER REFERENCES investigations(id), question TEXT);
CREATE TABLE IF NOT EXISTS verification_answers (id INTEGER PRIMARY KEY AUTOINCREMENT, question_id INTEGER REFERENCES verification_questions(id), user_id INTEGER REFERENCES users(id), answer TEXT);
CREATE TABLE IF NOT EXISTS notifications (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER REFERENCES users(id), message TEXT, link TEXT, is_read INTEGER DEFAULT 0, created TEXT);
CREATE TABLE IF NOT EXISTS recovery_requests (id INTEGER PRIMARY KEY AUTOINCREMENT, investigation_id INTEGER REFERENCES investigations(id), note TEXT, status TEXT DEFAULT 'pending', created TEXT);
"""
NEXT = {"New Case": "Wait for AI analysis", "Investigating": "Low score: keep watching for new reports", "Potential Match": "Owner starts ownership verification",
        "Verification Pending": "Owner answers questions / admin reviews", "Verified": "Owner requests recovery", "Recovery in Progress": "Admin approves handover",
        "Successfully Recovered": "Case closed", "Rejected": "No action"}

def now(): return datetime.now().strftime("%Y-%m-%d %H:%M")
def db():
    if "db" not in g:
        g.db = sqlite3.connect(os.path.join(BASE, "detective.db")); g.db.row_factory = sqlite3.Row; g.db.execute("PRAGMA foreign_keys=ON")
    return g.db
@app.teardown_appcontext
def close_db(e):
    d = g.pop("db", None)
    if d: d.close()
def q(sql, args=()): return db().execute(sql, args).fetchall()
def one(sql, args=()): return db().execute(sql, args).fetchone()
def run(sql, args=()):
    cur = db().execute(sql, args); db().commit(); return cur.lastrowid
def init_db():
    with app.app_context(): db().executescript(SCHEMA)

def login_required(f):
    @wraps(f)
    def w(*a, **k):
        if "uid" not in session: return redirect("/login")
        return f(*a, **k)
    return w
def admin_required(f):
    @wraps(f)
    @login_required
    def w(*a, **k):
        if not session.get("admin"): flash("Admins only.", "danger"); return redirect("/dashboard")
        return f(*a, **k)
    return w
@app.context_processor
def inject():
    unread = one("SELECT COUNT(*) c FROM notifications WHERE user_id=? AND is_read=0", (session["uid"],))["c"] if "uid" in session else 0
    return {"unread": unread}

# ---------- Agent 4: Notification and Recovery helpers ----------
def notify(uid, msg, link=""): run("INSERT INTO notifications (user_id,message,link,created) VALUES (?,?,?,?)", (uid, msg, link, now()))
def log(inv, text):
    row = one("SELECT history FROM investigations WHERE id=?", (inv,)); hist = json.loads(row["history"] or "[]"); hist.append([now(), text])
    run("UPDATE investigations SET history=? WHERE id=?", (json.dumps(hist), inv))
def set_status(inv, status, note):
    run("UPDATE investigations SET status=? WHERE id=?", (status, inv)); log(inv, note)
def priority(c):
    pts = c["score"] + {"Verified": 30, "Recovery in Progress": 30, "Verification Pending": 20}.get(c["status"], 0)
    return "High" if pts >= 85 else "Medium" if pts >= 55 else "Low"
def case_rows(where="", args=()):
    rows = q(f"""SELECT i.*, l.name lost, f.name found, l.user_id lost_uid, f.user_id found_uid, l.image limg, f.image fimg FROM investigations i
                 JOIN lost_items l ON l.id=i.lost_id JOIN found_items f ON f.id=i.found_id {where} ORDER BY i.score DESC""", args)
    return [{**dict(r), "priority": priority(r), "next": NEXT[r["status"]]} for r in rows]

# ---------- Sequential workflow: Analysis -> Matching -> Case Board -> Notification ----------
def investigate(kind, item_id):
    new = dict(one(f"SELECT * FROM {KINDS[kind]} WHERE id=?", (item_id,)))
    other = "found" if kind == "lost" else "lost"
    for o in q(f"SELECT * FROM {KINDS[other]} WHERE user_id != ?", (new["user_id"],)):
        lost, found = (new, dict(o)) if kind == "lost" else (dict(o), new)
        if one("SELECT 1 FROM investigations WHERE lost_id=? AND found_id=?", (lost["id"], found["id"])): continue
        res = agents.score_match(lost, found, UPLOADS)
        if res["score"] < 35: continue
        status = "Potential Match" if res["score"] >= 50 else "Investigating"
        inv = run("INSERT INTO investigations (lost_id,found_id,score,label,status,evidence,history,created) VALUES (?,?,?,?,?,?,?,?)",
                  (lost["id"], found["id"], res["score"], res["label"], status, json.dumps(res), "[]", now()))
        log(inv, "Report Submitted"); log(inv, "AI Analysis completed"); log(inv, f"{res['label']} found ({res['score']}%)")
        for uid in (lost["user_id"], found["user_id"]):
            notify(uid, f"Case #{inv}: {res['label']} for '{lost['name']}' ({res['score']}%)", f"/case/{inv}")

def save_image(f):
    if not f or not f.filename: return ""
    if f.filename.rsplit(".", 1)[-1].lower() not in ("png", "jpg", "jpeg", "gif", "webp"): return None
    name = datetime.now().strftime("%Y%m%d%H%M%S_") + secure_filename(f.filename); f.save(os.path.join(UPLOADS, name)); return name

def add_item(kind, uid, form, image):
    text = f'{form["name"]} {form["description"]} {form.get("features","")}'
    ai = agents.analyze_item(text)  # Agent 1
    return run(f"""INSERT INTO {KINDS[kind]} (user_id,name,category,image,description,colour,brand,features,private_detail,date,time,location,contact,created)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
               (uid, form["name"].strip(), form.get("category") or ai["category"], image, form["description"].strip(), form.get("colour") or ai["colour"],
                form.get("brand") or ai["brand"], form.get("features", ""), form.get("private_detail", ""), form["date"], form.get("time", ""),
                form["location"].strip(), form.get("contact", ""), now()))

# ---------- Pages ----------
@app.route("/")
def index(): return render_template("index.html")

@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        n, e, p = request.form["name"].strip(), request.form["email"].strip().lower(), request.form["password"]
        if not n or "@" not in e or len(p) < 6: flash("Enter a name, valid email and password (6+ chars).", "danger")
        elif one("SELECT 1 FROM users WHERE email=?", (e,)): flash("Email already registered.", "danger")
        else:
            run("INSERT INTO users (name,email,password) VALUES (?,?,?)", (n, e, generate_password_hash(p))); flash("Registered! Please login.", "success"); return redirect("/login")
    return render_template("auth.html", mode="register")

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        u = one("SELECT * FROM users WHERE email=?", (request.form["email"].strip().lower(),))
        if u and check_password_hash(u["password"], request.form["password"]):
            session.update(uid=u["id"], name=u["name"], admin=bool(u["is_admin"])); return redirect("/dashboard")
        flash("Wrong email or password.", "danger")
    return render_template("auth.html", mode="login")

@app.route("/logout")
def logout(): session.clear(); return redirect("/")

@app.route("/dashboard")
@login_required
def dashboard():
    uid = session["uid"]
    mine = case_rows("WHERE l.user_id=? OR f.user_id=?", (uid, uid))
    return render_template("dashboard.html", cases=mine[:4], lost=q("SELECT * FROM lost_items WHERE user_id=?", (uid,)), found=q("SELECT * FROM found_items WHERE user_id=?", (uid,)))

@app.route("/report/<kind>", methods=["GET", "POST"])
@login_required
def report(kind):
    if kind not in KINDS: return redirect("/dashboard")
    if request.method == "POST":
        f = request.form
        if not f.get("name", "").strip() or not f.get("description", "").strip() or not f.get("date") or not f.get("location", "").strip():
            flash("Name, description, date and location are required.", "danger")
        else:
            img = save_image(request.files.get("image"))
            if img is None: flash("Image must be png/jpg/gif/webp.", "danger")
            else:
                item_id = add_item(kind, session["uid"], f, img); investigate(kind, item_id)
                flash("Report saved. Detective AI has investigated existing reports!", "success"); return redirect("/matches")
    return render_template("report.html", kind=kind)

@app.route("/explore/<kind>")
@login_required
def explore(kind):
    if kind not in KINDS: return redirect("/dashboard")
    s = request.args.get("s", "").lower()
    items = [i for i in q(f"SELECT * FROM {KINDS[kind]} ORDER BY id DESC") if s in f'{i["name"]} {i["category"]} {i["location"]} {i["colour"]}'.lower()]
    return render_template("explore.html", kind=kind, items=items, s=s)

@app.route("/matches")
@login_required
def matches():
    uid = session["uid"]
    rows = case_rows() if session.get("admin") else case_rows("WHERE l.user_id=? OR f.user_id=?", (uid, uid))
    groups = {"High potential match": [], "Possible match": [], "Low similarity": []}
    for r in rows: groups[r["label"]].append(r)
    return render_template("cases.html", title="AI Detective Match Center", groups=groups)

@app.route("/cases")
@login_required
def cases():
    uid = session["uid"]
    rows = case_rows() if session.get("admin") else case_rows("WHERE l.user_id=? OR f.user_id=?", (uid, uid))
    order = {"High": 0, "Medium": 1, "Low": 2}; rows.sort(key=lambda r: order[r["priority"]])
    return render_template("cases.html", title="Detective Case Board", groups={"My Investigation Cases (by priority)": rows})

@app.route("/recovery")
@login_required
def recovery():
    uid = session["uid"]
    rows = [c for c in (case_rows() if session.get("admin") else case_rows("WHERE l.user_id=? OR f.user_id=?", (uid, uid))) if c["status"] in ("Verified", "Recovery in Progress", "Successfully Recovered")]
    return render_template("cases.html", title="Recovery Tracking", groups={"Recovery cases": rows})

def load_case(cid):
    rows = case_rows("WHERE i.id=?", (cid,))
    if not rows: return None
    c = rows[0]
    if not session.get("admin") and session["uid"] not in (c["lost_uid"], c["found_uid"]): return None
    return c

@app.route("/case/<int:cid>")
@login_required
def case(cid):
    c = load_case(cid)
    if not c: flash("Case not found.", "danger"); return redirect("/cases")
    lost = one("SELECT * FROM lost_items WHERE id=?", (c["lost_id"],)); found = one("SELECT * FROM found_items WHERE id=?", (c["found_id"],))
    qs = q("SELECT * FROM verification_questions WHERE investigation_id=?", (cid,))
    answered = bool(qs) and one("SELECT 1 FROM verification_answers WHERE question_id=?", (qs[0]["id"],))
    rec = one("SELECT * FROM recovery_requests WHERE investigation_id=?", (cid,))
    # Private details are never sent to the page; only the item owner sees their own lost-item details.
    return render_template("case.html", c=c, ev=json.loads(c["evidence"]), hist=json.loads(c["history"]), lost=lost, found=found, qs=qs, answered=answered, rec=rec,
                           is_owner=session["uid"] == c["lost_uid"])

@app.route("/case/<int:cid>/start", methods=["POST"])
@login_required
def start_verification(cid):
    c = load_case(cid)
    if not c or session["uid"] != c["lost_uid"] or c["status"] != "Potential Match": return redirect("/cases")
    cat = one("SELECT category FROM lost_items WHERE id=?", (c["lost_id"],))["category"]
    for text in agents.make_questions(cat): run("INSERT INTO verification_questions (investigation_id,question) VALUES (?,?)", (cid, text))
    set_status(cid, "Verification Pending", "Verification Requested"); notify(c["found_uid"], f"Case #{cid}: ownership verification started", f"/case/{cid}")
    return redirect(f"/case/{cid}")

@app.route("/case/<int:cid>/verify", methods=["POST"])
@login_required
def verify(cid):
    c = load_case(cid)
    if not c or session["uid"] != c["lost_uid"] or c["status"] != "Verification Pending": return redirect("/cases")
    qs = q("SELECT * FROM verification_questions WHERE investigation_id=?", (cid,)); answers = [request.form.get(f"a{x['id']}", "") for x in qs]
    for x, a in zip(qs, answers): run("INSERT INTO verification_answers (question_id,user_id,answer) VALUES (?,?,?)", (x["id"], session["uid"], a))
    truth = one("SELECT description||' '||features||' '||private_detail t FROM found_items WHERE id=?", (c["found_id"],))["t"]  # private, stays on server
    score, review, note = agents.check_answers(answers, truth)
    run("UPDATE investigations SET review_note=? WHERE id=?", (f"Verification score {score}%. {note}", cid))
    if review: log(cid, f"Answers scored {score}%: flagged for manual review"); notify_admins(f"Case #{cid} needs manual review", cid)
    else: set_status(cid, "Verified", f"Ownership Verified (answers scored {score}%)"); notify(c["lost_uid"], f"Case #{cid}: ownership verified. You can request recovery.", f"/case/{cid}")
    flash("Answers submitted.", "success"); return redirect(f"/case/{cid}")

def notify_admins(msg, cid):
    for a in q("SELECT id FROM users WHERE is_admin=1"): notify(a["id"], msg, f"/case/{cid}")

@app.route("/case/<int:cid>/recover", methods=["POST"])
@login_required
def recover(cid):
    c = load_case(cid)
    if not c or session["uid"] != c["lost_uid"] or c["status"] != "Verified": return redirect("/cases")
    run("INSERT INTO recovery_requests (investigation_id,note,created) VALUES (?,?,?)", (cid, request.form.get("note", "")[:300], now()))
    set_status(cid, "Recovery in Progress", "Recovery Requested"); notify(c["found_uid"], f"Case #{cid}: owner requested handover", f"/case/{cid}"); notify_admins(f"Case #{cid}: recovery needs approval", cid)
    return redirect(f"/case/{cid}")

@app.route("/admin/case/<int:cid>/<action>", methods=["POST"])
@admin_required
def admin_action(cid, action):
    c = load_case(cid)
    if not c: return redirect("/admin")
    if action == "verify" and c["status"] == "Verification Pending": set_status(cid, "Verified", "Ownership Verified by admin")
    elif action == "reject": set_status(cid, "Rejected", "Rejected by admin")
    elif action == "approve" and c["status"] == "Recovery in Progress":
        run("UPDATE recovery_requests SET status='approved' WHERE investigation_id=?", (cid,)); set_status(cid, "Successfully Recovered", "Recovery Approved, Case Closed")
    else: return redirect("/admin")
    for uid in (c["lost_uid"], c["found_uid"]): notify(uid, f"Case #{cid} update: {action} done by admin", f"/case/{cid}")
    return redirect("/admin")

@app.route("/notifications")
@login_required
def notifications():
    rows = q("SELECT * FROM notifications WHERE user_id=? ORDER BY id DESC", (session["uid"],))
    run("UPDATE notifications SET is_read=1 WHERE user_id=?", (session["uid"],))
    return render_template("notifications.html", rows=rows)

@app.route("/chat", methods=["GET", "POST"])
@login_required
def chat():
    if request.method == "POST":
        mine = case_rows("WHERE l.user_id=? OR f.user_id=?", (session["uid"], session["uid"]))
        return jsonify(answer=agents.ask_detective(request.json.get("q", ""), mine))
    return render_template("chat.html")

@app.route("/admin")
@admin_required
def admin():
    count = lambda t, w="": one(f"SELECT COUNT(*) c FROM {t} {w}")["c"]
    stats = {"Users": count("users"), "Lost items": count("lost_items"), "Found items": count("found_items"), "Potential matches": count("investigations", "WHERE score>=50"),
             "Pending verification": count("investigations", "WHERE status IN ('Verification Pending','Recovery in Progress')"), "Recovered": count("investigations", "WHERE status='Successfully Recovered'")}
    places = {}
    for t in KINDS.values():
        for r in q(f"SELECT location FROM {t}"): places[r["location"].title()] = places.get(r["location"].title(), 0) + 1
    return render_template("admin.html", stats=stats, places=sorted(places.items(), key=lambda x: -x[1]), users=q("SELECT * FROM users"), cases=case_rows(),
                           lost=q("SELECT * FROM lost_items"), found=q("SELECT * FROM found_items"))

@app.route("/admin/delete/<kind>/<int:iid>", methods=["POST"])
@admin_required
def delete_report(kind, iid):
    if kind in KINDS:
        col = "lost_id" if kind == "lost" else "found_id"
        run(f"DELETE FROM investigations WHERE {col}=?", (iid,)); run(f"DELETE FROM {KINDS[kind]} WHERE id=?", (iid,))
    return redirect("/admin")

if __name__ == "__main__":
    init_db()
    with app.app_context():
        if not one("SELECT 1 FROM users"):
            import seed; seed.load()
    app.run(debug=True)
