# Deploying KhabarNazar

This guide is for a teammate who has never deployed anything. Every command is for
**PowerShell on Windows**, run from the repository folder (`KhabarNazar_Frontend`) unless a step
says otherwise.

## How it fits together

```
iPhone (home-screen app) / any browser / Android APK
        │  HTTPS
        ▼
EAS Hosting: web build, https://khabarnazar.expo.app (owner azeem177)
        │  API calls, URL baked in at build time (EXPO_PUBLIC_API_URL)
        ▼
Modal: FastAPI backend + all AI models, CPU only
        https://azmkh--khabarnazar-web.us-east.modal.run
        ├── Volume khabarnazar-models  XLM-R checkpoints, CLIP/DINOv2 (Hugging Face cache), EasyOCR
        ├── Volume khabarnazar-data    uploads, heatmaps, LIME images
        └── Secret khabarnazar-env     DATABASE_URL, MIGRATION_DATABASE_URL, JWT_SECRET, CORS_*
        │  SQL over TLS
        ▼
Neon: PostgreSQL (project crimson-mud-09205509, AWS us-east-1)
```

The Android APK talks to Modal directly. Native apps are not affected by CORS.

## Measured numbers (2026-12-07, 4 CPU cores, 8 GiB)

| What | Time |
|---|---|
| Cold start: API answering, database connected | ~11 s |
| Cold start: every model loaded (`/health` → `models.ready: true`) | ~72 s |
| Urdu headline (XLM-R base) | 1.8 s |
| Roman Urdu headline (XLM-R large, 12 highlight words) | 5.7–6.0 s |
| Long Urdu article (TF-IDF) | 2.0 s |
| Image with text (OCR + text + detector + Grad-CAM) | 7.2 s |
| Image without text (detector + Grad-CAM) | 14.4 s |
| LIME | 25 s |
| Container memory after text, image and LIME checks | ~8.0 GB, of which ~5.7 GB is cached model files |

## Costs and limits

- **Modal:** the Starter plan includes a $30/month credit. 4 cores + 8 GiB costs about
  **$0.25 per hour** while a container runs. With scale-to-zero, a container runs only while it
  serves requests, plus 15 idle minutes. Two hours of use a day is about **$17/month**. Warm mode
  (`demo_day.ps1 on`) costs the same $0.25/hour all day, used or not: about $6/day. Turn it off
  after the demo.
- **Neon free plan:** 0.5 GB storage per project. Compute pauses after 5 idle minutes and wakes
  on the next query in about a second. The backend's connection pool handles this.
- **EAS Hosting (Expo free plan):** enough for a demo. The web build is a static site, so the
  hosting does no backend work. `app.json` uses `"web": {"output": "server"}` only so that EAS
  Hosting gets a route manifest. With `static` output, reloading a page such as `/result/12`
  returned the not-found page, because the host could not match `[id]` routes.
- **Models Volume:** about 4.5 GB of models. Modal Volumes are included in the plan.

## One-time setup (already done for this deployment)

You need: Python 3.13+ and the backend virtual environment (`backend\.venv`, see `backend/README.md`),
Node.js 20+, and accounts on modal.com, neon.com and expo.dev.

1. **Modal login.** Opens a browser:
   ```powershell
   backend\.venv\Scripts\modal.exe token new
   ```
2. **Neon.** Create a project at https://console.neon.tech in region *AWS US East 1 (N. Virginia)*,
   close to Modal's US region. Then:
   ```powershell
   npm i -g neon@latest
   neon login
   ```
   Write the two connection strings into `backend\.env.neon` and `backend\.env.modal`. Both files
   are git-ignored, never commit them. In **Connect** on the Neon dashboard, take the string with
   pooling **on** (host contains `-pooler`) as `DATABASE_URL` and the one with pooling **off** as
   `MIGRATION_DATABASE_URL`. Change `postgresql://` to `postgresql+psycopg://` in both.
   `backend\.env.modal` also holds:
   ```
   JWT_SECRET=<python -c "import secrets; print(secrets.token_urlsafe(48))">
   CORS_ORIGINS=["https://khabarnazar.expo.app"]
   CORS_ORIGIN_REGEX=^https://khabarnazar(--[a-z0-9-]+)?\.expo\.app$
   ```
3. **Modal Secret** from that file:
   ```powershell
   cd backend
   .venv\Scripts\modal.exe secret create khabarnazar-env --from-dotenv .env.modal
   cd ..
   ```
   To change a value later, edit the file and run the same command with `--force`, then redeploy.
4. **Fill the models Volume.** This takes about 15–25 minutes the first time and is safe to run
   again. It downloads both XLM-R releases (SHA-256 checked against GitHub), CLIP, DINOv2 and
   EasyOCR:
   ```powershell
   $env:PYTHONIOENCODING="utf-8"; backend\.venv\Scripts\modal.exe run backend\modal_app.py::setup_models
   ```
5. **Create the database tables** on Neon:
   ```powershell
   $env:PYTHONIOENCODING="utf-8"; backend\.venv\Scripts\modal.exe run backend\modal_app.py::migrate
   ```
   Or run it locally:
   ```powershell
   cd backend; $env:KHABARNAZAR_ENV_OVERLAY=".env.neon"; .venv\Scripts\python.exe -m alembic upgrade head; Remove-Item Env:KHABARNAZAR_ENV_OVERLAY; cd ..
   ```
   Optional: copy your local data to Neon with `backend\scripts\migrate_to_neon.py`, which has
   its own instructions at the top.
6. **Deploy the backend:**
   ```powershell
   $env:PYTHONIOENCODING="utf-8"; backend\.venv\Scripts\modal.exe deploy backend\modal_app.py
   ```
   Check it: open `https://azmkh--khabarnazar-web.us-east.modal.run/health`. The first call after
   idle takes about a minute. The page should show `"status": "healthy"`, the migrations
   `up_to_date` and every model `loaded`.
7. **Demo accounts.** Register a user and an admin account in the app, then promote the admin:
   ```powershell
   cd backend; $env:KHABARNAZAR_ENV_OVERLAY=".env.neon"; .venv\Scripts\python.exe scripts\set_user_role.py admin@example.com admin; Remove-Item Env:KHABARNAZAR_ENV_OVERLAY; cd ..
   ```
   If someone forgets their password, use `scripts\reset_password.py <email>` the same way.
8. **Expo account and web hosting.** The first time only:
   ```powershell
   npx eas-cli@latest login
   ```
   ```powershell
   npx eas-cli@latest init --account <your Expo account>
   ```
   Then publish the web build:
   ```powershell
   .\scripts\deploy_web.ps1
   ```
   The project is `@azeem177/KhabarNazar` and the site is `https://khabarnazar.expo.app`. On a new
   Expo project, the first deploy asks for a subdomain: choose `khabarnazar`.
   If you get a different one, put it in `CORS_ORIGINS` and `CORS_ORIGIN_REGEX` in
   `backend\.env.modal`, update the secret (step 3 with `--force`) and redeploy the backend
   (step 6).

## Updating after a code change

- **Backend code:** `backend\.venv\Scripts\modal.exe deploy backend\modal_app.py`. Code is added
  at container start, so this takes seconds. Changing `requirements.txt` rebuilds the image.
- **New Alembic migration:** run step 5 **before** deploying the new backend.
- **App / web code:** `.\scripts\deploy_web.ps1`. Use `.\scripts\deploy_web.ps1 -Preview` to try
  a preview URL first. Preview URLs match `CORS_ORIGIN_REGEX`, so they work against the backend.
- **Android APK** (internal build, about 15 minutes on Expo's servers):
  ```powershell
  npx eas-cli@latest build -p android --profile preview
  ```
  The finished build page has a QR code and download link for the `.apk`.

## iPhone: install as an app

1. Open `https://khabarnazar.expo.app` in **Safari**. Chrome on iPhone cannot add a full-screen web app.
2. Tap **Share** (square with an arrow) → **Add to Home Screen** → **Add**.
3. Open **KhabarNazar** from the home screen. It opens full screen without Safari's bars, with the
   purple icon and the name KhabarNazar.
4. **Sign in inside the home-screen app once.** Its storage is separate from Safari's, so a
   sign-in in Safari does not carry over. After that it stays signed in (24-hour token) and opens
   straight to Home.
5. **Images:** "Photo or camera" offers *Photo Library*, *Take Photo* and *Choose File*. HEIC
   photos and photos over 10 MB are converted to JPEG on the phone before upload. Other photos are
   sent unchanged.

## Demo-day checklist

1. The evening before: run a check from the iPhone app to confirm everything works.
2. About 30 minutes before the demo:
   ```powershell
   .\scripts\demo_day.ps1 on
   backend\.venv\Scripts\python.exe scripts\warmup.py --email <demo user email>
   ```
   The warm-up waits until every model is loaded, then runs one Urdu, one Roman Urdu and one image
   check and prints the times.
3. On the iPhone, open the home-screen app and check it shows Home without asking you to sign in.
4. After the demo: `.\scripts\demo_day.ps1 off`. This matters: warm mode costs about $6 a day.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| First check after a break takes about a minute, or `/health` shows models `not_loaded` | Cold start: the container scaled to zero. Wait, or use warm mode. |
| Browser console says *blocked by CORS policy* | The web origin is not in `CORS_ORIGINS` / `CORS_ORIGIN_REGEX`. Update `backend\.env.modal`, run `secret create ... --force`, redeploy. |
| "Choose a JPG, PNG, or WEBP image" on iPhone | Should not happen after the HEIC conversion. In Photos, share the photo *as JPEG* or take a screenshot of it. |
| "Session expired" / signed out | Tokens last 24 hours, and signing out or changing the password ends every session. Sign in again. |
| `/health` returns 503 with a migration message | Run the migration (step 5), then reload. |
| `modal deploy` fails with a missing secret | Step 3 was not done in this Modal workspace. |
| Modal says the credit is used up | Check usage at modal.com/settings/usage. Make sure warm mode is off. |

## Fallback: run the backend on the laptop

If Modal is unavailable, the laptop can serve the backend and a tunnel makes it reachable over the
internet:

```powershell
cd backend
$env:KHABARNAZAR_ENV_OVERLAY=".env.neon"   # same Neon database; leave this out to use your local one
$env:CORS_ORIGINS='["*"]'
.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

In a second PowerShell window (install with `winget install Cloudflare.cloudflared`):

```powershell
cloudflared tunnel --url http://localhost:8000
```

It prints an `https://<random>.trycloudflare.com` address. Build and publish the web app against it:

```powershell
.\scripts\deploy_web.ps1 -Preview -ApiUrl https://<random>.trycloudflare.com
```

Open the preview URL it prints on the iPhone. The tunnel address changes every time cloudflared
starts, and the laptop must stay awake and online.
