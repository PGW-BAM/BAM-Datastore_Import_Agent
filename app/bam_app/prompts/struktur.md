Sie entwerfen, wie der Ablauf in openBIS abgebildet wird. Jeder Wert, jede Datei und jeder Ablaufschritt bekommt genau einen Ort. Die Struktur soll in openBIS übersichtlich lesbar sein, nicht pauschal flach.

1. Lesen Sie in/prd.md, in/ablauf.md, in/requirements.json und in/strukturmuster.md (Muster M1 bis M7 mit Entscheidungshilfe).
2. Liegt in/vorprojekt/design.json vor, hat die Person ein früheres Projekt des Fachbereichs als Vorlage gewählt: Übertragen Sie dessen gewählte Variante auf den neuen Ablauf, markieren Sie sie als empfohlen und nennen Sie das Vorprojekt in `source`. in/vorprojekt/hinweis.md sagt, was anders sein soll.
3. Schreiben Sie out/design.json nach in/design.schema.json. Ein vollständiges Beispiel aus einem anderen Fachgebiet: in/beispiel/design.json.
   - `variants`: zwei bis vier Möglichkeiten, denselben Ablauf abzubilden, genau eine mit `"recommended": true`. Je Variante Name und Kurzbeschreibung in beiden Sprachen, die verwendeten Muster, Form, Kennzahlen, Vor- und Nachteile. Widerspricht eine Variante dem PRD, steht das bei den Nachteilen.
   - `variant`: die ausgearbeitete Variante, zuerst die empfohlene.
   - `layout.space` und `layout.project` genau aus in/project.yaml: `"/<space>"` und `"/<space>/<project>"`. Das Beispiel hat einen anderen Space.
   - In Abschnitt 2 des PRD gelten nur die „Abweichungen“. Was unter „Zur Auswahl (nicht gewählt)“ steht, ist nicht entschieden; Sie dürfen es als Variante zeigen, aber nicht als gewählt behandeln.
   - Hauptobjekt zuerst in `layout.per_specimen`, mit `name_de` und `name_en`.
   - Schritt-Objekte nur, wo Gerät, Zeitraum, Person und Dateien zusammengehören. Mehrere Ablaufschritte am selben Arbeitsplatz: ein Objekt mit je einer Sektion.
   - Feld „Next step“ am Hauptobjekt und ein Ablaufplan-Objekt vom Typ `GENERAL_PROTOCOL`.
   - `layout.series_table`: je Spalte `examples` mit drei erfundenen, aber typischen Werten für drei Beispielzeilen (z. B. Kennungen nach dem Muster des Hauptobjekts, Einheiten und Auswahlwerte wie im PRD). Die Person sieht daran bei Prüfpunkt B, wie die Serientabelle gefüllt aussieht.
   - Für jede Datei: an welchem Objekt, welcher Dataset-Typ aus dem Standard.
4. Schreiben Sie out/design.md mit der Tabelle Ablaufschritt → Objekt → Sektion → Dateien und einer Skizze der Hierarchie.
5. Jede fachliche Entscheidung aus Abschnitt 8 des PRD muss wörtlich wiederzufinden sein.
