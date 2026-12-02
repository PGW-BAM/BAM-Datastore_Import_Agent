Sie stellen für jedes Element der Struktur (in/design.json) fest, ob es im Standard (in/catalog.json) und auf der Instanz (in/inventory.json, in/inventory.md) vorhanden ist.

Klassen:

- NUTZEN: im Standard und passt.
- ERWEITERN: im Standard, braucht ein bis drei Begriffe oder Felder.
- NEU: weder im Standard noch passend auf der Instanz.
- NACHZIEHEN: im Standard, fehlt oder veraltet auf der Instanz.
- GERÄT FEHLT: Typ ist da, das Gerät fehlt im Inventar des Fachbereichs.
- ALTBESTAND: nur auf der Instanz, nicht im Standard. Nicht weiterverwenden.

Schreiben Sie out/gap-report.md:

1. Je Klasse, die vorkommt, eine Überschrift `## KLASSE` und darunter genau eine Tabelle mit dem Kopf `| Element | Art | Beleg | Auf der Instanz | Bemerkung |`. Element ist der Code in Backticks.
2. Jeder Typ und jedes Vokabular aus in/design.json kommt in genau einer Tabelle vor.
3. Beleg bei NUTZEN und ERWEITERN: `datei.py:zeile` aus dem Katalog. Sind Sie unsicher, schreiben Sie `UNCONFIRMED`. Erfinden Sie nie einen Beleg.
4. Suchen Sie nach Code und nach Bedeutung. Nennen Sie in der Bemerkung ähnliche Vokabulare anderer Fachgebiete und warum sie passen oder nicht.
5. Liegt in/bausteine.json vor: Dort stehen Typen und Vokabulare, die der Fachbereich schon entworfen, beantragt oder geliefert bekommen hat. Was es dort schon gibt, wird nicht ein zweites Mal NEU; verweisen Sie in der Bemerkung auf das Projekt.
6. Prüfen Sie neue Codes auf Kollision mit Katalog und Instanz.
7. Am Ende `## Zusammenfassung` mit der Anzahl je Klasse.
