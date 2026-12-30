# Verwarming migreren van Scheduler

Gebruik dit script vanaf je eigen pc nadat **Scouting Ruimteplanner 0.3.0** is toegevoegd aan Home Assistant. Eén uitvoering bedient de zes ruimtes van Sjorring. Gebruik bij voorkeur een HTTPS-adres van Home Assistant en een token van een HA-beheerder. De bestaande Scheduler-integratie moet actief beschikbaar zijn.

## Voorbereiden

Installeer de Python-afhankelijkheden vanuit de uitgepakte bronmap. De voorbeelden gebruiken PowerShell 7 en Python 3.13. Vervang het voorbeeldadres door het adres van de Home Assistant die je wilt migreren.

```powershell
py -3.13 -m pip install -r tools/requirements-migration.txt
$env:SCOUTING_HA_TOKEN = Read-Host 'Home Assistant-beheertoken' -MaskInput
$haUrl = 'https://ha-voorbeeld.example'
$planFile = 'migratie-scouting.json'
py -3.13 tools/migrate_scheduler.py plan --ha $haUrl --bestand $planFile
```

`plan` leest de ruwe Scheduler-regels en schrijft voorstellen naar het lokale JSON-bestand. De voorstellen laten zien welke tijdvakken de huidige regels verwarmen. Controleer deze vóór import.

1. Vul bij de zes ruimtes `idle` (basis °C), `preheat` (minuten) en `mode` (`heat` of `auto`) in. Controleer per ruimte de voorgestelde `climate`-entiteit. `oude_thermostaten` vermeldt eventuele historische thermostaatdoelen waarvan Scheduler na de omschakeling ook geen temperatuuracties meer mag uitvoeren.
2. Kies per regel een `besluit` en beschrijf je keuze bij `beoordeling`. Gebruik `overzetten` om de regel te vervangen door boekingen, `vervallen` om de regel uitsluitend uit te schakelen of `behouden` voor een regel die geen van de opgegeven thermostaten aanstuurt. Gebruik voor de oude nachtregeling `vervallen` zodra de zes basiswaarden akkoord zijn. Bij een regel die ook andere apparaten of functies aanstuurt, moet een beheerder eerst de verwarmingsacties losmaken in Scheduler en een nieuw migratiebestand genereren.
3. Kopieer alleen de gewenste regels uit `voorstellen` naar `boekingen`, eventueel met aangepaste tijden en temperatuurdoelen. Bewaar de `source` uit het voorstel. Voor een handmatig toegevoegde boeking begint een unieke `source` met de Scheduler-entiteits-ID en een schuine streep. Vul de **werkelijke aankomst- en vertrektijd** in. Zet bij een incidentele activiteit `weekly` op `false` en vermeld de concrete datum in `start` en `end`. Voor parttime BSO op afzonderlijke vaste weekdagen staat er één voorstel per weekdag. Vanaf 0.4.2 is overlap altijd toegestaan, ook met verschillende doeltemperaturen. Het oude veld `shared` mag in bestaande migratieplannen blijven staan. `owner` mag leeg blijven voor eigendom door het importerende account. Vul anders een bestaand HA-gebruikers-ID in.
4. Zet `goedgekeurd` op `true`. Laat het blok `scheduler` intact. Dit blok is de referentie om te controleren of de live regels na beoordeling zijn veranderd.

```powershell
py -3.13 tools/migrate_scheduler.py import --ha $haUrl --bestand $planFile
py -3.13 tools/migrate_scheduler.py status --ha $haUrl --bestand $planFile
```

De import is één wijziging van de plannerkalender. Een ongeldige ruimtekeuze stopt de hele import. Bij overlap geldt de vroegst gestarte, nog actieve boeking per ruimte. Bij een gelijke start geldt de hoogste temperatuur. Bij herhaling met hetzelfde plan blijven latere wijzigingen in de geïmporteerde boekingen bewaard. Om aangepaste boekingstijden door te voeren na import gebruik je de planner. Laat de planner in simulatie staan en loop in een normale gebruiksweek de ruimteprogramma’s, basisstand en huidige handbediening na.

## Omschakelen

Maak een Home Assistant-back-up en kies een tijd zonder lopende boekingen. Controleer dat de zes thermostaten bereikbaar zijn en de bevestigde verwarmingsmodus hebben. De scriptcontrole vergelijkt de Scheduler-regels met het beoordeelde plan en stopt zodra definities of oorspronkelijke schakelstanden afwijken.

```powershell
py -3.13 tools/migrate_scheduler.py activate --ha $haUrl --bestand $planFile --bevestig
```

Vóór de eerste schakeling maakt het script naast het plan een `*.herstel.json`-bestand. Bewaar beide bestanden lokaal. Ze bevatten configuratiegegevens, thermostaatdoelen en de voortgang. Houd Scheduler en de instellingen van de Ruimteplanner vrij van gelijktijdige wijzigingen tijdens omschakeling en herstel.

Bij verbindingsverlies geeft `status` de werkelijk waargenomen stand zodra Home Assistant weer bereikbaar is. Herhaal `activate` om een onderbroken omschakeling af te maken of kies `rollback`. Bij een fout tijdens de eerste omschakeling wacht het script op het stoppen van de plannerbesturing voordat de betrokken Scheduler-regels worden hersteld. Is de fase al `actief`, dan controleert een nieuwe `activate` alleen de toestand. Een handmatig gewijzigde thermostaat wordt gemeld en geeft geen automatische terugkeer. Gebruik daarvoor expliciet `rollback`.

## Terug naar Scheduler

```powershell
py -3.13 tools/migrate_scheduler.py rollback --ha $haUrl --bestand $planFile --bevestig
py -3.13 tools/migrate_scheduler.py status --ha $haUrl --bestand $planFile
Remove-Item Env:SCOUTING_HA_TOKEN
```

Controleer de zes thermostaten en lees `handmatige_controle`. Het huidige Scheduler-tijdvak kan sinds de omschakeling veranderd zijn. Als een doeltemperatuur ontbreekt of afwijkt, bepaal het geldende tijdvak en voer de Scheduler-actie zo nodig direct uit. Het script herstelt de stand van alleen de geraakte regels met een gelijk gebleven definitie. Bij een gewijzigde of ontbrekende regel blijft terugkeer open tot de beheerder dat heeft opgelost. De plannergegevens blijven beschikbaar. De terugkeer geeft een overzicht van gewijzigde reeksen en van komende boekingen met wijzigingen.

Bij een niet-geslaagde actie geeft het script exitcode `1`. Bij verbindingsverlies is de code `2`. Gebruik bij een fout tijdens omschakeling of terugkeer steeds hetzelfde migratie- en herstelbestand, zodat het script aan de hand van de waargenomen standen kan hervatten.

