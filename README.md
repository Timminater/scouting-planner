# Scouting Ruimteplanner

Een lokale Home Assistant-integratie met een eigen reserveringskalender en een Nederlandstalige Lovelace-kaart. De integratie bewaart de ruimtes, boekingen, uitzonderingen, verlengingen en gebruikersrollen in Home Assistants versiegebonden opslag. De kaart en de ruimteprogramma’s lezen dezelfde kalender. De planner gebruikt de tijdzone van de HA-installatie.

## Installeren via HACS

De integratie en de Lovelace-kaart worden samen geïnstalleerd. Onderstaande stappen gelden zodra de repository op GitHub is gepubliceerd. De eigen kalender begint op een nieuwe installatie leeg en de thermostaatbesturing staat standaard op simulatie.

1. Open **HACS → ⋮ → Aangepaste repositories**. Vul `https://github.com/Timminater/scouting-planner` in, kies het type **Integratie** en voeg de repository toe.
2. Zoek **Scouting Ruimteplanner** in HACS, kies **Downloaden** en herstart Home Assistant.
3. Ga bij een eerste installatie naar **Instellingen → Apparaten & diensten → Integratie toevoegen** en kies **Scouting Ruimteplanner**.
4. Vernieuw de browserpagina. De integratie laadt de kaartmodule automatisch. Open je dashboard en kies **Dashboard bewerken → Kaart toevoegen → Scouting Ruimteplanner**. Voor handmatige kaartconfiguratie volstaat het volgende.

```yaml
type: custom:scouting-ruimteplanner
```

### Updates en overstappen vanaf 0.1.0

Installeer de aangeboden update via HACS, herstart Home Assistant en vernieuw de browserpagina. De kaart gebruikt het versienummer van de integratie voor haar downloadadres. Je bestaande dashboardkaart gebruikt bij elke versie hetzelfde kaarttype.

Bij een overstap vanaf de handmatige versie laat je de bestaande configuratievermelding staan en download je de integratie via HACS naar dezelfde map. Zo blijft de bestaande opslag met ruimtes, boekingen en instellingen gekoppeld. Verwijder na de overstap de oude handmatig toegevoegde dashboardbron `/scouting-planner/card.js` uit de bronnenlijst of de bestaande YAML-bronnenconfiguratie. De kaart op het dashboard zelf kun je laten staan.

### Handmatige installatie

Kopieer uit het bronpakket alleen `custom_components/scouting_planner` naar `custom_components` in je Home Assistant-configuratiemap, zodat het manifest op `custom_components/scouting_planner/manifest.json` staat. Herstart Home Assistant en volg stap 3 en 4 hierboven.

## Uitbrengen van een versie

De beoogde publieke GitHub-repository is `Timminater/scouting-planner`. Plaats `hacs.json`, deze README en de map `custom_components` in de hoofdmap van de repository. Neem ook de tests en de meegeleverde `.gitignore` op. Geef de repository een beschrijving en onderwerpen, bijvoorbeeld `home-assistant`, `hacs` en `scouting`. Kies je een ander repositoryadres, pas dan de documentatie- en issuelinks in het integratiemanifest en het adres in deze handleiding aan.

Verhoog voor elke release het veld `version` in `custom_components/scouting_planner/manifest.json`, ook bij een wijziging die alleen de kaart betreft. Publiceer voor die commit een GitHub Release met dezelfde versie, bijvoorbeeld `v0.2.0`. HACS haalt de integratiemap en de meegeleverde kaart uit de broncode bij die tag. Er is geen apart releasebestand voor de kaart nodig. [HACS-publicatievereisten](https://www.hacs.xyz/docs/publish/start/) · [Integratiestructuur](https://www.hacs.xyz/docs/publish/integration/)

## Eerste gebruik

1. Open op de kaart **Ruimtes en toegang → Ruimte toevoegen**. Geef de ruimte een naam en een basistemperatuur. De voorverwarmtijd is standaard nul minuten.
2. Kies **Nieuwe boeking**. Een opkomst staat standaard op wekelijks, verhuur op eenmalig. Selecteer de ruimtes en voor elke ruimte een temperatuur. **Controleer overlap** laat zien of de boeking past en welke ruimte gedeeld wordt.
3. Klik in de dag- of weekgids op een boeking om één datum te verplaatsen, de reeks vanaf die datum te wijzigen of de reeks te stoppen.

Via **Instellingen → Apparaten & diensten → Scouting Ruimteplanner → Configureren** kun je wisselen tussen simulatie en thermostaatbesturing. Dezelfde kalender blijft in gebruik.

## Ruimtebeheer

- Een beheerder kan ruimtes toevoegen, hernoemen, buiten gebruik stellen en herstellen. Iedere ruimte heeft een eigen vaste ID, basistemperatuur, optionele thermostaat en voorverwarmtijd.
- Een naamswijziging werkt door in de planner en het ruimteprogramma. Hetzelfde programma blijft aan dezelfde ID gekoppeld.
- Een ruimte met lopende of toekomstige boekingen kan pas buiten gebruik zodra de boekingen verplaatst, afgezegd of beëindigd zijn. Bij een wekelijkse reeks kan dat met **Reeks vanaf hier stoppen**. Dit geldt ook voor toekomstige, afzonderlijk verplaatste opkomsten.
- Een buiten gebruik gestelde ruimte verdwijnt uit nieuwe boekingen. De gids toont haar nog op dagen waarop ze geboekt was. **Herstellen** gebruikt dezelfde ID. Daardoor blijft de historie één geheel.
- Voor een HA-beheerder is ruimtebeheer direct beschikbaar. Onder **Toegang** kan die beheerder per HA-gebruikers-ID de rol **Leiding**, **Verhuur** of **Alleen kijken** instellen. Leiding beheert de eigen opkomsten. Verhuur kan reserveren en voor een lopende eigen reservering verlenging aanvragen. Een beheerder beslist over die aanvraag in het boekingsdetail. De eigenaar is het HA-account dat de boeking maakt.

## Boekings- en verwarmingsregels

- Een multi-ruimteboeking wordt in één keer gecontroleerd en opgeslagen. Twee activiteiten kunnen dezelfde ruimte tegelijk gebruiken als beide delen toestaan en voor die ruimte dezelfde temperatuur vragen. Aansluitende boekingen mogen elk een eigen temperatuur hebben.
- Een wekelijkse reeks heeft een optionele, inclusieve einddatum. Een uitzondering hoort bij de oorspronkelijke week, ook als de opkomst naar een andere dag verhuist. Bij een wijziging vanaf een datum blijven eerdere weken en afzonderlijke uitzonderingen in latere weken behouden.
- Terugkerende activiteiten blijven op dezelfde lokale kloktijd bij zomer- en wintertijd. Een opkomst waarvan de start- of eindtijd in het ontbrekende voorjaarsuur valt wordt die week overgeslagen. Bij de dubbele tijd in het najaar geldt het eerste voorkomen.
- De doeltemperatuur komt uit de actieve boeking, vervolgens uit de eerstvolgende boeking binnen de ingestelde voorverwarmtijd en anders uit de basisstand. Bij opslaan, bij het laden en op de hele minuut rekent HA opnieuw. De planner schrijft alleen de doeltemperatuur van een gekoppelde thermostaat wanneer aansturing bij de installatie is ingeschakeld.
- Met **Verleng met 30 min** verschuift uitsluitend de eindtijd van de gekozen activiteit in de gekozen ruimte. Elke stap toetst overlap en de grens van twaalf uur vanaf de oorspronkelijke start. De knop **Geef ruimte vrij** beëindigt het gebruik voor één ruimte. Een herhaalde aanvraag met dezelfde oude eindtijd kan geen tweede verlenging veroorzaken.
- De server controleert de boekingsrechten, de revisie van de planning en overlap. Controle en opslag gebeuren onder hetzelfde slot. Bij een melding over een tussentijdse wijziging sluit je het formulier, open je de bijgewerkte boeking en pas je de wijziging opnieuw toe.

## Koppeling met de wanddisplays

Voor iedere actieve ruimte verschijnt een sensor **Ruimteprogramma <naam>**. Zoek de entiteit op naam in de entiteitenlijst van Home Assistant. De vaste `room_id` staat in de attributen. Bij gedeeld gebruik kiest het display welke actieve groep wil verlengen.

| Attribuut | Gebruik |
| --- | --- |
| `target` en sensorstatus | Doel in °C en toestand basis, voorverwarmen of actief |
| `today_text`, `next_text` | Tekst voor dagprogramma en eerstvolgende boeking |
| `upcoming_json` | Maximaal vier volgende boekingen voor deze ruimte, inclusief datum en tijd. Beschikbaar vanaf 0.3.1. |
| `active_json` | Actieve boekingen als JSON voor een ESPHome-tekstimport, met ID, oorspronkelijke datum, titel, begin, einde en doel |
| `active`, `next`, `today` | Dezelfde programmaonderdelen als gestructureerde HA-attributen |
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

De bronmap bevat elf kalendertests. Die draaien met Python en IANA-tijdzonedata. Op Windows kan hiervoor het Python-pakket `tzdata` nodig zijn.

```powershell
py -3.13 -m unittest discover -s tests -p test_calendar.py -v
```

De integratie en kaart zijn eerder functioneel getest op Home Assistant Core 2026.11.3.

## Later overstappen van Scheduler

Versie 0.3.0 levert een migratiescript waarmee een beheerder Scheduler kan uitlezen, in simulatie importeren, alle zes ruimtes omschakelen en weer terugkeren. Het script draait op de pc van de beheerder. Het staat in het bronpakket bij `tools`. [Migratiehandleiding](tools/README.md)

