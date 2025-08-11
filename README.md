
# Boston Briefing (All-in-One)

This repo:
- Generates a short, factual Boston news briefing (MP3)
- Publishes RSS + shownotes to GitHub Pages
- Hosts a mobile-friendly public page with a player and past episodes

## Setup

1) Create a public GitHub repo and upload these files at the repo root.
2) In **Settings → Pages**, set **Source = GitHub Actions**.
3) In **Settings → Secrets and variables → Actions**, add:
   - `PUBLIC_BASE_URL` — e.g. `https://<your-username>.github.io/boston-briefing`
   - Optional: `OPENAI_API_KEY`, `OPENAI_MODEL` (e.g. `gpt-4o`)
   - Optional: `ELEVEN_API_KEY`, `ELEVEN_VOICE_ID`
4) Edit `feeds.yml` and `prompt.txt` as needed.
5) Go to **Actions → Build & Deploy → Run workflow**.

Your site will be at:
`https://<your-username>.github.io/boston-briefing/site/`

Root (`/`) redirects there automatically.
