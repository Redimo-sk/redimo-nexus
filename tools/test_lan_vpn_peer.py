# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""The VPN client policy: a list of authorized /32 sources, the older single client, fail-closed parsing.

No root and no network: the WireGuard interface lookup is stood in."""
import hashlib
import ipaddress
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "foundation"))
import lan_vpn_peer as vpn

A, B, C = "100.64.0.7", "100.64.0.8", "100.127.255.254"  # check-public: allow private-ip (RFC 6598 fixtures)


def native(index):
    """Stand-ins for `ip -j -d link show` and if_nametoindex: a native WireGuard link."""
    link = SimpleNamespace(stdout=json.dumps([{"ifindex": index, "linkinfo": {"info_kind": "wireguard"}}]).encode())
    return (patch.object(vpn.subprocess, "run", return_value=link),
            patch.object(vpn.socket, "if_nametoindex", return_value=index))


class Policy(unittest.TestCase):
    def test_list_and_older_single_client(self):
        run, index = native(5)
        with run as ip, index:
            self.assertEqual(vpn.resolve({"interface": "wg0", "clients": [B + "/32", A + "/32", C + "/32"]}),
                             (tuple(map(ipaddress.IPv4Address, (A, B, C))), 5))
            self.assertEqual(vpn.resolve({"interface": "wg0", "client": A + "/32"}), ((ipaddress.IPv4Address(A),), 5))
        self.assertEqual([c.args[0][-1] for c in ip.call_args_list], ["wg0", "wg0"])

    def test_single_client_keeps_its_proof(self):
        # The proof of a one-client policy equals the proof of the older format (f1de76a).
        self.assertEqual(vpn.proof(((ipaddress.IPv4Address(A),), 5)), hashlib.sha256(f"{A}/5".encode()).hexdigest())
        two = vpn.proof(((ipaddress.IPv4Address(A), ipaddress.IPv4Address(B)), 5))
        self.assertEqual(two, hashlib.sha256(f"{A},{B}/5".encode()).hexdigest())
        self.assertIsNone(vpn.proof(None))

    def test_wrong_or_wider_policy_is_refused(self):
        for config in ({"interface": "wg0", "clients": [A + "/31"]}, {"interface": "wg0", "client": A + "/31"},
                       {"interface": "wg0", "clients": ["100.64.0.0/10"]}, {"interface": "wg0", "clients": [A]},  # check-public: allow private-ip (refused RFC 6598 range fixture)
                       {"interface": "wg0", "clients": ["192.168.3.5/32"]},  # check-public: allow private-ip (refused fixture)
                       {"interface": "wg0", "clients": []}, {"interface": "wg0", "clients": A + "/32"},
                       {"interface": "wg0", "clients": [A + "/32", A + "/32"]}, {"interface": "wg0", "clients": [None]},
                       {"interface": "wg0", "clients": ["100.64.1.%d/32" % i for i in range(33)]},
                       {"interface": "wg0", "client": A + "/32", "clients": [A + "/32"]},
                       {"interface": "wg0", "client": [A + "/32"]}, {"interface": "wg0"}, {"clients": [A + "/32"]},
                       {"interface": "wg0", "clients": [A + "/32"], "extra": 1}, [A + "/32"], None):
            run, index = native(5)
            with run as ip, index:
                with self.assertRaises((ValueError, TypeError, KeyError), msg=config):
                    vpn.resolve(config)
            ip.assert_not_called()
        run, index = native(5)
        with run, index:
            self.assertEqual(len(vpn.resolve({"interface": "wg0", "clients": ["100.64.1.%d/32" % i for i in range(32)]})[0]), 32)

    def test_interface_name_checked_before_any_command(self):
        with patch.object(vpn.subprocess, "run") as run:
            for name in ("", "-wg", "a" * 16, "wg 0", 7):
                with self.assertRaises(ValueError):
                    vpn.resolve({"interface": name, "clients": [A + "/32"]})
            run.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
