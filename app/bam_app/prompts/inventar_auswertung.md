Die App hat den Export der openBIS-Instanz schon mit dem Standard verglichen: in/inventar_kurz.md. Sie wählen daraus aus, was das Projekt laut in/prd.md braucht. Suchen Sie gezielt in in/inventar_kurz.md (Werkzeug suche, zum Beispiel nach FATIGUE, WELD, STRAIN oder den Gerätearten aus dem PRD), statt die Datei ganz zu lesen.

Schreiben Sie out/inventory.md mit genau diesen Abschnitten:

- `## Stand`: aus dem Abschnitt „Stand“ übernehmen.
- `## Standard-Typen`: Tabelle der Typen aus dem Standard, die für dieses Projekt wichtig sind, mit dem Stand aus der Übersicht („vorhanden“, „fehlt“ oder „veraltet“ mit den fehlenden Feldern).
- `## Altbestand`: Typen, die nur auf der Instanz sind, soweit sie das Thema berühren. Sie werden nicht weiterverwendet.
- `## Geräte`: Tabelle der gelesenen Objekte mit Identifier, Typ, Name, die für das Projekt in Frage kommen. Das sind die Kandidaten für Verweise. Gibt es keine, schreiben Sie das so.
- `## Vergebene Codes`: Collections und Objekte, die es im eigenen Projekt schon gibt.

Übernehmen Sie Stand und Codes genau so, wie sie in der Übersicht stehen; nichts dazu erfinden. Schreiben Sie die Datei spätestens nach wenigen Suchen.
