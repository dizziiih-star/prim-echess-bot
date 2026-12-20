# Handoff pro dalšího agenta – Prime Chess (@prim.echess)
Aktualizováno 20. 12. 2026. Uživatel píše česky, odpovídej česky. Chce krátké zprávy, rychlé výsledky a preview dřív, než se cokoli pustí naostro.

## 1. Co projekt je
Automat na šachové Shorts/Reels: Instagram, YouTube Shorts a TikTok (TikTok je teď rozbitý). Monetizace: týdenní placený PDF sešit (3 USD) na Gumroadu a web s nabídkou.
- Lokální složka: `D:\chessreels` (Windows, venv `.venv`, Stockfish `bin\stockfish.exe`, ffmpeg na PATH).
- Bot repo: `github.com/dizziiih-star/prim-echess-bot` (private, větev main).
- Web: repo `Primechess/primechess.github.io`, lokálně `D:\chessreels\site-repo`, nasazuje se samo přes `deploy.yml` na https://primechess.github.io
- Gumroad obchod: https://chessmaster3848.gumroad.com
- gh CLI: `C:/Program Files/GitHub CLI/gh.exe` (přihlášený jako dizziiih-star).

## 2. Denní videa (`.github/workflows/daily_reels.yml`)
Spouští ho cron-job.org 3× denně (6:47, 11:47, 19:47 Praha) přes workflow_dispatch.
Pipeline:
1. `run_daily.py` → `generate_episode.py` (Gemini napíše text, Stockfish ověří tahy) → `render_publish_reel.py` (render 60 fps).
2. `add_cta.py`: překryv na konci videa (IG „Follow“, YT „Subscribe“).
3. `caption_promo.py`: přidá do popisku řádek o sešitu.
4. `add_promo.py`: připojí ~6 s promo kartu „Want to get better at chess? … LINK IN BIO“ s obálkou posledního sešitu (YT: „link on my channel“).
5. `publish_instagram.py`, `publish_youtube.py`, `publish_tiktok.py`.
6. `archive_episode.py` a commit `history.json`.

Každý krok po renderu má fallback (`|| cp ...`), takže publikování se nezastaví.
**Workflow ručně NESPOUŠTĚJ bez souhlasu uživatele**, publikuje skutečná videa.

### Hlas (NOVĚ 20. 12., commit 1e53bd0)
- `render_publish_reel.py` → `synth_step_with_words`: zkusí nejdřív **Fish Audio** (`_fish_tts_bytes`).
  - Model `s3-pro-free` je zdarma, ale bez SLA a může skončit.
  - Hlas „Energetic Male“ `802e3bc2b27e49c2995d23ef70e6ac89`.
  - Lze přepsat proměnnými prostředí `FISH_VOICE_ID` a `FISH_MODEL`.
- Při chybě spadne zpět na edge-tts `en-US-GuyNeural` (původní hlas).
- Fish nevrací časy slov, proto je `_estimate_word_timings` odhadne podle délky slov a interpunkce (karaoke titulky). Když titulky ujíždějí, je to tady. Lepší řešení je zarovnání přes ASR (např. Fish ASR nebo whisper).
- Secret `FISH_API_KEY` je v GitHubu i v `D:\chessreels\.env` (gitignored). **Klíč byl vložen do chatu, uživatel ho má přegenerovat** a uložit znovu do obou míst.
- `generate_episode.py`: v promptu je nový blok „2b. VOICE & ENERGY“ (citoslovce BOOM!/Oof!/Wait…, max 1 slovo VELKÝMI písmeny na krok). Limity slov a validace zůstaly.
- První testovací run s novým hlasem: Actions run 50667504166 (20. 12. 19:08 UTC). **Uživatel ho má zkontrolovat na IG a YT.** Pokud se mu nelíbí: jiný hlas = změnit `FISH_VOICE_ID`; úplný návrat = `git revert 1e53bd0`.
- Ukázky hlasů: `output/voice_tests/F1–F5*.mp3`.
- Promo karta (`add_promo.py`) má pořád edge-tts hlas, dalo by se přepnout na Fish stejně.

## 3. Týdenní PDF sešit (`.github/workflows/weekly_workbook.yml`, neděle 08:00 UTC)
Pipeline:
1. `weekly_auto.py`: vybere epizodu, Gemini napíše texty (s validací a fallbackem), `weekly_drop.py` udělá PDF přes HTML a headless Chrome.
2. `drops/make_gumroad_art.py`: obálka a náhled.
3. `gumroad_api.py ... --publish`: vytvoří produkt za 3 USD. Měna se nastavuje přes `price_currency_type: "usd"`, protože účet je v CZK. Nahraje PDF, obálku i náhled přes ActiveStorage direct upload a zveřejní; při chybě nechá koncept.
4. `site_pack.py`: přidá sešit na web (`packs.json`, drží 3 nejnovější), pushne přes secret `SITE_TOKEN`.

Dispatch s `test=true` jen sestaví, nic nezveřejní.
- Vydáno: #01 siberian-trap, #02 albin-underpromotion-trap, #03 refuting-early-qh5-attacks. Registr je v `drops/gumroad_products.json` a `drops/published.json`, další číslo je 04.
- **Placené PDF NIKDY necommitovat ani nedávat na web** (`.gitignore` obsahuje `drops/gumroad/*/*.pdf`).
- Staré produkty zůstávají v prodeji, je to záměr uživatele.
- Ještě neproběhl plně automatický nedělní běh včetně Gumroadu a webu. **Zkontroluj ho.**

## 4. Secrets (GitHub → Actions)
GEMINI_API_KEY, IG_ACCESS_TOKEN, IG_USER_ID, YT_* (3), TIKTOK_* (4), GUMROAD_ACCESS_TOKEN, SITE_TOKEN (gh OAuth token uživatele, při odhlášení gh přestane fungovat), FISH_API_KEY.
Hodnoty nikdy nevypisuj. Gemini klíč je jen v GitHubu, ne lokálně.

## 5. Pravidla
- Neměnit chování rendereru bez souhlasu. Novinky dávat do samostatných skriptů s fallbackem. Záloha: `backups/videa_pred_promo_2026-12-19.tar.gz` (commit 66a4a67).
- Necommitovat `backups/`, `site-repo/`, `longform/`. Před `git pull --rebase` při neuklizeném stromu použít `git stash -u`.
- Každé šachové tvrzení ověřit python-chess + Stockfishem. Žádná vymyšlená ELO ani statistiky.
- Přerušené rendery nespouštět znovu samovolně.
- Odkaz v bio nastavuje uživatel ručně (doporučeno primechess.github.io).

## 6. TODO podle priority
1. Zkontrolovat první video s Fish hlasem (sync titulků, hlasitost, jestli citoslovce nepřehání). Případně přepnout i promo kartu na Fish.
2. Ověřit nedělní automatický sešit (Gumroad + web).
3. **GM pilíř** (`generate_episode.py`, formát GM_LEGEND): místo smyšlených „What if GM X vs GM Y“ ukazovat momenty ze **skutečných partií** se zdrojem. Komentující si stěžují, že tak GM nehrají.
4. **Longform, kompletně předělat** (`longform/render_longform.py` je jen prototyp, vypadá jako slepené Shorts). Potřebuje nový koncept, jiný vizuál (1920×1080), živý hlas (Fish) a jedno souvislé video.
5. TikTok: `invalid_grant`, potřeba nový refresh token (uživatel to odložil).
6. Úkoly uživatele: bio odkaz, testovací nákup se 100% slevou, přegenerovat Gumroad a Fish token, případně nahradit SITE_TOKEN fine-grained PAT.
7. Drobnosti: font těla PDF v CI, aktualizace actions na Node 20+.

## 7. Důležité soubory
`run_daily.py`, `generate_episode.py`, `render_publish_reel.py`, `add_cta.py`, `add_promo.py`, `caption_promo.py`, `publish_*.py`, `archive_episode.py`, `history.json`, `episodes/*.json` (kroky s `fast_chain` / `uci`), `weekly_auto.py`, `weekly_drop.py`, `gumroad_api.py`, `site_pack.py`, `drops/`, `longform/`.

## 8. Aktualizace 20. 12. večer – hlas + další úkoly (AKTUÁLNÍ STAV)
Hotovo (commit ba5217a):
- Fish hlas „řval“, opraveno: `_soften_for_tts()` v `render_publish_reel.py` (CAPS slova 3+ písmen → Capitalized, „?!“ → „?“, jen 1 „!“ na úsek); cache klíč `fish2:`. Prompt v `generate_episode.py` (blok 2b) zakazuje CAPS a víc než 1 „!“ na krok.
- Outro promo (`add_promo.py`) má `fish_tts()` se stejným hlasem a fallbackem na edge-tts; workflow krok CTA/promo má env FISH_API_KEY.
- Ukázky: `output/voice_tests/G_narrace_klidnejsi.mp3`, `G_promo_fish.mp3`. Uživatel je ještě nepotvrdil; pokud je hlas pořád moc energický → hledat klidnější hlas v knihovně Fish (`GET https://api.fish.audio/model?title=...&language=en`) a změnit `FISH_VOICE_ID`.
- Nové video s klidnějším hlasem zatím NEBYLO zveřejněno (čeká na plánovaný run nebo souhlas uživatele s ručním spuštěním).

### NOVÉ ÚKOLY OD UŽIVATELE (priorita teď)
A) **Proměna pěšce:** při promote se pěšec musí během animace rovnou změnit v novou figuru (dámu atd.), ne zůstat pěšcem / probliknout. Hledej v `render_supersampled_board(empty_base, b_before, mv, t_move, ...)` (render_publish_reel.py, volá se kolem ř. 1815): kreslí se `b_before` + posouvaná figura z `mv.from_square` → sprite musí pro `mv.promotion` přepnout na figuru `mv.promotion` (barva tahu) nejpozději při t_move≈0.5–1.0; po dopadu se board bere z push(mv), zkontrolovat i cold open (`precompute_cold_open_snapshot`) a fast_chain.
B) **Šipky – předělat animace, časování a logiku („blikají, dělají blbosti, ukazují špatně“):**
- Kreslení: `draw_tactical_arrow` (ř. ~362), volané z `render_board` (ř. ~431–480, parametr `arrows`).
- Časování: ř. ~1812 `arrows = st.get("arrows") if (is_last_sub and t_move >= 0.65) else None` → šipka naskočí natvrdo a mizí při každém sub-tahu fast_chainu = blikání. Udělat plynulý fade-in/„grow“ (délka šipky 0→1 za ~0.25 s), držet do konce kroku, fade-out jen při přechodu na další krok. Cold open ř. ~1625 a ř. ~1689 (arrows=None) sjednotit.
- Logika: šipky generuje Gemini (`generate_episode.py`, sanitizace ř. ~640–656 `clean_arrows`). Validovat přes python-chess na pozici PO tahu kroku: šipka musí být legální tah/útok figury stojící na startovním poli (nebo hrozba Stockfish best move), jinak zahodit; ideálně šipky generovat deterministicky ze Stockfishe (best move / hrozba soupeře) místo z Gemini. Barvy: hrozba červená, náš nápad tyrkys.
- Po úpravě: lokálně vyrenderovat preview z `episodes/*.json` (bez publikace), zkontrolovat snímky, ukázat uživateli, teprve pak commit.
C) Zbytek TODO viz sekce 6 (GM pilíř skutečné partie, longform rework, TikTok token, kontrola nedělního sešitu).
