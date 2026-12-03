"""De coördinator: wat de cloud over de apparaten weet, en of de stations
lokaal te vinden zijn (stap 1)."""
from __future__ import annotations

import asyncio
import logging
import statistics
import time
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from . import p2p
from .gebeurtenissen import FILTER_DETECTIES
from .berichten import (KANAAL_BINNEN, KANAAL_STATION, PARAM_ALARMSTAND, PARAM_BEWAKINGSSTAND,
                        alarmstand_naam)
from .p2p_sessie import P2PSessie
from .cloud import PARAM_LAN_IP, CaptchaNodig, CloudFout, EMailCodeNodig, EufyCloud, Sessie, parameter
from .const import (
    CLOUD_INTERVAL_S,
    CONF_EMAIL,
    CONF_LAND,
    CONF_SESSIE,
    CONF_WACHTWOORD,
    DOMAIN,
    LOKAAL_INTERVAL_S,
)

_LOGGER = logging.getLogger(__name__)

LIVE_ZINVOL_S = 90      # v0.11.0: is het gebeurtenisbeeld ouder, dan staat de persoon er meestal niet meer
LIVE_DUBBEL_S = 120     # na een persoon uit het live beeld (aanbellen) het gebeurtenisbeeld niet nog eens melden


def prive_ip(ip) -> bool:
    """Alleen thuisnetadressen (de cloud geeft in `ip_addr` het publieke IP)."""
    import ipaddress

    try:
        return ipaddress.ip_address(str(ip)).is_private
    except ValueError:
        return False


def lan_ip(station: dict) -> str | None:
    """Het LAN-adres van het station: parameter 1176 (CMD_GET_HUB_LAN_IP)."""
    for w in (parameter(station, PARAM_LAN_IP), station.get("ip_addr")):
        if w and prive_ip(w):
            return str(w)
    return None


def zoekadressen(stations: list[dict], eigen_broadcast: list[str]) -> list[str]:
    """Waar de zoekvraag heen gaat: het LAN-adres van elk station en zijn
    broadcast, de broadcastadressen van Home Assistant zelf, en
    255.255.255.255. Nooit een publiek adres."""
    uit: list[str] = []
    for s in stations:
        ip = lan_ip(s)
        for a in (ip, broadcast_van(ip)):
            if a and a not in uit:
                uit.append(a)
    for a in [*eigen_broadcast, "255.255.255.255"]:
        if a and a not in uit:
            uit.append(a)
    return uit


def broadcast_van(ip: str | None) -> str | None:
    """192.168.2.70 -> 192.168.2.255 (een /24, zoals bij vrijwel elk thuisnet)."""
    if not ip or ip.count(".") != 3:
        return None
    return ip.rsplit(".", 1)[0] + ".255"


class EufyLokaalCoordinator(DataUpdateCoordinator[dict]):
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(
            hass, _LOGGER, name=DOMAIN, update_interval=timedelta(seconds=CLOUD_INTERVAL_S)
        )
        self.entry = entry
        self.cloud = EufyCloud(
            async_get_clientsession(hass),
            entry.data[CONF_LAND], entry.data[CONF_EMAIL], entry.data[CONF_WACHTWOORD],
            Sessie.uit(entry.data.get(CONF_SESSIE)),
        )
        self.stations: dict[str, dict] = {}
        self.apparaten: dict[str, dict] = {}
        self.lokaal: dict[str, dict] = {}
        self.tellingen = {"zoekrondes": 0, "gevonden": 0, "niet_gevonden": 0, "ms": [],
                          "cloud_rondes": 0, "cloud_fouten": 0, "laatste_fout": None}
        self._afmelden = None
        self._laatste_adressen: list[str] = []
        self.sessies: dict[str, P2PSessie] = {}
        self._ciphers: dict[int, str] = {}
        # stap 3: wat de HomeBase lokaal vertelt
        self.lokale_params: dict[str, dict[int, dict[int, str]]] = {}
        self.alarmstand: dict[str, dict] = {}
        self.laatste_melding: dict[str, dict] = {}
        self.berichten_per_soort: dict[str, int] = {}
        # stap 5: laatste gebeurtenis, beelden en opnames
        self.laatste_info: dict[str, dict] = {}
        self.beelden: dict[str, dict] = {}
        self.opnames: dict[str, list] = {}
        self._beeld_voor: dict[str, tuple[str, float]] = {}  # bestand op de HomeBase -> (apparaat, gevraagd)
        self._activiteit_gevraagd: dict[str, float] = {}
        self._info_ronde = 0
        # stap 6: livestreams
        from .video import live_token_voor

        self.live: dict[str, "LiveStream"] = {}
        # gebeurtenissen per apparaat: soort -> laatste tijd
        self.detecties: dict[str, dict[str, float]] = {}
        self.laatste_gebeurtenis: dict[str, dict] = {}
        self._bij_gebeurtenis: list = []
        self.momentopnamen: dict[str, dict] = {}
        # v0.8.0: personen herkennen op het gebeurtenisbeeld (niet bij de deurbel)
        self.herkenning: dict[str, dict] = {}        # laatste uitslag per camera
        self.personen: dict[str, list[dict]] = {}    # logboek per camera, nieuwste eerst
        self.persoonsbeelden: dict[str, dict] = {}   # laatste beeld met een persoon
        self._herkend_pad: dict[str, str] = {}
        self._herken_slot = asyncio.Lock()
        # v0.9.0: ingeleerde personen (kenmerken, geen foto's) en nog onbekende gezichten
        from .bekenden import leeg as _leeg

        self.bekenden: dict = _leeg()
        # v0.7.19: één token per Home Assistant-run, niet per coördinator.
        # Na het herladen van de integratie kreeg de coördinator een nieuw
        # token, maar de stream van HA bleef de oude URL gebruiken: 16/17-10
        # elke ~15 min "404 Not Found" (113 keer), tot de volgende herstart.
        self.live_token = live_token_voor(hass)

    # cloud ----------------------------------------------------------------------

    async def _async_update_data(self) -> dict:
        voor = self.cloud.sessie.naar()
        try:
            stations = await self.cloud.stations()
            apparaten = await self.cloud.apparaten()
        except (EMailCodeNodig, CaptchaNodig) as err:
            raise ConfigEntryAuthFailed(f"Eufy vraagt opnieuw om bevestiging: {err}") from err
        except CloudFout as err:
            self.tellingen["cloud_fouten"] += 1
            self.tellingen["laatste_fout"] = f"{err} (code {err.code})"
            if err.code in (26006, 10019, 100056):
                raise ConfigEntryAuthFailed(str(err)) from err
            raise UpdateFailed(str(err)) from err
        except Exception as err:  # noqa: BLE001 - netwerk e.d.
            self.tellingen["cloud_fouten"] += 1
            self.tellingen["laatste_fout"] = f"{type(err).__name__}: {err}"
            raise UpdateFailed(str(err)) from err
        finally:
            if self.cloud.sessie.naar() != voor:
                self.hass.config_entries.async_update_entry(
                    self.entry, data={**self.entry.data, CONF_SESSIE: self.cloud.sessie.naar()}
                )
        self.tellingen["cloud_rondes"] += 1
        self.stations = {s["station_sn"]: s for s in stations if s.get("station_sn")}
        self.apparaten = {a["device_sn"]: a for a in apparaten if a.get("device_sn")}
        return {"stations": self.stations, "apparaten": self.apparaten, "tijd": time.time()}

    # lokaal ---------------------------------------------------------------------

    def start_lokaal(self) -> None:
        self._afmelden = async_track_time_interval(
            self.hass, self._zoek_lokaal, timedelta(seconds=LOKAAL_INTERVAL_S)
        )
        self.entry.async_on_unload(self._afmelden)
        self.hass.async_create_background_task(self._zoek_lokaal(), f"{DOMAIN}_eerste_zoektocht")

    async def _zoek_lokaal(self, _nu=None) -> None:
        verwacht = {s.get("p2p_did"): sn for sn, s in self.stations.items() if s.get("p2p_did")}
        if not verwacht:
            return
        adressen = zoekadressen(list(self.stations.values()), await self._eigen_broadcast())
        self._laatste_adressen = adressen
        try:
            gevonden = await p2p.zoek(adressen, set(verwacht))
        except OSError as err:
            self.tellingen["laatste_fout"] = f"zoeken: {err}"
            return
        self.tellingen["zoekrondes"] += 1
        nu = time.time()
        for did, sn in verwacht.items():
            g = gevonden.get(did)
            vorig = self.lokaal.get(sn) or {}
            if g is None:
                self.tellingen["niet_gevonden"] += 1
                self.lokaal[sn] = {**vorig, "gevonden": False, "laatst_gezocht": nu}
                continue
            self.tellingen["gevonden"] += 1
            ms = self.tellingen["ms"]
            ms.append(g.ms)
            del ms[:-200]
            self.lokaal[sn] = {
                "gevonden": True, "ip": g.ip, "poort": g.poort, "ms": g.ms,
                "laatst_gezien": nu, "laatst_gezocht": nu,
            }
        await self._houd_sessies()
        self._info_ronde += 1
        gevraagd = self.__dict__.setdefault("_info_voor_sessie", {})
        for sn, s in self.sessies.items():
            # elke 5 minuten, en meteen zodra een (nieuwe) sessie staat (v0.7.11: niet tot 5 min wachten)
            if self._info_ronde % 5 == 1 or (s.levend and gevraagd.get(sn) is not s):
                if s.levend:
                    gevraagd[sn] = s
                self.hass.loop.call_later(15, self._vraag_laatste_info, sn)
        self.async_update_listeners()

    # stap 2: de P2P-sessie ------------------------------------------------------------

    async def _houd_sessies(self) -> None:
        """Per gevonden station een sessie; bij uitval opnieuw verbinden."""
        for sn, l in self.lokaal.items():
            if not l.get("gevonden"):
                continue
            s = self.sessies.get(sn)
            # Alleen het IP telt: de poort in het zoekantwoord wisselt per ronde.
            if s is not None and s.levend and s.ip == l["ip"]:
                continue
            meting = s.meting if s is not None else None
            if s is not None:
                m = s.meting
                reden = ("ander IP" if s.ip != l["ip"] else "niet verbonden" if not m.verbonden else
                         f"{round(time.time() - max(m.laatst_iets_ontvangen or 0, m.verbonden_sinds or 0))} s stil")
                lijst = self.tellingen.setdefault("herverbonden", [])
                lijst.append({"t": round(time.time()), "reden": reden})
                del lijst[-6:-6]
                del lijst[:-6]
                if meting.verbonden:
                    meting.uitval += 1
                s.sluit()
            station = self.stations.get(sn) or {}
            # v0.2.1: één meting over alle pogingen heen (tellers lopen door).
            nieuw = P2PSessie(sn, station.get("p2p_did", ""), l["ip"], l["poort"], self._cipher_voor(sn), meting,
                              self._bij_bericht_voor(sn))
            nieuw._bij_video = self._bij_video_voor(sn)
            nieuw._bij_binair = self._bij_binair_voor(sn)
            for stream in self.live.values():  # lopende streams zijn met de oude sessie weg
                if (self.apparaten.get(stream.sn) or {}).get("station_sn") == sn:
                    stream.stop()
            self.sessies[sn] = nieuw
            try:
                await nieuw.verbind()
            except OSError as err:
                nieuw.meting.laatste_fout = f"verbinden: {err}"

    # stap 3: berichten ------------------------------------------------------------------

    def apparaat_bij_kanaal(self, station_sn: str, kanaal: int) -> str | None:
        """Het serienummer bij een kanaal van een station (255/1000 = het station zelf)."""
        if kanaal in (KANAAL_STATION, KANAAL_BINNEN):
            return station_sn
        for sn, a in self.apparaten.items():
            if a.get("station_sn") == station_sn and a.get("device_channel") == kanaal:
                return sn
        return None

    def lokale_parameters(self, sn: str) -> dict[int, str]:
        """Lokale parameters (uit CMD_CAMERA_INFO) van een station of apparaat."""
        if sn in self.stations:
            return (self.lokale_params.get(sn) or {}).get(KANAAL_STATION) or {}
        a = self.apparaten.get(sn) or {}
        kanaal = a.get("device_channel")
        if kanaal is None:
            return {}
        return (self.lokale_params.get(a.get("station_sn") or "") or {}).get(int(kanaal)) or {}

    def _bij_bericht_voor(self, station_sn: str):
        def bij_bericht(b: dict) -> None:
            soort = b.get("soort", "onbekend")
            self.berichten_per_soort[soort] = self.berichten_per_soort.get(soort, 0) + 1
            nu = time.time()
            if soort == "camera_info":
                self.lokale_params[station_sn] = b.get("parameters") or {}
                stand = (self.lokale_params[station_sn].get(KANAAL_STATION) or {}).get(PARAM_ALARMSTAND)
                if stand is not None and alarmstand_naam(stand):
                    vorig = self.alarmstand.get(station_sn) or {}
                    if vorig.get("naam") != alarmstand_naam(stand):
                        self.alarmstand[station_sn] = {"waarde": int(stand), "naam": alarmstand_naam(stand),
                                                       "bron": "camera_info", "sinds": nu}
                    else:
                        vorig["bevestigd"] = nu
            elif soort == "alarmstand":
                self.alarmstand[station_sn] = {"waarde": b["waarde"], "naam": b["alarmstand"],
                                               "bron": "melding station", "sinds": nu}
                # De bewakingsstand (1224) kan mee veranderd zijn: parameters verversen.
                self._ververs_parameters_straks(station_sn)
            if soort == "database":
                lijst = self.tellingen.setdefault("database_antwoorden", [])
                lijst.append({**(b.get("samenvatting") or {}), "t": round(nu)})
                del lijst[:-12]
                self._bij_database(station_sn, b)
                self.async_update_listeners()
                return
            if soort == "afbeelding":
                self._bij_afbeelding(station_sn, b)
                self.async_update_listeners()
                return
            if soort in ("melding", "alarmstand", "vertraagd_alarm", "alarm_ingeschakeld"):
                # na een gebeurtenis staat er vaak een nieuw beeld klaar
                self.hass.loop.call_later(8, self._vraag_laatste_info, station_sn)
            if int(b.get("kanaal", KANAAL_STATION)) not in (KANAAL_STATION, KANAAL_BINNEN) and \
                    soort in ("melding", "onbekend"):
                # v0.7.8: een camera die iets meldt (wakker, beweging, live) kan zo een nieuwe opname hebben
                self._vraag_info_na_activiteit(station_sn)
            if soort == "antwoord":
                lijst = self.tellingen.setdefault("antwoorden", [])
                lijst.append({"opdracht": b.get("opdracht"), "code": b.get("returncode"), "t": round(nu)})
                del lijst[:-8]
            o = self.__dict__.get("_ophalen", {}).get(station_sn)
            if o is not None and not o.klaar:
                # v0.13.0: alles wat tijdens het ophalen van een opname binnenkomt, voor de diagnose
                if soort == "antwoord" and b.get("opdracht") == 1350 and o.returncode is None \
                        and nu - o.begin < 5:
                    o.returncode = b.get("returncode")
                if b.get("opdracht") in (1303, 1304, 1024):
                    o.meldingen.append({"opdracht": b.get("opdracht"), "soort": soort,
                                        "code": b.get("returncode"), "na_s": round(nu - o.begin, 1)})
                    if b.get("opdracht") == 1304:
                        o.klaar = True
            if soort in ("ping", "antwoord", "camera_info"):
                self.async_update_listeners()
                return
            if soort == "melding":
                from .gebeurtenissen import gebeurtenis_uit

                g = gebeurtenis_uit(b)
                if g is not None:
                    self._gebeurtenis(station_sn, g, nu)
            apparaat = self.apparaat_bij_kanaal(station_sn, int(b.get("kanaal", KANAAL_STATION)))
            gebeurtenis = {**b, "station_sn": station_sn, "apparaat_sn": apparaat, "tijd": nu}
            self.laatste_melding[station_sn] = gebeurtenis
            self.hass.bus.async_fire(f"{DOMAIN}_bericht", gebeurtenis)
            self.async_update_listeners()
        return bij_bericht

    # stap 5: beelden en opnames -------------------------------------------------------

    def _account(self, station_sn: str) -> str:
        lid = (self.stations.get(station_sn) or {}).get("member") or {}
        return str(lid.get("admin_user_id") or self.cloud.sessie.user_id or "")

    def _vraag_laatste_info(self, station_sn: str) -> None:
        from .p2p_sessie import laatste_info_tekst

        s = self.sessies.get(station_sn)
        if s is not None and s.levend:
            s.vraag(laatste_info_tekst(self._account(station_sn), int(time.time() * 1000)), "laatste_info")

    def _vraag_opnames(self, station_sn: str) -> None:
        from homeassistant.util import dt as dt_util

        from .p2p_sessie import opnames_tekst

        s = self.sessies.get(station_sn)
        apparaten = [sn for sn, a in self.apparaten.items() if a.get("station_sn") == station_sn and sn != station_sn]
        if s is None or not s.levend or not apparaten:
            return
        # De einddatum telt niet mee (tot, niet t/m): vandaag tot morgen.
        nu = dt_util.now()
        s.vraag(opnames_tekst(self._account(station_sn), apparaten, nu.strftime("%Y%m%d"),
                              (nu + timedelta(days=1)).strftime("%Y%m%d"),
                              int(time.time() * 1000), aantal=50), "opnames")
        # v0.7.15: de HomeBase 3 kent geen lokale vraag met uitsneden (10017: ERROR_NO_SUPPORT) en
        # negeert het filter detection_type van 10006 (elke soort gaf dezelfde lijst). Persoon, dier
        # en voertuig zijn lokaal dus niet te bepalen; hier wordt daarom niets extra gevraagd.

    def _bij_database(self, station_sn: str, b: dict) -> None:
        from .p2p_sessie import afbeelding_tekst

        nu = time.time()
        if b.get("sub_opdracht") == 10013:
            nieuw = False
            for r in b.get("data") or []:
                sn = r.get("device_sn")
                p = r.get("payload") or {}
                if not sn:
                    continue
                pad = p.get("crop_hb3_path") or ""
                vorig = self.laatste_info.get(sn) or {}
                self.laatste_info[sn] = {"gebeurtenissen": p.get("event_count"), "pad": pad or None,
                                         "cloud_pad": p.get("crop_cloud_path") or None, "tijd": nu,
                                         "ruw": p}  # v0.7.10: alles bewaren om detectiesoorten te leren
                if vorig.get("gebeurtenissen") != p.get("event_count"):
                    nieuw = True  # v0.7.13: de opname zelf (trigger_type) bepaalt wat er gebeurde
                gevraagd = self._beeld_voor.get(pad)
                if pad and (self.beelden.get(sn) or {}).get("pad") != pad and \
                        (gevraagd is None or nu - gevraagd[1] > 120):
                    s = self.sessies.get(station_sn)
                    if s is not None and s.vraag(afbeelding_tekst(self._account(station_sn), pad), "afbeelding"):
                        self._beeld_voor[pad] = (sn, nu)
            if nieuw or not self.opnames:
                self.hass.loop.call_later(2, self._vraag_opnames, station_sn)
        elif b.get("sub_opdracht") == 10017:
            self._bij_uitsneden(station_sn, b.get("data") or [], nu)
        elif b.get("sub_opdracht") == 10006 and (b.get("samenvatting") or {}).get("transaction") in \
                self.__dict__.get("_filtervragen", {}):
            bits = self._filtervragen.pop((b.get("samenvatting") or {}).get("transaction"))
            self._bij_filter(station_sn, bits, b.get("data") or [], nu)
        elif b.get("sub_opdracht") == 10006:
            per_apparaat: dict[str, dict[int, dict]] = {}
            tabellen = [{"table_name": "history_record_info", "payload": b.get("data") or []}]
            for tabel in tabellen:
                if tabel.get("table_name") != "history_record_info":
                    continue
                for r in tabel.get("payload") or []:
                    sn = r.get("device_sn")
                    if not sn:
                        continue
                    # v0.7.10: het hele record bewaren (o.a. trigger_type en eventuele AI-velden),
                    # zodat de codes voor persoon/dier/voertuig te herleiden zijn.
                    per_apparaat.setdefault(sn, {})[r.get("record_id")] = dict(r)
            for sn, records in per_apparaat.items():
                self.opnames[sn] = sorted(records.values(), key=lambda r: str(r.get("start_time")),
                                          reverse=True)[:20]
                for r in self.opnames[sn][:5]:
                    self._meld_opname(station_sn, sn, r, nu)
            for sn in [a for a, x in self.apparaten.items() if x.get("station_sn") == station_sn]:
                self.opnames.setdefault(sn, [])

    def _bij_afbeelding(self, station_sn: str, b: dict) -> None:
        from .berichten import ontsleutel_afbeelding

        pad = b.get("bestand") or ""
        gevraagd = self._beeld_voor.pop(pad, None)
        if gevraagd is None:
            return
        sn = gevraagd[0]
        did = (self.stations.get(station_sn) or {}).get("p2p_did", "")
        data = ontsleutel_afbeelding(did, b.get("ruw") or b"")
        if data[:2] != b"\xff\xd8":
            self.tellingen["laatste_fout"] = (
                f"afbeelding {pad}: geen JPEG ({data[:4].hex()}; b64 {b.get('b64_lengte')} tekens, "
                f"begin {b.get('b64_begin')!r}, fout {b.get('fout')}, velden {b.get('sleutels')})")
            if not data:
                return
        eerste = sn not in self.beelden
        self.beelden[sn] = {"pad": pad, "data": data, "tijd": time.time(), "grootte": len(data)}
        if data[:2] == b"\xff\xd8" and self.herkent(sn) and self._herkend_pad.get(sn) != pad:
            self._herkend_pad[sn] = pad
            self.hass.async_create_background_task(
                self._async_herken(station_sn, sn, pad, data, eerste), f"{DOMAIN}_herkenning_{sn}")

    # v0.8.0: persoonsherkenning ---------------------------------------------------------

    def kan_herkennen(self, sn: str) -> bool:
        """Elke camera (geen station) kan meedoen; de entiteiten bestaan dan altijd."""
        return sn in self.apparaten and sn not in self.stations

    def herkent(self, sn: str) -> bool:
        """v0.11.0: beeldherkenning voor elke camera, ook de deurbel (Ruud 19-11), tenzij de
        schakelaar *Beeldherkenning* van die camera uit staat."""
        return self.kan_herkennen(sn) and sn not in self.__dict__.get("herkenning_uit", set())

    def zet_herkenning(self, sn: str, aan: bool) -> None:
        uit = self.__dict__.setdefault("herkenning_uit", set())
        (uit.discard if aan else uit.add)(sn)
        self.async_update_listeners()

    def _persoonsmap(self) -> str:
        from .persoonslog import SUBMAP

        return self.hass.config.path(".storage", DOMAIN, SUBMAP)

    def persoon_url(self, bestand: str | None) -> str | None:
        """v0.13.3: het token in het pad, niet als ?token=: de iPhone-app laadt een bijlage met
        een relatieve URL zonder de query (melding 24-11: 'Bijlage kan niet worden geladen, 404').
        Met het vaste beeldtoken, zodat oude meldingen ook na een herstart nog laden."""
        if not bestand:
            return None
        token = self.__dict__.get("beeld_token") or self.live_token
        return f"/api/{DOMAIN}/persoon/{token}/{bestand}"

    async def _async_herken(self, station_sn: str, sn: str, pad: str, data: bytes, eerste: bool) -> None:
        """Het gebeurtenisbeeld beoordelen; bij een persoon: detectie aan, beeld in het logboek."""
        from homeassistant.util import dt as dt_util

        from .herkenning import beoordeel
        from .persoonslog import beeldtijd_uit_pad, is_vers

        t = self.tellingen.setdefault("herkenning", {"beoordeeld": 0, "met_persoon": 0, "fouten": 0, "ms": []})
        async with self._herken_slot:  # één beeld tegelijk: het rekenwerk mag HA niet bezetten
            try:
                u = await self.hass.async_add_executor_job(beoordeel, data)
            except Exception as err:  # noqa: BLE001 - een mislukte beoordeling mag verder niets raken
                t["fouten"] += 1
                self.herkenning[sn] = {"tijd": time.time(), "pad": pad, "fout": f"{type(err).__name__}: {err}"}
                _LOGGER.warning("Beeld van %s niet beoordeeld: %s", sn, self.herkenning[sn]["fout"])
                return
        nu = time.time()
        beeldtijd = beeldtijd_uit_pad(pad, dt_util.get_default_time_zone())
        vers = is_vers(beeldtijd, nu, eerste)
        personen = u["personen"]
        honden = u.get("honden") or []
        zekerheid = max((p["zekerheid"] for p in personen), default=None)
        t["beoordeeld"] += 1
        t["ms"] = [*t["ms"][-49:], u["ms"]]
        self.herkenning[sn] = {"tijd": nu, "beeldtijd": beeldtijd, "pad": pad, "aantal": len(personen),
                               "zekerheid": zekerheid, "hoogste": u["hoogste"], "ms": u["ms"],
                               "honden": len(honden), "hond_hoogste": u.get("hond_hoogste", 0.0),
                               "vers": vers, "fout": None}
        if not vers or not (personen or honden):
            self.async_update_listeners()
            return
        if not personen:
            await self._async_alleen_hond(station_sn, sn, data, honden, beeldtijd, nu)
            return
        if nu - self.__dict__.get("_live_persoon", {}).get(sn, 0) < LIVE_DUBBEL_S:
            # al gemeld vanuit het live beeld bij aanbellen: niet nog eens
            self.herkenning[sn]["al_gemeld"] = True
            self.async_update_listeners()
            return
        t["met_persoon"] += 1
        # v0.9.0: wie is het? Live beeld (scherper) en gezichten vergelijken met de bekenden.
        # v0.11.0: alleen als het gebeurtenisbeeld vers genoeg is dat de persoon er nog kan staan.
        live_zinvol = beeldtijd is not None and nu - beeldtijd < LIVE_ZINVOL_S
        g = await self._async_gezichten(sn, data, personen, honden, live_zinvol)
        moment = await self._async_meld_persoon(station_sn, sn, g, personen, zekerheid, beeldtijd)
        if not g["gezichten"] and moment is not None and self._opname_automatisch():
            # v0.13.0: niemand meer in het live beeld: de gezichten uit de opname halen
            self.hass.async_create_background_task(
                self._async_namen_uit_opname(station_sn, sn, pad, moment), f"{DOMAIN}_opname_{sn}")

    async def _async_meld_persoon(self, station_sn: str, sn: str, g: dict, personen: list[dict],
                                  zekerheid: float | None, beeldtijd: float | None) -> None:
        """Detectie aan, beeld (met kaders) in het logboek en de gebeurtenis met namen."""
        from .herkenning import teken_vakken
        from .persoonslog import MAX_PER_CAMERA, opslaan

        bron_beeld, vakken, honden = g["beeld"], g["vakken"], g["honden"]
        if honden:
            self.detecties.setdefault(sn, {})["huisdier"] = time.time()
        namen = [x["naam"] for x in g["gezichten"] if x["naam"]]
        onbekend = [x for x in g["gezichten"] if not x["naam"]]
        self.herkenning.setdefault(sn, {}).update({"namen": namen, "onbekend": len(onbekend),
                                                   "gezichten": len(g["gezichten"]), "beeldbron": g["bron"]})
        nu = time.time()
        # v0.14.0: de hoogste hondzekerheid van dit beeld bij het moment bewaren (ook onder de drempel)
        hond_hoogste = (self.herkenning.get(sn) or {}).get("hond_hoogste")
        moment = {"tijd": int(beeldtijd or nu), "zekerheid": zekerheid, "aantal": len(personen), "bestand": None,
                  "namen": namen, "hond": bool(honden), "hond_hoogste": hond_hoogste}
        try:
            beeld = await self.hass.async_add_executor_job(teken_vakken, bron_beeld, vakken, honden)
            moment["bestand"] = await self.hass.async_add_executor_job(
                opslaan, self._persoonsmap(), sn, moment["tijd"], zekerheid, len(personen), beeld, nu, namen,
                bool(honden), hond_hoogste)
        except Exception as err:  # noqa: BLE001 - zonder logboekbeeld telt de detectie nog steeds
            beeld = bron_beeld
            _LOGGER.warning("Persoonsbeeld van %s niet bewaard: %s", sn, err)
        self.persoonsbeelden[sn] = {"data": beeld, **moment}
        self.personen[sn] = [moment, *(self.personen.get(sn) or [])][:MAX_PER_CAMERA]
        eerste_onbekend = onbekend[0]["id"] if onbekend and onbekend[0].get("id") else None
        self._gebeurtenis(station_sn, {"soort": "onbekend_persoon" if not namen else "bekend_persoon",
                                       "event_type": None, "apparaat_sn": sn,
                                       "persoon": " en ".join(namen) or None, "namen": namen,
                                       "onbekende_gezichten": len(onbekend), "gezicht_id": eerste_onbekend,
                                       "gezicht_beeld": self.persoon_url(f"gezicht_{eerste_onbekend}.jpg")
                                       if eerste_onbekend else None,
                                       "bron": "beeldherkenning", "beeldbron": g["bron"], "zekerheid": zekerheid,
                                       "aantal": len(personen), "hond": bool(honden), "moment": moment["tijd"],
                                       "beeld": self.persoon_url(moment["bestand"])}, nu)
        self.async_update_listeners()
        return moment

    def _opname_automatisch(self) -> bool:
        """Na drie mislukte pogingen op rij niet meer automatisch (tot een herstart): de
        HomeBase niet blijven vragen om iets wat hij weigert."""
        return self.__dict__.get("_opname_fouten_op_rij", 0) < 3

    async def _async_namen_uit_opname(self, station_sn: str, sn: str, thumb_pad: str, moment: dict) -> None:
        """v0.13.0: de opname bij een persoonsmoment ophalen, gezichten zoeken en de namen
        nagekomen melden (gebeurtenis soort 'namen', bron 'opname')."""
        from .bekenden import onbekend_erbij
        from .opname import opnamepad
        from .persoonslog import opslaan

        pad = opnamepad(thumb_pad, self.opnames.get(sn) or [])
        if not pad:
            return
        try:
            uit = await self.async_opname_bekijken(sn, pad)
        except Exception as err:  # noqa: BLE001
            uit = {"fout": f"{type(err).__name__}: {err}"}
        a = uit.get("analyse")
        t = self.tellingen.setdefault("herkenning", {"beoordeeld": 0, "met_persoon": 0, "fouten": 0, "ms": []})
        if a is None:
            self._opname_fouten_op_rij = self.__dict__.get("_opname_fouten_op_rij", 0) + 1
            t["opname_mislukt"] = t.get("opname_mislukt", 0) + 1
            return
        self._opname_fouten_op_rij = 0
        t["opname_bekeken"] = t.get("opname_bekeken", 0) + 1
        nu = time.time()
        for g in a["gezichten"]:
            if g["naam"] is None:
                try:
                    g["id"] = await self.hass.async_add_executor_job(
                        onbekend_erbij, self._persoonsmap(), self.bekenden, g["kenmerken"], g["uitsnede"], sn, nu)
                except OSError as err:
                    _LOGGER.warning("Onbekend gezicht niet bewaard: %s", err)
        if any(g.get("id") for g in a["gezichten"]):
            await self._async_bekenden_bewaren()
        namen = [g["naam"] for g in a["gezichten"] if g["naam"]]
        onbekend = [g for g in a["gezichten"] if not g["naam"]]
        t["gezichten"] = t.get("gezichten", 0) + len(a["gezichten"])
        t["herkend"] = t.get("herkend", 0) + len(namen)
        hond = bool(moment.get("hond") or a["hond"])
        # het logboek bijwerken: namen, hond en het beste beeld uit de opname
        hond_hoogste = max(moment.get("hond_hoogste") or 0.0, a.get("hond_hoogste") or 0.0)
        moment.update(namen=namen, hond=hond, hond_hoogste=hond_hoogste)
        if a["beeld"]:
            try:
                nieuw = await self.hass.async_add_executor_job(
                    opslaan, self._persoonsmap(), sn, moment["tijd"], moment["zekerheid"] or 0, moment["aantal"],
                    a["beeld"], nu, namen, hond, hond_hoogste)
                moment["bestand"] = nieuw
                self.persoonsbeelden[sn] = {"data": a["beeld"], **moment}
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Beeld uit de opname niet bewaard: %s", err)
        self.herkenning.setdefault(sn, {}).update({"namen": namen, "onbekend": len(onbekend),
                                                   "gezichten": len(a["gezichten"]), "beeldbron": "opname",
                                                   "opname_hond_hoogste": a.get("hond_hoogste")})
        # v0.13.2: per opname de hoogste hondzekerheid bewaren (laatste 50) om de drempel te bepalen
        lijst = t.setdefault("hond_hoogste_opnames", [])
        lijst.append(round(a.get("hond_hoogste", 0.0), 2))
        del lijst[:-50]
        eerste = onbekend[0].get("id") if onbekend else None
        self.hass.bus.async_fire(f"{DOMAIN}_gebeurtenis", {
            "soort": "namen", "bron": "opname", "apparaat_sn": sn, "station_sn": station_sn,
            "namen": namen, "persoon": " en ".join(namen) or None, "onbekende_gezichten": len(onbekend),
            "gezicht_id": eerste, "gezicht_beeld": self.persoon_url(f"gezicht_{eerste}.jpg") if eerste else None,
            "hond": hond, "beeld": self.persoon_url(moment.get("bestand")), "moment": moment["tijd"],
            "beelden": a["beelden"], "ms": a["ms"]})
        self.async_update_listeners()

    async def _async_herken_live(self, sn: str, jpeg: bytes) -> None:
        """v0.11.0: een live beeld (bij aanbellen) beoordelen: persoon, gezichten en melding."""
        from .herkenning import beoordeel

        station_sn = (self.apparaten.get(sn) or {}).get("station_sn") or ""
        try:
            async with self._herken_slot:
                u = await self.hass.async_add_executor_job(beoordeel, jpeg)
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Live beeld van %s niet beoordeeld: %s", sn, err)
            return
        if not u["personen"]:
            return
        self.__dict__.setdefault("_live_persoon", {})[sn] = time.time()
        t = self.tellingen.setdefault("herkenning", {"beoordeeld": 0, "met_persoon": 0, "fouten": 0, "ms": []})
        t["met_persoon"] += 1
        g = await self._async_gezichten(sn, jpeg, u["personen"], u.get("honden") or [], live=jpeg)
        await self._async_meld_persoon(station_sn, sn, g, u["personen"],
                                       max(p["zekerheid"] for p in u["personen"]), time.time())

    async def _async_alleen_hond(self, station_sn: str, sn: str, data: bytes, honden: list[dict],
                                 beeldtijd: float | None, nu: float) -> None:
        """v0.10.0: een hond zonder persoon: detectie Huisdier, beeld in het logboek, gebeurtenis 'hond'."""
        from .herkenning import teken_vakken
        from .persoonslog import MAX_PER_CAMERA, opslaan

        zekerheid = max(h["zekerheid"] for h in honden)
        moment = {"tijd": int(beeldtijd or nu), "zekerheid": zekerheid, "aantal": 0, "bestand": None,
                  "namen": [], "hond": True}
        try:
            beeld = await self.hass.async_add_executor_job(teken_vakken, data, [], honden)
            moment["bestand"] = await self.hass.async_add_executor_job(
                opslaan, self._persoonsmap(), sn, moment["tijd"], zekerheid, 0, beeld, nu, [], True)
        except Exception as err:  # noqa: BLE001 - zonder logboekbeeld telt de detectie nog steeds
            _LOGGER.warning("Hondbeeld van %s niet bewaard: %s", sn, err)
        self.personen[sn] = [moment, *(self.personen.get(sn) or [])][:MAX_PER_CAMERA]
        t = self.tellingen.setdefault("herkenning", {"beoordeeld": 0, "met_persoon": 0, "fouten": 0, "ms": []})
        t["met_hond"] = t.get("met_hond", 0) + 1
        self._gebeurtenis(station_sn, {"soort": "hond", "event_type": None, "apparaat_sn": sn, "persoon": None,
                                       "namen": [], "bron": "beeldherkenning", "zekerheid": zekerheid,
                                       "aantal": 0, "hond": True, "beeld": self.persoon_url(moment["bestand"])}, nu)
        self.async_update_listeners()

    async def _async_gezichten(self, sn: str, data: bytes, personen: list[dict],
                               honden: list[dict] | None = None, live_zinvol: bool = True,
                               live: bytes | None = None) -> dict:
        """Live momentopname (de camera is door de beweging toch wakker; 1920x1080 tegen 640x360
        van het gebeurtenisbeeld), daarop opnieuw de personen en per persoon het gezicht.
        v0.11.0: gezichten ALLEEN uit het live beeld. Uit het gebeurtenisbeeld (640x360) kwamen
        vlekken die op een gezicht leken (19-11). Zonder bruikbaar live beeld: alleen 'persoon'.
        Met 'live' (bij aanbellen al opgehaald) wordt geen nieuwe momentopname gevraagd.
        Fouten raken de detectie niet."""
        from .bekenden import onbekend_erbij
        from .gezichten import gezichten_in
        from .herkenning import beoordeel

        t = self.tellingen.setdefault("herkenning", {"beoordeeld": 0, "met_persoon": 0, "fouten": 0, "ms": []})
        uit = {"bron": "gebeurtenisbeeld", "beeld": data, "vakken": personen, "honden": list(honden or []),
               "gezichten": []}
        try:
            if live is None and live_zinvol and await asyncio.wait_for(self.async_momentopname(sn, "persoon"), 25):
                live = (self.momentopnamen.get(sn) or {}).get("data")
            if live:
                async with self._herken_slot:
                    u = await self.hass.async_add_executor_job(beoordeel, live)
                if u["personen"]:
                    uit.update(bron="live", beeld=live, vakken=u["personen"],
                               honden=u.get("honden") or uit["honden"])
                else:
                    t["live_niemand"] = t.get("live_niemand", 0) + 1
        except Exception as err:  # noqa: BLE001 - zonder live beeld verder met het gebeurtenisbeeld
            t["live_mislukt"] = t.get("live_mislukt", 0) + 1
            _LOGGER.debug("Geen live beeld van %s voor de gezichten: %s", sn, err)
        if uit["bron"] != "live":
            return uit
        try:
            async with self._herken_slot:
                gevonden = await self.hass.async_add_executor_job(
                    gezichten_in, uit["beeld"], uit["vakken"], self.bekenden["personen"])
        except Exception as err:  # noqa: BLE001
            t["gezicht_fouten"] = t.get("gezicht_fouten", 0) + 1
            _LOGGER.warning("Gezichten van %s niet bekeken: %s", sn, err)
            return uit
        nu = time.time()
        for x in gevonden:
            if x["naam"] is None:
                try:
                    x["id"] = await self.hass.async_add_executor_job(
                        onbekend_erbij, self._persoonsmap(), self.bekenden, x["kenmerken"], x["uitsnede"], sn, nu)
                except OSError as err:
                    _LOGGER.warning("Onbekend gezicht niet bewaard: %s", err)
            x.pop("uitsnede", None)
            x.pop("kenmerken", None)
        if any(x.get("id") for x in gevonden):
            await self._async_bekenden_bewaren()
        t["gezichten"] = t.get("gezichten", 0) + len(gevonden)
        t["herkend"] = t.get("herkend", 0) + sum(1 for x in gevonden if x["naam"])
        uit["gezichten"] = gevonden
        return uit

    async def _async_bekenden_bewaren(self) -> None:
        from .bekenden import opslaan as bekenden_opslaan

        try:
            await self.hass.async_add_executor_job(bekenden_opslaan, self._persoonsmap(), self.bekenden)
        except OSError as err:
            _LOGGER.warning("Ingeleerde personen niet bewaard: %s", err)

    async def async_gezicht_inleren(self, gezicht_id: str, naam: str | None) -> str | None:
        """Knop in de melding of dienst: het onbekende gezicht hoort bij 'naam' (None/onbekend = weg)."""
        from .bekenden import inleren

        if gezicht_id not in self.bekenden["onbekend"]:
            return None
        ingeleerd = await self.hass.async_add_executor_job(
            inleren, self._persoonsmap(), self.bekenden, gezicht_id, naam)
        await self._async_bekenden_bewaren()
        self.hass.bus.async_fire(f"{DOMAIN}_gezicht_ingeleerd", {"gezicht_id": gezicht_id, "naam": ingeleerd})
        self.async_update_listeners()
        return ingeleerd

    def wandel_overzicht(self) -> dict:
        """v0.12.0: wandelingen met de hond over alle camera's (zie wandelingen.py)."""
        from homeassistant.util import dt as dt_util

        from .wandelingen import per_persoon, wandelingen

        alle = [m for lijst in self.personen.values() for m in lijst]
        w = wandelingen(alle, time.time())
        begin = dt_util.start_of_local_day().timestamp()

        def tijd(t):
            return dt_util.as_local(dt_util.utc_from_timestamp(t)).isoformat()

        return {
            "vandaag": sum(1 for x in w["wandelingen"] if x["vertrek"] >= begin),
            "laatste": [{**x, "vertrek": tijd(x["vertrek"]), "terug": tijd(x["terug"])} for x in w["wandelingen"][:20]],
            "onderweg": {**w["onderweg"], "sinds": tijd(w["onderweg"]["sinds"])} if w["onderweg"] else None,
            "per_persoon_14_dagen": per_persoon(w["wandelingen"]),
        }

    def gezien_overzicht(self) -> dict:
        """v0.14.0: per persoon wanneer en waar voor het laatst gezien, en hoe vaak per dag."""
        from homeassistant.util import dt as dt_util

        from .gezien import per_persoon

        alle = [{**m, "sn": sn} for sn, lijst in self.personen.items() for m in lijst]
        o = per_persoon(alle, time.time(), dt_util.get_default_time_zone())
        for p in o["personen"]:
            p["laatst"] = dt_util.as_local(dt_util.utc_from_timestamp(p["laatst"])).isoformat()
            p["camera"] = (self.apparaten.get(p["sn"]) or {}).get("device_name") or p["sn"]
            p["beeld"] = self.persoon_url(p.pop("bestand"))
        return o

    def hond_meting(self) -> dict:
        """v0.14.0: hoe zeker het model van een hond was op de momenten met een persoon."""
        from .gezien import hond_meting
        from .herkenning import HOND_DREMPEL

        return hond_meting([m for lijst in self.personen.values() for m in lijst], HOND_DREMPEL)

    def gezichten_wachtend(self, aantal: int = 8) -> list[dict]:
        """Onbekende gezichten die op een naam wachten, nieuwste eerst (voor het dashboard)."""
        from homeassistant.util import dt as dt_util

        rijen = sorted(self.bekenden["onbekend"].items(), key=lambda kv: kv[1].get("tijd") or 0, reverse=True)
        return [{"id": i, "camera": (self.apparaten.get(o.get("camera")) or {}).get("device_name") or o.get("camera"),
                 "tijd": dt_util.as_local(dt_util.utc_from_timestamp(o.get("tijd") or 0)).isoformat(),
                 "beeld": self.persoon_url(f"gezicht_{i}.jpg")} for i, o in rijen[:aantal]]

    async def async_persoon_vergeten(self, naam: str) -> bool:
        from .bekenden import vergeten

        weg = vergeten(self.bekenden, naam)
        if weg:
            await self._async_bekenden_bewaren()
            self.async_update_listeners()
        return weg

    async def async_personen_laden(self) -> None:
        """Na het opstarten het logboek en het laatste persoonsbeeld teruglezen."""
        from .bekenden import laden as bekenden_laden
        from .persoonslog import lees, lijst, opruimen

        map_ = self._persoonsmap()
        try:
            from .persoonslog import beeldtoken

            self.beeld_token = await self.hass.async_add_executor_job(beeldtoken, map_)
        except OSError as err:
            _LOGGER.warning("Beeldtoken niet bewaard, het per-run-token blijft: %s", err)
        try:
            self.bekenden = await self.hass.async_add_executor_job(bekenden_laden, map_)
            await self.hass.async_add_executor_job(opruimen, map_, time.time())
            for sn in self.apparaten:
                if not self.kan_herkennen(sn):
                    continue
                momenten = await self.hass.async_add_executor_job(lijst, map_, sn)
                self.personen[sn] = [{k: m.get(k) for k in ("tijd", "zekerheid", "aantal", "bestand", "namen", "hond",
                                                            "hond_hoogste")}
                                     for m in momenten]
                met_persoon = [m for m in self.personen[sn] if m.get("aantal")]
                momenten = [m for m in momenten if m.get("aantal")]
                if met_persoon and sn not in self.persoonsbeelden:
                    data = await self.hass.async_add_executor_job(lees, map_, met_persoon[0]["bestand"])
                    if data:
                        self.persoonsbeelden[sn] = {"data": data, **met_persoon[0]}
        except OSError as err:
            _LOGGER.warning("Persoonslogboek niet gelezen: %s", err)

    def personen_overzicht(self, sn: str) -> dict:
        """Voor de sensor: aantal vandaag, de laatste momenten (met beeld-URL) en de laatste uitslag."""
        from homeassistant.util import dt as dt_util

        begin = dt_util.start_of_local_day().timestamp()
        momenten = self.personen.get(sn) or []
        h = self.herkenning.get(sn) or {}
        ms = (self.tellingen.get("herkenning") or {}).get("ms") or []
        return {
            "vandaag": sum(1 for m in momenten if m["tijd"] >= begin and m.get("aantal")),
            "hond_vandaag": sum(1 for m in momenten if m["tijd"] >= begin and m.get("hond")),
            "bewaard": len(momenten),
            "laatste": [{"tijd": dt_util.as_local(dt_util.utc_from_timestamp(m["tijd"])).isoformat(),
                         "zekerheid": m["zekerheid"], "aantal": m["aantal"], "namen": m.get("namen") or [],
                         "hond": bool(m.get("hond")),
                         "beeld": self.persoon_url(m["bestand"])}
                        for m in momenten[:20]],
            "laatste_uitslag": {k: h.get(k) for k in ("aantal", "zekerheid", "hoogste", "ms", "vers", "fout", "namen",
                                                      "onbekend", "gezichten", "beeldbron", "honden")} if h else None,
            "ingeleerd": {k: len(v) for k, v in sorted(self.bekenden["personen"].items())},
            "wacht_op_naam": len(self.bekenden["onbekend"]),
            "rekentijd_mediaan_ms": round(statistics.median(ms)) if ms else None,
        }

    # stap 6: livestream ----------------------------------------------------------------

    def live_stream(self, apparaat_sn: str):
        """De (enige) livestream van een camera, zo nodig aangemaakt."""
        from .video import LiveStream

        if apparaat_sn not in self.live:
            a = self.apparaten.get(apparaat_sn) or {}
            station_sn = a.get("station_sn") or ""
            kanaal = int(a.get("device_channel") or 0)
            self.live[apparaat_sn] = LiveStream(
                apparaat_sn, kanaal,
                lambda sleutel: self._start_live(apparaat_sn, sleutel),
                lambda: self._stop_live(apparaat_sn),
            )
        return self.live[apparaat_sn]

    def _start_live(self, apparaat_sn: str, publieke_sleutel: str) -> None:
        from .video_opdrachten import startopdracht

        a = self.apparaten.get(apparaat_sn) or {}
        station_sn = a.get("station_sn") or ""
        s = self.sessies.get(station_sn)
        if s is None or not s.levend:
            raise ConnectionError("geen lokale verbinding met de HomeBase")
        opdracht, tekst, route = startopdracht(
            int(a.get("device_type") or 0), int(a.get("device_channel") or 0),
            self._account(station_sn), publieke_sleutel, station_sn)
        self.live[apparaat_sn].route = route
        s.start_live(int(a.get("device_channel") or 0), opdracht, tekst)

    def _stop_live(self, apparaat_sn: str) -> None:
        a = self.apparaten.get(apparaat_sn) or {}
        s = self.sessies.get(a.get("station_sn") or "")
        if s is not None:
            s.stop_live(int(a.get("device_channel") or 0))

    def _bij_video_voor(self, station_sn: str):
        from .p2p_sessie import CMD_AUDIO_FRAME, CMD_VIDEO_FRAME

        def bij_video(kop, inhoud: bytes) -> None:
            if kop.opdracht not in (CMD_VIDEO_FRAME, CMD_AUDIO_FRAME):
                return
            for stream in self.live.values():
                if stream.actief and stream.kanaal == kop.kanaal and \
                        (self.apparaten.get(stream.sn) or {}).get("station_sn") == station_sn:
                    if kop.opdracht == CMD_VIDEO_FRAME:
                        stream.bij_frame(inhoud, kop.versleuteld)
                    else:
                        stream.bij_audio(inhoud)
                    return
        return bij_video

    def _bij_binair_voor(self, station_sn: str):
        """v0.13.0: frames van een opgehaalde opname (BINARY-kanaal)."""
        from .p2p_sessie import CMD_VIDEO_FRAME
        from .video import lees_videoframe

        def bij_binair(kop, inhoud: bytes) -> None:
            o = self.__dict__.get("_ophalen", {}).get(station_sn)
            if o is None or o.klaar:
                return
            nu = time.time()
            o.eerste_data = o.eerste_data or nu
            o.laatste_data = nu
            o.bytes += len(inhoud)
            if kop.opdracht != CMD_VIDEO_FRAME:
                if len(o.meldingen) < 20:
                    o.meldingen.append({"opdracht": kop.opdracht, "soort": "binair", "lengte": len(inhoud)})
                return
            from .opname import MAX_FRAMES

            if len(o.frames) < MAX_FRAMES:
                f = lees_videoframe(inhoud, kop.versleuteld, o.sleutel)
                if f is not None:
                    o.frames.append(f)
        return bij_binair

    async def async_opname_ophalen(self, sn: str, pad: str, max_s: float = 90.0):
        """v0.13.0: een opname van de HomeBase ophalen. Geeft het Ophalen-object terug
        (frames, returncode, meldingen); per station één tegelijk."""
        from .opname import STIL_S, Ophalen
        from .p2p_sessie import download_tekst
        from .video import RsaSleutel

        a = self.apparaten.get(sn) or {}
        station_sn = a.get("station_sn") or ""
        s = self.sessies.get(station_sn)
        if s is None or not s.levend:
            raise ConnectionError("geen lokale verbinding met de HomeBase")
        sloten = self.__dict__.setdefault("_ophaal_sloten", {})
        slot = sloten.setdefault(station_sn, asyncio.Lock())
        async with slot:
            sleutel = await self.hass.async_add_executor_job(RsaSleutel)
            kanaal = int(a.get("device_channel") or 0)
            o = Ophalen(sn, kanaal, pad, sleutel)
            self.__dict__.setdefault("_ophalen", {})[station_sn] = o
            try:
                s.start_download(kanaal, download_tekst(self._account(station_sn), kanaal, pad, sleutel.publiek_hex()))
                while not o.klaar:
                    await asyncio.sleep(0.5)
                    nu = time.time()
                    if o.returncode not in (None, 0):
                        o.fout = f"HomeBase weigert (code {o.returncode})"
                        break
                    if o.laatste_data and nu - o.laatste_data > STIL_S:
                        break
                    if not o.eerste_data and nu - o.begin > 15:
                        o.fout = "geen data binnen 15 s"
                        break
                    if nu - o.begin > max_s:
                        o.fout = f"na {max_s:.0f} s afgebroken"
                        break
            except Exception as err:  # noqa: BLE001
                o.fout = f"{type(err).__name__}: {err}"
            finally:
                o.klaar = True
                t = self.tellingen.setdefault("opnames_opgehaald", {"pogingen": 0, "gelukt": 0, "laatste": None})
                t["pogingen"] += 1
                t["gelukt"] += 1 if o.frames else 0
                t["laatste"] = o.samenvatting()
            return o

    async def async_opname_bekijken(self, sn: str, pad: str | None = None) -> dict:
        """v0.13.0: een opname ophalen en analyseren (dienst eufy_lokaal.opname_bekijken en
        automatisch na een persoon). Zonder pad: de nieuwste opname van de camera."""
        from .opname import analyseer

        if not pad:
            r = next((r for r in self.opnames.get(sn) or [] if r.get("storage_path")), None)
            pad = r.get("storage_path") if r else None
        if not pad:
            return {"fout": "geen opname bekend"}
        o = await self.async_opname_ophalen(sn, pad)
        uit = {"ophalen": o.samenvatting()}
        if not o.frames:
            return uit
        async with self._herken_slot:
            try:
                a = await self.hass.async_add_executor_job(analyseer, o.frames, self.bekenden["personen"])
            except Exception as err:  # noqa: BLE001
                uit["fout"] = f"analyse: {type(err).__name__}: {err}"
                return uit
        uit["analyse"] = a
        return uit

    def stream_url(self, apparaat_sn: str) -> str:
        poort = getattr(getattr(self.hass, "http", None), "server_port", None) or 8123
        ssl = bool(getattr(getattr(self.hass.config, "api", None), "use_ssl", False))
        return (f"{'https' if ssl else 'http'}://127.0.0.1:{poort}/api/{DOMAIN}/live/"
                f"{apparaat_sn}?token={self.live_token}")

    def _ververs_parameters_straks(self, station_sn: str, na_s: float = 3.0) -> None:
        s = self.sessies.get(station_sn)
        if s is not None:
            self.hass.loop.call_later(na_s, s.vraag_camera_info)

    async def async_zet_bewakingsstand(self, station_sn: str, stand: int) -> None:
        """Stap 4: de bewakingsstand lokaal zetten, zoals de app dat doet."""
        from homeassistant.exceptions import HomeAssistantError

        s = self.sessies.get(station_sn)
        if s is None or not s.levend:
            raise HomeAssistantError("Geen lokale verbinding met de HomeBase")
        lid = (self.stations.get(station_sn) or {}).get("member") or {}
        account = str(lid.get("admin_user_id") or self.cloud.sessie.user_id or "")
        gebruiker = str(lid.get("nick_name") or "Home Assistant")
        try:
            code = await s.zet_bewakingsstand(account, stand, gebruiker)
        except (TimeoutError, ConnectionError) as err:
            raise HomeAssistantError(f"HomeBase antwoordde niet: {err or 'geen antwoord binnen 10 s'}") from err
        self.tellingen["laatste_stand_opdracht"] = {"stand": stand, "returncode": code, "tijd": time.time()}
        if code != 0:
            raise HomeAssistantError(f"HomeBase weigerde de bewakingsstand (code {code})")
        # optimistisch bijwerken; de HomeBase bevestigt met 1151 en de parameters
        params = self.lokale_params.setdefault(station_sn, {}).setdefault(KANAAL_STATION, {})
        params[PARAM_BEWAKINGSSTAND] = str(stand)
        self._ververs_parameters_straks(station_sn)
        self.async_update_listeners()

    def bewakingsstand_waarde(self, station_sn: str) -> int | None:
        w = self.lokale_parameters(station_sn).get(PARAM_BEWAKINGSSTAND)
        try:
            return int(w) if w is not None else None
        except ValueError:
            return None

    def _bij_filter(self, station_sn: str, bits: int, records: list, nu: float) -> None:
        """Antwoord op een gefilterde 10006: deze opnames hebben de detectiesoort `bits`.
        Negeert de HomeBase het filter (zelfde lijst als zonder filter), dan niets doen."""
        ids = {r.get("record_id") for r in records if isinstance(r, dict)}
        alle = {r.get("record_id") for lijst in self.opnames.values() for r in lijst}
        stats = self.tellingen.setdefault("detectiefilter", {})
        if not ids:
            stats[str(bits)] = "0 opnames"
            return
        recent = {r.get("record_id") for lijst in self.opnames.values() for r in lijst[:5]}
        if recent and recent <= ids and len(ids) >= len(alle) * 0.9:
            stats[str(bits)] = f"genegeerd ({len(ids)} = alles)"
            return
        stats[str(bits)] = f"{len(ids)} opnames"
        uitsneden = self.__dict__.setdefault("uitsneden", {})
        for r in records:
            rid = r.get("record_id")
            u = uitsneden.setdefault(rid, {"bits": 0, "bekend": False, "ruw": []})
            u["bits"] |= bits
            if r.get("device_sn"):
                self._meld_opname(station_sn, r["device_sn"], r, nu)
        while len(uitsneden) > 300:
            uitsneden.pop(next(iter(uitsneden)))

    def _bij_uitsneden(self, station_sn: str, tabellen: list, nu: float) -> None:
        """10017: per opname de detectiebits (OR van alle uitsneden) en of de persoon bekend is."""
        uitsneden = self.__dict__.setdefault("uitsneden", {})
        opnames_per_id: dict = {}
        for tabel in tabellen:
            if not isinstance(tabel, dict):
                continue
            for r in tabel.get("payload") or []:
                rid = r.get("record_id")
                if rid is None:
                    continue
                if tabel.get("table_name") == "record_crop_picture_info":
                    u = uitsneden.setdefault(rid, {"bits": 0, "bekend": False, "ruw": []})
                    try:
                        u["bits"] |= int(r.get("detection_type") or 0)
                    except (TypeError, ValueError):
                        pass
                    if (r.get("person_id") or 0) > 0:
                        u["bekend"] = True
                    if len(u["ruw"]) < 5:
                        u["ruw"].append({k: r.get(k) for k in ("detection_type", "person_id", "crop_path",
                                                              "event_time", "person_recog_flag")})
                elif tabel.get("table_name") == "history_record_info":
                    opnames_per_id[rid] = r
        while len(uitsneden) > 300:
            uitsneden.pop(next(iter(uitsneden)))
        for rid, r in opnames_per_id.items():
            if r.get("device_sn"):
                self._meld_opname(station_sn, r["device_sn"], r, nu)

    def _meld_opname(self, station_sn: str, sn: str, r: dict, nu: float) -> None:
        """v0.7.12: een (nieuwe) opname als gebeurtenis(sen): persoon, voertuig, huisdier, ...
        Alleen opnames van de laatste 10 minuten, en elke soort per opname één keer."""
        from homeassistant.util import dt as dt_util

        from .gebeurtenissen import soorten_uit_opname

        if sn not in self.apparaten:
            return
        begin = dt_util.parse_datetime(str(r.get("start_time") or "").replace(" ", "T"))
        if begin is None:
            return
        if begin.tzinfo is None:
            begin = begin.replace(tzinfo=dt_util.get_default_time_zone())
        if nu - begin.timestamp() > 600:
            return
        rid = r.get("record_id")
        u = (self.__dict__.get("uitsneden") or {}).get(rid) or {}
        gemeld = self.__dict__.setdefault("_gemeld", {})
        al = gemeld.setdefault(rid, set())
        while len(gemeld) > 300:
            gemeld.pop(next(iter(gemeld)))
        vorige = self.laatste_gebeurtenis.get(sn) or {}
        for soort in soorten_uit_opname(r.get("trigger_type"), u.get("bits", 0), u.get("bekend", False)):
            if soort in al:
                continue
            al.add(soort)
            # beweging en aanbellen zijn er vaak al (teller of pushbericht)
            if soort in ("beweging", "aangebeld") and vorige.get("soort") in ("beweging", "aangebeld") and \
                    nu - (vorige.get("tijd") or 0) < 120:
                continue
            self._gebeurtenis(station_sn, {"soort": soort, "event_type": None, "apparaat_sn": sn,
                                           "persoon": None, "bron": "opname", "opname": rid,
                                           "trigger_type": r.get("trigger_type"),
                                           "detectie": u.get("bits", 0)}, nu)

    def _vraag_info_na_activiteit(self, station_sn: str) -> None:
        """Na activiteit van een camera twee keer de laatste info vragen (hooguit eens per 20 s)."""
        nu = time.time()
        gevraagd = self.__dict__.setdefault("_activiteit_gevraagd", {})
        if nu - gevraagd.get(station_sn, 0) < 20:
            return
        gevraagd[station_sn] = nu
        # De opname staat pas in de database als hij klaar is (vaak 20-60 s): een paar keer kijken.
        for na_s in (3, 15, 40, 75):
            self.hass.loop.call_later(na_s, self._vraag_laatste_info, station_sn)

    def _beweging_uit_teller(self, station_sn: str, sn: str, oud, nieuw, nu: float) -> None:
        """v0.7.8: de HomeBase stuurt lokaal geen 2037 bij beweging van een camera; wel loopt
        de gebeurtenisteller in de database op. Een hogere teller = beweging, tenzij er net al
        een gebeurtenis (aanbellen e.d.) van dat apparaat was."""
        try:
            oud_i, nieuw_i = int(oud), int(nieuw)
        except (TypeError, ValueError):
            return  # eerste meting (na start) of onleesbaar: geen beweging melden
        if nieuw_i <= oud_i or sn not in self.apparaten:
            return
        vorige = (self.laatste_gebeurtenis.get(sn) or {}).get("tijd") or 0
        if nu - vorige < 120:
            return
        self._gebeurtenis(station_sn, {"soort": "beweging", "event_type": None, "apparaat_sn": sn,
                                       "persoon": None, "bron": "nieuwe opname"}, nu)

    def _gebeurtenis(self, station_sn: str, g: dict, nu: float) -> None:
        """Beweging, aanbellen e.d.: detectie aan, gebeurtenis op de bus."""
        from .gebeurtenissen import DETECTIES, DUUR_S

        sn = g.get("apparaat_sn") or station_sn
        g = {**g, "station_sn": station_sn, "apparaat_sn": sn, "tijd": nu}
        self.laatste_gebeurtenis[sn] = g
        d = self.detecties.setdefault(sn, {})
        for naam, soorten in DETECTIES.items():
            if g["soort"] in soorten:
                d[naam] = nu
        self.hass.bus.async_fire(f"{DOMAIN}_gebeurtenis", {k: v for k, v in g.items() if k != "ruw"})
        if g["soort"] == "aangebeld" and sn in self.apparaten:
            # Bij aanbellen meteen een live momentopname (de deurbel is dan toch wakker).
            self.hass.async_create_background_task(self.async_momentopname(sn, "aangebeld"),
                                                   f"{DOMAIN}_momentopname_{sn}")
        for terug in list(self._bij_gebeurtenis):
            terug(sn, g)
        # na afloop de detecties weer uit
        self.hass.loop.call_later(DUUR_S + 1, self.async_update_listeners)
        # Het gebeurtenisbeeld staat er niet altijd meteen: na 4 en na 15 s kijken.
        self.hass.loop.call_later(4, self._vraag_laatste_info, station_sn)
        self.hass.loop.call_later(15, self._vraag_laatste_info, station_sn)

    async def async_momentopname(self, sn: str, reden: str = "gevraagd") -> bool:
        """Live beeld van een camera ophalen; klaar = gebeurtenis eufy_lokaal_momentopname."""
        from .video import momentopname

        begin = time.time()
        try:
            jpeg = await momentopname(self.live_stream(sn))
        except Exception as err:  # noqa: BLE001
            m = self.momentopnamen.setdefault(sn, {})
            m["fout"] = f"{type(err).__name__}: {err}"
            m["fout_tijd"] = time.time()
            monster = getattr(err, "monster", b"")
            if monster:
                # v0.7.20: wat er wel binnenkwam bewaren, voor de analyse
                await self._async_monster_bewaren(sn, monster)
            self.hass.bus.async_fire(f"{DOMAIN}_momentopname", {"apparaat_sn": sn, "gelukt": False,
                                                                 "reden": reden, "fout": str(err)})
            self.async_update_listeners()
            return False
        self.momentopnamen[sn] = {"data": jpeg, "tijd": time.time(), "duur_s": round(time.time() - begin, 1),
                                  "reden": reden, "grootte": len(jpeg), "fout": None}
        await self._async_momentopname_bewaren(sn)
        if reden == "aangebeld" and self.herkent(sn):
            # v0.11.0: wie staat er voor de deur? Het live beeld is er toch al.
            self.hass.async_create_background_task(self._async_herken_live(sn, jpeg),
                                                   f"{DOMAIN}_herken_aanbellen_{sn}")
        self.hass.bus.async_fire(f"{DOMAIN}_momentopname", {"apparaat_sn": sn, "gelukt": True, "reden": reden})
        self.async_update_listeners()
        return True

    def _opslagmap(self) -> str:
        from .opslag import MAP

        return self.hass.config.path(".storage", *MAP)

    async def _async_momentopname_bewaren(self, sn: str) -> None:
        """v0.7.17: het beeld ook op schijf, zodat het een herstart overleeft."""
        from .opslag import momentopname_opslaan

        try:
            await self.hass.async_add_executor_job(momentopname_opslaan, self._opslagmap(), sn,
                                                   self.momentopnamen[sn])
        except OSError as err:
            _LOGGER.warning("Momentopname van %s niet bewaard: %s", sn, err)

    async def _async_monster_bewaren(self, sn: str, monster: bytes) -> None:
        from .opslag import monster_opslaan

        try:
            await self.hass.async_add_executor_job(monster_opslaan, self._opslagmap(), sn, monster)
        except OSError as err:
            _LOGGER.warning("Videomonster van %s niet bewaard: %s", sn, err)

    async def async_momentopnamen_laden(self) -> None:
        """v0.7.17: na het opstarten de bewaarde momentopnamen terugzetten."""
        from .opslag import momentopname_laden

        map_ = self._opslagmap()
        for sn in self.apparaten:
            if sn in self.stations or sn in self.momentopnamen:
                continue
            try:
                m = await self.hass.async_add_executor_job(momentopname_laden, map_, sn)
            except OSError as err:
                _LOGGER.warning("Bewaarde momentopname van %s niet gelezen: %s", sn, err)
                continue
            if m:
                self.momentopnamen[sn] = m

    def detectie_aan(self, sn: str, naam: str) -> bool:
        from .gebeurtenissen import DUUR_S

        t = (self.detecties.get(sn) or {}).get(naam)
        return t is not None and time.time() - t < DUUR_S

    def bewakingsstand(self, station_sn: str) -> str | None:
        w = self.lokale_parameters(station_sn).get(PARAM_BEWAKINGSSTAND)
        return alarmstand_naam(w) if w is not None else None

    def _cipher_voor(self, sn: str):
        async def haal(cipher_id: int) -> str | None:
            if cipher_id in self._ciphers:
                return self._ciphers[cipher_id]
            beheerder = str(((self.stations.get(sn) or {}).get("member") or {}).get("admin_user_id") or "")
            sleutel = await self.cloud.cipher(cipher_id, beheerder or (self.cloud.sessie.user_id or ""))
            if sleutel:
                self._ciphers[cipher_id] = sleutel
            return sleutel
        return haal

    def stop(self) -> None:
        for l in self.live.values():
            l.stop()
        for s in self.sessies.values():
            s.sluit()

    async def _eigen_broadcast(self) -> list[str]:
        """De broadcastadressen van de netwerkkaarten van Home Assistant."""
        try:
            from homeassistant.components import network

            return [str(a) for a in await network.async_get_ipv4_broadcast_addresses(self.hass)
                    if str(a) != "255.255.255.255"]
        except Exception:  # noqa: BLE001
            return []

    def samenvatting(self) -> dict[str, Any]:
        t = self.tellingen
        ms = t["ms"]
        rondes = t["zoekrondes"] * max(1, len([s for s in self.stations.values() if s.get("p2p_did")]))
        return {
            "stap": "4 - lokale berichten, parameters en bewakingsstand",
            "laatste_stand_opdracht": t.get("laatste_stand_opdracht"),
            "antwoorden": t.get("antwoorden"),
            "database_antwoorden": t.get("database_antwoorden"),
            "herverbonden": t.get("herverbonden"),
            "detectiefilter": t.get("detectiefilter"),
            "stations": len(self.stations),
            "apparaten": len(self.apparaten),
            "cloud_rondes": t["cloud_rondes"],
            "cloud_fouten": t["cloud_fouten"],
            "zoekrondes": t["zoekrondes"],
            "lokaal_gevonden_procent": round(100 * t["gevonden"] / rondes, 1) if rondes else None,
            "antwoordtijd_mediaan_ms": round(statistics.median(ms), 1) if ms else None,
            "token_geldig_tot": self.cloud.sessie.token_tot,
            "laatste_fout": t["laatste_fout"],
            "zoekadressen": self._laatste_adressen,
            "lokaal": {
                sn: {**v, "naam": (self.stations.get(sn) or {}).get("station_name")}
                for sn, v in self.lokaal.items()
            },
            "p2p": {sn: s.samenvatting() for sn, s in self.sessies.items()},
            "berichten_per_soort": self.berichten_per_soort,
            "lokale_parameters": {sn: {str(k): len(v) for k, v in kanalen.items()}
                                  for sn, kanalen in self.lokale_params.items()},
            "alarmstand": self.alarmstand,
            "beelden": {sn: {k: v for k, v in b.items() if k != "data"} for sn, b in self.beelden.items()},
            "opnames": {sn: len(v) for sn, v in self.opnames.items()},
            "live": {sn: {**l.samenvatting(), "route": getattr(l, "route", None)} for sn, l in self.live.items()},
            "herkenning": {**{k: v for k, v in (t.get("herkenning") or {}).items() if k != "ms"},
                           "camera's": [sn for sn in self.apparaten if self.herkent(sn)],
                           "ingeleerd": {k: len(v) for k, v in self.bekenden["personen"].items()},
                           "wacht_op_naam": len(self.bekenden["onbekend"]),
                           "hond_meting": self.hond_meting(),
                           "laatste": self.herkenning},
        }
