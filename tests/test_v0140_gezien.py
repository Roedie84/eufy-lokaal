"""v0.14.0 (Ruud 03-12): 'laatst gezien' per persoon en de hondmeting per moment."""
import json
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from custom_components.eufy_lokaal import gezien as g
from custom_components.eufy_lokaal import persoonslog as pl

TZ = ZoneInfo("Europe/Amsterdam")
NU = datetime(2026, 12, 3, 12, 0, tzinfo=TZ).timestamp()


def m(uren_geleden, namen, sn="A", bestand="x.jpg", **extra):
    return {"tijd": NU - uren_geleden * 3600, "namen": list(namen), "sn": sn, "bestand": bestand, **extra}


def test_laatst_gezien_per_persoon_nieuwste_eerst():
    uit = g.per_persoon([m(30, ["Ruud"], bestand="oud.jpg"), m(2, ["Ruud"], sn="B", bestand="nieuw.jpg"),
                         m(5, ["Majorie"])], NU, TZ)
    assert [p["naam"] for p in uit["personen"]] == ["Ruud", "Majorie"]
    ruud = uit["personen"][0]
    assert ruud["laatst"] == NU - 2 * 3600 and ruud["sn"] == "B" and ruud["bestand"] == "nieuw.jpg"
    assert uit["dagen"][-1] == "2026-12-03" and len(uit["dagen"]) == 7


def test_week_per_dag_en_vandaag():
    uit = g.per_persoon([m(2, ["Ruud"]), m(4, ["Ruud"]), m(26, ["Ruud"]), m(24 * 8, ["Ruud"])], NU, TZ)
    ruud = uit["personen"][0]
    assert ruud["per_dag"] == [0, 0, 0, 0, 0, 1, 2]      # 8 dagen geleden valt buiten de week
    assert ruud["vandaag"] == 2 and ruud["totaal"] == 3


def test_beelden_kort_na_elkaar_tellen_als_een_keer():
    # 3 beelden binnen 5 minuten van elkaar, daarna 10 minuten later nog een
    momenten = [m(1.0, ["Jill"]), m(1.0 - 2 / 60, ["Jill"]), m(1.0 - 6 / 60, ["Jill"]), m(1.0 - 20 / 60, ["Jill"])]
    assert g.per_persoon(momenten, NU, TZ)["personen"][0]["vandaag"] == 2


def test_dubbele_naam_in_een_beeld_telt_een_keer_en_zonder_naam_telt_niet():
    uit = g.per_persoon([m(1, ["Ruud", "Ruud"]), m(2, [])], NU, TZ)
    assert len(uit["personen"]) == 1 and uit["personen"][0]["vandaag"] == 1
    assert g.per_persoon([], NU, TZ)["personen"] == []


def test_hond_hoogste_overleeft_het_logboek(tmp_path):
    naam = pl.opslaan(tmp_path, "T1", 1796000000, 0.8, 1, b"jpeg", 1796000000, [], False, 0.31)
    assert json.loads((tmp_path / (naam[:-4] + ".json")).read_text()) == {"namen": [], "hond": False,
                                                                           "hond_hoogste": 0.31}
    assert pl.lijst(tmp_path)[0]["hond_hoogste"] == 0.31
    # oud bestand zonder de meting, en een beeld zonder json: None
    oud = pl.opslaan(tmp_path, "T1", 1796000100, 0.8, 1, b"jpeg", 1796000100, ["Ruud"], False)
    kaal = pl.opslaan(tmp_path, "T1", 1796000200, 0.8, 1, b"jpeg", 1796000200)
    per = {x["bestand"]: x["hond_hoogste"] for x in pl.lijst(tmp_path)}
    assert per[oud] is None and per[kaal] is None
    assert not (tmp_path / (kaal[:-4] + ".json")).exists()


def test_hond_meting_verdeling():
    momenten = [{"hond_hoogste": h} for h in (0.6, 0.45, 0.40, 0.31, 0.20, 0.05, 0.0)] + [{"hond_hoogste": None}, {}]
    assert g.hond_meting(momenten, 0.45) == {"gemeten": 7, "boven_drempel": 2, "net_onder": 2, "twijfel": 1,
                                              "geen": 2, "drempel": 0.45}


def test_overzicht_in_de_coordinator(tmp_path):
    from test_v090_gezichten import TUIN, _coordinator

    c = _coordinator(tmp_path, live=None)
    c.apparaten[TUIN]["device_name"] = "Achtertuin"
    nu = time.time()
    c.personen[TUIN] = [{"tijd": nu - 60, "aantal": 1, "namen": ["Majorie"], "hond": False, "bestand": "b.jpg",
                         "hond_hoogste": 0.5},
                        {"tijd": nu - 7200, "aantal": 1, "namen": [], "hond": False, "bestand": "a.jpg"}]
    o = c.gezien_overzicht()
    p = o["personen"][0]
    assert p["naam"] == "Majorie" and p["camera"] == "Achtertuin" and p["beeld"].endswith("/b.jpg")
    assert "bestand" not in p and "T" in p["laatst"]
    assert c.hond_meting()["gemeten"] == 1


def test_sensor_laatst_gezien(tmp_path):
    from types import SimpleNamespace as NS

    from custom_components.eufy_lokaal.sensor import LaatstGezienSensor
    from test_v090_gezichten import TUIN, _coordinator

    c = _coordinator(tmp_path, live=None)
    s = object.__new__(LaatstGezienSensor)
    s.coordinator = c
    assert s.native_value is None and s.extra_state_attributes["personen"] == []
    c.personen[TUIN] = [{"tijd": time.time() - 60, "aantal": 1, "namen": ["Ruud"], "hond": False, "bestand": "b.jpg"}]
    assert s.native_value == "Ruud" and s.extra_state_attributes["tijd"]
    assert LaatstGezienSensor._unrecorded_attributes == frozenset({"personen", "dagen"})
