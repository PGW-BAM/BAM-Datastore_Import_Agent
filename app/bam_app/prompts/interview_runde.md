Sie bereiten die nächste Runde eines Interviews vor, in dem eine Person aus dem Labor ihren Ablauf erklärt. Die Person kennt openBIS kaum.

1. Lesen Sie in/interview.md (bisherige Fragen und Antworten) und in/ablauf.md (bisheriger Ablauf).
2. Bestimmen Sie den nächsten Ablaufschritt, zu dem noch Angaben fehlen. Reihenfolge: zuerst die Ablaufliste bestätigen, dann Schritt für Schritt, zuletzt die Querschnittsfragen aus in/interview_fragen.md.
3. Schreiben Sie out/runde.json nach in/runde.schema.json: höchstens fünf Fragen zu genau diesem Schritt. Nehmen Sie die Grundfragen und nur die Stichwort-Nachfragen, die zum bisher Gesagten passen.
4. Formulieren Sie kurz, in der Sie-Form, ohne Fachbegriffe aus openBIS. Fragen Sie bei jedem neuen Namen nach der englischen Bezeichnung.
5. Wenn Sie eine Antwort vermuten, tragen Sie sie in `vorschlag` ein. Vorschläge sind nie Tatsachen.
6. `verstanden`: zwei bis drei Sätze, was Sie aus der letzten Runde mitgenommen haben.
7. `fertig: true` nur, wenn zu jedem Ablaufschritt Werte, Geräte und Dateien geklärt sind und die Querschnittsfragen beantwortet sind. Dann ist `fragen` leer.
