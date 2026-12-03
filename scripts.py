"""Viral script engine.

- A library of proven short-form formats (AI story, POV, hook→twist, cliffhanger series...).
- 'Inspiration': paste a viral video's transcript/description and Ergo turns its structure into
  a reusable format for your library (the content itself is never copied).
- Scripts come out scene-by-scene, each scene a ready-to-render 8-second Veo prompt with a
  locked character sheet so the same character looks the same in every shot.
- Render scenes with Veo/Nova, or export a Google Flow prompt pack and upload the clips back.
- Variations are deliberately different (hook, angle, camera, motion), never near-duplicates.
"""
import json

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

import db
import ergo
import media

router = APIRouter()

db.conn().executescript("""
CREATE TABLE IF NOT EXISTS formats(
  id INTEGER PRIMARY KEY, name TEXT, best_for TEXT, beats TEXT, rules TEXT, length TEXT,
  source TEXT, builtin INTEGER DEFAULT 0, created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS scripts(
  id INTEGER PRIMARY KEY, client_id INTEGER, format_id INTEGER, topic TEXT, platform TEXT,
  data TEXT, status TEXT DEFAULT 'draft', created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS script_scenes(
  id INTEGER PRIMARY KEY, script_id INTEGER, n INTEGER, provider TEXT, job TEXT, media_url TEXT,
  status TEXT, note TEXT, UNIQUE(script_id, n));
""")

TALKING = [
    ("Talking head: founder story", "Owners building trust: why they started, what they care about",
     "1) Hook line to camera (a surprising fact or confession). 2) The moment they decided to start. 3) The hard part. "
     "4) What makes the business different now. 5) Warm invite / CTA.",
     "Spoken like a real conversation, short sentences. B-roll of the shop every 3-5s while the story continues.", "5 beats, 35-50s"),
    ("Talking head: 3 quick tips", "Experts: mechanics, cleaners, realtors, trainers, dentists",
     "1) Hook: 'If you ___, stop scrolling.' 2) Tip 1 with a quick demo cutaway. 3) Tip 2. 4) Tip 3 (best one). 5) 'Follow for more' / CTA.",
     "Each tip under 2 sentences. On-screen numbers 1-2-3. Only true, practical tips.", "5 beats, 30-45s"),
    ("Talking head: answer a question", "Turn real customer questions into videos",
     "1) Read the real question on screen and out loud. 2) Straight answer in one sentence. 3) Why / example. 4) Invite more questions.",
     "Only real questions the owner provides or common ones they confirm.", "4 beats, 20-35s"),
    ("Talking head: hot take", "Personality-driven engagement",
     "1) Bold opinion in the first 2 seconds. 2) The reason. 3) A story that proves it. 4) Ask viewers if they agree.",
     "Opinion must be the owner's real view, respectful, and about the industry, not attacking a named competitor.", "4 beats, 20-35s"),
    ("Talking head: offer / announcement", "Specials, new services, events, openings",
     "1) Hook with the news. 2) What it is + who it's for. 3) The details (only real prices/dates). 4) Clear CTA with deadline if real.",
     "Never invent a discount or deadline.", "4 beats, 15-30s"),
    ("Talking head: don't hire until you ask", "Contractors and services: build trust before the sale",
     "1) 'Don't hire a ___ in Hawaii until you ask these 3 questions.' 2) Q1 + why. 3) Q2. 4) Q3. 5) 'We'll answer all three, call us.'",
     "Questions must be genuinely useful, not scare tactics.", "5 beats, 35-50s"),
]
BUILTIN = TALKING + [
    ("AI mechanism → real before/after", "Products and services with a visible result: hair, skin, detailing, cleaning, repairs, lawn, food",
     "1) 0-5s: hyper-real AI macro shot of HOW the product/service works (drop hits the surface, spreads, reacts, absorbs) "
     "with one curiosity caption pinned on screen ('How the viral ___ actually works 😳'). 2) Hard cut at ~5s to a real, "
     "raw selfie-style clip captioned '4 weeks ago 🥀': bad lighting, worried face, hand showing the problem. "
     "3) Hard cut at ~10s to a real clip captioned 'Current day 🥴': better lighting, confident angle, hand revealing the result. "
     "Trending sound, no talking. ~15s total so it loops into the satisfying AI shot.",
     "Only beat 1 is AI; beats 2-3 MUST be real, unedited footage of real results (never AI-faked before/afters). "
     "Captions: one short line per beat, centered, white, one emoji. The AI shot sells curiosity, the real shots sell trust. "
     "Contrast lighting and mood between 'before' and 'after'. Label the AI part; add #ad if it's sponsored; no medical or "
     "guaranteed-results claims.", "3 beats, ~15s"),
    ("AI story (cinematic mini-movie)", "Brand stories, origin stories, AI-made channels",
     "1) Frame 1 must be a striking image or line that raises a question. 2) Setup: who the character is and what they want (one scene). "
     "3) Problem/obstacle. 4) Turning point. 5) Payoff with emotion. 6) Final shot mirrors the first so it loops.",
     "Every scene is one 8-second shot. Repeat the exact character sheet in every visual prompt. Spoken lines short (under 20 words per scene). "
     "No narration of what we can already see.", "4-6 scenes, 32-48s"),
    ("POV", "Relatable moments from the customer's or worker's side",
     "1) On-screen 'POV: you…' setup in the first frame. 2) The situation escalates. 3) Punchline or wholesome reveal.",
     "Camera is the viewer's eyes. Keep it real and specific to the local area.", "2-3 scenes, 10-20s"),
    ("Hook → twist", "Surprising facts, behind-the-scenes",
     "1) 'I thought ___ until ___' hook. 2) Expectation shown. 3) Twist revealed. 4) One-line takeaway.",
     "Reveal the twist after 60% of the runtime, not before.", "3 scenes, 15-25s"),
    ("3 things nobody tells you", "Tips, insider knowledge, education",
     "1) Hook naming the topic and promising #3 is the best. 2) Tip 1. 3) Tip 2. 4) Tip 3 (strongest). 5) Quick CTA.",
     "Each tip is one scene with a visual demo, not talking heads only.", "4-5 scenes, 25-40s"),
    ("Before / after transformation", "Cleaning, detailing, landscaping, hair, renovation, food",
     "1) Ugliest 'before' first with a question on screen. 2) Fast process montage. 3) Slow reveal of the 'after'. 4) Side by side.",
     "Only show real before/afters from the business; AI may only be used for stylized intros.", "3-4 scenes, 15-30s"),
    ("Storytime cliffhanger (Part 1/2)", "Series that bring viewers back",
     "1) Hook with the most dramatic moment. 2) Rewind: how it started. 3) Build tension. 4) Cut at the peak with 'Part 2 tomorrow'.",
     "Part 2 must open by replaying the cliffhanger in 1 second.", "3-4 scenes, 30-45s"),
    ("Day in the life (fast cuts)", "Showing the people behind the business",
     "1) Alarm or first moment of the day. 2) 6-10 quick cuts of real work. 3) Best moment of the day. 4) End-of-day line.",
     "Cuts every 1-2 seconds; time stamps on screen.", "4 scenes, 20-30s"),
    ("Myth vs fact", "Clearing up misconceptions in the industry",
     "1) 'Stop believing this' hook. 2) Myth shown. 3) Fact proven visually. 4) Repeat once more. 5) CTA.",
     "Facts must be true. No made-up statistics.", "3-5 scenes, 20-35s"),
    ("Reply to a comment", "Engagement, answering real customer questions",
     "1) Show the real comment on screen. 2) Answer by showing, not telling. 3) Invite the next question.",
     "Only use real comments.", "2-3 scenes, 15-30s"),
    ("Satisfying process", "Food prep, crafting, cleaning, making things",
     "1) Close-up of the most satisfying moment first. 2) The process step by step with crisp sound. 3) Finished product hero shot.",
     "Sound design matters more than words. Minimal talking.", "3 scenes, 10-20s"),
]
for f in BUILTIN:
    if not db.row("SELECT id FROM formats WHERE builtin=1 AND name=?", (f[0],)):
        db.run("INSERT INTO formats(name,best_for,beats,rules,length,source,builtin) VALUES(?,?,?,?,?,?,1)", (*f, "WOD library"))


OAHU_PRESETS = [
    # ---- AI mechanism → real before/after (Michael's proven format) ----
    {"format": "AI mechanism → real before/after", "industry": "AC cleaning", "topic": "AC coil cleaning in humid Hawaii: AI shot of foam melting black mold off the coils, then the real dirty coil and the real clean one",
     "hook": "What's actually inside your AC in Hawaii 😳", "before": "Before 🥀", "after": "After 🥶"},
    {"format": "AI mechanism → real before/after", "industry": "Solar panel cleaning", "topic": "Solar panel cleaning on the West Side: AI shot of salt spray and dust blocking a solar cell, then washed clean and glowing; real hazy panels then real clean panels",
     "hook": "Why your solar panels make less money in Kapolei 😳", "before": "6 months of salt air 🥀", "after": "Same day 🤑"},
    {"format": "AI mechanism → real before/after", "industry": "Termite & pest control", "topic": "Termite treatment: AI shot of termite tunnels inside a wood beam with treatment foam flowing through, then real damage and the real treated area",
     "hook": "How termites are eating your house right now 😳", "before": "Found this 🥀", "after": "Handled 😮‍💨"},
    {"format": "AI mechanism → real before/after", "industry": "Auto detailing", "topic": "Ceramic coating vs red dirt: AI shot of red dirt grinding into clear coat then coating beading water; real dirty truck after a Waianae dirt road, then real glossy truck",
     "hook": "How red dirt actually ruins your paint 😳", "before": "Weekend in Waianae 🥀", "after": "Current day 🥴"},
    {"format": "AI mechanism → real before/after", "industry": "Pressure washing", "topic": "Driveway/lanai pressure washing: AI shot of mildew roots in concrete pores blasted out by a water jet; real black lanai, then half-and-half pass and full reveal",
     "hook": "What's actually growing on your driveway 😳", "before": "Before 🥀", "after": "20 minutes later 🥴"},
    {"format": "AI mechanism → real before/after", "industry": "Barbershop", "topic": "The perfect fade: AI slow-motion macro of clipper blades blending 0 to 2; real grown-out customer walking in, then fresh fade in the mirror",
     "hook": "How a perfect fade actually works 😳", "before": "Walked in like 🥀", "after": "Walked out like 😮‍💨"},

    # ---- Talking heads ----
    {"format": "Talking head: founder story", "industry": "Plate lunch spot", "topic": "Why the owner opened a plate lunch spot in Kapolei and what keeps them going",
     "hook": "I almost didn't open this place", "before": "", "after": ""},
    {"format": "Talking head: don't hire until you ask", "industry": "Contractor", "topic": "Don't hire a contractor in Hawaii until you ask these 3 questions (license, permits, timeline)",
     "hook": "Don't hire a contractor in Hawaii until you ask this", "before": "", "after": ""},
    {"format": "Talking head: 3 quick tips", "industry": "Mechanic", "topic": "3 things to check on your car before a long drive to the North Shore",
     "hook": "Driving to the North Shore this weekend? Watch this first", "before": "", "after": ""},
    {"format": "Talking head: answer a question", "industry": "Realtor", "topic": "Answering: is leasehold a bad deal on Oahu? (only facts the realtor confirms)",
     "hook": "Is leasehold a bad deal? Let me explain", "before": "", "after": ""},
    {"format": "Talking head: hot take", "industry": "Gym", "topic": "Hot take: you don't need a gym membership to start, you need a schedule",
     "hook": "Unpopular opinion from a gym owner", "before": "", "after": ""},
    # ---- AI story (cinematic mini-movie) ----
    {"format": "AI story (cinematic mini-movie)", "industry": "Plate lunch spot", "topic": "Fictional auntie who almost closed her Kapolei plate lunch shop, until her grandson posts one video and a line forms out the door",
     "hook": "She almost locked the doors for good", "before": "", "after": ""},
    {"format": "AI story (cinematic mini-movie)", "industry": "Fishing charter", "topic": "Fictional young Waianae captain inherits his grandpa's old boat and takes his first charter out at sunrise",
     "hook": "His grandpa's boat hadn't left the harbor in 10 years", "before": "", "after": ""},
    {"format": "AI story (cinematic mini-movie)", "industry": "Gym", "topic": "Fictional Ewa Beach dad who couldn't carry his kid up the stairs starts at the local gym; 6-shot journey to carrying her on his shoulders at the beach",
     "hook": "He got winded carrying his daughter up 12 stairs", "before": "", "after": ""},
    # ---- POV ----
    {"format": "POV", "industry": "Shave ice stand", "topic": "POV: it's 92 degrees in Ewa Beach and you finally make it to the front of the shave ice line",
     "hook": "POV: it's 92° in Ewa and you're next in line", "before": "", "after": ""},
    {"format": "POV", "industry": "Mechanic", "topic": "POV: your check engine light comes on during H-1 traffic and you call the shop that actually picks up",
     "hook": "POV: check engine light on the H-1 at 4:30pm", "before": "", "after": ""},
    {"format": "POV", "industry": "Tattoo shop", "topic": "POV: you finally get the Polynesian piece you've been planning for 3 years",
     "hook": "POV: 3 years of planning, 1 session", "before": "", "after": ""},
    # ---- Hook → twist ----
    {"format": "Hook → twist", "industry": "Roofing", "topic": "I thought the leak was from the roof... it was the solar panel mounting bolts",
     "hook": "I thought the roof was leaking until…", "before": "", "after": ""},
    {"format": "Hook → twist", "industry": "Bakery", "topic": "Customers think our bestseller is the malasada... the real one sells out before 7am",
     "hook": "Everyone orders the wrong thing here", "before": "", "after": ""},
    # ---- 3 things nobody tells you ----
    {"format": "3 things nobody tells you", "industry": "Real estate agent", "topic": "3 things nobody tells you about buying a house in Kapolei (HOA, leasehold vs fee simple, flood zones)",
     "hook": "3 things nobody tells you about buying in Kapolei", "before": "", "after": ""},
    {"format": "3 things nobody tells you", "industry": "Car rental / dealer", "topic": "3 things nobody tells you about owning a car on Oahu (salt air rust, safety check timing, parking)",
     "hook": "3 things nobody tells you about cars on Oahu", "before": "", "after": ""},
    {"format": "3 things nobody tells you", "industry": "Landscaping", "topic": "3 things nobody tells you about keeping a lawn green on the dry West Side",
     "hook": "Why your West Side lawn is always brown", "before": "", "after": ""},
    # ---- Before / after transformation ----
    {"format": "Before / after transformation", "industry": "Landscaping", "topic": "Overgrown Makakilo backyard to clean yard in one day, real job footage",
     "hook": "They hadn't seen their backyard in 2 years", "before": "", "after": ""},
    {"format": "Before / after transformation", "industry": "Nail salon", "topic": "Plain nails to custom tropical set, real client, sped-up process",
     "hook": "She said 'surprise me'", "before": "", "after": ""},
    # ---- Storytime cliffhanger ----
    {"format": "Storytime cliffhanger (Part 1/2)", "industry": "Towing", "topic": "The craziest tow call we got at 2am in Waianae (real story from the owner)",
     "hook": "2am call. Waianae. You won't believe where the car was", "before": "", "after": ""},
    {"format": "Storytime cliffhanger (Part 1/2)", "industry": "Moving company", "topic": "The heaviest thing we ever moved up a Makakilo hill (real story from the owner)",
     "hook": "The client said 'it's not that heavy'…", "before": "", "after": ""},
    # ---- Day in the life ----
    {"format": "Day in the life (fast cuts)", "industry": "Food truck", "topic": "Day in the life of a Kapolei food truck: 4am prep to sold out by 1pm",
     "hook": "4:00am, Kapolei", "before": "", "after": ""},
    {"format": "Day in the life (fast cuts)", "industry": "Plumber", "topic": "A day in the life of a West Side plumber: 5 calls, 1 disaster",
     "hook": "Call #1 of 5 today", "before": "", "after": ""},
    # ---- Myth vs fact ----
    {"format": "Myth vs fact", "industry": "Dentist", "topic": "Myths about kids' teeth parents in Hawaii still believe (only facts the dentist confirms)",
     "hook": "Stop believing this about your kid's teeth", "before": "", "after": ""},
    {"format": "Myth vs fact", "industry": "Window tint", "topic": "Myths about window tint laws and heat in Hawaii (only facts the shop confirms)",
     "hook": "Darker tint doesn't mean cooler", "before": "", "after": ""},
    # ---- Reply to a comment ----
    {"format": "Reply to a comment", "industry": "Any shop", "topic": "Answer a real customer comment asking about price or wait time, by showing it",
     "hook": "Replying to a real comment", "before": "", "after": ""},
    # ---- Satisfying process ----
    {"format": "Satisfying process", "industry": "Poke shop", "topic": "Cubing fresh ahi and building a poke bowl, crisp knife and ice sounds",
     "hook": "The sound of fresh ahi", "before": "", "after": ""},
    {"format": "Satisfying process", "industry": "Auto detailing", "topic": "Foam cannon on a red-dirt-covered truck, slow-motion rinse",
     "hook": "Red dirt doesn't stand a chance", "before": "", "after": ""},
]


@router.get("/api/presets")
def presets():
    return OAHU_PRESETS


def admin_dep(request: Request):
    from app import admin
    admin(request.headers.get("authorization", ""))


def _json(raw, opener="{"):
    closer = "}" if opener == "{" else "]"
    try:
        return json.loads(raw[raw.index(opener): raw.rindex(closer) + 1])
    except ValueError:
        return None


# ---------------- formats & inspiration ----------------
@router.get("/api/formats", dependencies=[Depends(admin_dep)])
def list_formats():
    return db.rows("SELECT * FROM formats ORDER BY builtin, CASE WHEN builtin=0 THEN -id ELSE id END")


class InspirationIn(BaseModel):
    text: str = Field(min_length=20, description="Transcript, description or shot-by-shot notes of a viral video")
    link: str = ""
    name: str = ""
    views: str = ""


@router.post("/api/formats/from-inspiration", dependencies=[Depends(admin_dep)])
def from_inspiration(i: InspirationIn):
    raw = ergo.once(
        "You are a short-form video strategist. You reverse-engineer WHY a video worked, as a reusable structure. "
        "Never copy its words, characters or specific story: extract the pattern only.",
        f"Viral video notes{(' (' + i.views + ' views)') if i.views else ''}:\n{i.text[:6000]}\n\n"
        'Reply with ONLY JSON: {"name": "short format name", "best_for": "...", '
        '"beats": "numbered beats with timing", "rules": "hook technique, pacing, retention tricks, what makes it loop or get shared", '
        '"length": "scenes and seconds"}', max_tokens=1200, temperature=0.4)
    f = _json(raw) or {"name": i.name or "Inspiration format", "best_for": "", "beats": raw, "rules": "", "length": ""}
    fid = db.run("INSERT INTO formats(name,best_for,beats,rules,length,source) VALUES(?,?,?,?,?,?)",
                 (i.name or f.get("name"), f.get("best_for", ""), f.get("beats", ""), f.get("rules", ""), f.get("length", ""),
                  i.link or "pasted inspiration"))
    return db.row("SELECT * FROM formats WHERE id=?", (fid,))


@router.delete("/api/formats/{fid}", dependencies=[Depends(admin_dep)])
def delete_format(fid: int):
    db.run("DELETE FROM formats WHERE id=? AND builtin=0", (fid,))
    return {"ok": True}


# ---------------- scripts ----------------
class ScriptReq(BaseModel):
    format_id: int
    topic: str = Field(min_length=3)
    platform: str = Field("TikTok / Reels / Shorts")
    variations: int = Field(2, ge=1, le=3)
    real_story: str = Field("", description="Real details from the owner. Required for customer stories")
    speaker: str = Field("", description="Who talks on camera, e.g. 'Auntie Lani, the owner'")


SCHEMA = ('{"title":"...","hooks":[{"on_screen":"...","spoken":"...","visual":"..."}],'
          '"character_sheet":"exact look of each recurring character (age, face, hair, clothes, colors) or empty",'
          '"scenes":[{"n":1,"seconds":8,"source":"ai or real (real = must be filmed for real, e.g. genuine before/after)","visual_prompt":"Veo-ready: subject + action + setting + camera move + lens + lighting + mood, '
          'includes the character sheet word for word","dialogue":"spoken line or voiceover","on_screen_text":"...","sound":"music/sfx"}],'
          '"loop_ending":"how the last frame connects to the first","cta":"...","caption":"...","hashtags":["..."],'
          '"ai_disclosure":"label to use if any scene is AI-generated"}')
ANGLES = ["emotional and cinematic", "funny and fast-paced", "mysterious, curiosity-driven", "inspirational underdog"]
CAMERAS = ["slow dolly-ins and close-ups", "handheld documentary style", "drone and wide establishing shots, then tight cuts"]


def write_script(c, fmt, req, k):
    from app import BRAND, profile
    raw = ergo.once(
        BRAND + "\n" + profile(c) +
        "\nYou write viral short-form video scripts. The first 2 seconds decide everything. Write for sound-off viewers too "
        "(on-screen text carries the story). Be specific to West O'ahu and this business. Never invent reviews, prices, "
        "statistics or customer stories; if a real story isn't provided, make the characters clearly fictional.",
        f"FORMAT: {fmt['name']}\nBEATS: {fmt['beats']}\nRULES: {fmt['rules']}\nLENGTH: {fmt['length']}\n"
        f"TOPIC: {req.topic}\nPLATFORM: {req.platform}\n"
        f"{('REAL STORY FROM THE OWNER (use only these facts): ' + req.real_story) if req.real_story else ''}\n"
        f"This is variation {k + 1}: make it {ANGLES[k % len(ANGLES)]}, filmed with {CAMERAS[k % len(CAMERAS)]}. "
        "It must use a different hook, angle and motion from other variations.\n"
        + (f"TALKING HEAD: a real person ({req.speaker or 'the owner'}) speaks to camera. Each scene is ONE spoken beat (3-8s). "
           "Put the exact words to say in 'dialogue' (natural, how a local owner actually talks, ~150 words per minute total). "
           "Scenes where they speak are source 'real' with visual_prompt = framing + energy direction (e.g. 'chest-up, leaning in, smile'). "
           "Add optional b-roll cutaways as extra notes in on_screen_text or as source 'ai' scenes. Never invent credentials. "
           if fmt["name"].startswith("Talking head") else "Each scene is ONE 8-second shot. ") +
        f"Give 3 hooks that are different from each other.\nReply with ONLY JSON in this shape: {SCHEMA}",
        max_tokens=3500, temperature=0.85)
    data = _json(raw) or {"title": req.topic, "hooks": [], "character_sheet": "", "loop_ending": "", "cta": "", "caption": "",
                          "hashtags": [], "ai_disclosure": "Made with AI",
                          "scenes": [{"n": 1, "seconds": 8, "visual_prompt": raw[:1500], "dialogue": "", "on_screen_text": "", "sound": ""}]}
    data["angle"] = ANGLES[k % len(ANGLES)]
    return db.run("INSERT INTO scripts(client_id,format_id,topic,platform,data) VALUES(?,?,?,?,?)",
                  (c["id"], fmt["id"], req.topic, req.platform, json.dumps(data)))


@router.post("/api/clients/{cid}/scripts", dependencies=[Depends(admin_dep)])
def new_scripts(cid: int, req: ScriptReq):
    c = db.row("SELECT * FROM clients WHERE id=?", (cid,))
    fmt = db.row("SELECT * FROM formats WHERE id=?", (req.format_id,))
    if not c or not fmt:
        raise HTTPException(404, "Client or format not found")
    if "customer" in fmt["name"].lower() and not req.real_story.strip():
        raise HTTPException(400, "Customer stories need the real story from the owner")
    return [get_script(write_script(c, fmt, req, k)) for k in range(req.variations)]


@router.get("/api/clients/{cid}/scripts", dependencies=[Depends(admin_dep)])
def list_scripts(cid: int):
    return [get_script(r["id"]) for r in db.rows("SELECT id FROM scripts WHERE client_id=? ORDER BY id DESC LIMIT 30", (cid,))]


@router.get("/api/scripts/{sid}", dependencies=[Depends(admin_dep)])
def get_script(sid: int):
    s = db.row("SELECT s.*, f.name AS format FROM scripts s LEFT JOIN formats f ON f.id=s.format_id WHERE s.id=?", (sid,))
    if not s:
        raise HTTPException(404)
    s["data"] = json.loads(s["data"])
    s["scenes_media"] = {r["n"]: r for r in db.rows("SELECT * FROM script_scenes WHERE script_id=?", (sid,))}
    return s


class SceneEdit(BaseModel):
    data: dict


@router.put("/api/scripts/{sid}", dependencies=[Depends(admin_dep)])
def edit_script(sid: int, e: SceneEdit):
    db.run("UPDATE scripts SET data=? WHERE id=?", (json.dumps(e.data), sid))
    return get_script(sid)


def scene_prompt(d, sc):
    sheet = d.get("character_sheet", "")
    p = sc.get("visual_prompt", "")
    if sheet and sheet[:40] not in p:
        p = f"{p}\nCharacters: {sheet}"
    if sc.get("dialogue"):
        p += f'\nDialogue/voiceover: "{sc["dialogue"]}"'
    if sc.get("sound"):
        p += f"\nAudio: {sc['sound']}"
    return p + "\nVertical 9:16, no on-screen text or subtitles."


class RenderReq(BaseModel):
    provider: str = Field("", pattern="^(|google|amazon)$")
    scenes: list[int] = []


@router.post("/api/scripts/{sid}/render", dependencies=[Depends(admin_dep)])
def render(sid: int, r: RenderReq):
    s = get_script(sid)
    out = []
    for sc in s["data"].get("scenes", []):
        n = sc.get("n")
        if (r.scenes and n not in r.scenes) or sc.get("source") == "real":
            continue
        try:
            job = media.start_video(scene_prompt(s["data"], sc), r.provider)
            db.run("INSERT OR REPLACE INTO script_scenes(script_id,n,provider,job,status) VALUES(?,?,?,?,?)",
                   (sid, n, r.provider or media.VIDEO_PROVIDER, job, "rendering"))
            out.append(n)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(502, f"Scene {n}: {e}")
    db.run("UPDATE scripts SET status='rendering' WHERE id=?", (sid,))
    poll_scenes()
    return get_script(sid)


def poll_scenes():
    for row in db.rows("SELECT * FROM script_scenes WHERE status='rendering'"):
        try:
            state, val = media.video_status(row["job"])
        except Exception as e:  # noqa: BLE001
            state, val = "failed", str(e)
        if state == "done":
            db.run("UPDATE script_scenes SET status='done', media_url=? WHERE id=?", (val, row["id"]))
        elif state == "failed":
            db.run("UPDATE script_scenes SET status='failed', note=? WHERE id=?", (str(val)[:300], row["id"]))


@router.post("/api/scripts/{sid}/scenes/{n}/upload", dependencies=[Depends(admin_dep)])
async def upload_scene(sid: int, n: int, file: UploadFile = File(...)):
    """Upload a clip made in Google Flow (or filmed for real) for this scene."""
    data = await file.read()
    if len(data) > 300 * 1024 * 1024:
        raise HTTPException(413, "Max 300 MB")
    try:
        url = media.save_upload(data, file.filename or "clip.mp4")
    except ValueError as e:
        raise HTTPException(400, str(e))
    db.run("INSERT OR REPLACE INTO script_scenes(script_id,n,provider,media_url,status) VALUES(?,?,?,?,?)",
           (sid, n, "upload", url, "done"))
    return get_script(sid)


@router.get("/api/scripts/{sid}/flow-pack", dependencies=[Depends(admin_dep)], response_class=PlainTextResponse)
def flow_pack(sid: int):
    """Paste-ready prompts for Google Flow (uses your Flow subscription credits instead of API costs)."""
    s = get_script(sid)
    d = s["data"]
    lines = [f"GOOGLE FLOW PROMPT PACK: {d.get('title', s['topic'])}", f"Format: {s['format']} · Angle: {d.get('angle', '')}", ""]
    if d.get("character_sheet"):
        lines += ["CHARACTER SHEET (make one image of each character first, then add it as an Ingredient to every shot):",
                  d["character_sheet"], ""]
    for sc in d.get("scenes", []):
        if sc.get("source") == "real":
            lines += [f"SHOT {sc.get('n')} ({sc.get('seconds', 8)}s): FILM THIS FOR REAL, don't generate it",
                      sc.get("visual_prompt", ""), f"Caption: {sc.get('on_screen_text', '')}", ""]
            continue
        lines += [f"SHOT {sc.get('n')} ({sc.get('seconds', 8)}s)", scene_prompt(d, sc), ""]
    lines += ["IN FLOW: New project → add character Ingredients → paste each shot as its own clip (Veo, 9:16) → "
              "use Extend or Jump to for continuity → arrange in Scenebuilder → export → upload each clip back to this script.",
              "", f"ON-SCREEN TEXT (add in CapCut/TikTok): " + " | ".join(sc.get("on_screen_text", "") for sc in d.get("scenes", [])),
              f"CAPTION: {d.get('caption', '')} {' '.join(d.get('hashtags', []))}",
              f"AI LABEL: turn on the platform's AI-generated content label ({d.get('ai_disclosure', 'Made with AI')})."]
    return "\n".join(lines)


@router.post("/api/scripts/{sid}/to-calendar", dependencies=[Depends(admin_dep)])
def to_calendar(sid: int, channel: str = "tiktok", when: str = ""):
    from datetime import datetime, timedelta
    s = get_script(sid)
    d = s["data"]
    clip = next((m["media_url"] for _, m in sorted(s["scenes_media"].items()) if m.get("media_url")), None)
    when = when or (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d 17:30")
    text = f"{d.get('caption', '')}\n{' '.join(d.get('hashtags', []))}".strip()
    if channel == "tiktok":
        hook = (d.get("hooks") or [{}])[0]
        text = f"HOOK: {hook.get('on_screen', '')}\n\n{text}\n\nScript #{sid}: open it for the full shot list."
    cid = db.run("INSERT INTO content(client_id,channel,text,visual_prompt,media_url,scheduled_at,status) VALUES(?,?,?,?,?,?,?)",
                 (s["client_id"], channel, text, (d.get("scenes") or [{}])[0].get("visual_prompt", ""), clip, when, "draft"))
    db.run("UPDATE scripts SET status='scheduled' WHERE id=?", (sid,))
    return {"content_id": cid}


# ---------------- teleprompter (record on the phone, lands in the script) ----------------
import hashlib as _h
import hmac as _hm


def _ptok(sid):
    from app import ADMIN_TOKEN
    import os as _os
    key = (_os.getenv("CREW_SECRET") or ADMIN_TOKEN).encode()
    return f"{sid}.{_hm.new(key, f'p{sid}'.encode(), _h.sha256).hexdigest()[:24]}"


def _psid(token):
    try:
        sid = int(token.split(".")[0])
    except ValueError:
        raise HTTPException(404)
    if not _hm.compare_digest(_ptok(sid), token):
        raise HTTPException(404)
    return sid


@router.get("/api/scripts/{sid}/prompter-link", dependencies=[Depends(admin_dep)])
def prompter_link(sid: int, request: Request):
    import os as _os
    get_script(sid)
    base = _os.getenv("PUBLIC_BASE_URL", "").rstrip("/") or str(request.base_url).rstrip("/")
    return {"url": f"{base}/p/{_ptok(sid)}"}


@router.get("/p/{token}")
def prompter_page(token: str):
    from fastapi.responses import FileResponse
    _psid(token)
    return FileResponse("static/prompter.html")


@router.get("/api/prompter/{token}")
def prompter_data(token: str):
    s = get_script(_psid(token))
    d = s["data"]
    hook = (d.get("hooks") or [{}])[0]
    lines = []
    if hook.get("spoken"):
        lines.append({"text": hook["spoken"], "cue": "HOOK: " + (hook.get("on_screen") or "")})
    for sc in d.get("scenes", []):
        if sc.get("dialogue"):
            lines.append({"text": sc["dialogue"], "cue": sc.get("visual_prompt", "")[:120]})
    words = sum(len(x["text"].split()) for x in lines)
    return {"title": d.get("title") or s["topic"], "lines": lines, "words": words, "seconds": round(words / 2.5)}


@router.post("/api/prompter/{token}/upload")
async def prompter_upload(token: str, file: UploadFile = File(...)):
    sid = _psid(token)
    data = await file.read()
    if len(data) > 300 * 1024 * 1024:
        raise HTTPException(413, "Max 300 MB")
    name = file.filename or "take.mp4"
    if not name.lower().endswith((".mp4", ".mov", ".webm")):
        name = "take.webm" if "webm" in (file.content_type or "") else "take.mp4"
    try:
        url = media.save_upload(data, name)
    except ValueError as e:
        raise HTTPException(400, str(e))
    low = db.row("SELECT MIN(n) m FROM script_scenes WHERE script_id=? AND n<=0", (sid,))["m"]
    take = 0 if low is None else low - 1
    db.run("INSERT INTO script_scenes(script_id,n,provider,media_url,status,note) VALUES(?,?,?,?,?,?)",
           (sid, take, "teleprompter", url, "done", "talking-head take"))
    db.audit("prompter.take", sid)
    return {"ok": True, "take": -take + 1}
