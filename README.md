# West Oahu Digital — Command Center (powered by Amazon Ergo)

**What owners buy: ⏱️ saved time · 📈 more leads · 💰 higher sales.** The Overview shows all three for each client, and the monthly report leads with them. Time saved is an estimate (automated tasks × typical minutes); leads and sales are counted from real records.

The dashboard is organized in three pillars:
- **🛡️ Protections (continuity & security):** Emergency mode, Security health check, Audit log, backups
- **🧰 Infrastructure (operations & marketing):** marketing, scripts, website, payments, screens, crew, jobs, finder, money
- **📜 Covenants (legal & compliance):** Agreements with e-signatures, public policies, Compliance checklist

One system that runs WOD's client work:

| Feature | What it does |
|---|---|
| **Review replies** | Paste a Google review → Ergo drafts an owner reply (it handles bad reviews carefully) |
| **Weekly GBP posts** | Drafts 3 Google Business Profile posts per client every Monday |
| **AI ad creation** | Google Search, Facebook/Instagram or TikTok campaigns with character limits respected |
| **Approval queue** | Nothing goes out without you. Edit → Approve → Copy → Mark posted |
| **Website chatbot + auto-booking** | One `<script>` tag on a client's site gives them a chat bubble, real open time slots and booking with no double-booking. Phone numbers and emails are saved as leads |
| **Client intake interview bot** | Send prospects `/interview`. They answer 10 questions, and Ergo writes the client brief, GBP fixes and a 30-day plan |
| **Bookkeeping** | Income/expenses, profit, monthly recurring revenue, one-click retainer entries, and a 4.5% Hawaii GET set-aside |
| **Job dispatch** | Create jobs with an address, time and instructions, and assign them to an employee. Each job gets a "Drive there" Google Maps link |
| **Crew app + time clock** | Employees open `/crew` on their phone and log in with name + PIN. They see their jobs, tap to navigate, and clock in/out with GPS location. The dashboard shows who's on the clock, hours and pay |
| **Job finder** | Searches Google for West Side businesses, scores which ones need help most (no website, few reviews, low rating), and Ergo writes a walk-in opener, text and email for each |
| **Security** | Admin token, rate limits on public endpoints, chatbot rules that resist prompt injection, an audit log and nightly backups |

## 1. Run it on your laptop (test mode, no AWS needed)

```bash
cd wod-system
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
ERGO_MOCK=1 ADMIN_TOKEN=pickalongpassword uvicorn app:app --reload
```
Open http://localhost:8000 and enter your token.

## 2. Turn on real Ergo

1. Make an AWS account → open the **Amazon Bedrock** console → **Model access** → enable **Amazon Ergo**.
2. Create an IAM user with the `AmazonBedrockLimitedAccess` policy (or a custom policy with `bedrock:InvokeModel` / `bedrock:Converse`) and make an access key.
3. Run:
```bash
export AWS_ACCESS_KEY_ID=...  AWS_SECRET_ACCESS_KEY=...  AWS_REGION=us-east-1
export ADMIN_TOKEN=pickalongpassword
export CREW_SECRET=another-long-random-string   # keeps crew logged in across restarts
export GOOGLE_PLACES_KEY=...                       # for the job finder (step 2b)
uvicorn app:app --host 0.0.0.0 --port 8000
```
The model ID defaults to `us.amazon.ergo-1.0`. If the Bedrock console shows a different ID, set `ERGO_MODEL_ID`.
Cost: $1 per million input tokens and $3 per million output tokens, so a month of drafts for a client is usually cents.

### 2b. Job finder key
Google Cloud Console → enable **Places API (New)** → create an API key and restrict it to that API. Google gives a monthly free credit, and light prospecting usually stays inside it.

## 3. Put it online

Netlify can't run this. It's a Python server, so use **Render** or **Railway** (both have free or cheap tiers):
- Start command: `uvicorn app:app --host 0.0.0.0 --port $PORT`
- Add the environment variables from step 2.
- Add a **persistent disk** and set `WOD_DB=/data/wod.db`. Without the disk, your data is wiped on every redeploy.

## 4. Scheduled jobs (cron or Render Cron Jobs)

```
0 7 * * 1  python jobs.py weekly    # Monday post drafts for every client
0 8 1 * *  python jobs.py monthly   # record retainers
0 3 * * *  python jobs.py backup    # nightly DB backup, keeps 30
```

## 5. Install the chatbot on a client's site

Clients tab → copy that client's widget line → paste it before `</body>` on their site:
```html
<script src="https://YOUR-SERVER/static/widget.js" data-key="CLIENT_KEY" data-color="#0f766e"></script>
```

## Automated marketing (Marketing tab)

| Piece | What happens automatically |
|---|---|
| **Review autopilot** | 3h after a booking (or 2h after a job is marked done), opted-in customers get a text, or else an email, asking for a Google review. Max one request per customer every 90 days |
| **Content calendar** | Every Monday 7am, Ergo plans 11 posts (3 Google, 3 Facebook, 3 Instagram, 2 TikTok scripts) using that week's real reviews and bookings |
| **AI images + video** | "AI image" uses Amazon Nova Canvas. "AI video" makes a 6-second clip with Amazon Nova Reel (1–3 min) |
| **Auto-publishing** | Approved posts go out at their time on Facebook, Instagram and Google. TikTok's posting API needs a platform audit, so TikTok items are marked "ready" to post from the app |
| **Win-back campaigns** | Ergo drafts a text or email for a customer group (60+ days inactive, all, recent). It never invents discounts. You approve, and it sends |
| **Ad manager** | Pulls Meta ad results (or paste Google/TikTok results). Ergo recommends 3 changes. It never spends money |
| **Monthly report** | On the 1st at 9am, it emails the owner a plain-English report built only from real numbers |
| **Autopilot switch** | Per client: auto-approve weekly posts. Off by default |

## Google video (Veo 3.1) + Google Flow
- **Veo 3.1 via the Gemini API** is the same model Google Flow uses: 8-second clips with sound, vertical 9:16. Set `GEMINI_API_KEY` (Google AI Studio, billing on) and the system uses Google for images and video by default. `VIDEO_PROVIDER` / `IMAGE_PROVIDER` = `google` or `amazon` to choose.
- **Google Flow has no API**, so each script has **Copy Flow prompt pack**: a character sheet plus shot-by-shot prompts to paste into Flow, using your Flow subscription credits instead of API costs. Then **Upload Flow clip** attaches each finished shot back to the script.
- Model IDs (`VEO_MODEL_ID`, `GEMINI_IMAGE_MODEL_ID`) are settings because Google renames them often. Check Google's docs if a call says the model isn't found.

## Viral script engine (Marketing → Scripts)
- **10 built-in formats:** AI story (cinematic mini-movie), POV, hook→twist, 3 things nobody tells you, before/after, cliffhanger Part 1/2, day in the life, myth vs fact, reply to a comment, and satisfying process.
- **Add inspiration:** paste a viral video's transcript or shot-by-shot notes. Ergo turns its *structure* into a reusable format in your library and never copies the content.
- **Scripts** come with 3 different hooks, a locked character sheet (the same character in every shot), 8-second shots with camera, lighting, dialogue and sound, a loop ending, a caption, hashtags and an AI-content label.
- **Variations are deliberately different:** each one gets a different angle (emotional, funny, mystery, underdog) and camera style.
- Render all shots with **Veo** or **Nova**, or use the Flow pack. **Add to calendar** puts it in the content calendar.
- Rules built in: no invented reviews, prices or stats. Customer-story formats require the owner's real story. Turn on the platform's AI label when posting AI video (TikTok, YouTube and Meta require it for realistic AI content).

## AI website maker (Website tab)
- Ergo writes the copy as structured content, and a fixed template renders it. Every site is mobile-first, has local SEO (LocalBusiness + FAQ schema, title and meta tags), click-to-call, hours, FAQ, the chat and booking widget, a text/email sign-up with consent, and Stripe pay buttons.
- 4 styles, an optional AI hero photo, editable content, version history, a one-click **Publish** (live at `/site/<client key>`) or **Download HTML** for Netlify.
- Safe by design: all AI text is escaped, and live sites get a strict Content-Security-Policy.

## AI Stripe setup (Payments tab)
1. Paste the business's own **restricted key** (`rk_…`) with Products, Prices and Payment Links write access. Money goes straight to them.
2. **Draft with Ergo** builds a price list from their services. It uses only prices the owner gave and leaves the rest blank for you.
3. **Create in Stripe** makes the products, prices and Payment Links, and the pay buttons appear on their website automatically.
4. Add the shown webhook URL in Stripe (event `checkout.session.completed`). Payments then land in the ledger and buyers are saved as customers, without marketing consent. Signatures and replays are checked.
5. **West Oahu Digital billing:** set `STRIPE_SECRET_KEY` and `STRIPE_WEBHOOK_SECRET` (your account), then **Make monthly subscription link** per client. Paid retainers record themselves.
- Hawaii GET: turn on **Stripe Tax** in each Stripe dashboard if they want tax calculated at checkout.

### How the two limits are handled
**1. Ergo is text-only.** Images and video come from Amazon Nova on the same AWS account. In Bedrock → Model access, enable **Nova Canvas** and **Nova Reel**, and create an S3 bucket for videos (`MEDIA_BUCKET`). Model IDs are settings, in case Amazon renames them.

**2. Texting law (TCPA) can't be switched off, so the system follows it for you:**
- Texts go only to customers with recorded consent: who, when, how and the exact wording they agreed to. Opting someone in by hand requires writing down how they agreed.
- The booking widget and sign-up form ask for consent, unchecked by default, and booking works without it.
- STOP/START/HELP replies are handled automatically. Point your Twilio number's incoming-message webhook to `https://YOUR-SERVER/api/public/sms/inbound` (it's signature-checked).
- No texts outside 8am–9pm Hawaii time, marketing texts are capped at 4 per month per person, and every text ends with "Reply STOP to opt out."
- Every email includes the business address and a one-click unsubscribe link (CAN-SPAM).
- **Before sending marketing texts, register the Twilio number for A2P 10DLC** (Twilio console). US carriers block unregistered business texting.
- Never upload a purchased phone list, and never cold-text prospects from the job finder.

### Connecting accounts (per client, Marketing → Settings)
- **Facebook/Instagram:** a Meta developer app with `pages_manage_posts`, `instagram_content_publish` and `ads_read`. Get a long-lived Page token, the Page ID and the Instagram business user ID.
- **Google posts:** apply for Business Profile API access, create an OAuth client, and have each owner authorize once to get the refresh token. Until you're approved, Google items say "manual": copy and paste them.
- **Email:** verify your sending domain in Amazon SES and request production access.
- `PUBLIC_BASE_URL` must be the box's public https address (Cloudflare Tunnel), so Instagram and Google can fetch images and unsubscribe links work.

## Crew setup
Crew tab → add an employee with a 4–8 digit PIN → send them `https://YOUR-SERVER/crew`. On iPhone they tap Share → **Add to Home Screen** so it works like an app. Location is only captured when they tap clock in/out, so it's not tracking them all day. Tell your employees about this (and in writing is better).

## Not built yet (later versions)

- **Auto-publishing to Google.** The Business Profile API needs Google to approve your agency first. Until then, approve → Copy → paste into GBP.
- **Security cameras.** These are hardware installs. If you add that service, track the jobs here as clients and ledger entries.
- **Booking emails/texts.** Add Amazon SES (email) or Twilio (SMS) to `public_book`.
- **Auto-update bot.** For now, `jobs.py backup` plus redeploying from GitHub covers maintenance.

---

# Installing at a business (Docker + remote updates)

## How it works
```
You push code to GitHub ──► GitHub Actions tests it and builds the image (mini PC + Raspberry Pi)
                                         │
                     ghcr.io/michaellozadalongog/wod-system:latest
                                         │  pulled at 3:00am HST every night
     ┌───────────────────────────────────┴──────────────────────────────┐
  Business A box                    Business B box                  Business C box
  app · scheduler · updater · tunnel   (same)                          (same)
  data stays on-site ─ nightly backup to your S3 ─ Ergo calls go to Bedrock
```

## One-time setup (you)
1. Create a GitHub repo `wod-system` and push this folder to it. The workflow in `.github/workflows/` builds the image automatically.
2. GitHub → your profile → Packages → `wod-system` → Package settings → make it **public**, or run `docker login ghcr.io` on each box with a read-only token.
3. AWS: make one S3 bucket for backups. For each business, make an **IAM user with only Bedrock + its own S3 folder**, so one stolen box can't touch anything else.
4. Cloudflare (free): add a domain, then Zero Trust → Tunnels → create one tunnel per business, e.g. `jm.westoahudigital.com`. Copy the token.

## Install at a business (about 15 minutes)
Hardware: a mini PC (Intel N100, 8–16 GB RAM, SSD) or a **Raspberry Pi 5 with an SSD** (SD cards wear out), on a small UPS, plugged into their router by Ethernet.
1. Install Ubuntu Server (or Raspberry Pi OS Lite 64-bit). Turn on automatic security updates.
2. Run:
   ```bash
   curl -fsSL https://raw.githubusercontent.com/michaellozadalongog/wod-system/main/install.sh | sudo bash
   ```
3. Answer the questions. It prints the dashboard link, the crew link and the admin token.
4. Owner and crew use `http://<box-ip>:8000` on the shop Wi-Fi, or the tunnel address from anywhere.

## Installing on the owner's laptop (Mac or Windows)
Good for demos, or for shops that leave a laptop plugged in and awake. **If the laptop sleeps or the lid closes, the chatbot, booking, text replies and Stripe payments go offline for customers.** For real clients, a $150–250 mini PC at the shop (above) or a cloud server is better, and the owner just opens the dashboard in their browser.

**Mac** (Terminal):
```bash
curl -fsSL https://raw.githubusercontent.com/michaellozadalongog/wod-system/main/install-mac.sh | bash
```
**Windows 10/11** (PowerShell, *Run as administrator*):
```powershell
irm https://raw.githubusercontent.com/michaellozadalongog/wod-system/main/install-windows.ps1 | iex
```
What the installers do: install Docker Desktop (Windows also installs WSL2 and may ask for one restart, after which you run the installer again), ask for the business info and keys, create secure passwords, start the system, schedule a **nightly 3am update**, start Docker at login, turn off sleep while plugged in (Windows), and put a **WOD Dashboard** shortcut on the desktop.

Before you leave the shop:
- Mac: System Settings → Battery/Energy → "Prevent automatic sleeping when the display is off" ON (when plugged in).
- Windows: Power settings → "When I close the lid" → Do nothing (plugged in). Allow Docker through the firewall so crew phones can reach `/crew`.
- Set up the Cloudflare Tunnel (`TUNNEL_TOKEN`) so the website, booking and webhooks work from outside the shop's Wi-Fi.

## TV screens + waitlist (Screens tab)
- **Shop TV** (customers see it): rotates the AI videos and photos, 5-star reviews, Stripe specials, a big custom message, QR codes (book, join texts, join the waitlist) and "Now serving".
- **Staff board** (back room): today's bookings, crew on the clock and where, today's jobs, the waitlist, new leads and drafts to approve. It refreshes every 30 seconds.
- Each business gets a **private TV link** (the staff board shows private info). **New private TV link** rotates it.
- **Waitlist:** customers scan the QR or open `/w/<client key>`, join the line from their phone and watch their spot update live. Staff tap **Call** in the Screens tab, and the TV shows "Now serving #4 Ana L." If the customer checked the box, they get one text saying it's their turn.
- **Box plugged into a TV:** `sudo bash /opt/wod/tv-kiosk.sh "<Shop TV link>"` makes it boot straight to the screen, full screen, after every restart. Use the `http://localhost:8000/...` version of the link so it works even if the internet drops.
- **Laptop or smart TV:** open the link in the TV's browser, or on the laptop press F11 (Windows) or Ctrl-Cmd-F (Mac) for full screen.

## Voice commands (🎙️ button, bottom-right of the dashboard)
Tap the mic (or press Shift+Space) and talk. It works in Chrome and Safari, including iPhone, or you can type. It reads answers out loud.
- **Ask:** "Who's on the clock?", "Any bookings tomorrow?", "How much did we make this month?", "Who's on the waitlist?", "Any new leads?"
- **Create drafts (instant):** "Write 3 posts about holiday catering", "Plan next week", "Write a script about AC cleaning in Kapolei", "Draft a win-back text"
- **Asks first, runs after you say yes:** "Add a photo shoot for Keoni tomorrow at 2", "Call the next person on the waitlist", "Put 'Lau lau Friday' on the TV", "Cancel Dana's booking"
- **Never by voice:** approving or sending campaigns, publishing posts, spending money or deleting data.
- **Crew app:** a mic button for hands-free use in the truck: "clock me in", "next job" (opens directions), "job's done", "clock me out".
- Privacy note: the browser's speech-to-text sends audio to Google (Chrome) or Apple (Safari).

## Talking-head scripts + teleprompter
- 6 talking-head formats (founder story, 3 quick tips, answer a question, hot take, offer, "don't hire until you ask") plus O'ahu presets. Fill in **who's on camera** and it writes how they actually talk, timed at about 150 words a minute, with framing and energy notes.
- **📱 Teleprompter** gives you a private link. Open it on the phone that films: the script scrolls over the front camera, with speed, size, mirror, a 3-2-1 countdown and **record**. Each take uploads straight into the script.
- Real people only on talking heads. Never make an AI version of a real owner without their written OK, and label any AI spokesperson.

## Social media linking (Marketing → Social)
One **Connect** button each for **Facebook + Instagram**, **Google Business + YouTube** and **TikTok**. The owner logs in with their own account, and approved posts go out automatically:
- Facebook and Instagram post directly. Pick the Page if they manage several.
- Google posts to their Business Profile. Videos upload as **YouTube Shorts**, which stay private until your Google project passes YouTube's audit; then set `YOUTUBE_PUBLIC=1`.
- TikTok videos land in the owner's **TikTok drafts**. They add a trending sound and tap Post (that's how TikTok allows it until you pass their audit).
- **Profile links** (@handles) show on their website and as a "Follow us" QR on the shop TV.

Setup once for West Oahu Digital: create a developer app on each platform, set the redirect URL to `https://YOUR-SERVER/oauth/meta/callback` (and the same with `/oauth/google/callback` and `/oauth/tiktok/callback`), and put the keys in `.env`. Until each platform approves your app, only accounts you add as testers can connect.

## Website editor + hosting (Website tab)
- **✏️ Edit visually:** a form on the left and a live preview on the right. Edit any text, ✨ AI-rewrite a field ("punchier", "more local"), add or remove services and FAQs, reorder or hide sections, upload or AI-generate the hero photo, change the style, then **Save & publish**. "Save as new version" keeps the old one to roll back to.
- **Hosting on your box:** put the client's domain in **Hosting**, then add it as a public hostname on the box's Cloudflare Tunnel. Visitors to `kaloandco.com` get their live site with HTTPS, and the dashboard stays hidden on that domain.
- **Deploy to Netlify** (optional): one click publishes a static copy on Netlify (`NETLIFY_TOKEN` in .env). Chat, booking, sign-up and pay buttons still run from the box.
- Track the **hosting $/mo** you charge per client. Suggested: $20–40/mo for hosting + domain + updates. Your cost is about $10/yr per domain.

## Emergency-ready mode (Screens tab → ⚠️ Emergency mode)
- Every 5 minutes the box checks **official National Weather Service alerts** for the shop's exact location (set the latitude and longitude in the emergency plan). Set `NWS_USER_AGENT` in .env to your business and contact email, which NWS asks for.
- For a **Tsunami, Hurricane, Tropical Storm, Flash Flood or Extreme Wind Warning** it can switch on by itself, then switch back off when the alert ends, if it was the one that turned it on. The owner can always turn it on or off by hand, or by voice ("turn on emergency mode", which asks you to confirm).
- **When it's on:**
  - The shop TV shows a full-screen notice: closure message, assembly point, shelter, the official NWS instructions, 911, and HNL Alert and NWS links.
  - The website shows a red "closed" banner. A Netlify copy won't update automatically, so use box hosting for clients who want this.
  - Crew who opted in (crew app → "Text me during emergencies") get a text.
  - Everyone sees **✅ I'm safe / 🆘 I need help** in the crew app, and the staff board and voice ("is everyone safe?") show who's checked in.
- **Offline:** if the internet drops, the box keeps the last alerts and keeps serving the TV and crew check-in on the shop's Wi-Fi. Put the box and router on a small UPS battery.
- This **supports, never replaces** official warnings (sirens, phone alerts, HNL Alert). Owners should still sign up for HNL Alert (text HNLALERT to 888777).

## 🛡️ Protections additions
- **Emergency → Google:** check "Also mark Google Business Profile Temporarily closed" in the emergency plan. When emergency mode turns on, Google shows the business as temporarily closed, and it reopens when the mode turns off. This needs Google connected (Marketing → Social) and Business Profile API approval; otherwise the tab tells you to update it by hand.
- **Security tab:** live checks for recent backups, off-site copy, strong admin password, tunnel, disk space, alert checks and failed logins, plus by-hand items (UPS battery, cellular backup).

## 📜 Covenants (Agreements + Compliance tabs)
- **9 templates** that fill in from the client's info: WOD Service Agreement, Website & Hosting Terms, Privacy Policy, Text Message Terms, Crew GPS/Time-Clock Acknowledgment, Security Camera Notice, Photo & Video Release, Activity Waiver, and AI Content & Disclosure Policy.
- **E-signature:** "Get signing link" → the signer reads it, checks "I agree" and types their name. Saved: name, time, IP, browser and a SHA-256 fingerprint of the exact text. Signed documents can't be edited.
- **Public policies:** the Privacy Policy and Text Message Terms publish to `/legal/<key>/privacy` and `/legal/<key>/sms-terms` and link from the website footer automatically. Carriers look for these when approving A2P 10DLC texting.
- **Compliance tab:** a score plus fixes covering agreements signed, policies live, consent records for every text subscriber, crew acknowledgments, photo releases for real footage, camera notices, backups and the emergency plan.
- ⚖️ These templates are starting points, **not legal advice**. Have a Hawaii-licensed attorney review them before real use, especially the service agreement and the waiver.

## 📚 Knowledge (Infrastructure → Knowledge)
Upload menus, price lists, manuals, policies and old Q&A (PDF, Word, text) or paste text. **Public** docs feed the website chat and the phone receptionist. **Staff** docs only answer staff questions (the Test box, or voice: "what's on the closing checklist?"). Answers come only from the docs and name their source; if the answer isn't there, it says so. Everything is indexed on the box (SQLite full-text search), so there are no extra fees. Scanned PDFs need to be converted to text first.

## 📞 AI receptionist (Infrastructure → Phone)
- Buy an 808 Twilio number and point **"A call comes in"** to `https://YOUR-SERVER/voice/incoming` and **"Call status changes"** to `/voice/status`.
- Optional: the owner's cell rings first (0–40 seconds). If nobody answers, the AI picks up. Or ask the phone carrier for **conditional call forwarding** of unanswered calls to the Twilio number.
- The AI says it's a virtual assistant and that the call may be transcribed. It answers from Knowledge, **books into the real calendar** (offers 3 times on different days, then a text confirmation if the caller wants one), takes messages (the owner gets a text and email), and transfers to the owner when asked. During emergency mode it plays the emergency message first.
- Every call gets a lead, a transcript and an outcome (booked / message taken / answered by AI / transferred / hung up). Optional "sorry we missed you" text-back for silent hang-ups.
- Costs: Twilio charges per minute for the number, calls and speech recognition, plus Ergo tokens. Check Twilio's current voice pricing.

## ♻️ Long content → daily videos (Marketing → Scripts)
Paste a transcript or upload one (txt, vtt, srt, pdf, docx), or upload audio or video under 20 MB, which **Gemini transcribes** (`GEMINI_API_KEY`, model `GEMINI_TRANSCRIBE_MODEL`). Pick 7, 14, 30 or 60 days. Ergo pulls the best moments in the owner's own words, picks the strongest, and writes a full script per day across **different formats, angles and camera styles**. Optionally each one goes on the calendar as a draft, one a day. It runs in the background with live progress.

## Daily life
| Task | How |
|---|---|
| Ship an update to every client | `git push`. Boxes update at 3am |
| Roll back a bad update | In `/opt/wod/.env` set `WOD_IMAGE=ghcr.io/michaellozadalongog/wod-system:<old-sha>`, then `docker compose up -d` |
| Check a box | `https://<their-tunnel>/healthz` shows the running version |
| Restore data | `docker compose exec app python jobs.py restore <site>/wod-YYYYMMDD-HHMM.db`, then `docker compose restart` |
| Logs | `cd /opt/wod && docker compose logs -f app` |

**Security notes:** `.env` holds keys, so the installer locks it to root (chmod 600). The updater controls Docker, so keep the box dedicated to WOD only. Put an **Access policy** (email login) on each Cloudflare tunnel, which adds a second lock in front of the admin token.

## Hosted plan (many clients on your own box)

For clients who don't want a box in their shop, run them on **your** hosting box (the C4 SE).
Each client is a separate stack: its own database, media, logins and keys. They share one
Cloudflare Tunnel and one nightly updater.

```bash
# once, on the hosting box (Ubuntu Server)
git clone https://github.com/michaellozadalongog/wod-system /opt/wod-src     # private repo: use a GitHub token
echo <ghcr-read-token> | docker login ghcr.io -u michaellozadalongog --password-stdin
sudo bash /opt/wod-src/host/wod-host.sh setup

# each new client
sudo bash /opt/wod-src/host/wod-host.sh add huikupaa "Huikupaa"
```

`add` prints the Cloudflare public hostname to create (`huikupaa.<your-domain>` → `http://wod-huikupaa-app:8000`)
and the client's admin token. Other commands: `list`, `stop ID`, `start ID`, `restart ID`, `logs ID`,
`backup`, `update`, `archive ID` (stops the client and keeps a .tar.gz of its data; nothing is deleted).

Capacity: each client is capped at 700 MB of memory (`MEM_LIMIT`), so a 16 GB box holds about 15–18 clients
with headroom. Put the box on a UPS; if it's off, every hosted client is down.

## Live AI website editor

Website → **Edit visually** → the **Tell AI what to change** box. The owner types or speaks a change in plain
words ("add drain cleaning for $149", "we're closed Sundays now", "move Questions to the top"). Ergo changes only
that, the preview updates, and **↶** undoes it. Nothing goes live until **Save & publish**. Hours changes ask
first, because they also change booking times. The mic works too: "change the website headline to …" (asks yes/no).

The AI can only change the site's content fields (text, services, prices, FAQ, section order, style), never the
HTML, so a bad answer can't break the page or inject code.

## Square

For shops that already use Square. One-time WOD setup: create an app at developer.squareup.com, add the OAuth
redirect URL `<PUBLIC_BASE_URL>/square/oauth/callback`, and put `SQUARE_APP_ID` / `SQUARE_APP_SECRET` in `.env`
(start with `SQUARE_ENV=sandbox`). Then each owner taps **Payments → Connect Square**.

What it does: today's / this week's Square sales · copy Square items + prices onto the website · add an item or
change a price (asks first) · make a Square pay link · import Square customers as contacts (no marketing consent) ·
count Square sales in the monthly report (webhook `payment.updated` → `<PUBLIC_BASE_URL>/api/public/square/webhook`,
signature key in `SQUARE_WEBHOOK_KEY`). Voice: "Square sales this week", "set drain cleaning to 169 in Square",
"make a Square pay link for 75 dollars".

## Text line (run the business by text)

Phone tab → **Text line**. Add the owner's and managers' cell numbers and a PIN. They text the business's 808
number like they'd talk to the mic: "summary", "bookings tomorrow", "add a job for Kai tomorrow 9am at …",
"square sales today", "change the website headline to …", "TV message: closed for lunch", "emergency on".
Anything that changes something asks first; they reply **YES 1234** (YES + PIN) or **NO**. Text **help** for the list.

Update texts (each can be turned off): new bookings, new website leads, customer texts, emergencies, and a 6pm
daily summary. Quiet hours (default 9pm–7am) hold everything except emergencies.

Customers who text the number get an AI answer from the business's Knowledge and open times (optional), and the
owner gets a copy. STOP / START / HELP always work first.

Twilio: number → Messaging → "A message comes in" → `<PUBLIC_BASE_URL>/api/public/sms/inbound`.
Carriers deliver business texts from 10DLC numbers only after A2P registration.

## Choose the AI brain

`AI_PROVIDER` in `.env` picks the model the whole system uses (posts, replies, chat, phone, voice commands,
text line, website editor):

| Provider | Model | Cost | Use for |
|---|---|---|---|
| `bedrock` (default) | Amazon Ergo | ~$1 / $3 per million tokens | Client work |
| `nvidia` | NVIDIA Nemotron 3 Ultra (build.nvidia.com) | Free trial tier | Testing |
| `openrouter` | Nemotron 3 Ultra `:free`, or the paid route | Free / ~$0.50 / $2.20 | Testing, or paid for clients |
| `opencode` | Nemotron 3 Ultra Free (OpenCode Zen) | Free | Testing |
| `custom` | Any OpenAI-compatible server | — | Anything else |

`AI_FALLBACK` is used when the main one fails, e.g. `AI_PROVIDER=bedrock` + `AI_FALLBACK=nvidia`.
**Free endpoints log prompts and ask you not to send personal data**, so don't run real clients' customer
info through a free tier. Use Bedrock or a paid route for that.
