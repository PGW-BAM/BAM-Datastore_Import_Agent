"""The page "KI verbinden" (/ki, and inside the set-up frame /einrichtung/ki).

One card per choice: Requesty, Mistral (API), Anthropic (API), Eigener Endpunkt (all with a key), Mistral Vibe and
Claude Code (programs on this machine). The states come from a probe_all job (jobs.py); asking an endpoint for its models
and the trial run are jobs too. The server itself never talks to a provider.

Secrets: a key comes only in the POST body of its form, goes straight to settings.store_key under the key name that
belongs to the card (never one from the form) and is not kept. Every POST ends with a 303 to a GET.
"""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from starlette.responses import RedirectResponse

from .. import profile as profiles
from .. import settings
from ..providers import models as model_table
from ..providers import presets, registry
from ..workspace import Workspace
from . import flash, jobs as jobs_module
from .pages import redirect, render
from .security import form
from .texts import t

router = APIRouter()
FRESH = 120.0                # seconds a probe_all result is shown without a new check
ANTHROPIC_KEY = "ANTHROPIC_API_KEY"
TIERS = model_table.TIERS


@dataclass(frozen=True)
class Choice:
    id: str
    provider: str
    kind: str                # key | program
    preset: str = ""         # api_openai only


CHOICES = (
    Choice("requesty", "api_openai", "key", "requesty"),
    Choice("mistral", "api_openai", "key", "mistral"),
    Choice("anthropic", "api_anthropic", "key"),
    Choice("custom", "api_openai", "key", "custom"),
    Choice("vibe", "vibe_cli", "program"),
    Choice("claude", "claude_cli", "program"),
)
BY_ID = {c.id: c for c in CHOICES}


def _choice(card_id: str) -> Choice:
    choice = BY_ID.get(card_id)
    if choice is None:
        raise HTTPException(404)
    return choice


def key_name(choice: Choice) -> str:
    """The one key name of a card. It never comes from a form."""
    if choice.provider == "api_anthropic":
        return ANTHROPIC_KEY
    if choice.id == "vibe":
        return registry.VIBE_KEY_NAME
    return presets.get(choice.preset).key_env


def _see_other(request: Request, card: str = "") -> RedirectResponse:
    """Back to the page the form was on (the set-up frame or /ki), at the card."""
    back = request.query_params.get("zurueck")
    base = "/einrichtung/ki" if back == "einrichtung" else "/ki"
    return redirect(request, base + (f"#karte-{card}" if card else ""))


def chosen_provider() -> str | None:
    """The provider the settings FILE names, or None when it names none (the default claude_cli of settings.load() is
    no choice of the person). Read-only, never raises; an unknown name counts as none."""
    try:
        import tomllib
        path = Path(settings.FILE)
        if not path.is_file():
            return None
        data = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:          # noqa: BLE001 - missing, unreadable, not TOML: nothing chosen
        return None
    value = data.get("provider") if isinstance(data, dict) else None
    value = value.strip() if isinstance(value, str) else None
    return value if value in registry.IDS else None


def provider_label(cfg: dict) -> str:
    """The name of the chosen provider ("" when the person chose none)."""
    provider = chosen_provider()
    if provider == "api_openai":
        preset = presets.which(cfg)
        return t(f"ki.card.{preset}") if preset in ("requesty", "mistral", "custom") else t("ki.card.mistral")
    names = {"api_anthropic": "anthropic", "vibe_cli": "vibe", "claude_cli": "claude"}
    return t(f"ki.card.{names[provider]}") if provider in names else str(provider or "")


# --- division rules ------------------------------------------------------------------------------------------------

@dataclass
class Division:
    name: str
    rule: profiles.ProviderRule
    endpoints: profiles.EndpointRule

    @property
    def binding(self) -> bool:
        return self.rule.allowed is not None or bool(self.rule.problem)

    def address_for(self, provider: str) -> str:
        return self.endpoints.addresses.get(provider) or registry.DEFAULT_ENDPOINTS.get(provider, "")

    def permits(self, choice: Choice, address: str | None = None) -> bool:
        """Does this division allow the card (and, for a fixed preset, this address of it)?"""
        if not self.binding:
            return True
        if not self.rule.permits(choice.provider):
            return False
        if choice.provider not in registry.DEFAULT_ENDPOINTS:
            return True
        if self.endpoints.problem:
            return False
        allowed = self.address_for(choice.provider)
        if choice.provider == "api_anthropic":
            return True
        if address is not None:
            return registry.address(address) == registry.address(allowed)
        return presets.for_address(allowed) == choice.preset


def divisions(workspace: Path | None) -> list[Division]:
    """Every division named by a profile of the work folder, with its provider and endpoint rule (read here, no provider work)."""
    if workspace is None:
        return []
    try:
        ws = Workspace(Path(workspace))
        names = []
        for path in profiles._files(ws):
            data = profiles._yaml(path, strict=True)
            name = data.get("division") if isinstance(data, dict) else None
            if isinstance(name, str) and name.strip() and name.strip() not in names:
                names.append(name.strip())
        out = [Division(n, profiles.provider_rule(ws, n), profiles.endpoint_rule(ws, n)) for n in names]
        if not names:
            rule = profiles.provider_rule(ws, "")
            if rule.problem:          # unreadable profiles: nothing can be said to be allowed
                out.append(Division(t("ki.division_unknown"), rule, profiles.EndpointRule({})))
        return out
    except Exception:      # noqa: BLE001 - a broken work folder must not break the page
        return []


def allowed(choice: Choice, rules: list[Division], address: str | None = None) -> bool:
    return not rules or any(d.permits(choice, address) for d in rules)


def _provider_names(ids) -> str:
    names = {"api_openai": t("ki.provider.api_openai"), "api_anthropic": t("ki.card.anthropic"),
             "vibe_cli": t("ki.card.vibe"), "claude_cli": t("ki.card.claude")}
    return ", ".join(names.get(i, i) for i in sorted(ids)) or t("ki.division_none")


def division_notes(rules: list[Division]) -> list[dict]:
    out = []
    for d in rules:
        if not d.binding:
            continue
        if d.rule.problem:
            out.append({"division": d.name, "problem": d.rule.problem, "allowed": "", "addresses": []})
            continue
        addresses = []
        if d.endpoints.problem:
            addresses.append(d.endpoints.problem)
        else:
            for provider in ("api_openai", "api_anthropic"):
                if d.rule.permits(provider):
                    addresses.append(t("ki.division_address", provider=_provider_names([provider]),
                                       address=registry.shown(d.address_for(provider))))
        out.append({"division": d.name, "problem": "", "allowed": _provider_names(d.rule.allowed or ()),
                    "addresses": addresses})
    return out


# --- the cards ---------------------------------------------------------------------------------------------------

@dataclass
class Card:
    choice: Choice
    title: str
    what: str
    privacy: list[str]
    pills: list[tuple[str, str]] = field(default_factory=list)
    state: str = ""                  # zustand of the card macro
    allowed: bool = True
    key_stored: bool = False
    selected: bool = True            # api_openai: the preset the settings select
    ready: bool = False
    default: bool = False
    detail: str = ""
    version: str = ""
    probe_state: str = ""
    checking: bool = False
    addresses: list[tuple[str, str]] = field(default_factory=list)
    address: str = ""
    models: list[str] = field(default_factory=list)
    tiers: dict = field(default_factory=dict)
    unpriced: list[str] = field(default_factory=list)
    model_note: str = ""
    model_job: object = None
    try_job: object = None
    try_text: str = ""
    try_ok: bool = False
    ask_delete: bool = False
    own_key: bool = False
    found: bool = False
    connected: int = 0               # models of the endpoint after a successful models job
    caution: str = ""                # the programs: the notice that the work folder boundary is not checked
    personal: str = ""               # the programs: the note about personal subscriptions (in an expandable block)
    open: bool = False               # its form block is open: the chosen provider, a message or running work for it


def _card_note(notes: list, card_id: str) -> bool:
    return any(n.target == card_id for n in notes)


def cli_notice() -> str:
    from .. import __main__ as cli_main
    return cli_main.CLI_NOTICE


def _probe(request: Request):
    """(the last probe_all result or None, the running job or None, is the result fresh). Starts nothing: a GET has no
    effect. The page's script asks for a check by POST /ki/pruefen when the result is not fresh (see ki.js)."""
    jobs = request.app.state.jobs
    latest = jobs.latest("probe_all")
    if latest is not None and latest.status == "running":
        return None, latest, False
    if latest is None or latest.status != "done":
        return None, None, False
    stale = getattr(request.app.state, "probe_stale", False)
    fresh = not stale and latest.ended is not None and jobs.clock() - latest.ended < FRESH
    return latest.result, None, fresh


def start_probe(app) -> None:
    """Check every provider again, in a child process (a POST only)."""
    app.state.probe_stale = False
    try:
        app.state.jobs.start("probe_all")
    except jobs_module.Busy:            # one is running already: its result will do
        pass


def invalidate(app) -> None:
    """The settings or the key store changed: the next page view checks again."""
    app.state.probe_stale = True


def _last_models(app, provider: str) -> dict:
    return (getattr(app.state, "model_lists", None) or {}).get(provider) or {}


def model_list_for(app, choice: Choice, cfg: dict) -> list[str]:
    """The ids of the last fetched model list that belongs to this card's endpoint (else none)."""
    last = _last_models(app, choice.provider)
    if not last.get("models"):
        return []
    if choice.provider == "api_openai":
        own = (cfg.get("api_openai") or {}).get("base_url") or registry.DEFAULT_ENDPOINTS["api_openai"]
        if last.get("address") != registry.address(own):
            return []
    return list(last["models"])


def remember_models(app):
    """on_done of the jobs: keep the model list of a finished models job (also after the job has expired)."""
    def done(job):
        if job.action == "models" and job.result.get("ok"):
            app.state.model_lists[job.args[0]] = {"models": [m for m in job.result.get("models") or [] if isinstance(m, str)],
                                                 "address": job.result.get("address") or "",
                                                 "preset": job.result.get("preset") or ""}
        if job.action in ("models", "try"):
            invalidate(app)
    return done


def _prices() -> dict:
    try:
        return model_table.load().get("prices") or {}
    except ValueError:
        return {}


def build_cards(request: Request, cfg: dict, probe: dict | None, checking: bool, rules: list[Division],
                notes: list) -> list[Card]:
    app = request.app
    jobs = app.state.jobs
    providers = (probe or {}).get("providers") or {}
    selected_preset = presets.which(cfg)
    own_url = (cfg.get("api_openai") or {}).get("base_url") or ""
    prices = _prices()
    asks = {n.target for n in notes if n.code == "ask_delete"}
    chosen = chosen_provider()
    cards = []
    for choice in CHOICES:
        card = Card(choice, t(f"ki.card.{choice.id}"), t(f"ki.what.{choice.id}"), [])
        if choice.preset:
            preset = presets.get(choice.preset)
            card.privacy = [preset.privacy]
            card.selected = choice.preset == selected_preset
            if preset.addresses:
                card.addresses = [(url, label) for label, url in preset.addresses if allowed(choice, rules, url)]
                card.address = own_url if card.selected and own_url else (card.addresses[0][0] if card.addresses else "")
            else:
                card.address = own_url if card.selected else ""
                if not card.address and rules:
                    fixed = [d.address_for("api_openai") for d in rules if d.binding and d.permits(choice)]
                    card.address = fixed[0] if fixed else ""
        elif choice.provider == "api_anthropic":
            card.privacy = [t("ki.privacy.anthropic")]
        else:
            card.privacy = [t(f"ki.privacy.cli_{choice.id}")]
            card.caution, card.personal = cli_notice(), t("ki.personal_note")
        card.allowed = allowed(choice, rules)
        if choice.kind == "key" or choice.id == "vibe":
            card.key_stored = settings.has_key(key_name(choice))
        card.ask_delete = choice.id in asks
        found = providers.get(choice.provider) or {}
        card.checking = checking and not found
        if card.selected and found:
            card.ready, card.probe_state = bool(found.get("ready")), str(found.get("state") or "")
            card.detail, card.version = str(found.get("detail") or ""), str(found.get("version") or "")
        if choice.provider in settings.MODEL_SECTIONS and card.selected:
            card.models = model_list_for(app, choice, cfg)
            card.tiers = dict((cfg.get(choice.provider) or {}).get("models") or {})
            card.unpriced = sorted({v for v in card.tiers.values() if v not in prices})
            last = _last_models(app, choice.provider)
            card.model_note = t("ki.models_from_table") if choice.provider == "api_anthropic" and last.get("models") else ""
            job = jobs.latest("models", choice.provider)
            if job is not None and job.status == "running":
                card.model_job = job
            elif job is not None and not job.result.get("ok") and job.result.get("sentence"):
                card.model_note = str(job.result["sentence"])
            card.connected = len(card.models)
        if card.selected:
            tj = jobs.latest("try", choice.provider)
            if tj is not None and tj.status == "running":
                card.try_job = tj
            elif tj is not None:
                card.try_text = tj.result.get("text") or tj.result.get("sentence") or ""
                card.try_ok = bool(tj.result.get("ok"))
        if choice.id == "vibe":
            card.own_key = (cfg.get("vibe_cli") or {}).get("own_key") is True
        card.found = bool(card.version) or card.probe_state not in ("", "nicht installiert")
        card.default = chosen == choice.provider and card.selected
        card.open = (card.default or _card_note(notes, choice.id) or card.ask_delete
                     or card.model_job is not None or card.try_job is not None)
        _pills(card)
        cards.append(card)
    return cards


def _pills(card: Card) -> None:
    pills = []
    if card.default:
        pills.append((t("pill.default"), "standard"))
    if not card.allowed:
        pills.append((t("pill.not_allowed"), "fehlt"))
        card.state = "aus"
    elif card.choice.kind == "key" and not card.key_stored:
        pills.append((t("pill.key_missing"), "fehlt"))
    elif card.choice.kind == "key" and not card.selected:
        pills.append((t("pill.key_stored"), "wartet"))
    elif card.checking:
        pills.append((t("pill.checking"), "wartet"))
    elif card.ready:
        pills.append((t("pill.ready"), "bereit"))
        card.state = "standard" if card.default else "bereit"
    elif card.probe_state in ("nicht installiert",):
        pills.append((card.probe_state, "fehlt"))
    elif card.probe_state in ("nicht angemeldet", "Modell unbekannt"):
        pills.append((card.probe_state, "wartet"))
    elif card.probe_state:
        pills.append((card.probe_state, "fehler"))
        card.state = "fehler"
    card.pills = pills


def page(request: Request, setup: bool = False):
    notes = flash.take(request)
    cfg = settings.load()
    probe, job, fresh = _probe(request)
    rules = divisions(request.app.state.config.workspace)
    cards = build_cards(request, cfg, probe, job is not None, rules, notes)
    current = next((c for c in cards if c.default), None)
    context = dict(cards=cards, keyed=[c for c in cards if c.choice.kind == "key"],
                   programs=[c for c in cards if c.choice.kind == "program"], current=current,
                   probe_job=job, now=request.app.state.jobs.clock(), notes=notes,
                   problems=(probe or {}).get("problems") or [], division_notes=division_notes(rules),
                   model_choice=cfg.get("model_choice") or settings.MODEL_CHOICES[0], model_choices=settings.MODEL_CHOICES,
                   choice_labels=_choice_texts(),
                   setup=setup, tiers=TIERS, tier_labels={tier: t(f"ki.tier.{tier}") for tier in TIERS},
                   ready_default=current is not None and current.ready,
                   # connected but not yet confirmed: the step people miss; offered at the top and on its card
                   offer=None if (current is not None and current.ready) else next(
                       (c for c in cards if c.ready and c.allowed and not c.default), None),
                   check_due=job is None and not fresh, unchecked=job is None and probe is None)
    if setup:
        from .views_setup import steps
        return render(request, "einrichtung_ki.html", steps=steps(2, request.app), **context)
    return render(request, "ki.html", **context)


@router.get("/ki")
def ki_page(request: Request):
    return page(request)


@router.post("/ki/pruefen")
async def check_again(request: Request):
    await form(request)
    start_probe(request.app)
    return _see_other(request)


# --- keys --------------------------------------------------------------------------------------------------------------

def _forbidden(request: Request, choice: Choice, address: str | None = None):
    rules = divisions(request.app.state.config.workspace)
    if not allowed(choice, rules, address):
        flash.put(request, "not_allowed", "fehler", target=choice.id)
        return _see_other(request, choice.id)
    return None


def _start_models(request: Request, choice: Choice, card: str) -> None:
    try:
        request.app.state.jobs.start("models", choice.provider)
    except jobs_module.Busy:
        flash.put(request, "busy", "vorsicht", target=card)


@router.post("/ki/schluessel/{card_id}")
async def save_key(card_id: str, request: Request):
    choice = _choice(card_id)
    if choice.kind != "key":
        raise HTTPException(404)
    fields = await form(request)
    cfg = settings.load()
    name = key_name(choice)                         # never from the form: a posted key_env is ignored
    changes: dict = {}
    if choice.preset:
        address = fields.get("adresse", "").strip() or None
        try:
            changes = presets.changes(choice.preset, address)
        except ValueError as e:
            fields.clear()
            flash.put(request, "address_refused", "fehler", [str(e)], target=card_id)
            return _see_other(request, card_id)
        refused = _forbidden(request, choice, changes["api_openai"]["base_url"])
        if refused is not None:
            fields.clear()
            return refused
        if presets.which(cfg) != choice.preset:
            changes["api_openai"]["models"] = None   # models of another endpoint would not be found there
    else:
        refused = _forbidden(request, choice)
        if refused is not None:
            fields.clear()
            return refused
        changes = {"api_anthropic": {"key_env": ANTHROPIC_KEY}}
    value = fields.pop("api_key", "")
    fields.clear()
    if value.strip():
        problem = settings.store_key(name, value)
        value = ""
        if problem:
            flash.put(request, "key_refused", "fehler", [problem], target=card_id)
            return _see_other(request, card_id)
    elif not settings.has_key(name):
        flash.put(request, "key_empty", "fehler", target=card_id)
        return _see_other(request, card_id)
    del value
    problems = settings.save(changes)
    if problems:
        flash.put(request, "settings_refused", "fehler", problems, target=card_id)
        return _see_other(request, card_id)
    invalidate(request.app)
    _start_models(request, choice, card_id)
    flash.put(request, "key_saved", "erfolg", target=card_id)
    return _see_other(request, card_id)


@router.post("/ki/schluessel/{card_id}/loeschen")
async def delete_key(card_id: str, request: Request):
    choice = _choice(card_id)
    if choice.kind != "key" and choice.id != "vibe":
        raise HTTPException(404)
    fields = await form(request)
    if fields.get("bestaetigt") != "ja":
        flash.put(request, "ask_delete", "vorsicht", target=card_id)
        return _see_other(request, card_id)
    problem = settings.forget_key(key_name(choice))
    if problem:
        flash.put(request, "delete_failed", "fehler", [problem], target=card_id)
    else:
        flash.put(request, "key_deleted", "erfolg", target=card_id)
        if settings.has_key(key_name(choice)):
            flash.put(request, "key_in_env", "hinweis", target=card_id)
    request.app.state.model_lists.pop(choice.provider, None)
    invalidate(request.app)
    return _see_other(request, card_id)


# --- models per tier ---------------------------------------------------------------------------------------------

@router.post("/ki/modelle/{card_id}")
async def save_models(card_id: str, request: Request):
    choice = _choice(card_id)
    if choice.provider not in settings.MODEL_SECTIONS:
        raise HTTPException(404)
    fields = await form(request)
    cfg = settings.load()
    if choice.preset and presets.which(cfg) != choice.preset:
        flash.put(request, "models_not_selected", "fehler", target=card_id)
        return _see_other(request, card_id)
    known = set(model_list_for(request.app, choice, cfg))
    if not known:
        flash.put(request, "models_no_list", "fehler", target=card_id)
        return _see_other(request, card_id)
    chosen, wrong = {}, []
    for tier in TIERS:
        value = fields.get(tier, "").strip()
        if not value:
            chosen[tier] = None
        elif value in known:
            chosen[tier] = value
        else:
            wrong.append(t("ki.model_not_listed", tier=t(f"ki.tier.{tier}")))   # the value itself is never repeated
    if wrong:
        flash.put(request, "models_refused", "fehler", wrong, target=card_id)
        return _see_other(request, card_id)
    problems = settings.save({choice.provider: {"models": chosen}})
    if problems:
        flash.put(request, "settings_refused", "fehler", problems, target=card_id)
        return _see_other(request, card_id)
    invalidate(request.app)
    flash.put(request, "models_saved", "erfolg", target=card_id)
    return _see_other(request, card_id)


@router.post("/ki/modelle/{card_id}/abfragen")
async def fetch_models(card_id: str, request: Request):
    choice = _choice(card_id)
    if choice.provider not in settings.MODEL_SECTIONS:
        raise HTTPException(404)
    await form(request)
    _start_models(request, choice, card_id)
    return _see_other(request, card_id)


# --- which model works: by task, or one tier's model for everything ---------------------------------------------------

def _choice_texts() -> dict:
    return {"nach_aufgabe": (t("ki.choice.nach_aufgabe"), t("ki.choice.nach_aufgabe_text")),
            "leicht": (t("ki.choice.leicht"), t("ki.choice.leicht_text")),
            "mittel": (t("ki.choice.mittel"), t("ki.choice.mittel_text")),
            "schwer": (t("ki.choice.schwer"), t("ki.choice.schwer_text"))}


@router.post("/ki/modellwahl")
async def save_model_choice(request: Request):
    fields = await form(request)
    value = fields.get("modellwahl", "")
    if value not in settings.MODEL_CHOICES:
        flash.put(request, "choice_refused", "fehler")
        return _see_other(request, "modellwahl")
    problems = settings.save({"model_choice": value})
    if problems:
        flash.put(request, "settings_refused", "fehler", problems)
    else:
        flash.put(request, "choice_saved", "erfolg")
    return _see_other(request, "modellwahl")


# --- default, trial run ----------------------------------------------------------------------------------------------

@router.post("/ki/standard/{card_id}")
async def make_default(card_id: str, request: Request):
    choice = _choice(card_id)
    await form(request)
    refused = _forbidden(request, choice)
    if refused is not None:
        return refused
    cfg = settings.load()
    changes: dict = {"provider": choice.provider}
    if choice.preset:
        own = (cfg.get("api_openai") or {}).get("base_url")
        if presets.which(cfg) != choice.preset:
            try:
                section = presets.changes(choice.preset, None)["api_openai"]
            except ValueError as e:
                flash.put(request, "address_refused", "fehler", [str(e)], target=card_id)
                return _see_other(request, card_id)
            section["models"] = None
        else:
            section = presets.changes(choice.preset, own)["api_openai"] if own else presets.changes(choice.preset)["api_openai"]
        changes["api_openai"] = section
    problems = settings.save(changes)
    if problems:
        flash.put(request, "settings_refused", "fehler", problems, target=card_id)
    else:
        flash.put(request, "default_saved", "erfolg", target=card_id)
    invalidate(request.app)
    return _see_other(request, card_id)


@router.post("/ki/probelauf/{card_id}")
async def trial_run(card_id: str, request: Request):
    choice = _choice(card_id)
    await form(request)
    refused = _forbidden(request, choice)
    if refused is not None:
        return refused
    if choice.preset and presets.which(settings.load()) != choice.preset:
        flash.put(request, "models_not_selected", "fehler", target=card_id)
        return _see_other(request, card_id)
    try:
        request.app.state.jobs.start("try", choice.provider)
    except jobs_module.Busy:
        flash.put(request, "busy", "vorsicht", target=card_id)
    return _see_other(request, card_id)


# --- the two programs ----------------------------------------------------------------------------------------------

@router.post("/ki/vibe")
async def vibe_key(request: Request):
    choice = BY_ID["vibe"]
    fields = await form(request)
    mode = fields.get("modus")
    value = fields.pop("api_key", "")
    fields.clear()
    if mode == "eigen":
        if value.strip():
            problem = settings.store_key(registry.VIBE_KEY_NAME, value)
            value = ""
            if problem:
                flash.put(request, "key_refused", "fehler", [problem], target=choice.id)
                return _see_other(request, choice.id)
        elif not settings.has_key(registry.VIBE_KEY_NAME):
            flash.put(request, "key_empty", "fehler", target=choice.id)
            return _see_other(request, choice.id)
        own = True
    elif mode == "vibe":
        own = False
    else:
        return _see_other(request, choice.id)
    del value
    problems = settings.save({"vibe_cli": {"own_key": own}})
    if problems:
        flash.put(request, "settings_refused", "fehler", problems, target=choice.id)
    else:
        flash.put(request, "vibe_own" if own else "vibe_theirs", "erfolg", target=choice.id)
    invalidate(request.app)
    return _see_other(request, choice.id)


def claude_command() -> list[str] | None:
    """The program as the adapter finds it."""
    from ..providers.claude_cli import ClaudeCli
    return ClaudeCli()._cmd()


def open_console(args: list[str]) -> None:
    """Start a program in its own visible console window (the only console the app ever opens). No shell."""
    if os.name == "nt":
        subprocess.Popen(args, creationflags=subprocess.CREATE_NEW_CONSOLE, close_fds=True)
    else:
        subprocess.Popen(args, start_new_session=True, stdin=subprocess.DEVNULL)


@router.post("/ki/claude/anmelden")
async def claude_login(request: Request):
    await form(request)
    refused = _forbidden(request, BY_ID["claude"])
    if refused is not None:
        return refused
    cmd = claude_command()
    if not cmd:
        flash.put(request, "claude_missing", "fehler", target="claude")
        return _see_other(request, "claude")
    try:
        request.app.state.open_console(list(cmd) + ["auth", "login"])
    except OSError:
        flash.put(request, "claude_failed", "fehler", target="claude")
        return _see_other(request, "claude")
    flash.put(request, "claude_started", "hinweis", target="claude")
    invalidate(request.app)
    return _see_other(request, "claude")
