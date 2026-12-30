# Scouting Ruimteplanner

Een lokale Home Assistant-integratie met een eigen reserveringskalender en een Nederlandstalige Lovelace-kaart. De integratie bewaart de ruimtes, boekingen, uitzonderingen en verlengingen in Home Assistants versiegebonden opslag. De kaart en de ruimteprogramma’s lezen dezelfde kalender. De planner gebruikt de tijdzone van de HA-installatie.

## Installeren via HACS

De integratie en de Lovelace-kaart worden samen geïnstalleerd. Onderstaande stappen gelden zodra de repository op GitHub is gepubliceerd. De eigen kalender begint op een nieuwe installatie leeg en de thermostaatbesturing staat standaard op simulatie.

1. Open **HACS → ⋮ → Aangepaste repositories**. Vul `https://github.com/Timminater/scouting-planner` in, kies het type **Integratie** en voeg de repository toe.
2. Zoek **Scouting Ruimteplanner** in HACS, kies **Downloaden** en herstart Home Assistant.
3. Ga bij een eerste installatie naar **Instellingen → Apparaten & diensten → Integratie toevoegen** en kies **Scouting Ruimteplanner**.
4. Vernieuw de browserpagina. De integratie laadt de kaartmodule automatisch. Open je dashboard en kies **Dashboard bewerken → Kaart toevoegen → Scouting Ruimteplanner**. Voor handmatige kaartconfiguratie volstaat het volgende.

```yaml
type: custom:scouting-ruimteplanner
# Optioneel:
title: Ruimteplanner        # kop van de kaart
view: week                  # day, week of month bij openen
rooms: [Grote zaal, Keuken] # alleen deze ruimtes tonen (naam of ID)
```

In een dashboard met secties neemt de kaart automatisch de volle breedte.

### Wat is er nieuw in 0.4.2

- Dezelfde ruimte mag in meerdere boekingen tegelijk voorkomen. Dit geldt ook voor verhuur, bestaande boekingen, terugkerende activiteiten en verlengen op een wanddisplay. De kaart laat zien waar activiteiten overlappen. Je kunt direct opslaan.
- De vroegst gestarte activiteit die nog loopt bepaalt de temperatuur per ruimte. Bij een gelijke start geldt de hoogste gevraagde temperatuur. Ook als er drie of meer groepen zijn, neemt na vertrek van de eerste de eerstvolgende actieve groep het over.
- Voorbeeld voor de Keuken. Bevers gebruiken de keuken van 16.00 tot 20.00 uur op 17,5 °C. R/S start om 19.00 uur en blijft tot 22.00 uur. De temperatuur van R/S geldt vanaf 20.00 uur. Verlengen de Bevers tot 20.30 uur, dan neemt R/S om 20.30 uur over.
- Bestaande boekingen blijven staan. Een nieuwe import en een firmware-update van de displays zijn niet nodig.

### Wat is er nieuw in 0.4.0

- **Popups** voor boekingen, wijzigingen, bevestigingen en ruimtebeheer in plaats van tekst onder het rooster. Op een telefoon openen ze schermvullend.
- **Maandweergave** naast dag en week. Klik op een dag om naar de dagweergave te gaan.
- **Klik in een lege cel** of op de tijdlijn om een boeking te starten met ruimte, dag en tijd al ingevuld. Tijdens het invullen controleert de kaart direct of de boeking past.
- **Live bijgewerkt**: wijzigingen vanaf een ander apparaat of een wanddisplay verschijnen meteen. Na middernacht springt de kaart vanzelf naar de nieuwe dag.
- **Thema en mobiel**: de kaart volgt het HA-thema, ook donker, en toont op smalle schermen een agenda-lijst.
- **Geen rollen meer**: iedere Home Assistant-gebruiker beheert de planning. Alleen gebouwbeheerders hebben een HA-account; gebruikers van het gebouw bedienen de wanddisplays.
- **Thermostaat**: de planner stuurt alleen bij een overgang (voorverwarmen, een wisseling van de leidende boeking of een wijziging van haar temperatuur). Een temperatuur die iemand op het wanddisplay instelt, blijft staan zolang dezelfde boeking en haar ingestelde doeltemperatuur leidend blijven.
- Ook activiteiten met verschillende temperaturen kunnen een ruimte delen.
- **Verlengen** kan tot twaalf uur na de geplande eindtijd.
- De planner controleert alleen lopende en toekomstige activiteiten op overlap.

### Updates en overstappen vanaf 0.1.0

Installeer de aangeboden update via HACS, herstart Home Assistant en vernieuw de browserpagina. De kaart gebruikt het versienummer van de integratie voor haar downloadadres. Je bestaande dashboardkaart gebruikt bij elke versie hetzelfde kaarttype.

Bij een overstap vanaf de handmatige versie laat je de bestaande configuratievermelding staan en download je de integratie via HACS naar dezelfde map. Zo blijft de bestaande opslag met ruimtes, boekingen en instellingen gekoppeld. Verwijder na de overstap de oude handmatig toegevoegde dashboardbron `/scouting-planner/card.js` uit de bronnenlijst of de bestaande YAML-bronnenconfiguratie. De kaart op het dashboard zelf kun je laten staan.

### Handmatige installatie

Kopieer uit het bronpakket alleen `custom_components/scouting_planner` naar `custom_components` in je Home Assistant-configuratiemap, zodat het manifest op `custom_components/scouting_planner/manifest.json` staat. Herstart Home Assistant en volg stap 3 en 4 hierboven.

## Uitbrengen van een versie

De beoogde publieke GitHub-repository is `Timminater/scouting-planner`. Plaats `hacs.json`, deze README en de map `custom_components` in de hoofdmap van de repository. Neem ook de tests en de meegeleverde `.gitignore` op. Geef de repository een beschrijving en onderwerpen, bijvoorbeeld `home-assistant`, `hacs` en `scouting`. Kies je een ander repositoryadres, pas dan de documentatie- en issuelinks in het integratiemanifest en het adres in deze handleiding aan.

Verhoog voor elke release het veld `version` in `custom_components/scouting_planner/manifest.json`, ook bij een wijziging die alleen de kaart betreft. Publiceer voor die commit een GitHub Release met dezelfde versie, bijvoorbeeld `v0.2.0`. HACS haalt de integratiemap en de meegeleverde kaart uit de broncode bij die tag. Er is geen apart releasebestand voor de kaart nodig. [HACS-publicatievereisten](https://www.hacs.xyz/docs/publish/start/) · [Integratiestructuur](https://www.hacs.xyz/docs/publish/integration/)

## Eerste gebruik

1. Kies op de kaart **Ruimtes → Ruimte toevoegen**. Geef de ruimte een naam, een basistemperatuur en eventueel een thermostaat en voorverwarmtijd.
2. Kies **Nieuwe boeking** of klik in een lege cel van het rooster. Een opkomst staat standaard op wekelijks, verhuur op eenmalig. Vink de ruimtes aan en kies per ruimte een temperatuur. Gebruik **Extra tijd** als een ruimte langer nodig is. Je ziet meteen de eindtijd per ruimte en onderin het formulier of de boeking past.
3. Klik op een boeking voor de details. Daar kun je één datum of de reeks vanaf die datum wijzigen of afzeggen, en een lopende boeking per ruimte met 30 minuten verlengen of vrijgeven.

Via **Instellingen → Apparaten & diensten → Scouting Ruimteplanner → Configureren** kun je terug naar simulatie. Schakel na een Scheduler-import de besturing uitsluitend via het migratiescript in. Zonder zo’n import kan dit via Configureren, buiten een boeking en met bereikbare thermostaten in de juiste stand. Dezelfde kalender blijft in gebruik.

## Ruimtebeheer

- Iedere ruimte heeft een eigen vaste ID, basistemperatuur, optionele thermostaat en voorverwarmtijd. Een thermostaat kan aan één ruimte gekoppeld zijn.
- Een naamswijziging werkt door in de planner en het ruimteprogramma. Hetzelfde programma blijft aan dezelfde ID gekoppeld.
- Een ruimte met lopende of toekomstige boekingen kan pas buiten gebruik zodra de boekingen verplaatst, afgezegd of beëindigd zijn. Bij een reeks kan dat met **Afzeggen → Reeks vanaf hier stoppen**.
- Een buiten gebruik gestelde ruimte verdwijnt uit nieuwe boekingen. De planner toont haar nog op dagen waarop ze geboekt was. **Herstellen** gebruikt dezelfde ID, zodat de historie één geheel blijft.
- Iedere Home Assistant-gebruiker kan plannen en ruimtes beheren. De kaart toont per boeking wie haar heeft aangemaakt.

## Boekings- en verwarmingsregels

- Een boeking voor meerdere ruimtes wordt in één keer gecontroleerd en opgeslagen. De kaart meldt in welke ruimtes de tijden overlappen. De oude instelling voor exclusief gebruik heeft geen invloed meer.
- Met **Extra tijd** plan je per ruimte 0 tot 720 minuten boven op de algemene eindtijd. Boek bijvoorbeeld de zaal en keuken van 19.00 tot 21.00 uur en vul bij de keuken 60 minuten in. De zaal is vanaf 21.00 uur weer beschikbaar, de keuken vanaf 22.00 uur. De extra tijd geldt ook voor herhalingen. De knop **+30 min** verlengt vanaf de geplande eindtijd van de betreffende ruimte.
- Onder **Herhaling** kies je **Eenmalig**, **Wekelijks**, **Eens per 2 weken** of **Maandelijks**. Bij een reeks zie je de eerstvolgende drie datums na de begindatum. Vul je een laatste datum in, dan toont de kaart alleen herhalingen tot en met die dag.
- Bij **Maandelijks** bepaalt de begindatum de opties. Kies bijvoorbeeld maandag 4 januari 2027 voor de 4e van elke maand of de eerste maandag. Valt de start op de laatste maandag, dan kun je ook steeds de laatste maandag kiezen. Bestaat een vaste datum in een kortere maand niet, dan geldt de laatste dag van die maand.
- Via **Wijzigen** kun je één boeking aanpassen of de reeks vanaf de gekozen boeking wijzigen. Eerdere boekingen en afzonderlijke uitzonderingen op latere datums blijven behouden.
- Terugkerende activiteiten blijven op dezelfde lokale kloktijd bij zomer- en wintertijd. Een activiteit waarvan de start- of eindtijd in het ontbrekende voorjaarsuur valt, wordt overgeslagen. Bij de dubbele tijd in het najaar geldt het eerste voorkomen.
- **Doeltemperatuur.** Bij één actieve boeking geldt haar temperatuur, vóór de start al tijdens de voorverwarmtijd. Zonder boeking geldt de basistemperatuur.
- **Overlap.** Komt er een tweede groep bij terwijl de ruimte al in gebruik is, dan blijft de thermostaat staan zoals hij staat, ook als iemand de temperatuur met de hand heeft verhoogd. Zodra de eerste boeking eindigt, krijgt de vroegst gestarte resterende boeking voorrang. Bij een gelijke start geldt de hoogste temperatuur. Als alleen een later gestarte groep vertrekt, blijft de ingestelde temperatuur staan.
- **Handmatig bijstellen.** De planner past de temperatuur aan wanneer de leidende boeking of het geplande doel verandert, ook bij voorverwarmen en terugkeer naar de basisstand. Daartussen blijft een temperatuur die op het wanddisplay is ingesteld staan, ook na een herstart van HA. De waarde wordt afgerond op de stapgrootte en grenzen van de thermostaat. De planner controleert de teruggelezen doeltemperatuur en probeert bij uitblijven van bevestiging maximaal drie keer per ongewijzigde opdracht. Hij blijft controleren op een late bevestiging. De kaart toont een waarschuwing bij een fout of begrensd doel. Bij uitgeschakelde verwarming of ventilatiestand blijft de handmatig gekozen stand behouden. Bij een nieuwe koppeling krijgt de nieuwe thermostaat het actuele programma. Controleer de oude thermostaat zelf, die houdt zijn laatste instelling.
- De planner schrijft alleen naar een gekoppelde thermostaat wanneer aansturing bij de installatie is ingeschakeld. Schakel je van simulatie naar aansturing, dan zet de planner alle thermostaten één keer op het actuele programma.
- Met **+30 min** verschuift uitsluitend de eindtijd van de gekozen activiteit in de gekozen ruimte, tot maximaal twaalf uur na de geplande eindtijd. De boeking kan daardoor overlappen met een volgende activiteit. **Vrijgeven** beëindigt het gebruik voor één ruimte. Een herhaalde aanvraag met dezelfde oude eindtijd kan geen tweede verlenging veroorzaken.
- De server berekent overlap buiten de hoofdtaak van Home Assistant en controleert bij opslag de actuele planningsversie onder één slot. Bij gelijktijdige wijzigingen toont de kaart de actuele boeking. Je eigen invoer blijft zichtbaar totdat je de nieuwste versie laadt of het venster sluit. Ook afzeggen, ruimtebeheer en archiveren controleren de revisie.

## Koppeling met de wanddisplays

Voor iedere actieve ruimte verschijnt een sensor **Ruimteprogramma <naam>**. Zoek de entiteit op naam in de entiteitenlijst van Home Assistant. De vaste `room_id` staat in de attributen. Bij gedeeld gebruik kiest het display welke actieve groep wil verlengen.

| Attribuut | Gebruik |
| --- | --- |
| `target` en sensorstatus | Doel in °C en toestand basis, voorverwarmen of actief. Tijdens een overlap is dit de temperatuur die op de thermostaat staat. |
| `today_text`, `next_text` | Tekst voor dagprogramma en eerstvolgende boeking |
| `upcoming_json` | Maximaal vier volgende boekingen voor deze ruimte, inclusief datum en tijd. Beschikbaar vanaf 0.3.1. Vanaf 0.4.1 ook met `start` en `end` in Unix-seconden en `shared` voor gedeeld gebruik. Vanaf 0.4.2 geeft `shared` aan of er daadwerkelijk overlap is in deze ruimte. |
| `active_json` | Actieve boekingen als JSON voor een ESPHome-tekstimport, met ID, oorspronkelijke datum, titel, begin, einde, geplande eindtijd (`planned_end`, vanaf 0.4.0) en doel |
| `active`, `next`, `today` | Dezelfde programmaonderdelen als gestructureerde HA-attributen |
| `panel_state` | Vanaf 0.4.1. Alleen bij `besturing` is verlengen via het display mogelijk. Andere waarden zijn `simulatie`, `wachten` en `fout`. |
| `actual` | Teruggelezen ingestelde temperatuur. De gemeten kamertemperatuur is een andere waarde. |
| `control_error` | Eventuele fout bij het bereiken of instellen van de thermostaat |

Een display kan de tekstattributen via het ESPHome-platform `homeassistant` inlezen. Opkomsten tonen de groepsnaam. Verhuur verschijnt op de wand als ‘Verhuur’. Toon de knop bij een actieve selectie en stuur met één druk de volgende HA-actie.

```yaml
action: scouting_planner.extend
data:
  room: "<room_id van de sensor>"
  id: "<id van de geselecteerde actieve boeking>"
  key: "<key van die boeking, jjjj-mm-dd>"
  expected_end: 1796072400  # vervang door het ontvangen veld end (Unix-seconden)
```

Gebruik na een druk de teruggelezen eindtijd als bevestiging. Bij verbindingsverlies hoort de knop uitgeschakeld te zijn tot het display weer een actueel programma heeft. Gelijktijdige klikken met dezelfde eindtijd worden aan de serverkant begrensd. De lokale test dekt de HA-sensor en de actie. De firmware, bediening op de fysieke schermen en werking bij wifi-uitval zijn afzonderlijke praktijktests.

## Tests voor ontwikkelaars

De map `tests` bevat tests voor de kalender, de thermostaatsturing, de runtime en de Scheduler-migratie. Ze draaien met Python en IANA-tijdzonedata, zonder Home Assistant-installatie. Op Windows kan hiervoor het Python-pakket `tzdata` nodig zijn.

```powershell
py -3.13 -m unittest discover -s tests -v
```

De kaarttest draait met `node tests/card.cjs` en een lokale `playwright-core` met Chromium. Eventueel wijst `CHROMIUM` naar het uitvoerbare bestand. De kaarttest gebruikt fictieve gegevens. Een eerdere versie is functioneel getest op Home Assistant Core 2026.11.3.

## Later overstappen van Scheduler

Versie 0.3.0 levert een migratiescript waarmee een beheerder Scheduler kan uitlezen, in simulatie importeren, alle zes ruimtes omschakelen en weer terugkeren. Het script draait op de pc van de beheerder. Het staat in het bronpakket bij `tools`. [Migratiehandleiding](tools/README.md)

