# Changelog — Eufy Lokaal

## v0.14.0 — laatst gezien per persoon, hondmeting bewaard

- Ruud 03-12: nieuwe sensor *Laatst gezien* (Eufy Lokaal). De stand is wie het laatst herkend is; in de attributen staat per persoon de tijd, de camera, het beeld en hoe vaak hij of zij de afgelopen 7 dagen per dag is gezien (`personen`, `dagen`). Het komt uit het bestaande logboek, dus de voorbije dagen staan er meteen in. Beelden van dezelfde persoon binnen 5 minuten tellen als één keer.
- Hond: de hoogste hondzekerheid (ook onder de drempel van 45 %) wordt nu per moment in het logboek bewaard in plaats van alleen in het geheugen; de meting van v0.13.2 begon na elke herstart opnieuw en leverde daardoor niets op. De verdeling staat in de diagnostiek onder `herkenning.hond_meting`. De herkenning zelf verandert niet.

## v0.13.3 — beeld in de iPhone-melding laadt weer

- Ruud 24-11: melding "Onbekend persoon gezien, Voordeur 14:49" gaf "Bijlage kan niet worden geladen - 404", terwijl het beeld wel in het logboek stond en HA niet herstart was. De beeld-URL had het token als `?token=`; de iPhone-app laadt een bijlage met een relatieve URL zonder die query. Nu staat het token in het pad: `/api/eufy_lokaal/persoon/<token>/<bestand>`. De oude vorm met `?token=` blijft werken (dashboard, oudere meldingen).
- Vast beeldtoken (`.storage/eufy_lokaal/personen/beeldtoken`) in plaats van het token per HA-run: meldingen en het logboek op het dashboard blijven ook na een herstart laden. Het livestream-token blijft per run. Het tokenbestand zelf is niet via de URL op te vragen.

## v0.13.2 — hond: meten waarom hij niet gezien wordt

- 19/20-11: in 29 opnames met een persoon (ook de avondwandeling om 22:17) is de hond nooit herkend. Om de drempel (45 %) te kunnen bepalen, wordt nu per beeld en per opname de hoogste hondzekerheid bewaard, ook onder de drempel (`hond_hoogste` in de laatste uitslag, `hond_hoogste_opnames` in de diagnostiek, de laatste 50). Verder verandert er niets.

## v0.13.1 — alleen bruikbare gezichten uit de opname

- Eerste echte proef 19-11 16:47: de HomeBase stuurt de opnames (625 videoberichten, twee keer CMD_DOWNLOAD_FINISH) en er kwamen gezichten uit, maar één persoon die voorbij liep gaf vier 'gezichten': één goed, drie van opzij, overbelicht of half. Nu telt een gezicht alleen als het (bijna) recht van voren is (neus tussen de ogen, ogen niet te dicht bij elkaar) en niet wit uitgebeten of te donker, en komen er nooit meer gezichten uit een opname dan er tegelijk personen in beeld waren. Per gezicht nieuwe waarden `frontaal`, `belichting` en `kwaliteit`; de analyse meldt `gezichten_gezien` en `gezichten_bruikbaar`.

## v0.13.0 — gezichten uit de opname

- Gevonden 19-11: wie in de achtertuin voorbij loopt, is al weg als het live beeld er is (10-15 s na de start van de opname; 4 van 4 keer niemand meer in beeld). Nu haalt de integratie na een persoon zonder gezicht de opname zelf lokaal van de HomeBase (dezelfde videoframes als de livestream, op het BINARY-kanaal, versleuteld met een eigen sleutel), neemt er 2 beelden per seconde uit (hooguit 30) en zoekt daarin personen, gezichten en de hond. Gezichten die op elkaar lijken tellen als één persoon; per persoon het grootste, scherpste gezicht.
- De namen komen 'na': eerst de gewone persoonsgebeurtenis, daarna de gebeurtenis `namen` (bron `opname`) met `namen`, `gezicht_id`/`gezicht_beeld` van een onbekend gezicht, `hond` en `moment` (zelfde als in de persoonsgebeurtenis). Het logboek krijgt de namen en het beste beeld uit de opname.
- Nieuwe dienst `eufy_lokaal.opname_bekijken` (camera, optioneel pad): haalt de nieuwste opname op en geeft de uitkomst terug (ophalen + analyse), om te testen.
- Let op: eufy-security-client meldt dat de HomeBase 3 deze opdracht weigerde (-104) met het oude protocol. Weigert hij hier ook, dan stopt het automatisch ophalen na drie keer op rij (tot een herstart) en blijft alles verder zoals het was; de uitkomst staat in de diagnostiek onder `opnames_opgehaald`.
- Alleen lezen: de nieuwe opdracht (CMD_SET_PAYLOAD met cmd 1024) mag alleen een pad op de HomeBase en onze sleutel bevatten; wissen of iets anders kan er niet mee.

## v0.12.0 — wandelen met de hond

- Nieuwe sensor *Wandelingen met de hond vandaag* (Eufy Lokaal). Afgeleid uit het logboek van alle camera's (Ruud 19-11: meestal via de achtertuin): de hond met iemand gezien, daarna 4 minuten tot 3 uur geen hond, dan de hond terug = een wandeling. Korte wandelingen tellen mee (bij regen soms 5 minuten). Wie: de herkende namen bij vertrek en terugkomst samen.
- Attributen: `onderweg` (sinds, met wie, minuten) zolang de hond met iemand weg is, `laatste` (vertrek, terug, duur, namen) en `per_persoon_14_dagen`.
- Een afleiding, geen meting: blijft iemand met de hond een paar minuten buiten beeld in de tuin, dan telt dat ook als wandeling.

## v0.11.0 — betere gezichten, ook de deurbel

- Gevonden 19-11 bij de eerste echte gezichten: na een herstart werd een opname van 4 minuten oud nog beoordeeld; het live beeld kwam toen de persoon al weg was, en uit het kleine gebeurtenisbeeld (640x360) kwam een vlek die als gezicht werd bewaard. Nu:
  - gezichten alleen nog uit het live beeld; zonder bruikbaar live beeld blijft het 'persoon';
  - een live beeld alleen als de opname hooguit 90 s oud is;
  - een gezicht moet minstens 40 pixels breed zijn (was 24) en 80 % zeker (was 60 %).
- De deurbel doet mee (Ruud 19-11). Bij aanbellen wordt de live momentopname die er toch al komt meteen beoordeeld (personen en gezichten); het gebeurtenisbeeld van dezelfde opname wordt daarna niet nog eens gemeld.
- Nieuwe schakelaar *Beeldherkenning* per camera (instelling, overleeft een herstart). Uit = geen beoordeling en geen extra live beeld, dus geen extra batterijverbruik.

## v0.10.0 — de hond

- Hetzelfde model dat personen herkent, ziet ook honden (geen extra rekenwerk). Vanaf 45 % zekerheid en 3 % van de beeldhoogte gaat *Huisdier* 30 s aan; in het beeld komt een blauw kader (personen geel).
- Alleen een hond: gebeurtenis `hond` (bron `beeldherkenning`), beeld in het logboek, geen live beeld en geen gezichten. Persoon met hond: de gewone persoonsgebeurtenis met `hond: true`; het logboek bewaart per moment of de hond erbij was.
- *Personen vandaag* telt alleen nog momenten met een persoon en heeft het attribuut `hond_vandaag`; elk moment in `laatste` heeft `hond`. *Laatste persoon* toont alleen beelden met een persoon.

## v0.9.0 — wie staat er in beeld?

- Bij een persoon op zolder of achtertuin haalt de integratie meteen een live beeld op (1920x1080, ~2 s; de camera is door de beweging al wakker). Het gebeurtenisbeeld van de HomeBase is 640x360: een gezicht is daarop ~20 pixels, te klein om te herkennen. Lukt het live beeld niet, dan wordt het gebeurtenisbeeld gebruikt.
- Per persoon wordt in het bovenste deel van het persoonsvak het gezicht gezocht (YuNet, MIT), rechtgezet op ogen, neus en mond, en omgezet in 128 kenmerken (SFace, Apache-2.0). Die worden vergeleken met de ingeleerde personen (cosinus, vanaf 0,40 dezelfde persoon). Uitkomst getoetst tegen OpenCV 5.1: zelfde gezichten op dezelfde plek, kenmerken 0,998 gelijk.
- Inleren: een onbekend gezicht wacht 7 dagen op een naam (hooguit 50). Een naam geven kan met een knop in de melding (actie `EUFY_GEZICHT|<id>|<naam>`), met de dienst `eufy_lokaal.gezicht_inleren` of via het dashboard. Per persoon worden hooguit 20 sets kenmerken bewaard, geen foto's. `eufy_lokaal.persoon_vergeten` wist iemand.
- De gebeurtenis heet nu `bekend_persoon` (met `namen` en `persoon`, bv. "Jill en Ruud") of `onbekend_persoon` (met `gezicht_id` en `gezicht_beeld` van het eerste onbekende gezicht). *Persoon* krijgt het attribuut `namen`; het logboek bewaart de namen per moment. *Persoon* gaat daardoor een paar seconden later aan (live beeld + gezichten).
- Nieuwe sensor *Gezichten zonder naam* met de lijst wachtende gezichten (beeld, camera, tijd) en per persoon het aantal ingeleerde gezichten.
- Het rekenwerk staat nu apart (`rekenen.py`) en kent ook BatchNorm, PRelu, Gemm en gewone groepsconvoluties; `tools/omzetten.py` zet een ONNX-model om.

## v0.8.0 — personen herkennen, lokaal

- De HomeBase 3 zegt lokaal niet óf er een persoon in beeld is (zie v0.7.15); de sensoren *Persoon* gingen daardoor nooit aan (19-11: 0 keer in 7 dagen, tegen 373 keer beweging bij de deurbel). Nu beoordeelt de integratie zelf het beeld dat de HomeBase bij elke beweging opslaat. Er wordt geen stream gestart en er gaat niets naar buiten.
- Alleen voor camera's die geen deurbel zijn (nu: zolder en achtertuin). De deurbel doet niet mee.
- Het model is YOLOX-tiny (Apache-2.0), meegeleverd in `model/personen.npz` (9 MB) en uitgerekend met alleen numpy: geen extra pakketten, dus niets dat bij een update van Home Assistant kan ontbreken. Rekentijd ongeveer 0,2 s per beeld, één beeld tegelijk, buiten de event-loop. De uitkomst is getoetst tegen onnxruntime (afwijking < 0,02).
- Een persoon telt vanaf 45 % zekerheid en 6 % van de beeldhoogte. Dan gaat *Persoon* 30 s aan, komt er een gebeurtenis `eufy_lokaal_gebeurtenis` (soort `onbekend_persoon`, bron `beeldherkenning`, met zekerheid, aantal en een link naar het beeld) en wordt het beeld met kader bewaard.
- Nieuw per camera: beeld *Laatste persoon* en sensor *Personen vandaag* (met de laatste 20 momenten, de laatste uitslag en de rekentijd). Het logboek staat in `.storage/eufy_lokaal/personen/`, 14 dagen, hooguit 300 beelden per camera, en overleeft een herstart.
- Een oud beeld (ouder dan 10 minuten, zoals het eerste beeld na een herstart) wordt wel beoordeeld maar geeft geen melding.
- Let op: het beeld komt pas als de opname klaar is; *Persoon* loopt dus tot ongeveer een minuut achter op *Beweging*. Er wordt één stilstaand beeld per opname beoordeeld.

## v0.7.21 — accutemperatuur als temperatuur

- Gevonden bij de opschoonronde van 02-11: de drie sensoren *Batterijtemperatuur* (`*_battery_temp`, °C) hadden geen `device_class`. Een parametersensor in °C krijgt nu `temperature`, zodat Home Assistant hem als temperatuur toont en omrekent. Geeft zo'n sensor geen getal, dan is hij onbekend in plaats van een tekst.

## v0.7.20 — momentopname van de camera's

- Gevonden bij de opschoonronde van 22-10: *Live momentopname* van achtertuin en zolder was sinds 11-10 onbeschikbaar. Er wordt daar nooit aangebeld, dus er kwam nooit een momentopname. De entiteit toont nu het laatste beeld van de HomeBase zolang er geen live beeld is; het attribuut `bron` zegt welk beeld het is (`live` of `laatste beeld (HomeBase)`).
- De momentopname van de zolder (S350, 4K) mislukte steeds met een lege `TimeoutError`: er kwamen wel frames en keyframes binnen, maar met 4 frames werd het nooit een beeld. Nu worden na een mislukte poging meer frames verzameld (tot 60) en via de parser van FFmpeg gedecodeerd (een keyframe dat over meerdere berichten verdeeld is, lukt zo ook), wordt ook de andere codec (H.264/H.265) geprobeerd, en is de time-out 20 s in plaats van 12 s.
- Lukt het toch niet, dan zegt de fout hoeveel frames en keyframes er kwamen, welke codec en waarom het decoderen mislukte. De ruwe videodata staat dan in `.storage/eufy_lokaal/momentopname_<serienummer>_mislukt.bin` voor de analyse.

## v0.7.19 — livestream blijft bereikbaar na herladen

- Gevonden bij de HA-controle van 17-10: de stream van de deurbel gaf sinds 16-10 elke ~15 minuten "404 Not Found" (113 keer). Het livestream-token hoorde bij de coördinator; na het herladen van de integratie kwam er een nieuw token, terwijl de stream van Home Assistant de oude URL bleef gebruiken.
- Nu één token per Home Assistant-run (in `hass.data`): herladen houdt hetzelfde token.

## v0.7.18 — diagnose niet meer in de database

- De diagnosesensoren *Eufy lokaal* (~8,5 KB) en *P2P* van de HomeBase (~4,4 KB, pakket- en hexdumps) schreven hun attributen bij elke update naar de recorder: samen ongeveer 60 MB per dag. Die attributen gaan niet meer naar de database; live blijven ze gewoon zichtbaar, net als in de diagnostiek.

## v0.7.17 — live momentopname overleeft een herstart

- *Live momentopname* stond alleen in het geheugen. Na elke herstart van Home Assistant waren de momentopnames van deurbel en camera's onbeschikbaar, tot er weer werd aangebeld of de dienst `eufy_lokaal.momentopname` liep. Het laatste beeld per camera wordt nu ook bewaard in `.storage/eufy_lokaal/` en bij het opstarten teruggezet, met tijd en reden. Het attribuut `bewaard` zegt of het beeld van voor de herstart is.

## v0.7.16 — alleen zinvolle parameters

- De HomeBase stuurt per camera ook alle instellingen van andere apparaattypen mee. Nog maar 12 parameters worden een eigen entiteit, met Nederlandse naam en eenheid: PIR-sensor, status-LED, batterijtemperatuur, dagen in gebruik, detecties en opnames totaal, luidsprekervolume, microfoon/luidspreker uit, clipduur, bewegingsgevoeligheid en nachtzichtmodus. De rest wordt bij het opstarten opgeruimd en blijft zichtbaar in *Lokale parameters*.

## v0.7.15 — gefilterde opnamevraag weer uit

- De HomeBase 3 negeert het filter `detection_type`: elke soort gaf dezelfde 20 opnames, waardoor alle recente opnames ten onrechte als persoon, huisdier én voertuig werden gemeld. De gefilterde vragen zijn weer weg. Lokaal is alleen beweging (trigger 2) en aanbellen (8) te bepalen.

## v0.7.14 — detectiesoorten via gefilterde opnamevraag

- De HomeBase 3 kent de lokale vraag met uitsneden (10017) niet (ERROR_NO_SUPPORT). Nu vraagt de integratie per soort (persoon, voertuig, huisdier) de opnames van vandaag op met het filter `detection_type`; opnames die terugkomen krijgen die soort. Negeert de HomeBase het filter (dezelfde lijst als zonder filter), dan gebeurt er niets; de uitkomst staat in de diagnostiek onder `detectiefilter`.

## v0.7.13 — live kijken is geen persoon

- `trigger_type` 4 blijkt bij de HomeBase 3 een opname door live kijken (app of HA), niet een persoon. Zulke opnames geven geen gebeurtenis meer; beweging komt nu uit de opname zelf (2 = beweging, 8 = aanbellen) in plaats van alleen uit de teller.
- Persoon, huisdier, voertuig, geluid en pakket komen alleen uit de uitsneden (detection_type); die staan nu per opname in het attribuut `opnames` van *Opnames*.

## v0.7.12 — persoon, huisdier, voertuig, geluid en pakket

- Uit de database van de HomeBase: `trigger_type` (4 = persoon, 8 = aanbellen) van elke opname en de uitsneden (`detection_type`: 1/2 persoon, 4 voertuig, 8 huisdier, 128 geluid, 256 huilen, 512/1024 pakket) via een lokale databasevraag (10017). Elke nieuwe opname (laatste 10 minuten) zet de bijbehorende detecties aan en geeft een gebeurtenis, één keer per soort.
- Een bekende persoon (person_id) wordt *bekend_persoon*.

## v0.7.11 — beelden direct na het opstarten

- Zodra de lokale sessie staat, worden laatste beelden en opnames meteen opgevraagd. Lukte de eerste verbinding niet, dan bleven ze tot 5 minuten onbeschikbaar.

## v0.7.10 — meetversie voor detectiesoorten

- *Opnames* toont nu het volledige record van elke opname en de ruwe laatste info van de HomeBase (attribuut `laatste_info_ruw`, niet in de recorder). Daarmee worden de codes voor persoon, dier en voertuig herleid.

## v0.7.9 — beweging sneller in HA

- Na elk bericht van een camera (wakker, beweging, live) wordt de laatste info na 3, 15, 40 en 75 s opgevraagd. Een opname staat pas in de database als hij klaar is; zo zie je beweging en beeld binnen ongeveer een minuut in plaats van tot 5 minuten later.

## v0.7.8 — beweging van camera's

- De HomeBase stuurt lokaal geen bewegingsbericht (2037) voor camera's; alleen aanbellen komt zo binnen. Beweging wordt nu herkend aan de gebeurtenisteller in de database: loopt die op, dan gaat *Beweging* 30 s aan en verschijnt het nieuwe beeld.
- Een camera die wakker wordt (bericht 1400) laat na 3 en 12 s de laatste info opvragen, zodat beweging en beeld snel binnen zijn.

## v0.7.7 — geen dubbele ruimtenaam in entiteit-ID's

- Heet een camera net als zijn ruimte (Zolder op de zolder), dan wordt het ID `zolder_…` in plaats van `zolder_zolder_…`.

## v0.7.6 — entiteit-ID's volgen de ruimte

- Eenmalig worden de entiteit-ID's opnieuw gemaakt zoals Home Assistant dat zelf doet (ruimte + apparaat + naam). Na het verplaatsen van een camera naar een andere ruimte gaf Home Assistant de oude ID's terug.

## v0.7.5 — geen dubbele parameters

- Parameters die al een eigen entiteit hebben (batterij, wifi-signaal, alarmstand, bewakingsstand, LAN-IP) worden geen extra parameter-entiteit meer; bestaande worden opgeruimd.

## v0.7.4 — alleen parameters met een naam

- Parameters zonder bekende naam ("Parameter <nummer>") worden geen entiteit meer; bestaande worden bij het opstarten uit het entiteitenregister verwijderd.

## v0.7.3 — gebeurtenisbeeld sneller binnen

- Na een gebeurtenis (beweging, aanbellen) wordt het nieuwe beeld na 4 én na 15 s opgevraagd, zodat **Laatste beeld** vrijwel direct bijgewerkt is (nodig om beelden bij beweging op te slaan).

## v0.7.2 — momentopname robuuster, H.265

- Momentopname: SPS/PPS uit eerdere frames worden voor het keyframe gezet en er worden een paar frames gedecodeerd tot er beeld is; lukt het niet, dan het volgende keyframe.
- H.265 (HEVC) wordt herkend (streamsoort in de kop of de NAL-kop) en zo ook in de livestream en de momentopname gebruikt.

## v0.7.1 — live momentopname bij aanbellen

- Bij aanbellen haalt de integratie meteen een **live beeld** op: livestream kort starten, het eerste keyframe naar JPEG (PyAV + Pillow), stream direct weer stoppen. Te zien als **Live momentopname** (image-entiteit) en als gebeurtenis `eufy_lokaal_momentopname`.
- Dienst `eufy_lokaal.momentopname` (doel: een camera) voor hetzelfde op elk moment.

## v0.7.0 — geluid, aanbellen en detecties, alle parameters als entiteiten

- **Geluid** in de livestream: AAC (ADTS) van de HomeBase gaat mee in de MPEG-TS.
- **Gebeurtenissen**: de HomeBase 3 meldt lokaal beweging, persoon, aanbellen enz. (CMD_NOTIFY_PAYLOAD → 2037). Per camera binaire sensoren **Beweging**, **Persoon**, **Huisdier**, **Voertuig**, **Geluid**, **Pakket** en bij de deurbel **Aangebeld** (30 s aan), een **Gebeurtenis**-entiteit (event) en de bus-gebeurtenis `eufy_lokaal_gebeurtenis`. Direct daarna wordt het nieuwe beeld opgehaald.
- **Alle parameters** die de HomeBase lokaal geeft, zijn nu een eigen (diagnose)entiteit, met een leesbare naam waar die bekend is.

## v0.6.2 — livestream werkt; zuiniger en veiliger

- Getest: Schuur/zolder (S350) 4K 15 fps en de deurbel (E340) 1600×2200, frames ontsleuteld zonder fouten.
- Na de maximale duur (10 min) 5 minuten rust: een lezer die blijft herverbinden kan een batterijcamera niet eindeloos laten streamen.
- Minder rekenwerk per videopakket (honderden per seconde).
- `herverbonden`: waarom de sessie opnieuw werd opgebouwd.

## v0.6.1 — camera's van alle apparaten

- `via_device` weggelaten: Home Assistant weigerde daardoor de camera-entiteiten van twee van de drie camera's.

## v0.6.0 — stap 6: livestream, lokaal

- Per camera een **camera-entiteit**: stilstaand beeld = het laatste gebeurtenisbeeld; live beeld op vraag via de HomeBase (geen cloud).
- Startopdracht per cameratype zoals eufy-security-client op een HomeBase 3; per stream een eigen RSA-sleutel, de HomeBase versleutelt daarmee de AES-sleutel van de frames.
- Frames (H.264) worden per kijker in MPEG-TS verpakt (PyAV) en via `/api/eufy_lokaal/live/<sn>?token=…` geserveerd; dat is de `stream_source`, zodat go2rtc/WebRTC en HLS werken.
- Zonder kijkers stopt de stream na 20 s, en na 10 minuten altijd (batterij). Nog zonder geluid.
- Videopakketten die door elkaar binnenkomen worden weer op volgorde gezet.
- Naar de HomeBase gaat nog steeds alleen wat nodig is: bewakingsstand, leesvragen, livestream starten/stoppen (broncodetoets).

## v0.5.4 — einddatum telt niet mee

- De HomeBase leest de einddatum als "tot": de vraag loopt nu van vandaag tot morgen.

## v0.5.3 — opnames van vandaag

- De HomeBase geeft bij een begindatum de oudste opnames vanaf die dag; de vraag gaat nu over vandaag (tot 50), zodat de nieuwste erin staan.

## v0.5.2 — alle beelden, opnames per datum

- Afbeeldingen in de URL-variant van base64 (`-`/`_`) worden nu ook gelezen; daardoor ontbrak het beeld van één camera.
- Opnames via CMD_DATABASE_QUERY_BY_DATE (10006, platte lijst); 10017 blijft herkend.
- `database_antwoorden` en tekst bij onbekende berichten in de diagnose.

## v0.5.1 — vragen één voor één

- De HomeBase beantwoordt één databasevraag of afbeelding tegelijk: vragen gaan nu in een rij, de volgende pas na het antwoord (of na 15 s).
- Base64 van afbeeldingen robuuster (witruimte, ontbrekende opvulling); bij een mislukt beeld staat de oorzaak in `laatste_fout`.
- `antwoorden`: de laatste returncodes van de HomeBase.

## v0.5.0 — stap 5: laatste beeld en opnames, lokaal

- Per camera een **Laatste beeld** (image-entiteit): de HomeBase geeft het pad van het laatste gebeurtenisbeeld (database, 10013), de integratie haalt de JPEG lokaal op (CMD_DATABASE_IMAGE, 1308). Beelden met de kop "eufysecurity" worden ontsleuteld (getoetst tegen eufy-security-client).
- Per camera **Opnames**: opnames van gisteren en vandaag op de HomeBase (database, 10017), de laatste 10 met tijden en pad in de attributen.
- Elke 5 minuten bijgewerkt, en 8 s na elke melding of wisseling van de alarmstand.
- Naar de database gaan alleen leesvragen (10013, 10017); wissen of wijzigen wordt geweigerd (toets).

## v0.4.0 — stap 4: bewakingsstand lokaal instellen

- Nieuw: **Bewakingsstand** (select: weg, thuis, schema, aangepast 1-3, geofence, uitgeschakeld) en **Alarm** (alarmpaneel: weg, thuis, aangepast, uitschakelen) per HomeBase.
- Zoals de app op firmware ≥ 2.0.7.9: CMD_SET_PAYLOAD (1350) met CMD_SET_ARMING (1224), versleuteld. De integratie wacht op de returncode van de HomeBase en meldt een weigering als fout; daarna worden de parameters ververst.
- Een melding van een nieuwe alarmstand (ook vanuit de app) ververst de parameters, zodat de bewakingsstand meeloopt.
- Het enige dat de integratie verandert is de bewakingsstand; de broncodetoets bewaakt dat.
- RSA-fout bij de sessiesleutel geeft nu de oorzaak.

## v0.3.0 — stap 3: lokale berichten en parameters (alleen lezen)

- Na de sessiesleutel vraagt de integratie CMD_CAMERA_INFO (1103) op: alle parameters van HomeBase en apparaten, lokaal. Elke 10 minuten opnieuw. Verstuurde opdrachten worden herhaald tot de HomeBase ze bevestigt.
- Berichten die de HomeBase uit zichzelf stuurt (alarmstand, vertraagd alarm, meldingen) gaan als gebeurtenis `eufy_lokaal_bericht` de bus op, met station en apparaat.
- Nieuwe sensoren: per station **Alarmstand** en **Laatste melding**; per station en apparaat **Lokale parameters** (diagnose, niet in de recorder).
- Batterij en wifi-signaal nemen de lokale waarde als die er is (attribuut `bron`).
- Nog steeds niets dat iets verandert: alleen GATEWAYINFO en CAMERA_INFO gaan naar de HomeBase (broncodetoets).

## v0.2.4 — sessiesleutel: eerst niveau 1 ontsleutelen

- Het GATEWAYINFO-antwoord op het CONTROL-kanaal is zelf met de sleutel van niveau 1 versleuteld; daarbinnen staan het cipher-id (op de HomeBase: 189) en het RSA-blok. Getoetst op een echt pakket van de HomeBase 3.

## v0.2.3 — sessiesleutel van de HomeBase 3

- De HomeBase 3 (firmware 3.8) antwoordt op CMD_GATEWAYINFO via het CONTROL-kanaal (soort 2); dat kanaal wordt nu ook gelezen.
- Het antwoord (144 bytes) heeft geen returncode: cipher-id, twee lege bytes en één RSA-blok. Beide vormen worden geprobeerd, de cloud beslist.
- `sleutel_pogingen` laat per poging zien wat er gebeurde.

## v0.2.2 — sessie blijft staan, DATA-inhoud zichtbaar

- Niet meer elke minuut opnieuw verbinden: de poort in het zoekantwoord wisselt per ronde, alleen het IP telt nog.
- `laatste_data`: inhoud van binnenkomende DATA-pakketten met wat ermee gebeurde; `voorbeelden`: het eerste pakket van elke soort.

## v0.2.1 — P2P-diagnose

- Elk P2P-pakket wordt geteld per soort, in en uit (`pakketten_in`, `pakketten_uit`), met de koppen van de laatste pakketten (`laatste_pakketten`).
- De meting loopt door over herverbindingen; `uitval` telt nu correct.
- Een sessie geldt als levend zolang er binnen 30 s iets binnenkomt (niet alleen PONG).

## v0.2.0 — stap 2: een lokale, versleutelde P2P-sessie met de HomeBase

Stap 1 vond de HomeBase lokaal (192.168.2.52, ~20 ms). Nu een eigen sessie:

- **Verbinden**: CHECK_CAM met de p2p_did naar het gevonden adres (en ±3
  poorten), wachten op CAM_ID; daarna elke 5 s PING, en PONG op elke PING
  van het station. Geen PONG in 20 s = uitval; bij de volgende zoekronde
  (elke minuut) wordt opnieuw verbonden.
- **Sessiesleutel**: eerste opdracht CMD_GATEWAYINFO (1100). Het antwoord
  geeft een cipher-id en een RSA-versleutelde sleutel; de RSA-sleutel komt
  één keer uit de cloud (`v2/app/cipher/get_ciphers`) en wordt bewaard
  zolang de integratie draait. Lukt dat niet: niveau 1 (sleutel uit
  serienummer en p2p_did).
- **Berichten**: elk DATA-pakket krijgt een ACK, wordt in volgorde gezet en
  ingelezen (16 bytes kop "XZYH"), ook als het over meerdere pakketten
  loopt; versleutelde inhoud wordt met de sessiesleutel ontsleuteld. Deze
  stap telt per opdracht wat het station stuurt - de basis voor stap 3.
- **Alleen lezen**: buiten CHECK_CAM, PING/PONG, ACK en CMD_GATEWAYINFO
  stuurt deze versie niets (broncodetoets).
- Nieuwe sensor per station: **P2P** (verbonden, versleuteld / niet
  verbonden), met rtt, versleutelingsniveau, aantal berichten per opdracht
  en de laatste berichten.

Tests: 26 (o.a. RSA-vector uit Node.js, berichten over meerdere pakketten,
volledige sessie tegen een nagebootst station).

## v0.1.2 — eigen icoon

Een eigen icoon in `brand/` (schild met cameralens), zodat de integratie in
Home Assistant herkenbaar is. Bewust geen Eufy-logo: dat is een merk van
Anker en dit project is daar niet aan verbonden.

## v0.1.1 — de HomeBase lokaal zoeken op het goede adres

Eerste meting 11-10 13:00: ingelogd, 1 station (HomeBase T8030) en 3
apparaten gevonden, maar "niet lokaal gevonden". Oorzaak: `ip_addr` uit de
cloud is het publieke IP (86.88.x.x), dus de zoekvraag ging het internet op.
Nu: het LAN-adres uit stationparameter 1176 (CMD_GET_HUB_LAN_IP, alleen als
het een thuisnetadres is), de broadcast daarvan, de broadcastadressen van
Home Assistant zelf en 255.255.255.255 - nooit een publiek adres. De sensor
IP-adres toont het LAN-adres (het publieke staat als attribuut). De
gebruikte zoekadressen staan in de sensor "Eufy lokaal".

## v0.1.0 — stap 1: inventaris uit de cloud en de stations lokaal vinden

Gevraagd 11-10-2026: "Kun je ook de eufy zaken lokaal implementeren? Dit zou
een aparte integratie kunnen worden" - "Alles, ook al wordt de integratie
groot."

- **Cloud** (`cloud.py`): API-adres per land, inloggen met
  `v2/passport/login_sec` (wachtwoord AES-256-CBC met een ECDH-geheim,
  P-256), 2FA per e-mail en captcha, apparaat vertrouwen na een code,
  versleutelde station- en apparatenlijst. Token en sleutels bewaard in de
  config entry (zonder wachtwoord in de sessie), dus geen nieuwe login bij
  een herstart; bij een verlopen login vraagt HA om opnieuw in te loggen.
  Getoetst tegen Node.js-crypto (zelfde publieke sleutel, zelfde geheim,
  zelfde versleuteling).
- **Lokaal vinden** (`p2p.py`): elke minuut een LOCAL_LOOKUP (`f1 30`) naar
  het IP van elk station en het broadcastadres op UDP 32108; het antwoord
  (`f1 41`) bevat de p2p_did, die met de cloud wordt vergeleken. Verder
  stuurt deze versie het station niets.
- **Sensoren**: "Eufy lokaal" (samenvatting), per station Lokaal, Firmware
  en IP-adres, per apparaat Batterij en Wifi-signaal waar bekend.
- **Diagnose** zonder wachtwoord, token, sleutels of licenties.

Tests: 14 (versleuteling tegen Node-vectoren, inloggen tegen een
nagebootste cloud, zoeken tegen een nagebootst station).
