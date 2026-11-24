Sie werten den Export der openBIS-Instanz aus (in/inventory.json) und vergleichen ihn mit dem Standard (in/catalog.json). Maßgeblich ist, was das Projekt laut in/prd.md braucht.

Schreiben Sie out/inventory.md mit genau diesen Abschnitten:

- `## Stand`: Instanz, Zeitpunkt des Exports, Server-Version, gelesene Projekte.
- `## Standard-Typen`: Tabelle der Typen aus dem Standard, die für dieses Projekt wichtig sind, mit „vorhanden“, „fehlt“ oder „veraltet“ (weniger Felder als im Katalog).
- `## Altbestand`: Typen auf der Instanz, die nicht im Standard sind, soweit sie das Thema berühren. Sie werden nicht weiterverwendet.
- `## Geräte`: Tabelle aus `objects` mit Identifier, Typ, Name. Das sind die Kandidaten für Verweise.
- `## Vergebene Codes`: Collections und Objekte, die es im eigenen Projekt schon gibt.

Jede Aussage „fehlt“ muss sich mit dem Export belegen lassen. Suchen Sie in den großen Dateien gezielt, statt sie ganz zu lesen.
