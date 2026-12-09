"""Demo data. Matches are NOT hardcoded: each report goes through the real investigate() logic."""
import os
from PIL import Image, ImageDraw
from werkzeug.security import generate_password_hash
import app as A

PAIRS = [  # (lost, found)
 (("Black Samsung Wallet","Wallet","black","Samsung","Black leather wallet with student ID card","Small tear near the stitching","2026-12-03","College Library"),
  ("Black Leather Wallet","Wallet","black","","Black wallet with some cards inside, found on a bench","Stitching slightly torn","2026-12-03","College Library Entrance")),
 (("Blue OnePlus Phone","Mobile Phone","blue","OnePlus","Blue phone with cracked screen","Cracked top corner","2026-12-02","Canteen"),
  ("Blue Mobile Phone","Mobile Phone","blue","OnePlus","Blue phone with crack on screen, found near tables","","2026-12-04","Canteen Area")),
 (("Red Backpack","Backpack","red","Skybags","Red backpack with laptop sleeve","Keychain on zip","2026-12-01","Bus Stop"),
  ("Green Backpack","Backpack","green","Wildcraft","Green school bag","","2026-12-06","Main Gate")),
 (("Silver Casio Watch","Watch","silver","Casio","Silver metal watch","Scratch on glass","2026-12-02","Sports Ground"),
  ("Silver Watch","Watch","silver","Casio","Silver wrist watch found on the ground","Small glass scratch","2026-12-03","Sports Ground Gate")),
]
COL = {"black": (30, 30, 30), "blue": (40, 80, 200), "red": (200, 40, 40), "green": (40, 150, 70), "silver": (180, 180, 190)}

def make_image(name, colour):
    fn = f"demo_{name.replace(' ', '_')}.png"
    im = Image.new("RGB", (300, 300), (230, 230, 240)); d = ImageDraw.Draw(im)
    d.rounded_rectangle((60, 90, 240, 210), 20, fill=COL[colour]); d.text((70, 250), name, fill=(40, 40, 60)); im.save(os.path.join(A.UPLOADS, fn)); return fn

def load():
    for n, e, p, adm in [("Admin", "admin@demo.com", "admin123", 1), ("Riya (Owner)", "riya@demo.com", "demo123", 0), ("Arjun (Finder)", "arjun@demo.com", "demo123", 0)]:
        A.run("INSERT INTO users (name,email,password,is_admin) VALUES (?,?,?,?)", (n, e, generate_password_hash(p), adm))
    riya, arjun = A.one("SELECT id FROM users WHERE email='riya@demo.com'")["id"], A.one("SELECT id FROM users WHERE email='arjun@demo.com'")["id"]
    for lost, found in PAIRS:
        for kind, uid, t in (("lost", riya, lost), ("found", arjun, found)):
            f = dict(name=t[0], category=t[1], colour=t[2], brand=t[3], description=t[4], features=t[5], private_detail=t[5] + " " + t[4], date=t[6], location=t[7], time="10:00", contact="demo@demo.com")
            A.investigate(kind, A.add_item(kind, uid, f, make_image(t[0], t[2])))

if __name__ == "__main__":
    A.init_db()
    with A.app.app_context(): load()
