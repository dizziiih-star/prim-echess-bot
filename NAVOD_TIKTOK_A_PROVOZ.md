# Prime Chess – návod k TikToku a provozu (bez AI asistenta)

## 0. Co už běží samo
- Repozitář: https://github.com/dizziiih-star/prim-echess-bot (soukromý)
- Plánovač: GitHub Actions, 3× denně (cca 07:00, 13:00, 19:00)
- Publikuje: Instagram @prim.echess + YouTube Shorts (kanál Primechess)
- Ruční spuštění: GitHub → repo → záložka **Actions** → "Daily Chess Reels" → **Run workflow**
- Kontrola, že vše běží: záložka **Actions** – zelená fajfka = OK, červený křížek = klikni na běh a otevři chybný krok.
- Tajné klíče: repo → **Settings → Secrets and variables → Actions**
  (GEMINI_API_KEY, IG_USER_ID, IG_ACCESS_TOKEN, YT_CLIENT_ID, YT_CLIENT_SECRET, YT_REFRESH_TOKEN)

> Pozor: GitHub u nových repozitářů občas plánovaný běh zpozdí nebo vynechá. Když v daný čas nic nevyjde, stačí ručně spustit **Run workflow**.

## 1. Co ještě udělat na YouTube kanálu (5 minut)
1. Studio (studio.youtube.com) → **Přizpůsobení → Základní informace**: vyplň popis kanálu, přidej odkaz na Instagram.
2. **Přizpůsobení → Branding**: nahraj profilovku (kulatá, 800×800) a banner `d:\chessreels\output\youtube_banner_primechess.jpg` (už nahraný).
3. **Nastavení → Kanál → Pokročilé nastavení**: audience = **Ne, toto video není určeno dětem** (kanál celkově).
4. Ověř telefon (studio → Funkce → Ověření telefonem), jinak YouTube může omezit některé funkce.
5. Zkontroluj, že je v Google Cloud zapnuté **YouTube Data API v3** (projekt arcane-sentinel-518016-v8) a aplikace je **In production**.

## 2. TikTok – postup krok za krokem

### 2.1 Účet
1. Založ TikTok účet (název např. `prim.echess`), v mobilu jej nastav jako **Business/Creator**.
2. Zapni 2FA.

### 2.2 Vývojářská aplikace
1. https://developers.tiktok.com → přihlas se účtem TikTok → **Manage apps → Connect an app** (vytvoř organizaci/individual developer).
2. Název aplikace: `Prime Chess Publisher`, kategorie např. *Entertainment*.
3. Do **App details** vyplň (pouze tyto adresy už máme nasazené):
   - Website URL: `https://dizziiih-star.github.io/primechess-site/`
   - Privacy Policy URL: `https://dizziiih-star.github.io/primechess-site/privacy.html`
   - Terms of Service URL: `https://dizziiih-star.github.io/primechess-site/terms.html`
4. **Add products**: přidej **Login Kit** a **Content Posting API**.
   - Scopes: `user.info.basic`, `video.upload`, `video.publish`
5. **Redirect URI** (Login Kit, Desktop/Web): `http://localhost:8766/callback`
6. Ulož si **Client key** a **Client secret** (Credentials).
7. Content Posting API → zapni **Direct Post**. Odešli aplikaci k **Audit/Review** (viz níže).

### 2.3 Dvě varianty publikace
- **Inbox/Draft (funguje hned, bez auditu):** video přistane jako koncept v TikTok aplikaci na mobilu, ty jen klepneš **Publikovat**. V `publish_tiktok.py` je to výchozí režim (`TIKTOK_MODE=inbox`).
- **Direct Post (plně automatické):** TikTok ho povolí až po úspěšném **auditu aplikace** (trvá dny až týdny). Bez auditu se příspěvky přes Direct Post vydávají jen jako soukromé (SELF_ONLY).
- Do žádosti o audit napiš: "Internal tool for a single creator account to publish original educational chess videos. No third-party users' data is collected." + nahraj krátké screen-record video, jak funguje autorizace a nahrání.

### 2.4 Získání tokenu (jednou, na tvém PC)
1. Otevři PowerShell:
```powershell
cd d:\chessreels
$env:TIKTOK_CLIENT_KEY = "VLOZ_CLIENT_KEY"
$env:TIKTOK_CLIENT_SECRET = "VLOZ_CLIENT_SECRET"
.\.venv\Scripts\python.exe auth_tiktok.py
```
2. Otevře se prohlížeč → přihlas se do TikToku → **Authorize**.
3. V konzoli se vypíše `SUCCESS_TIKTOK_REFRESH_TOKEN=...` – zkopíruj ho.
4. Přidej do GitHubu (Settings → Secrets and variables → Actions → New repository secret):
   - `TIKTOK_CLIENT_KEY`
   - `TIKTOK_CLIENT_SECRET`
   - `TIKTOK_REFRESH_TOKEN`
   - `TIKTOK_MODE` = `inbox` (po schválení auditu změň na `direct`)
   Nebo v PowerShellu: `gh secret set TIKTOK_REFRESH_TOKEN --body "..."` (musíš být přihlášený přes `gh auth login`).
5. Od příštího běhu se video odešle i na TikTok (workflow už krok obsahuje a přeskočí ho, dokud secrets nejsou).

> Poznámka: do TikToku se v inbox režimu vkládá jen video; popisek a hashtagy doplníš v aplikaci při publikaci.

## 3. Co dělat, když něco nejde
| Problém | Řešení |
|---|---|
| Instagram: "API access blocked" | Meta bezpečnostní kontrola: zapni 2FA na FB i IG, vyřeš výzvy v business.facebook.com/business-support-home, token zkus znovu |
| Instagram token přestal fungovat | Meta for Developers → app primechessbot → vygeneruj nový System User token, přepiš secret `IG_ACCESS_TOKEN` |
| YouTube "invalid_grant" | Znovu spusť `auth_youtube.py` (viz níže), nový refresh token dej do `YT_REFRESH_TOKEN` |
| Gemini model už neexistuje | Skript sám zkusí záložní modely a pak vestavěnou banku partií; případně uprav seznam `models_cascade` v `generate_episode.py` |
| Plánovaný běh nevyjel | Actions → Run workflow (ručně) |
| Letní čas | Cron je v UTC: v létě (od konce března) změň `5,11,17` na `4,10,16` v `.github/workflows/daily_reels.yml` |

Znovu-autorizace YouTube:
```powershell
cd d:\chessreels
$env:YT_CLIENT_ID = "30497109725-s5qf3iv80pinln2bj4ncvtbsailg7sfm.apps.googleusercontent.com"
$env:YT_CLIENT_SECRET = "<viz Google Cloud → Auth Platform → Clients>"
.\.venv\Scripts\python.exe auth_youtube.py
```

## 4. Důležité soubory
- `generate_episode.py` – AI scénář + kontrola tahů + záložní banka partií
- `render_publish_reel.py` – 60 fps render videa
- `publish_instagram.py`, `publish_youtube.py`, `publish_tiktok.py` – nahrávání
- `.github/workflows/daily_reels.yml` – plánovač
- `history.json` – už použitá témata
</Content>
<parameter name="Overwrite">true