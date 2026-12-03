"""Loads a made-up demo business into the real system so you can show it live.
   ERGO_MOCK=1 ADMIN_TOKEN=demo WOD_DB=demo.db python seed_demo.py && ERGO_MOCK=1 ADMIN_TOKEN=demo WOD_DB=demo.db uvicorn app:app
"""
import json, secrets
import db
import crew  # creates crew tables

db.init()
cid = db.run("INSERT INTO clients(name,industry,city,phone,services,faq,monthly_fee,public_key,hours) VALUES(?,?,?,?,?,?,?,?,?)", (
    "Kalo & Co. Plate Lunch (demo)", "Plate lunch restaurant", "Kapolei", "(808) 555-0142",
    "Plate lunches, catering for 10-100 people",
    "Open Mon-Sat 10am-8pm, closed Sunday. Catering needs 3 days notice. Free parking. Lau lau on Fridays.",
    150, secrets.token_urlsafe(10), json.dumps({d: ["10:00", "20:00"] for d in ["mon", "tue", "wed", "thu", "fri", "sat"]})))
db.run("INSERT INTO reviews(client_id,author,rating,text,draft) VALUES(?,?,?,?,?)", (cid, "Keoni M.", 5,
       "Best kalua pig in Kapolei!", "Mahalo Keoni! So happy the kalua pig hit the spot. Come see us again soon!"))
db.run("INSERT INTO reviews(client_id,author,rating,text,draft) VALUES(?,?,?,?,?)", (cid, "Dana R.", 2,
       "Waited 25 minutes at lunch rush.", "Dana, we're sorry about the wait. Please call the shop so we can make it right."))
db.run("INSERT INTO posts(client_id,topic,draft) VALUES(?,?,?)", (cid, "Holiday catering",
       "Holiday party coming up? Kalo & Co. caters for 10 to 100 people on the West Side. Order 3 days ahead."))
eid = db.run("INSERT INTO employees(name,phone,pin_hash,hourly_rate) VALUES(?,?,?,?)", ("Keoni", "", crew.hash_pin("1234"), 20))
db.run("INSERT INTO jobs(client_id,title,address,employee_id,date,start_time) VALUES(?,?,?,?,date('now','localtime'),?)",
       (cid, "Install chat widget + photos", "Kapolei Commons, Kapolei, HI", eid, "09:00"))
for kind, amt, cat in [("income", 18420, "sales"), ("expense", 9310, "supplies & payroll")]:
    db.run("INSERT INTO ledger(client_id,kind,amount,category) VALUES(?,?,?,?)", (cid, kind, amt, cat))
print("Demo loaded. Crew login: Keoni / PIN 1234")
