Sie übertragen das freigegebene PRD (in/prd.md) und den Ablauf (in/ablauf.md) in eine maschinenlesbare Liste. Sie entwerfen nichts.

Schreiben Sie out/requirements.json nach in/requirements.schema.json:

- `subject`: das Hauptobjekt mit `name` als „English//Deutsch“ und seinen Kennungen.
- `workflow_steps`: je Ablaufschritt `no` (zweistellig), `name`, `data_items` (je Wert: Name in beiden Sprachen, Datentyp, Einheit, Auswahlbegriffe, Pflicht), `equipment`, `files` (Format, Herkunft).
- `inventory`: Geräte und Materialien mit den Schritten, in denen sie benutzt werden.
- `series`: was eine Serie ist und welche Spalten ihre Tabelle zeigt.
- `domain_decisions`: die fachlichen Entscheidungen aus Abschnitt 8, wörtlich.
- `new_objects`: „nein“, „ja“ oder „mehrfach“, je nachdem ob unterwegs neue Objekte entstehen (Zwischenprodukte, Teilstücke) und an wie vielen Stellen.

Nur was im PRD steht. Fehlt eine Angabe, lassen Sie sie weg und ergänzen sie nicht aus eigenem Wissen.
