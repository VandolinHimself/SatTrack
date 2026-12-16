"""Offline regression tests for aircraft matching, map parsing and aggregate history."""

import json
import sqlite3
import tempfile
import unittest
from collections import Counter
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from sattrack import aircraft_history as history
from sattrack.config import KismetCfg
from sattrack.kismet_adsb import _auth_params, _fetch_map, kismet_gui_url, KismetAuthError
from sattrack.aircraft_registry import ROW_SIZE, _address_index, address_type, resolve_type, type_catalog
from sattrack.kismet_adsb import _aircraft_identity, _parse_device, _parse_map_payload


def device(address="FFFFFF", model="Unknown", reported="Unknown"):
    return {
        "adsb.device": {
            "adsb.device.icao": address,
            "adsb.device.callsign": "TEST",
            "kismet.adsb.icao_record": {
                "adsb.icao.model": model,
                "adsb.icao.type": reported,
                "adsb.icao.owner": "Unknown",
            },
        },
        "kismet.device.base.location": {
            "kismet.common.location.last": {
                "kismet.common.location.geopoint": [-97, 33],
                "kismet.common.location.alt": 2300.0,
                "kismet.common.location.heading": 95,
                "kismet.common.location.speed": 720,
            },
        },
    }


class TypeLookupTest(unittest.TestCase):
    def test_reception_orders_circular_counts_and_ignores_missing_signal(self):
        dev = device()
        dev["kismet.device.base.packets.rrd"] = {
            "kismet.common.rrd.last_time": 121,
            "kismet.common.rrd.minute_vec": list(range(60)),
        }
        dev["kismet.device.base.signal"] = {
            "kismet.common.signal.type": "none", "kismet.common.signal.last_signal": 0,
        }
        rx = _parse_device(dev).to_dict()["reception"]
        self.assertEqual(rx["counts"], list(range(2, 60)) + [0, 1])
        self.assertNotIn("dbm", rx)
        dev["kismet.device.base.signal"].update({
            "kismet.common.signal.type": "dbm", "kismet.common.signal.last_signal": -68,
        })
        self.assertEqual(_parse_device(dev).reception["dbm"], -68)

    def test_position_age_uses_position_packet_and_explicit_vertical_units(self):
        dev = device()
        dev["kismet.device.base.last_time"] = 200
        dev["adsb.device"].update({"adsb.device.even_ts": 180, "adsb.device.odd_ts": 181,
                                   "adsb.device.vertical_rate_fpm": -1200})
        parsed = _parse_device(dev).to_dict()
        self.assertEqual(parsed["position_ts"], 181)
        self.assertAlmostEqual(parsed["vertical_speed_m_s"], -6.096)
        dev["adsb.device"]["vertical_speed_m_s"] = 0
        self.assertEqual(_parse_device(dev).vertical_speed_m_s, 0)
        self.assertIsNone(_parse_device(device()).vertical_speed_m_s)

    def test_bundled_data_and_search_boundaries(self):
        index = _address_index()
        self.assertGreater(len(index), 300_000 * ROW_SIZE)
        self.assertGreater(len(type_catalog()), 2000)
        for row in (0, len(index) // ROW_SIZE // 2, len(index) // ROW_SIZE - 1):
            i = row * ROW_SIZE
            code = index[i+3:i+ROW_SIZE].decode("ascii").strip()
            self.assertEqual(address_type(index[i:i+3].hex()), code)
            self.assertIn(code, type_catalog())
        self.assertIsNone(address_type("invalid"))

    def test_explicit_type_wins_over_address_and_model(self):
        with patch("sattrack.aircraft_registry.address_type") as lookup:
            info = resolve_type("004002", " a21n ", "Boeing 737-800")
        lookup.assert_not_called()
        self.assertEqual((info.code, info.type_class, info.wake_category), ("A21N", "L2J", "M"))
        self.assertEqual(info.source, "kismet")

    def test_kismet_variants(self):
        examples = {
            "BOEING 737-8": "B38M",
            "BOEING 737 MAX 9": "B39M",
            "BOEING 737-8H4": "B738",
            "BOEING 737-823": "B738",
            "BOEING 737-73T": "B737",
            "BOEING 767-300F": "B763",
            "BOEING 757-232": "B752",
            "EMBRAER S A ERJ 170-200 LL": "E75L",
            "EMBRAER EMB-120ER": "E120",
            "AIRBUS INDUSTRIE A300 F4-622R": "A306",
            "AIRBUS A321-231": "A321",
            "AIRBUS A321-271NX": "A21N",
            "BOMBARDIER INC CL-600-2C10": "CRJ7",
            "TEXTRON AVIATION INC 680A": "C68A",
            "PILATUS AIRCRAFT LTD PC-12/47E": "PC12",
            "DASSAULT-BREGUET FALCON 20": "FA20",
            "SAAB AB SAAB 340B": "SF34",
            "CESSNA 172N": "C172",
            "ROBINSON R44 II": "R44",
        }
        for name, code in examples.items():
            with self.subTest(model=name):
                info = resolve_type("", model=name)
                self.assertEqual((info.code, info.source), (code, "model"))
        self.assertIsNone(resolve_type("", model="Fixed wing multiple engine").code)
        self.assertIsNone(resolve_type("", model="Unknown Aircraft").code)

    def test_registry_enriches_unknown_with_no_per_aircraft_request(self):
        with patch("requests.sessions.Session.request", side_effect=AssertionError("Network")):
            with patch("sattrack.aircraft_registry.address_type", return_value="B763") as search:
                result = _parse_device(device("0Xab12ef")).to_dict()
        search.assert_called_once_with("AB12EF")
        self.assertEqual(result["model"], "BOEING 767-300")
        self.assertEqual(result["type_source"], "mictronics")
        self.assertEqual(result["wake_category"], "H")
        self.assertIsNone(result["operator"])
        self.assertEqual(result["speed_m_s"], 200.0)
        self.assertEqual(result["speed_kts"], 388.8)
        self.assertEqual(result["heading"], 95.0)

    def test_reported_location_and_record_format(self):
        dev = device(reported="R44")
        adsb = dev["adsb.device"]
        adsb["adsb.device.icao_record"] = adsb.pop("kismet.adsb.icao_record")
        dev["kismet.device.base.reported_location"] = {
            "kismet.common.location.last": {"kismet.common.location.geopoint": [-105.3, 38.8]},
        }
        ac = _parse_device(dev)
        self.assertEqual((ac.lon, ac.lat), (-105.3, 38.8))
        self.assertEqual((ac.type_code, ac.type_class), ("R44", "H1P"))
        self.assertEqual(_aircraft_identity({"adsb.device.icao": "123abc",
                                            "adsb.icao.type": "SR22"})[1].code, "SR22")

    def test_rotorcraft_category_does_not_assert_a_model(self):
        dev = device()
        dev["adsb.device"]["kismet.adsb.icao_record"]["adsb.icao.atype"] = "Helicopter / Rotorcraft"
        track = _parse_device(dev)
        self.assertIsNone(track.type_code)
        self.assertEqual(track.type_class, "H0-")

    def test_faulty_and_duplicate_tracks_do_not_hide_good_ones(self):
        bad = device()
        bad["kismet.device.base.location"]["kismet.common.location.last"][
            "kismet.common.location.geopoint"] = ["bad", 1]
        good = device(model="CESSNA 172N")
        tracks, size = _parse_map_payload({"kismet.adsb.map.devices": [bad, good, None, good]})
        self.assertEqual((len(tracks), size), (1, 4))
        self.assertEqual(tracks[0].type_code, "C172")


class ProxyTest(unittest.TestCase):
    def test_proxy_auth_keeps_receiver_secrets_on_station(self):
        cfg = KismetCfg(proxy_auth=True, username="receiver", password="test", api_key="test")
        self.assertEqual(_auth_params(cfg), (None, {}))

    @patch("sattrack.kismet_adsb._http_session")
    def test_map_uses_proxy_path_and_headers_without_query_credentials(self, session):
        cfg = KismetCfg(url="https://example.test/kismet/", username="receiver", password="test")
        response = session.return_value.get.return_value
        response.text = "{}"
        response.json.return_value = {}
        response.status_code, response.is_redirect = 200, False
        self.assertEqual(_fetch_map(cfg.url, cfg, 2), {})
        get = session.return_value.get
        get.assert_called_once()
        self.assertEqual(get.call_args.args[0], "https://example.test/kismet/phy/ADSB/map_data.json")
        self.assertNotIn("params", get.call_args.kwargs)
        self.assertFalse(get.call_args.kwargs["allow_redirects"])
        self.assertEqual(get.call_args.kwargs["auth"], ("receiver", "test"))
        self.assertEqual(kismet_gui_url(cfg), "https://example.test/kismet/#adsb.adsb_map")
        response.is_redirect = True
        with self.assertRaises(KismetAuthError):
            _fetch_map(cfg.url, cfg, 2)

    def test_key_is_only_passed_as_cookie(self):
        cfg = KismetCfg(api_key="test-key")
        self.assertEqual(_auth_params(cfg), (None, {"KISMET": "test-key"}))


class HistoryTest(unittest.TestCase):
    def test_map_sampling_keeps_only_aggregate_type_counts(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(history, "data_dir", return_value=Path(tmp)), \
                patch.object(history, "_last_sample", -1), patch.object(history.time, "time", return_value=120) as now:
            self.assertEqual(history.saved_counts(), Counter())
            history.record_sample(["A320", "A320", None])
            history.record_sample(["C172"])
            now.return_value = 180
            history.record_sample(["A320", "C172"])
            self.assertEqual(history.saved_counts(), {"A320": 3, "UNKNOWN": 1, "C172": 1})
            with closing(sqlite3.connect(Path(tmp) / history._DATABASE)) as db:
                columns = [r[1] for r in db.execute("PRAGMA table_info(type_counts)")]
            self.assertEqual(columns, ["type_code", "observations"])

    def test_closed_kismet_archive_without_positions(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sample.kismet"
            payload = json.dumps({"adsb.device": device(reported="B738")["adsb.device"]}).encode()
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("CREATE TABLE devices (phyname TEXT, device BLOB)")
                db.executemany("INSERT INTO devices VALUES (?, ?)", [
                    ("ADSB", payload), ("IEEE802.11", payload), ("ADSB", b"malformed"),
                ])
            before = path.read_bytes()
            self.assertEqual(history.count_devices(history._archive_devices(path)), {"B738": 1})
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual(list(Path(tmp).iterdir()), [path])


if __name__ == "__main__":
    unittest.main()
