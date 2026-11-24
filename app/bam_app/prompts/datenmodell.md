Sie schreiben die Python-Klassen für alles, was im Abgleich (in/gap-report.md) NEU ist, so dass sie als Pull Request an bam-masterdata gehen können.

1. out/datamodel/object_types.py und out/datamodel/vocabularies.py nach dem Muster in in/beispiel/. Basisklassen aus v0 importieren, z. B. `from bam_masterdata.datamodel.v0.object_types import Sample`.
2. Nur NEU-Zeilen ergeben Klassen. Für NUTZEN und NACHZIEHEN schreiben Sie nichts.
3. ERWEITERN-Zeilen kommen nach out/datamodel/extend.json: Liste aus Vokabular, Beleg und neuen Begriffen.
4. Neue Typen erben direkt von einer BAM-Basisklasse. So wenige neue Typen wie möglich.
5. Jedes Feld: `code`, `data_type`, `property_label` (englisch), `property_label_de`, `description` als `English//Deutsch`, `mandatory`, `section`; Einheiten über `units`; Auswahlfelder mit `vocabulary_code`; Verweise mit `data_type="OBJECT"` und `object_code`.
6. Jeder Begriff: `code`, `label`, `label_de`, `description`.
7. Codes, Namen und Sektionen genau wie in in/design.json. Ändern Sie dort nichts ab.
8. Die Dateien müssen sich importieren lassen und den checker von bam-masterdata ohne Fehler bestehen; die App prüft beides.
