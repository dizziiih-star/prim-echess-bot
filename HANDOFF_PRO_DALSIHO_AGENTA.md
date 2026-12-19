# Handoff pro dalšího agenta – projekt Prime Chess (@prim.echess)

Stav k 2026-12-19 ~18:00 SEČ. Žádná tajná hesla/tokeny tu nejsou (viz sekce Secrets).

## 1. Co projekt je
Automat, který 3×/den (cíl: 2×/den) vyrobí 60 FPS šachové video 1080×1920 a vydá ho na Instagram Reels, YouTube Shorts a TikTok. Běží v cloudu, PC nemusí být zapnutý. Cena 0 Kč.

- Lokální složka: `d:\chessreels` (venv `.venv`, Stockfish `bin\stockfish.exe`, ffmpeg přes WinGet)
- Repo: https://github.com/dizziiih-star/prim-echess-bot (private, větev `main`)
- Web (právní stránky): https://dizziiih-star.github.io/primechess-site/ (lokálně `C:\Users\gepar\.gemini\antigravity\scratch\primechess-site`)
- Uživatel mluví česky, odpovídej česky, stručně.

## 2. Jak to běží
- Spouštěč: **cron-job.org** volá `POST https://api.github.com/repos/dizziiih-star/prim-echess-bot/actions/workflows/daily_reels.yml/dispatches` s tělem `{"ref":"main"}` a hlavičkami `Accept`, `Content-Type`, `Authorization: Bearer <fine-grained PAT "cronjobreels">` (PAT musí mít u repa `prim-echess-bot` oprávnění Actions: Read and write).
- Časy: 6:47, 11:47, 19:47 (Europe/Prague). **Doporučení: nechat jen 6:47 a 19:47** – IG při 7 videech/den dává ~200 views.
- Workflow `.github/workflows/daily_reels.yml` má jen `workflow_dispatch` (NEPŘIDÁVAT `schedule:`; GitHub cron je nespolehlivý). Má volitelný vstup `bank_title` (vynutí konkrétní epizodu z banky).
- Pipeline: `run_daily.py` → `generate_episode.py` (Gemini + Stockfish ověření) → `render_publish_reel.py` (render) → `publish_instagram.py`, `publish_youtube.py`, `publish_tiktok.py` → commit `history.json`.
- Před commitem/pushem vždy `git pull --rebase origin main` (bot commituje `history.json`).

## 3. Obsahový systém (4 formáty, rotace v `history.json` → `recent_formats`)
`TACTICAL_PUZZLE` (začíná v midgame, 3s odpočet), `OPENING_TRAP` (cold-open náhled), `GM_LEGEND` (VS karta s avatary), `BLUNDER_PUNISH`. Nikdy 2× stejný formát po sobě. Duplicitní zahájení se blokují (`_is_trap_already_used`). Epizody jsou ověřené `python-chess` + Stockfish; záložní banka `VERIFIED_EPISODE_BANK` (8 epizod). Hooky: první věta max ~10 slov, žádné "Watch/In this/Today".
- Gemini kaskáda: `gemini-3.8-flash` první (starý `gemini-2.0-flash` už neexistuje).

## 4. Secrets (GitHub → Settings → Secrets → Actions)
`GEMINI_API_KEY`, `IG_USER_ID`, `IG_ACCESS_TOKEN`, `YT_CLIENT_ID`, `YT_CLIENT_SECRET`, `YT_REFRESH_TOKEN`, `TIKTOK_CLIENT_KEY`, `TIKTOK_CLIENT_SECRET`, `TIKTOK_REFRESH_TOKEN`, `TIKTOK_MODE` (=`inbox`). Hodnoty NIKDY necommitovat (`.env` je v `.gitignore`).

## 5. Známé problémy / TODO (podle priority)
1. **TikTok refresh token se neustále zneplatňuje (`invalid_grant`).** TikTok při každém obnovení rotuje token a `publish_tiktok.py` nový `refresh_token` (`_new_rt`) nikam neukládá. Oprava: po refreshi uložit nový token zpět do GitHub Secret (GitHub API s PAT mající „Secrets: write“, nebo jiné úložiště). Ruční obnova: `auth_tiktok.py` (env `TIKTOK_CLIENT_KEY/SECRET` sandboxu, otevře prohlížeč, vypíše `SUCCESS_TIKTOK_REFRESH_TOKEN=`), pak `gh secret set TIKTOK_REFRESH_TOKEN`.
2. TikTok běží jen jako **Sandbox / inbox** (video přistane v aplikaci jako koncept). Direct Post vyžaduje schválení Production aplikace (zamítnuto: název aplikace nesouhlasil s doménou webu + „personal use“). Řešení: vlastní doména odpovídající názvu `Primechess`, popis jako nástroj pro tvůrce; pak `TIKTOK_MODE=direct`.
3. Instagram ~200 views/video: příliš mnoho videí/den + nový účet. Nejlepší video bylo „What if Witty Alien … Horatio Caro“ (39 lajků, komentář „But Gotham did“) → fungují šachově-kulturní vtipy a srovnání er. Komentáře zatím minimální. IG insights (views/watch time) API vrací prázdno – sledovat ručně.
4. YouTube je výrazně lepší (1–2,5 tis. views/video; nejlepší Légal's Mate 2 449, Double Check puzzle 2 265). Hádanky s odpočtem fungují.
5. Instagram token (System User) – pokud přestane fungovat, vygenerovat nový v Meta for Developers (app `primechessbot`) a přepsat `IG_ACCESS_TOKEN`.
6. Windows PowerShell 5.1: žádné `&&`, složité `python -c` psát do souboru. `git` je v `C:\Program Files\Git\cmd`, `gh` v `C:\Program Files\GitHub CLI` – přidat do `$env:PATH`.

## 6. Plán obchodu (zatím nezačato)
Uživatel chce prodávat levná PDF (cca $5) – kompilace pastí/hádanek s teorií + PGN soubor, přes Gumroad/Payhip/Lemon Squeezy, propagace přes bio a popisky videí. Chce samostatný web (vygeneruje sám) a druhého agenta, který čte vydané epizody a dělá PDF.
Navržený první krok: ukládat každou vydanou epizodu (`output/current_episode.json`) do `episodes/RRRR-MM-DD_nazev.json` v repu (rozšířit krok „Save episode history“ ve workflow o `git add episodes/`). PDF agent musí každou teorii/variantu ověřit přes `python-chess` + Stockfish. Do popisků videí přidat odkaz až bude web/pokladna hotová. Právní stránky (`privacy.html`, `terms.html`) doplnit o prodej digitálních produktů.

## 7. Důležité soubory
`generate_episode.py` (scénáře, ověření, banka), `render_publish_reel.py` (60 FPS renderer, audio mixér v NumPy), `publish_*.py`, `auth_tiktok.py`, `auth_youtube.py`, `run_daily.py`, `history.json`, `NAVOD_TIKTOK_A_PROVOZ.md` (starší návod, částečně zastaralý), `assets/` (figurky, fonty, avatary).
Ukázková videa: `d:\chessreels\output\showcase_*.mp4`.
