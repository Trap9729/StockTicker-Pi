# StockTicker (ny version) – Design

*Arbetsnamn: StockTicker. Repo-namnet bestäms när repot skapas.*

## Syfte och varför
En fristående aktie-ticker på en Raspberry Pi 4B (2 GB) med 10,1" USB-touchskärm. Den startar direkt in i appen och visar ett antal aktier (och krypto), en per rad, där ägaren själv väljer vilka "element" som visas på varje rad (pris, graf, öppningspris, föregående stängning med mera). Allt ställs in på touchskärmen, inklusive wifi.

**Varför den görs om:** den gamla versionen (`PycharmProjects/StockTicker`: tkinter + yfinance + en Flask-sida, inställningar i `Stocks.txt`) korruptade SD-kortet och gick inte att starta igen. Den var också primitiv och hade inget stöd för touch. Den nya ska överleva strömavbrott lika bra som PyroTV (som ägaren har testat och som håller), se modern ut och vara gjord för touch.

**Användning:** står på ett skrivbord, men ska enkelt kunna följa med på resejobb och anslutas till nya nätverk (hotell, mobilens hotspot, kontor).

## Mål
- Startar rakt in i appen, utan inloggning eller skrivbord. Ett strömavbrott kräver aldrig manuell reparation.
- Konfigurerbara rader: varje aktie har en rad, och varje element på raden kan slås på/av, flyttas och justeras.
- Två visningslägen: **radläge** (standard 4–5 rader, upp till 8) och **gridläge** (bara priser).
- Wifi helt från touchskärmen: söka nätverk, ansluta, spara flera, byta snabbt. Fungerar på hotellnät med inloggningssida.
- Analysverktyg, byggda så att fler kan läggas till. Första verktyget: **kursgräns**.
- Uppdateringsknapp i appen som kollar om en ny version finns och installerar den säkert, med automatisk återgång om den nya versionen inte startar.
- Fortsätter visa senast kända kurser när internet eller Yahoo inte svarar. Skärmen blir aldrig tom.
- Svenskt gränssnitt (alla texter i en fil så att fler språk kan läggas till senare).

## Icke-mål (inte nu)
- Ingen webbsida eller mobilsida för inställningar. **Inställningar görs endast på touchskärmen** (ägarens beslut). Appen svarar inte på nätverket alls.
- Ingen portfölj (antal ägda aktier, värde), ingen valutaomräkning, inga nyheter.
- Inget ljud.
- Ingen annan kurskälla än Yahoo i första versionen (men källan är utbytbar, se nedan).
- Inga automatiska uppdateringar. Uppdatering sker bara när någon trycker på knappen.

## Anti-mål (misslyckande även om det "fungerar")
- Ett korrupt SD-kort eller en enhet som inte startar efter strömavbrott.
- En tom eller frusen skärm för att Yahoo eller nätet krånglar.
- Att man sitter fast på ett nätverk (eller utan nätverk) på resa och inte kan byta från skärmen.
- En uppdatering som lämnar enheten med svart skärm.
- Att råka ändra något genom att nudda skärmen.
- Att det känns primitivt eller hackigt att använda med fingret.

## Hårdvara och förutsättningar
- Raspberry Pi 4B, 2 GB RAM.
- Samma skärm som PyroTV: 10,1" 16:10, **1280×800**, HDMI-A-1 plus USB-touch.
- Raspberry Pi OS Lite 64-bit, Debian 12 "Bookworm" (Legacy-avbildningen), samma som PyroTV, av samma skäl som står i PyroTV:s `deploy/README.md` (installationen bygger på Bookworms beteende vid första start och overlay).
- Ingen realtidsklocka i Pi:n: tiden är fel tills den har synkats över nätet.
- Kurser från Yahoo Finance (inofficiellt). Det finns ingen gratis officiell källa för Stockholmsbörsen. Kontrollerat 2026-12: Nasdaq tar betalt för nordisk data, EODHD (20 anrop/dag) och Marketstack (100/månad) ger bara dagsslut, och Twelve Datas gratisnivå verkar bara täcka amerikanska börser.

## Tillvägagångssätt (valt)
| Alternativ | Vad det innebär | Avvägning |
|---|---|---|
| **A. Webbapp i kiosk, som PyroTV (valt)** | Python-backend (FastAPI) som systemd-tjänst; gränssnittet är en webbsida i Chromium under sway | Återanvänder PyroTV:s beprövade grund: installationsskript, skrivskyddad rot, `/data`-partition, kiosk, touch-kalibrering, skärmtangentbord, NetworkManager. Chromium tar 300–500 MB, vilket ryms gott på 2 GB. |
| B. Qt-program i Python | Eget fönster utan webbläsare | Lättare, men tangentbord, wifi-vy och touch måste byggas om och Qt under Wayland på Pi är otestat för ägaren. |
| C. Ritat direkt (pygame/SDL) | Allt ritas för hand | Lättast för datorn, men mycket arbete och risk att det känns primitivt igen. |

Ägaren valde **A**.

## Grund från PyroTV (återanvänds)
Från `Documents/PyroTV/deploy` och `frontend`:
- `install.sh` (idempotent, `--dry-run`, `--yes`, `--dev`), som anpassas: egen användare och tjänst, egna paket (inget mpv/ffmpeg/PipeWire/hotspot).
- Skrivskyddad rot (`overlay.sh`, overlayroot), skrivskyddad `/boot/firmware`, separat ext4-partition `/data` (`noatime,commit=30`), journal i RAM, zram-swap.
- Kiosk: autologin på tty1 → sway → `kiosk.sh` som håller Chromium igång och visar en statisk offline-sida om backend inte är uppe.
- `touch-calibrate.py` (tryck på 4 hörn, sparas på `/data`), körbar från inställningarna.
- Skärmtangentbordet `frontend/js/keyboard.js`.
- Chromium öppnar `http://127.0.0.1/`.

Skillnad mot PyroTV: backend lyssnar **bara på 127.0.0.1**. Det finns ingen hotspot, ingen mobilsida och ingen PIN. Administration sker via SSH.

*Min bedömning:* **SSH tillåter bara nyckelinloggning** (lösenordsinloggning avstängd). Enheten sitter på främmande nät (hotell, kontor), där vem som helst i samma nät annars kan försöka logga in. `install.sh` kopierar den installerande användarens `authorized_keys` och vägrar stänga av lösenord om ingen nyckel finns.

## Strömavbrott och skydd av kortet
- Roten är alltid skrivskyddad. Allt som ändras ligger på `/data`.
- **Inställningar:** en JSON-fil på `/data`, skrivs alltid som temporär fil → `fsync` → atomiskt namnbyte. Den förra versionen sparas som `.bak`. Vid start valideras filen; om den är trasig används `.bak`, och om även den är trasig används standardinställningar (och ett meddelande visas). Inställningarna har ett versionsnummer så att framtida versioner kan migrera dem.
- **Kurscache:** senast kända kurser och grafdata hålls i minnet och skrivs till `/data` sällan (ungefär var 15:e minut och vid avstängning), så att enheten visar något direkt efter omstart även utan nät, utan att slita på kortet.
- **Wifi-profiler:** NetworkManagers profiler måste överleva omstart trots skrivskyddad rot. De lagras på `/data` (till exempel genom att `/data/network/system-connections` bind-monteras över `/etc/NetworkManager/system-connections` innan NetworkManager startar; exakt lösning är byggarens val, men profilerna ska ligga på `/data` och skrivas atomiskt).
- **Tidszon:** systemet går i UTC. Vald tidszon sparas i inställningarna och appen räknar själv om tiden för visning (det går inte att ändra `/etc/localtime` beständigt på en skrivskyddad rot).
- **Klocka:** tidssynk via systemd-timesyncd. Tills tiden är synkad visar statusraden "Tiden ej synkad" och appen litar inte på klockan för börsens öppettider.

## Kurser (datakälla)
- Kurskällan är en utbytbar modul med ett tydligt gränssnitt (sök ticker, hämta kurs, hämta grafdata, börsstatus), så att en annan källa kan kopplas in senare utan att resten skrivs om. Första implementationen: Yahoo Finance. En låtsaskälla med påhittad data finns för utveckling och tester på PC.
- Om `yfinance` eller Yahoos JSON-adresser används direkt är byggarens val; versionen ska låsas och vara lätt att uppgradera via appens uppdatering.
- **Sparsam hämtning:** kurser var 60:e sekund när någon av aktiernas börser är öppen, var 15:e minut när alla är stängda (båda går att ändra i inställningarna). Grafdata hämtas mer sällan än priset (till exempel dagsgrafen var 5:e minut, längre perioder en gång i timmen). Flera tickers hämtas i samma anrop där det går.
- **När Yahoo krånglar:** försök igen med växande paus (backoff), visa senast kända värde gråtonat med "uppdaterad för X min sedan". Vid spärr (HTTP 429) väntar appen längre innan den försöker igen.
- **Börsstatus** (öppen, för-/eftermarknad, stängd) tas från Yahoos uppgifter om varje ticker, inte från en egen helgdagskalender.
- **Fördröjning:** om Yahoo anger att en börs data är fördröjd visas en liten markering ("fördröjd 15 min") på raden.
- **Krypto** (Yahoos typ "CRYPTOCURRENCY", till exempel `BTC-USD`): förändringen räknas mot kursen för 24 timmar sedan, inte mot "gårdagens stängning". Det beteendet kommer från den gamla versionen. Aktier jämförs med föregående dags stängning.
- Värden visas i aktiens egen valuta.
- *Min bedömning:* **huvudpriset och förändringen gäller ordinarie handel.** Kurser före och efter börsens öppettider (främst amerikanska aktier) visas som ett eget element ("Efterhandel 189,20 +0,4 %"), som är avstängt som standard.

## Skärmen
Upplösning 1280×800. Mörkt tema, stora touchytor, grönt för upp och rött för ner.

### Statusrad (överst)
Klocka (vald tidszon), status för börserna som aktierna finns på, när kurserna senast hämtades, wifi-ikon (tryck → wifi-inställningar) och kugghjul (tryck → inställningar).

```
┌──────────────────────────────────────────────────────────────────┐
│ 14:32  Sthlm ÖPPEN  NY STÄNGD            ⟳ 2 min sedan   📶   ⚙  │
├──────────────────────────────────────────────────────────────────┤
│ TEL2 B   132,40 SEK  ▲ +1,8 %   ╱╲_╱‾‾╲╱‾   Öppn 130,10  Fg 130,05 │
├──────────────────────────────────────────────────────────────────┤
│ BTC      97 412 USD  ▼ −0,6 %   ‾╲_╱╲__╱    Hög 98 100  Låg 96 800 │
├──────────────────────────────────────────────────────────────────┤
│ ...                                                              │
```

### Radläge (standard)
- En aktie per rad. Antal rader per sida: 1–8, **standard 5**. Raderna delar på höjden (cirka 150 px vid 5 rader, cirka 95 px vid 8) och text och graf skalas med raden.
- Elementen på raden ligger i den ordning ägaren valt. Grafen tar det utrymme som blir över.
- *Min bedömning:* listan kan innehålla upp till 16 aktier. Fler aktier än rader per sida → sidorna växlar automatiskt (intervall går att ställa in) och man kan svepa mellan dem.

### Gridläge (bara priser)
- Rutor med namn, pris och förändring i procent. Rutans bakgrund är grön eller röd efter dagens rörelse.
- Rutstorleken anpassas efter antalet aktier (till exempel 2×2 för 4, 4×3 för 12, 4×4 för 16).

### Element (alla kan slås på/av och justeras per rad)
| Element | Inställningar |
|---|---|
| Namn / ticker | visa namn, ticker eller båda |
| Pris | antal decimaler |
| Förändring | procent, kronor/valuta eller båda |
| Graf | period: dag, 5 dagar, 1 månad, 1 år; visa kursgränser i grafen |
| Öppningspris | – |
| Föregående stängning | – |
| Dagens högsta/lägsta | – |
| Volym | förkortad (1,2 M) |
| 52 veckor högsta/lägsta | – |
| Valuta | – |
| Börsstatus | öppen/stängd-markering |
| Senast uppdaterad | tid sedan senaste kurs |
| Före/efter börs | pris och förändring utanför ordinarie handel; avstängt som standard |

- En **standardmall** används för nya rader, och det finns en knapp för att kopiera en rads upplägg till alla rader.
- Nya element ska kunna läggas till senare genom att en ny komponent registreras, utan ändringar i resten.

## Inställningar (bara på touchskärmen)
- Kugghjulet öppnar en redigeringsvy med stora knappar. Utanför redigeringsvyn gör en touch ingenting (utom wifi-ikonen, kugghjulet, att kvittera ett larm, sidbyte genom svep och att väcka en släckt skärm).
- **Aktier:** lägg till genom att skriva namn på skärmtangentbordet och välja bland Yahoos sökträffar (till exempel "telia" → `TELIA.ST`). Ta bort och ändra ordning genom att dra.
- **Rader och element:** slå på/av, ordna och justera varje element per rad; standardmall; kopiera till alla.
- **Visningsläge:** rad eller grid, antal rader per sida, intervall för sidbyte.
- **Uppdateringsintervall:** när börsen är öppen och när den är stängd.
- **Tidszon.**
- **Nattläge:** schema (till exempel 23–07, olika för helg) då skärmen dimmas eller släcks. Tryck väcker den.
- **Wifi** (se nedan).
- **Touch-kalibrering** (PyroTV:s 4-hörnsverktyg).
- **Uppdatering** (se nedan).
- **Om:** version, IP-adress, lagring, senaste fel från kurskällan.

## Analysverktyg
- Byggs som separata verktyg som registreras i appen, så att fler kan läggas till senare (ägaren väntar sig fler).
- **Kursgräns (första verktyget):**
  - En eller flera gränser per aktie: "över X" eller "under X".
  - Gränsen syns som en tunn streckad linje i grafen.
  - När kursen passerar gränsen blinkar raden och en banderoll visas (till exempel "TEL2 B över 140,00") tills någon trycker på den. Bara bild, inget ljud.
  - Varje gräns är antingen **engångs** (stängs av när den löst ut) eller **återkommande**. En återkommande gräns laddas om först när kursen har gått tillbaka en bit förbi gränsen (marginal, standard 0,5 %), så att den inte slår om fram och tillbaka.
  - Gränser kontrolleras på nya kurser, inte på gamla cachade värden efter en omstart.
  - *Min bedömning:* gränsen jämförs med samma pris som raden visar som huvudpris (ordinarie handel, se Kurser).
  - *Min bedömning:* **ett larm väcker inte en släckt skärm i nattläge.** Krypto handlas dygnet runt och USA-börserna på svensk kvällstid, så en skärm som tänds klockan 3 i ett hotellrum vore fel. Larm som löser ut under natten samlas och visas som banderoll ("2 larm under natten") när skärmen väcks eller schemat tar slut.

## Wifi
- **Söka och ansluta:** lista närliggande nätverk med signalstyrka och om de är låsta. Tryck → skriv lösenord på skärmtangentbordet → anslut. Tydligt besked om det lyckas eller vad som gick fel (fel lösenord, ingen IP, ingen internetanslutning).
- **Sparade nätverk:** flera nätverk sparas; enheten ansluter automatiskt till det bästa kända den hittar. Ett sparat nätverk kan glömmas eller prioriteras. Byte till ett annat sparat nätverk ska gå med ett par tryck.
- **Dolt nätverk:** kan läggas till manuellt med namn.
- **Hotellnät med inloggningssida:** NetworkManagers anslutningskontroll upptäcker läget "portal". Appen visar då en knapp "Logga in på nätverket", som öppnar inloggningssidan i ett eget Chromium-fönster ovanpå appen, med en stor "Klar"-knapp för att gå tillbaka. (Hur fönstret öppnas under sway är något som ska provas tidigt, se Risker.)
- **Företagsnät (WPA-Enterprise):** användarnamn och lösenord (PEAP/MSCHAPv2 och TTLS/PAP). *Min bedömning:* certifikatfiler stöds inte i första versionen.
- **Land för wifi** (regleringsdomän) går att ställa in, eftersom enheten kan resa utomlands.
- Utan nät fungerar allt annat; statusraden visar en tydlig nätverksikon som leder till wifi-inställningarna.
- Backend använder NetworkManager (`nmcli` eller D-Bus) med en polkit-regel, som PyroTV gör, så att appens användare får hantera wifi utan root.

## Uppdatering av appen (knapp i inställningarna)
> **Ändrat 2026-12-23 (ägarens beslut):** inga signerade releaser. Enheten jämför sin version med `VERSION` på `main` och hämtar `main` direkt. Det som står nedan om releaser, versionsanteckningar och signering gäller inte längre; resten gäller.
- Källan är **GitHub-releaser i ett publikt repo** (ingen nyckel behövs). Bara releaser som ägaren publicerat räknas; förhandsreleaser och vanliga commits ignoreras.
- **"Sök efter uppdatering"** frågar GitHub om senaste release och visar till exempel "v1.3 finns, du har v1.2", med versionsanteckningarna och en knapp "Installera".
- **Själva appen ligger på `/data`**, inte i den skrivskyddade roten:
  - `/data/app/releases/<version>/` innehåller en version vardera (kod och egen Python-miljö).
  - `/data/app/current` pekar på den aktiva versionen och byts i ett enda atomiskt steg.
  - Nedladdningen kontrolleras innan något byts. Avbryts den, finns den gamla versionen kvar orörd.
  - *Min bedömning:* **releaser signeras** (Ed25519). Den hemliga nyckeln finns bara på ägarens PC, och den publika nyckeln läggs i den skrivskyddade roten av `install.sh`. Uppdateraren kör som root och hämtar kod över hotellnät, så en kontrollsumma i samma release räcker inte: den fångar en trasig nedladdning men inte en falsk release. Ett litet skript på PC:n bygger, signerar och laddar upp releasen.
- **Automatisk återgång:** efter bytet måste den nya versionen rapportera att den är frisk (backend svarar och gränssnittet har laddat) inom cirka 60 sekunder. Annars växlar pekaren tillbaka till den förra versionen och ett meddelande visas. De två senaste versionerna sparas.
- **Uppdateraren ligger i den skrivskyddade roten** (installerad av `install.sh`), som en liten separat tjänst, så att en trasig release aldrig kan förstöra själva uppdateringsfunktionen.
- Ändringar som kräver nya systempaket (apt) eller ändringar i operativsystemet görs som tidigare via SSH med overlay avstängd. En release kan ange lägsta OS-nivå; om enheten inte uppfyller den visas det i stället för att installera.

## Utveckling och test
- Allt utom wifi, skärmsläckning och uppdateringens filbyten ska kunna köras på en vanlig PC mot låtsaskällan.
- Enhetstester för kursberäkningar (inklusive kryptoregeln), larm med marginal, inställningsfilens läsning/skrivning och reservläge, samt uppdateringens växling och återgång.
- Ett enkelt end-to-end-test i webbläsare (som PyroTV:s Playwright-test) av huvudskärmen och inställningarna.

## Tillgång till hårdvaran
Byggaren får **SSH-åtkomst till en riktig Pi 4B med 10,1"-skärmen** (ägarens beslut). Planen börjar därför med de fyra riskerna nedan, provade direkt på Pi:n, och resten byggs på resultaten. Resultaten skrivs ner i `docs/spike-results.md`. Ägaren behövs bara för det som kräver händer på plats: att titta på skärmen, trycka på den och dra ur strömmen. Det läggs in som korta kontrollpunkter i planen. Inloggning sker med SSH-nyckel; byggaren skriver aldrig in lösenord.

## Risker att prova tidigt på riktig Pi
1. Inloggningssida för hotellnät: att öppna ett separat Chromium-fönster ovanpå kiosken under sway och stänga det igen.
2. Wifi-profiler på `/data` med NetworkManager och skrivskyddad rot, över flera omstarter.
3. Släcka och väcka HDMI-skärmen (sway `output … power off/on`) och att touch fortfarande ger händelser när skärmen är släckt. Om ljusstyrkan inte kan styras över HDMI blir "dimma" en mörk överlagring i gränssnittet.
4. Uppdatering med återgång när strömmen dras mitt i en installation.

## Lämnas åt byggaren
Utseendet i detalj (typsnitt, exakta storlekar, animationer), val av grafbibliotek (litet och snabbt, till exempel uPlot), `yfinance` eller direkta Yahoo-anrop, partitionsstorlekar, filformat för release-paketet, exakta systemd-enheter och installationssteg.

## Beslut från ägaren
- Ny app från grunden; den gamla korruptade och saknade touch.
- Yahoo Finance som kurskälla (efter kontroll av alternativen).
- PyroTV:s skydd mot korruption återanvänds; ägaren har testat det och det fungerar.
- Lätt att byta nätverk, med tanke på att enheten följer med på resejobb.
- Samma skärm som PyroTV (10,1").
- 4–5 rader som standard, upp till 8, och ett gridläge med bara priser.
- Alla element ska kunna slås på/av och ändras.
- Analysverktyg, med kursgräns först; fler kan komma.
- Inställningar endast på touchskärmen.
- Uppdateringsknapp som kollar om en ny version finns och installerar den.
- Publikt GitHub-repo.
- Tillvägagångssätt A (webbapp i kiosk som PyroTV).
- Byggaren får SSH-åtkomst till en riktig Pi för att prova och testa.
- **En enda enhet, ägarens egen.** Ingen färdig SD-kortsavbildning behövs; installationen görs med ett `install.sh` i PyroTV:s stil (med manuella steg som att redigera `cmdline.txt`), och felsökning kan ske via SSH.

## Mina bedömningar (kan ändras)
Uppdateringsintervall 60 s / 15 min; nattläge med schema; kursgräns som bara bild; upp till 16 aktier med automatiskt sidbyte; tidszon i appen med systemet i UTC; WPA-Enterprise utan certifikat; appen på `/data` med atomiskt byte och automatisk återgång; ingen valutaomräkning; signerade releaser; SSH bara med nyckel; larm väcker inte skärmen i nattläge; huvudpris från ordinarie handel med före/efter börs som eget element.
