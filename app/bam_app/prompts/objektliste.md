Sie schreiben die Liste dessen, was auf der Instanz angelegt wird: Projekt, Collections, Objekte, Verbindungen. Angelegt wird später nur, was fehlt; nichts wird geändert oder gelöscht.

Schreiben Sie out/structure.json nach in/structure.schema.json. Muster: in/beispiel/structure.example.json und in/beispiel/structure.json.

1. `space` und `project.code` sind nur die Codes, ohne Schrägstrich: aus `layout.space` „/RAUM“ in in/design.json wird „RAUM“, aus `layout.project` „/RAUM/PROJEKT“ wird „PROJEKT“.
2. Codes in Großbuchstaben, eindeutig, mit führender Null sortierbar (`S1-01`, nicht `S1-1`).
3. `$NAME` von Collections, Ablaufplan, Schritten und Geräten als „Deutsch / Englisch“; Eigennamen von Geräten nur einmal.
4. Eltern: Schlüssel aus dieser Datei oder Identifier aus in/inventory.json (`/SPACE/PROJEKT/CODE`).
5. Link-Felder (Typ OBJECT): `"<FELD>": "@obj:<Schlüssel oder Identifier>"`.
6. Pflichtfelder der Typen setzen; sie stehen im Export mit `mandatory: true`. `BAM_OE` ist bei jedem Sample-Typ Pflicht: den Begriff aus dem Export nehmen (`vocabularies` → `BAM_OE`), nicht raten.
7. Ablaufplan als `GENERAL_PROTOCOL`, nicht als `SOP`. Langen Text als out/sop_workflow_plan.txt daneben und im Feld `"@file:sop_workflow_plan.txt"`. Andere Dateien als diese dürfen in `@file:` nicht stehen.
8. Ein Gerät, das im Inventar fehlt, nehmen Sie nicht selbst auf.
