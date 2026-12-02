"""The ten AI tasks of the workflow: what each reads, writes, how it is checked and how it is split."""

from __future__ import annotations

import json
from pathlib import Path

from . import validators
from .tasks import Part, TaskSpec

EXAMPLE = "@repo:tools/tests/fixtures/synthese"   # a complete project from another field, as a pattern


def _design(folder: Path) -> dict:
    """design.json of a folder, or {} when it cannot be used. Reads like the validators do (a BOM is tolerated)."""
    try:
        data = json.loads((folder / "design.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):       # ValueError covers broken JSON and broken encoding
        return {}
    return data if isinstance(data, dict) else {}


def _codes(items) -> list[str]:
    """The codes of a list of entries; entries of another shape are left out."""
    if not isinstance(items, list):
        return []
    return [x["code"] for x in items if isinstance(x, dict) and isinstance(x.get("code"), str) and x["code"]]


def parts_struktur(pdir: Path, outs: list[Path]) -> Part | None:
    if not outs:
        return Part("Varianten und Gerüst",
                    "Schreiben Sie in out/design.json alle Varianten (variants, eine empfohlen) und für die ausgearbeitete "
                    "Variante nur das Gerüst: object_types mit code, parent_class, name_de, name_en, description und "
                    "covers_steps, aber mit leerer properties-Liste. design.md in diesem Teil noch nicht ausarbeiten "
                    "(eine Überschrift genügt).")
    types = _codes(_design(outs[0]).get("object_types"))
    if not types:
        if len(outs) == 1:
            return Part("Vollständig ausarbeiten",
                        "Das Gerüst aus dem ersten Teil ist nicht lesbar oder nennt keine Objekttypen. Schreiben Sie "
                        "out/design.json und out/design.md jetzt vollständig, wie in der Aufgabe oben beschrieben.")
        return None
    i = len(outs) - 1
    if i < len(types):
        return Part(f"Objekttyp {types[i]}",
                    f"Arbeiten Sie in out/design.json nur den Objekttyp {types[i]} aus: properties mit section, mandatory, "
                    "Datentyp, Einheit und beiden Sprachen, dazu section_order. Alle anderen Teile der Datei unverändert lassen.")
    if i == len(types):
        return Part("Zusammenführen",
                    "Vervollständigen Sie out/design.json: vocabularies, section_names_de, layout, dataset_mapping, "
                    "step_location_map, metrics. Schreiben Sie dann out/design.md mit der Tabelle "
                    "Ablaufschritt → Objekt → Sektion → Dateien und einer Skizze der Hierarchie.")
    return None


def parts_datenmodell(pdir: Path, outs: list[Path]) -> Part | None:
    types = _codes(_design(pdir).get("object_types"))
    i = len(outs)
    if i < len(types):
        return Part(f"Typ {types[i]}",
                    f"Schreiben Sie in out/datamodel/object_types.py nur die Klasse für {types[i]}. Klassen, die dort "
                    "schon stehen, nicht ändern. out/datamodel/vocabularies.py in diesem Teil nur anlegen, falls sie fehlt. "
                    f"Steht {types[i]} im Abgleich (in/gap-report.md) nicht unter NEU, ändern Sie in diesem Teil nichts.")
    if i == len(types):
        return Part("Vokabulare",
                    "Schreiben Sie out/datamodel/vocabularies.py vollständig und, falls der Abgleich ERWEITERN enthält, "
                    "out/datamodel/extend.json. object_types.py nur ändern, wenn ein Vokabular-Code nicht passt.")
    return None


def parts_objektliste(pdir: Path, outs: list[Path]) -> Part | None:
    layout = _design(pdir).get("layout")
    series = _codes(layout.get("collections") if isinstance(layout, dict) else None)
    i = len(outs)
    if i == 0:
        return Part("Gerüst",
                    "Schreiben Sie in out/structure.json space, project, alle collections und die Objekte, die direkt im "
                    "Projekt liegen (z. B. den Ablaufplan). Noch keine Objekte der Serien.")
    if i - 1 < len(series):
        return Part(f"Serie {series[i - 1]}",
                    f"Ergänzen Sie in out/structure.json die Objekte der Serie {series[i - 1]} (Hauptobjekte, Schritte, "
                    "Eltern, Link-Felder). Alles Vorhandene unverändert lassen.")
    return None


SPECS: dict[str, TaskSpec] = {s.id: s for s in (
    TaskSpec(id="interview_runde",
             inputs=("interview_stand.md?", "interview.md", "ablauf.md", "@repo:workflow/interview_fragen.md",
                     "@repo:schemas/runde.schema.json"),
             outputs=("runde.json",), check=validators.runde),
    TaskSpec(id="prd",
             inputs=("interview.md", "ablauf.md", "@repo:templates/prd.md=vorlage/prd.md", f"{EXAMPLE}/prd.md=beispiel/prd.md",
                     "@repo:app/bam_app/prompts/prinzipien{lang}.md=prinzipien.md"),
             outputs=("prd.md", "ablauf.md"), check=validators.prd),
    TaskSpec(id="inventar_auswertung",
             inputs=("prd.md", "inventar_kurz.md"),
             outputs=("inventory.md",), check=validators.inventory_md),
    TaskSpec(id="anforderungen",
             inputs=("prd.md", "ablauf.md", "@repo:schemas/requirements.schema.json"),
             outputs=("requirements.json",), check=validators.requirements),
    TaskSpec(id="struktur",
             inputs=("prd.md", "ablauf.md", "requirements.json", "inventory.md?", "project.yaml", "@catalog",
                     "@repo:workflow/strukturmuster.md", "@repo:schemas/design.schema.json",
                     f"{EXAMPLE}/design.json=beispiel/design.json"),
             outputs=("design.json", "design.md"), check=validators.design, next_part=parts_struktur),
    TaskSpec(id="abgleich",
             inputs=("design.json", "requirements.json", "inventory.md?", "@inventory?", "@catalog"),
             outputs=("gap-report.md",), check=validators.gap_report),
    TaskSpec(id="datenmodell",
             inputs=("design.json", "gap-report.md", "requirements.json", "@catalog",
                     f"{EXAMPLE}/datamodel/object_types.py=beispiel/object_types.py",
                     f"{EXAMPLE}/datamodel/vocabularies.py=beispiel/vocabularies.py"),
             outputs=("datamodel/object_types.py", "datamodel/vocabularies.py"),
             optional_outputs=("datamodel/extend.json",), check=validators.datamodel, next_part=parts_datenmodell),
    TaskSpec(id="antragstexte",
             inputs=("request/issue.md", "request/mail.txt", "request/request.json", "prd.md", "gap-report.md"),
             outputs=("request/issue.md", "request/mail.txt"), check=validators.request_texts),
    TaskSpec(id="nachfrage",
             inputs=("delivery_check.md", "request/issue.md"),
             outputs=("request/nachfrage.md",), check=validators.followup),
    TaskSpec(id="objektliste",
             inputs=("design.json", "prd.md", "@inventory?", "spec.json?", "@repo:schemas/structure.schema.json",
                     "@repo:templates/structure.example.json=beispiel/structure.example.json",
                     f"{EXAMPLE}/structure.json=beispiel/structure.json"),
             outputs=("structure.json",), optional_outputs=("sop_workflow_plan.txt",),
             check=validators.structure, next_part=parts_objektliste),
)}
