Sie schreiben die Python-Klassen für alles, was im Abgleich (in/gap-report.md) NEU ist, so dass sie als Pull Request an bam-masterdata gehen können.

1. out/datamodel/object_types.py und out/datamodel/vocabularies.py nach dem Muster in in/beispiel/. Basisklassen aus v0 importieren, z. B. `from bam_masterdata.datamodel.v0.object_types import Sample`.
2. Nur NEU-Zeilen ergeben Klassen. Für NUTZEN und NACHZIEHEN schreiben Sie nichts.
3. ERWEITERN-Zeilen kommen nach out/datamodel/extend.json, genau in dieser Form: `[{"vocabulary": "CODE_DES_VORHANDENEN_VOKABULARS", "citation": "Beleg aus dem Abgleich (Datei:Zeile)", "terms": [{"code": "NEUER_BEGRIFF", "label": "English", "label_de": "Deutsch", "description": "English//Deutsch"}]}]`. Ohne ERWEITERN-Zeilen gibt es die Datei nicht.
4. Neue Typen erben direkt von einer BAM-Basisklasse. So wenige neue Typen wie möglich.
5. Jedes Feld: `code`, `data_type`, `property_label` (englisch), `property_label_de`, `description` als `English//Deutsch`, `mandatory`, `section`; Einheiten über `units`; Auswahlfelder mit `vocabulary_code`; Verweise mit `data_type="OBJECT"` und `object_code`.
6. Jeder Begriff: `code`, `label`, `label_de`, `description`.
7. Codes, Namen und Sektionen genau wie in in/design.json. Ändern Sie dort nichts ab.
8. Die Dateien müssen sich importieren lassen und den checker von bam-masterdata ohne Fehler bestehen; die App prüft beides.
9. Die Dateien enthalten nur Importe aus `bam_masterdata` und Klassen mit Feld-Definitionen: keine Funktionen, keine Berechnungen, keine anderen Importe. Die App lehnt alles andere ab, bevor sie die Dateien lädt. Gibt es für eine der beiden Dateien nichts Neues, enthält sie nur einen Docstring. Felder mit Skripten (`dynamic_script`, `validation_script`) setzen Sie nie.
