"""v0.14.0: wie is wanneer voor het laatst gezien, uit het logboek van de camera's.

Ruud 03-12: 'laatst gezien' per persoon op het dashboard, met een weekoverzicht. De namen
staan al per moment in het logboek (persoonslog); dit telt ze per persoon. Beelden die
kort na elkaar komen (iemand loopt door de tuin) tellen als één keer."""
from __future__ import annotations

from datetime import datetime, timedelta

SAMEN_S = 5 * 60     # momenten van dezelfde persoon hooguit 5 min uit elkaar: één keer
DAGEN = 7


def per_persoon(momenten: list[dict], nu: float, tijdzone, dagen: int = DAGEN) -> dict:
    """momenten: {'tijd', 'namen', 'sn', 'bestand'} van alle camera's.

    Geeft {'dagen': [datum per dag, oudste eerst], 'personen': [...]} met per persoon
    'laatst' (tijd), 'sn', 'bestand', 'vandaag', 'per_dag' (keren per dag, oudste eerst)
    en 'totaal'. Nieuwst geziene persoon eerst."""
    vandaag = datetime.fromtimestamp(nu, tijdzone).date()
    datums = [vandaag - timedelta(days=d) for d in range(dagen - 1, -1, -1)]
    plek = {d: i for i, d in enumerate(datums)}
    uit: dict[str, dict] = {}
    for m in sorted(momenten, key=lambda m: m["tijd"]):
        for naam in dict.fromkeys(m.get("namen") or []):
            p = uit.setdefault(naam, {"naam": naam, "laatst": 0, "sn": None, "bestand": None,
                                      "per_dag": [0] * dagen, "_vorig": None})
            if p["_vorig"] is None or m["tijd"] - p["_vorig"] > SAMEN_S:
                dag = datetime.fromtimestamp(m["tijd"], tijdzone).date()
                if dag in plek:
                    p["per_dag"][plek[dag]] += 1
            p["_vorig"] = m["tijd"]
            p.update(laatst=m["tijd"], sn=m.get("sn"), bestand=m.get("bestand"))
    personen = []
    for p in sorted(uit.values(), key=lambda p: -p["laatst"]):
        del p["_vorig"]
        p["vandaag"], p["totaal"] = p["per_dag"][-1], sum(p["per_dag"])
        personen.append(p)
    return {"dagen": [d.isoformat() for d in datums], "personen": personen}


def hond_meting(momenten: list[dict], drempel: float) -> dict:
    """Hoe zeker was het model van een hond, op de momenten met een persoon? Alleen de
    momenten waar dat gemeten is (v0.14.0 bewaart het per moment). Om de drempel te kiezen."""
    gemeten = [m["hond_hoogste"] for m in momenten if m.get("hond_hoogste") is not None]
    return {
        "gemeten": len(gemeten),
        "boven_drempel": sum(1 for h in gemeten if h >= drempel),
        "net_onder": sum(1 for h in gemeten if drempel * 2 / 3 <= h < drempel),
        "twijfel": sum(1 for h in gemeten if drempel / 3 <= h < drempel * 2 / 3),
        "geen": sum(1 for h in gemeten if h < drempel / 3),
        "drempel": drempel,
    }
