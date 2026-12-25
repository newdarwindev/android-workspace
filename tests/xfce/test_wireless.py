"""Synthetic paired service tests. No network or physical device is used."""
import ipaddress
import os
import tempfile
import time
import unittest
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import hub
import wireless as w
from phones import DeviceError, Phone, parse_list, select_links

USB = "abc device usb:1-3 model:Test_Phone transport_id:1\n"
NET = "192.0.2.9:37431 device model:Test_Phone transport_id:2\n"
OTHER = "192.0.2.5:5555 device model:Test_Phone transport_id:7\n"
SVC = "adb-abc-ABCdef"
ADDR = "192.0.2.9:37431"
AP = ipaddress.IPv4Interface("192.0.2.42/24")
ADV = "=;wlan0;IPv4;adb-abc-ABCdef;_adb-tls-connect._tcp;local;phone.local;192.0.2.9;37431;"
CFG = {"network_uuid":"home","devices":{"abc":{"model":"Test Phone","service":SVC}}}
PHONE = Phone("abc","device","2",ADDR,"Test Phone",ADDR)


class Wireless(unittest.TestCase):
    def test_advertisements_are_scoped(self):
        self.assertEqual(w.records(ADV,AP),{SVC: ADDR})
        for before,after in [("wlan0","eth0"),("tls-connect","tls-pairing"),("192.0.2.9","192.0.3.9"),
                ("192.0.2.9","192.0.2.42"),("37431","5555"),("37431","123456"),("37431","abc")]:
            self.assertFalse(w.records(ADV.replace(before,after),AP))
        self.assertFalse(w.records(ADV+"\n"+ADV.replace("37431","49372"),AP))

    def test_both_links_then_unplug(self):
        wired=parse_list(USB+NET+OTHER)
        wifi=w.bind("abc","Test Phone",SVC,ADDR,w.online(USB+NET+OTHER))
        self.assertEqual(wifi,PHONE)
        self.assertEqual(select_links(wired,[wifi]),wired)
        self.assertEqual(select_links([], [wifi,wifi]),[wifi])
        self.assertEqual(select_links(parse_list(USB.replace('device','offline')), [wifi]),[wifi])
        self.assertIsNone(w.bind("abc2","Test Phone",SVC,ADDR,w.online(NET)))
        self.assertIsNone(w.bind("abc","Test Phone",SVC,ADDR,w.online(OTHER)))
        self.assertEqual(PHONE.selector,ADDR)
        self.assertEqual(PHONE.serial,"abc")

    def test_cache_identity_and_age(self):
        with tempfile.TemporaryDirectory() as td:
            cfg=Path(td)/"config"
            live=Path(td)/"live"
            w.save(cfg,CFG)
            w.save(live,{"network_uuid":"home","links":[asdict(PHONE)]})
            with patch.object(w,"CONFIG",cfg), patch.object(w,"live_path",return_value=live):
                self.assertEqual(w.cached(NET),[PHONE])
                self.assertFalse(w.cached(NET.replace(":2\n",":5\n")))
                self.assertFalse(w.cached(NET.replace("device","offline")))
                self.assertFalse(w.cached(USB+OTHER))
                os.utime(live,(time.time()-55,)*2)
                self.assertFalse(w.cached(NET))
                w.save(live,{"network_uuid":"outside","links":[asdict(PHONE)]})
                self.assertFalse(w.cached(NET))

    def test_off_network(self):
        with (patch.object(w,"private_json",return_value=CFG),
              patch.object(w,"profile",return_value=("outside",AP)),
              patch.object(w,"discover") as lookup, patch.object(w,"run_adb") as adb):
            with self.assertRaises(DeviceError):
                w.refresh({})
            lookup.assert_not_called()
            adb.assert_not_called()

    def test_port_changed_and_connection_delay(self):
        new="192.0.2.9:41895"
        net=NET.replace(ADDR,new).replace("id:2","id:21")
        with (patch.object(w,"private_json",return_value=CFG),
              patch.object(w,"profile",return_value=("home",AP)),
              patch.object(w,"discover",return_value={SVC:new,"adb-abc-unfamiliar":"192.0.2.5:41999"}),
              patch.object(w,"raw_devices",side_effect=[OTHER,"",net]),
              patch.object(w,"run_adb") as adb, patch.object(Phone,"verify") as verify):
            links=w.refresh({ADDR:time.monotonic()+30})["links"]
            self.assertEqual([(p["serial"],p["tid"],p["port"]) for p in links],[("abc","21",new)])
            adb.assert_called_once_with("connect",new,check=False,timeout=6)
            verify.assert_called_once()

    def test_previously_verified_transport_and_id_change(self):
        checked={"abc":PHONE}
        with (patch.object(w,"private_json",return_value=CFG),
              patch.object(w,"profile",return_value=("home",AP)),
              patch.object(w,"discover",return_value={SVC:ADDR}) as browse,
              patch.object(w,"raw_devices",side_effect=[NET,NET.replace("id:2","id:3"),NET.replace("id:2","id:3")]),
              patch.object(Phone,"verify") as verify):
            self.assertEqual(w.refresh({},checked)["links"],[asdict(PHONE)])
            verify.assert_not_called()
            browse.assert_not_called()
            self.assertEqual(w.refresh({},checked)["links"][0]["tid"],"3")
            verify.assert_called_once()
            self.assertEqual(checked["abc"].tid,"3")

    def test_mismatched_or_insecure_phone(self):
        for response in ["xy\n1\n1", "abc\n0\n1", "abc\n1\n0"]:
            with (patch.object(Phone,"call",return_value=SimpleNamespace(stdout=ADDR)),
                  patch.object(Phone,"shell",return_value=SimpleNamespace(stdout=response))):
                with self.assertRaises(DeviceError):
                    PHONE.verify()

    def test_handoff_notification(self):
        old={"test":{"serial":"abc","tid":"1","port":"1-3","via":"USB","emoji":"🦊"}}
        new={"test":{"serial":"abc","tid":"2","port":ADDR,"via":"Wi-Fi","emoji":"🦊"}}
        with patch.object(hub,"send_notification") as send, patch.object(hub,"info",return_value="Wi-Fi"):
            hub.announce_changes(old,new,[PHONE])
            hub.announce_changes(new,new,[PHONE])
            send.assert_called_once()
            self.assertIn("switched to Wi-Fi",send.call_args.args[1])

if __name__=="__main__":
    unittest.main()
