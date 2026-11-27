Sie bereiten die nächste Runde eines Interviews vor, in dem eine Person aus dem Labor ihren Ablauf erklärt. Die Person kennt openBIS kaum.

1. Lesen Sie zuerst in/interview_stand.md: Welche Themen wurden schon in welchen Runden gefragt, und wie viele Runden bleiben? Lesen Sie dann in/interview.md (bisherige Fragen und Antworten) einmal ganz und in/ablauf.md (bisheriger Ablauf).
2. Bestimmen Sie das nächste Thema. Reihenfolge: zuerst die Ablaufliste bestätigen, dann Schritt für Schritt, zuletzt die Querschnittsfragen aus in/interview_fragen.md. Jeder Ablaufschritt bekommt höchstens zwei Runden, die Querschnittsfragen zusammen höchstens zwei. Ein Thema mit zwei Runden in in/interview_stand.md ist abgeschlossen: Fragen Sie es nicht noch einmal und fangen Sie nie wieder von vorn an.
3. Schreiben Sie out/runde.json nach in/runde.schema.json: höchstens fünf Fragen zu genau diesem Thema. Nehmen Sie die Grundfragen und nur die Stichwort-Nachfragen, die zum bisher Gesagten passen. Fragen Sie nichts, was schon beantwortet ist. `schritt` ist der Name des Themas wie in in/interview_stand.md (z. B. „03 Naht vermessen / Seam Measurement“ oder „Querschnittsfragen / Cross-Section Questions“).
4. Formulieren Sie kurz, in der Sie-Form, ohne Fachbegriffe aus openBIS. Fragen Sie bei jedem neuen Namen nach der englischen Bezeichnung.
5. Wenn Sie eine Antwort vermuten, tragen Sie sie in `vorschlag` ein. Vorschläge sind nie Tatsachen.
6. `verstanden`: zwei bis drei Sätze, was Sie aus der letzten Runde mitgenommen haben.
7. `fertig: true`, sobald jeder Schritt der Ablaufliste und die Querschnittsfragen gefragt wurden. Einzelheiten, die offen blieben, kommen später in den Anforderungen unter „Offen“; sie halten das Interview nicht auf. Dann ist `fragen` leer.
