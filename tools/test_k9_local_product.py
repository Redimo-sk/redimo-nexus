# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Focused local source-switch and nonsecret CLI contract tests. No production service."""
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

SRC = Path(__file__).resolve().parents[1] / 'foundation'


def module(name, src=SRC):
    spec = importlib.util.spec_from_file_location(name.replace('-','_'), src/(name+'.py'))
    out = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(out)
    return out


class Contract(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.mark = base/'mode'
        self.conf = base/'credential.conf'
        self.old = b'legacy\n'
        self.new = b'local\n'
        self.mark.write_bytes(b'ecosystem\n')
        self.conf.write_bytes(self.old)
        self.steps = []

    def switch(self, pre=None, manager=None):
        m = module('k9-product')
        m.switch(self.mark,self.conf,self.old,self.new,pre or (lambda:self.steps.append('admitted')),
                 manager or (lambda product:self.steps.append(product)))

    def test_commit_marker_last(self):
        def read_back(product):
            self.assertTrue(product)
            self.assertEqual(self.mark.read_bytes(), b'ecosystem\n')
            self.assertEqual(self.conf.read_bytes(), self.new)
            self.steps.append('verified')
        self.switch(manager=read_back)
        self.assertEqual(self.steps,['admitted','verified'])
        self.assertEqual(self.mark.read_bytes(),b'product\n')

    def test_admission_failure_no_write(self):
        before=(self.mark.stat().st_ino,self.conf.stat().st_ino)
        def refused():raise RuntimeError('admission')
        with self.assertRaises(RuntimeError):self.switch(refused)
        self.assertEqual(before,(self.mark.stat().st_ino,self.conf.stat().st_ino))
        self.assertEqual([],self.steps)

    def test_failed_live_configuration_restored(self):
        def manager(local):
            self.steps.append(local)
            if local:raise RuntimeError('service configuration')
        with self.assertRaises(RuntimeError):self.switch(manager=manager)
        self.assertEqual(self.mark.read_bytes(),b'ecosystem\n')
        self.assertEqual(self.conf.read_bytes(),self.old)
        self.assertEqual(self.steps,['admitted',True,False])

    def test_unknown_dropin_untouched(self):
        self.conf.write_bytes(b'unknown')
        with self.assertRaises(Exception):self.switch()
        self.assertEqual(self.steps,[])
        self.assertEqual(self.conf.read_bytes(),b'unknown')

    def test_changed_during_admission_refused(self):
        with self.assertRaises(Exception):self.switch(lambda:self.conf.write_bytes(b'changed'))
        self.assertEqual(self.steps,[])
        self.assertEqual(self.conf.read_bytes(),b'changed')

    def test_no_secret_returned_and_previous_cipher_preserved_on_preflight_failure(self):
        admin = module('k9-admin')
        # Override only the isolated test instance's destination. No installed credential is accessed.
        target = self.mark.parent/'creds'/'local.cred'
        admin.PRODUCT_CREDENTIAL=target
        def issue(_owner,_methods,_period,_expect,report):
            report.update(cluster_id='test',revoked=0,broker_tokens=1)
            return {'cluster_id':'test','accessor':'test-accessor','token':'synthetic-only'}
        def encrypt(argv,**kwargs):
            Path(argv[-1]).write_bytes(b'test ciphertext')
        with patch.object(admin.wire,'methods',return_value={}),patch.object(admin.k9_vault,'provision',side_effect=issue) as p:
            with patch.object(admin.subprocess,'run',side_effect=encrypt):
                result=admin.provision('test-owner','1h',None,None)
                self.assertEqual({'stored':True,'cluster_id':'test'},result)
            with patch.object(admin.subprocess,'run',side_effect=OSError('not available')):
                with self.assertRaises(OSError):admin.provision('test-owner','1h',None,None)
            self.assertEqual(p.call_count,1)
            self.assertEqual(target.read_bytes(),b'test ciphertext')

    def test_other_destination_refused_before_vault(self):
        admin=module('k9-admin')
        with patch.object(admin.k9_vault,'provision') as issue:
            with self.assertRaises(ValueError):admin.provision('test-owner','1h','/nonproduct',None)
            issue.assert_not_called()


if __name__=='__main__':unittest.main()
