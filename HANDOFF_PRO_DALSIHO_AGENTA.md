# Handoff pro dalšího agenta – Prime Chess (@prim.echess)
Aktualizováno 1. 1. 2027 (pro Claude Code je připraven i lokální `D:\chessreels\CLAUDE.md`). Uživatel píše česky, odpovídej česky. Chce krátké zprávy, rychlé výsledky a preview dřív, než se cokoli pustí naostro.

## 1. Co projekt je
Automat na šachové Shorts/Reels: Instagram, YouTube Shorts a TikTok (TikTok je teď rozbitý). Monetizace: týdenní placený PDF sešit (3 USD) na Gumroadu a web s nabídkou.
- Lokální složka: `D:\chessreels` (Windows, venv `.venv`, Stockfish `bin\stockfish.exe`, ffmpeg na PATH).
- Bot repo: `github.com/dizziiih-star/prim-echess-bot` (**PUBLIC** od 30. 12. 2026, větev main — nikdy necommitovat secrets ani placená PDF!).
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

## 9. Aktualizace 31. 12. 2026 – Kompletní audit & oprava všech pipeline chyb (AKTUÁLNÍ STAV)
Hotovo:
1. **Opraven 45m zásek Fish Audio TTS (`render_publish_reel.py`, `add_promo.py`, `run_daily.py`):**
   - Model `s3-pro-free` byl u Fish Audio vyřazen a visel 60 s na každém requestu (celkem ~36 minut mrtvého čekání → GitHub Actions `45m` cancel 31. 12.).
   - Přepnuto na aktuální bezplatný model **`s2.1-pro-free`** (~1.3 s odezva), přidána automatická detekce případné budoucí změny free modelu z HTTP 402 hlášky, timeout snížen na `12 s` (max 2 pokusy) a zaveden sdílený circuit-breaker (`output/.fish_circuit_open`), který při výpadku Fish okamžitě přepne zbytek videa i všechny 3 `add_promo.py` běhy na `edge-tts` (< 15 s místo 36 min).
2. **Opraven generátor epizod, modely a reálné GM partie (`generate_episode.py`):**
   - Aktualizována kaskáda modelů pro prosinec 2026 (`gemini-4-neon`, `gemini-4-carbon`, `gemini-helium`, `gemini-4-hydrogen` — opraven překlep `gemini-hydrogen` → 404 a odstraněny zastaralé `gemini-2.5-*`).
   - Přidána automatická oprava matového závěru přes Stockfish, pokud AI po ≥ 6 legálních půltazích v jasně vyhrané matové pozici splete poslední tah.
   - Z kroků bez tahů (`is_cold_open`, `is_vs_intro`, `is_puzzle_prompt`) se striktně čistí zbloudilé `uci`/`fast_chain`/`fen`/`arrows` klíče (vyčištěn i archivní `2026-12-22_how-to-punish-the-foolish-f6-pawn.json`).
   - Pilíř `GM_LEGEND` přepsán na **100% skutečné historické velmistrovské partie** s podporou reálných soupeřů, roku a turnaje (`white_player_custom` / `black_player_custom`, např. Carlsen vs. Sipke Ernst 2004, Fischer vs. Myagmarsuren 1967, Tal vs. Tringov 1964 — žádné vymyšlené amatérské „What If Magnus vs Hikaru" chyby).
   - Rozšířena záložní banka `VERIFIED_EPISODE_BANK` na 13 Stockfishem ověřených partií + bezpečný neduplikátní fallback při výpadku Gemini API.
3. **Opravena animace proměny pěšce a taktických šipek (`render_publish_reel.py`, `generate_episode.py`):**
   - **Proměna pěšce (`A`):** Pěšec se při `mv.promotion` v `t_move >= 0.54` plynule (s pružinovým popem) mění na novou figuru (jezdec/dáma) a po dopadu (`t_move >= 0.999`) už nikdy nezůstane vykreslený jako pěšec.
   - **Taktické šipky (`B`):** Odstraněno dvojité naskočení/probliknutí šipek při aktivaci odznaku `!!`/`#` (monotónní `arrow_progress` + jemný fade-out na konci kroku). Všechny šipky se geometricky validují přes `python-chess` (`board.attacks` + 1-blocker X-ray vazba) a na `#`/`!!` tazích se deterministicky doplňují reálné útočné/matové šipky (zlatá = mat, tyrkysová = náš útok/vazba, červená = hrozba/napadená figura).
4. **Opraven nedělní PDF sešit (`weekly_drop.py`, `weekly_auto.py`, `weekly_workbook.yml`, `.gitignore`):**
   - Opraven pád nedělního běhu 27. 12. (`is_cold_open` krok s `uci`) i pád PGN exportu na pozicích začínajících z `initial_fen` (`game.setup(board)` — nyní prochází **26/26** archivovaných epizod).
   - Adaptivní velikost SVG šachovnic na stranách 3–4 (zabraňuje přetečení přes 5 stran A4), `--no-sandbox` pro headless Chrome na Ubuntu CI a ochrana placeného PDF před veřejným stažením z GitHub Actions artefaktů poté, co se repozitář stal public.
   - Do `.gitignore` přidány `backups/`, `site-repo/` a `longform/`.

Zbývá do budoucna (čeká na uživatele / další fázi):
- **TikTok OAuth (`invalid_grant`):** v commitu `b9d352a` opraveno automatické ukládání rotovaného `TIKTOK_REFRESH_TOKEN` do GitHub Secrets přes `SITE_TOKEN` a vylepšen `auth_tiktok.py` (bezpečné Inbox scopy + auto-upload secrets přes `gh`). Pro znovuzapnutí stačí na PC jednou spustit `.\.venv\Scripts\python.exe auth_tiktok.py` a potvrdit v prohlížeči.
- **Dodatečné vylepšení (`b9d352a`, 1. 1. 2027):** vynucena SAN notace v promptech generátoru + auto-slučování kroků při `> 10` krocích, zpřesněn slabikový sync Fish titulků, doplněny Linux PDF fonty + Node 24 v GitHub Actions a opravena proměna pěšce/rošáda v `longform/render_longform.py`. Všechny 4 plánované běhy 31. 12. – 1. 1. prošly **4/4 úspěšně** na IG i YT Shorts.
- **Longform 16:9 videa (`longform/`):** samostatný budoucí projekt na přání uživatele (kompletní přepracování 16:9 konceptu).

## 10. Přestavba 2. 1. 2027 (má přednost před staršími částmi)

- **Týdenní sešit je nový:** `weekly_auto.py` + `workbook.py` (24 tematických hádanek, vysvětlená řešení, past týdne, 11 stran, bez Gemini). `weekly_drop.py` už neexistuje; části 3 a 9 o něm neplatí.
- **Hlas a promo:** volba v `voice.json`, na konci videa se promo namluví.
- **Render:** `run_daily.py` → `render_remotion.py` → `video/` (Remotion, React). Když selže, naskočí starý `render_publish_reel.py` + `add_cta.py` + `add_promo.py`. Úspěch značí `output/.remotion_ok`.
- **Hlas:** `video/narration.py`, edge-tts Andrew, celý text jedním dechem, časy slov přímo z hlasu. Jiný hlas: proměnné `NARRATOR_VOICE`, `NARRATOR_RATE`. Uživateli vadil zrychlený a po větách lepený hlas z Fishe.
- **Obsah jen ze skutečných partií:** `puzzle_source.py` staví všechny 4 typy z bank v `puzzles/`: hádanky (`lichess.json`, 686, `build_puzzle_bank.py`), pasti v zahájení (`openings.json`, 700 matových) a partie velmistrů (`masters.json`, 472, jen ověřené tituly), obojí `build_game_bank.py` (Lichess API). Gemini jen píše text (`write_script`), partie nikdy nevymýšlí: dřív selhával 7 ze 7 pokusů. Bez Gemini se použijí pevné věty.
- **Pravdivost textu:** `explain.py` dodává ověřené důvody tahů a odmítne větu o figurce/tahu, které na desce nejsou.
- **Dlouhé video (prototyp, nepublikuje se):** `video/export_long.py` + `npx remotion render Long ../output/long_prototype.mp4` a `still Thumb`. Šest hádanek od lehké po těžkou, 16:9.
- **Učení:** `collect_stats.py` (YouTube zhlédnutí i bez přihlášení) a `learning.py` každou noc → `stats/strategy.json`, `stats/REPORT.md`. Automat mění jen typ videa, styl první věty a konec videa; vzhled a kód ne.
- **Videa:** hook celý čitelný od prvního snímku, jedna prosba o sledování až po matu, potom karta nebo pruh s webem. Cíl 15 až 20 sekund. Žádná vymyšlená procenta ani ELO.
- **Náhled v CI bez publikování:** workflow `preview_video.yml`.
- **Značka:** `assets/brand/` (pěšec s korunou, heslo „Every pawn can become a queen.“), generuje `build_brand.py`. Stejná paleta je ve `video/src/brand.ts` a na webu v `site-repo/src/site.css`.
- **Web:** `site-repo` je od základu nový: hratelná hádanka, sešity, odkazy na kanály. Před pushem `npm test` a `npm run build`.
