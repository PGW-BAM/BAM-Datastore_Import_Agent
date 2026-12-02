"""The provider work of the web interface, in a child process of the server (see jobs.py):

    python -X utf8 -m bam_app.web.probe probe_all
    python -X utf8 -m bam_app.web.probe models <provider id>
    python -X utf8 -m bam_app.web.probe try <provider id>

prints exactly one JSON object on stdout; everything else that is printed goes to stderr. The settings and the key store
are read here, by the child itself: no key ever reaches it on the command line or through a pipe, and none is in the
answer (only states, versions, model ids and German sentences).
"""

from __future__ import annotations

import contextlib
import io
import json
import sys

PROVIDER_IDS = ("claude_cli", "vibe_cli", "api_anthropic", "api_openai")


def probe_all() -> dict:
    from .. import settings
    from ..providers import registry
    cfg = settings.load()
    found = registry.probe_all(cfg)
    return {"ok": True, "providers": {pid: {"ready": p.ready, "state": p.state, "version": p.version, "detail": p.detail}
                                      for pid, p in found.items()},
            "problems": settings.problems()}


def model_list(provider_id: str) -> dict:
    """The model ids of the provider's endpoint as configured in the settings. Anthropic has no model list in the app:
    there the key is checked by the probe and the ids of the app's model table are offered."""
    from .. import settings
    from ..providers import models, presets, registry
    cfg = settings.load()
    try:
        provider = registry.make(provider_id, cfg, personal_models=True)
    except Exception as e:             # noqa: BLE001 - only the class: the text might name a secret
        return {"ok": False, "models": [], "sentence": f"Der Anbieter ließ sich nicht einrichten ({type(e).__name__})."}
    url = getattr(provider, "base_url", None) or ""
    where = {"address": registry.address(url) if url else "", "preset": presets.which(cfg) if provider_id == "api_openai" else ""}
    lister = getattr(provider, "list_models", None)
    if callable(lister):
        ids, sentence = lister()
        return {"ok": bool(ids), "models": list(ids), "sentence": sentence, **where}
    if provider_id == "api_anthropic":
        state = provider.probe()
        if not state.ready:
            return {"ok": False, "models": [], "sentence": f"{state.state}: {state.detail}".strip(), **where}
        table = models.load()
        ids = sorted({m for m in (table.get("anthropic") or {}).values() if isinstance(m, str)})
        return {"ok": True, "models": ids, "sentence": "", "from_table": True, **where}
    return {"ok": False, "models": [], "sentence": "Dieser Anbieter hat keine Modellliste.", **where}


def trial(provider_id: str) -> dict:
    from .. import __main__ as cli_main
    from .. import settings
    cfg = settings.load()
    captured = io.StringIO()
    with contextlib.redirect_stdout(captured):
        code = cli_main._try(provider_id, cfg)
    return {"ok": code == 0, "text": captured.getvalue().strip()}


def run(argv: list[str]) -> dict:
    if len(argv) == 1 and argv[0] == "probe_all":
        return probe_all()
    if len(argv) == 2 and argv[0] in ("models", "try") and argv[1] in PROVIDER_IDS:
        return model_list(argv[1]) if argv[0] == "models" else trial(argv[1])
    return {"ok": False, "sentence": "Unbekannter Auftrag."}


def main(argv: list[str] | None = None) -> int:
    from ..quiet import no_console_windows
    no_console_windows()                  # a probed program must not open a console window on the person's desktop
    real = sys.stdout
    sys.stdout = sys.stderr               # whatever anything else prints must not spoil the one JSON object
    try:
        result = run(list(sys.argv[1:] if argv is None else argv))
    except Exception as e:                # noqa: BLE001 - only the class: the text might name a secret
        result = {"ok": False, "sentence": f"Die Prüfung ist mit einem Fehler beendet worden ({type(e).__name__})."}
    finally:
        sys.stdout = real
    real.write(json.dumps(result, ensure_ascii=False) + "\n")
    real.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
