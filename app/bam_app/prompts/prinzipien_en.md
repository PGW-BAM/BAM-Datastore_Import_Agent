| No. | Principle | In short |
|---|---|---|
| P1 | Readable at a glance | Space → project → series (collection) → objects. Parent/child shows origin and order, a reference field shows "was used". |
| P2 | Flat type hierarchy | New types inherit directly from a BAM base class; as few new types as possible. |
| P3 | Properties on the main object | What describes the specimen, batch or component sits on it. The series table is the overview. |
| P4 | Step objects only where needed | An object of its own only where instrument, time span, operator and files belong together; otherwise one section per step. |
| P5 | Workflow visible | Sections in workflow order, a field "Next step" on the main object, a workflow plan describes all steps. |
| P6 | Standard first | Instruments, materials and types from bam-masterdata; non-standard types on the instance are not reused. |
| P7 | Tables as files | Tables and measurement series are stored as files, not as single fields. |
| P8 | Bilingual | Every name in German and English ("Deutsch / English"); sections in openBIS in English. |
