# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Focused local source-switch and nonsecret CLI contract tests. No production service."""
from contextlib import redirect_stderr, redirect_stdout
import importlib.util
import io
import json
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
                with self.assertRaises(admin.EncryptionUnavailable):admin.provision('test-owner','1h',None,None)
            self.assertEqual(p.call_count,1)
            self.assertEqual(target.read_bytes(),b'test ciphertext')

    def isolated_admin(self, revoked):
        admin = module('k9-admin')
        target = self.mark.parent/'creds'/'local.cred'
        admin.PRODUCT_CREDENTIAL=target
        def issue(_owner,_methods,_period,_expect,report):
            report.update(cluster_id='test',revoked=revoked,broker_tokens=1)
            return {'cluster_id':'test','accessor':'test-accessor','token':'synthetic-only'}
        return admin, target, issue

    def test_failure_after_issue_has_evidence_and_own_error(self):
        # R7 of b8b6d80, finding N2: the second encrypt fails after the vault made the new token.
        admin, target, issue = self.isolated_admin(2)
        calls=[]
        def encrypt(argv,**kwargs):
            calls.append(argv)
            if len(calls)==2:raise OSError('transient')
            Path(argv[-1]).write_bytes(b'test ciphertext')
        err=io.StringIO()
        with patch.object(admin.wire,'methods',return_value={}),patch.object(admin.k9_vault,'provision',side_effect=issue):
            with patch.object(admin.subprocess,'run',side_effect=encrypt),redirect_stderr(err):
                with self.assertRaises(admin.CredentialNotStored) as stop:admin.provision('test-owner','1h',None,None)
        self.assertEqual(stop.exception.args,('test','OSError'))
        self.assertIn('cluster_id=test revoked=2 broker_tokens=1',err.getvalue())
        self.assertNotIn('synthetic-only',err.getvalue()+str(stop.exception))
        self.assertFalse(target.exists())

    def test_stored_credential_synced(self):
        admin, target, issue = self.isolated_admin(0)
        def encrypt(argv,**kwargs):Path(argv[-1]).write_bytes(b'test ciphertext')
        real=os.fsync
        synced=[]
        def fsync(fd):
            synced.append(os.path.realpath('/proc/self/fd/%d'%fd));real(fd)
        with patch.object(admin.wire,'methods',return_value={}),patch.object(admin.k9_vault,'provision',side_effect=issue):
            with patch.object(admin.subprocess,'run',side_effect=encrypt),patch.object(admin.os,'fsync',side_effect=fsync):
                with redirect_stderr(io.StringIO()):admin.provision('test-owner','1h',None,None)
        self.assertEqual(target.read_bytes(),b'test ciphertext')
        self.assertTrue(any(p.endswith('/sealed') for p in synced),synced)
        self.assertIn(os.path.realpath(target.parent),synced)

    def test_main_messages_after_and_before_issue(self):
        admin = module('k9-admin')
        mask=os.umask(0o022);os.umask(mask);self.addCleanup(os.umask,mask)
        cases=((admin.CredentialNotStored('test','OSError'),'made a new broker token','--expect-cluster-id test'),
               (admin.EncryptionUnavailable('CalledProcessError'),'cannot encrypt','nothing was issued or revoked'))
        for failure,first,second in cases:
            with self.subTest(failure=type(failure).__name__):
                stdin=io.TextIOWrapper(io.BytesIO(b'{"token":"synthetic-only"}'))
                with patch.object(admin.os,'geteuid',return_value=0),patch.object(admin,'provision',side_effect=failure),\
                     patch.object(admin.sys,'stdin',stdin),patch.object(admin.resource,'setrlimit'):
                    with self.assertRaises(SystemExit) as end:
                        admin.main(['provision','--expect-cluster-id','3f2b8c1e-9a4d-4e6b-8c2f-1a2b3c4d5e6f'])
                message=str(end.exception.code)
                self.assertIn(first,message);self.assertIn(second,message)
                self.assertNotIn('synthetic-only',message)

    def test_evidence_line_is_not_a_condition_of_storing(self):
        # R7 of 1ff6e37, finding N1: a stderr that cannot be written, or none at all, never stops the storing, and
        # nothing goes to stdout in its place.
        class Unwritable(io.StringIO):
            def write(self, text):
                raise OSError('stderr closed')
        for stream in (Unwritable(), None):
            with self.subTest(stderr=type(stream).__name__):
                admin, target, issue = self.isolated_admin(1)
                def encrypt(argv,**kwargs):Path(argv[-1]).write_bytes(b'test ciphertext')
                out=io.StringIO()
                with patch.object(admin.wire,'methods',return_value={}),patch.object(admin.k9_vault,'provision',side_effect=issue):
                    with patch.object(admin.subprocess,'run',side_effect=encrypt),patch.object(admin.sys,'stderr',stream),\
                         redirect_stdout(out):
                        result=admin.provision('test-owner','1h',None,None)
                self.assertEqual({'stored':True,'cluster_id':'test'},result)
                self.assertEqual(target.read_bytes(),b'test ciphertext')
                self.assertEqual(out.getvalue(),'')
                target.unlink()

    def test_failure_before_the_replacement_keeps_the_file(self):
        # R7 of 1ff6e37, finding N1: until os.replace the path keeps what it had, and the outcome is "not stored".
        admin, target, issue = self.isolated_admin(1)
        target.parent.mkdir(mode=0o700)
        target.write_bytes(b'previous ciphertext');target.chmod(0o600)
        def encrypt(argv,**kwargs):Path(argv[-1]).write_bytes(b'test ciphertext')
        with patch.object(admin.wire,'methods',return_value={}),patch.object(admin.k9_vault,'provision',side_effect=issue):
            with patch.object(admin.subprocess,'run',side_effect=encrypt),patch.object(admin.os,'replace',side_effect=OSError('EXDEV')),\
                 redirect_stderr(io.StringIO()):
                with self.assertRaises(admin.CredentialNotStored) as stop:admin.provision('test-owner','1h',None,None)
        self.assertEqual(stop.exception.args,('test','OSError'))
        self.assertEqual(target.read_bytes(),b'previous ciphertext')

    def test_failed_directory_sync_after_the_replacement_is_its_own_outcome(self):
        # R7 of 1ff6e37, finding N1: after os.replace the new credential is in place; a failed sync of the directory
        # is not "not stored" and does not ask for another provision, which would revoke the stored token.
        admin, target, issue = self.isolated_admin(1)
        def encrypt(argv,**kwargs):Path(argv[-1]).write_bytes(b'test ciphertext')
        real=admin.synced
        def synced(path):
            if Path(path)==target.parent:raise OSError('EIO')
            real(path)
        with patch.object(admin.wire,'methods',return_value={}),patch.object(admin.k9_vault,'provision',side_effect=issue):
            with patch.object(admin.subprocess,'run',side_effect=encrypt),patch.object(admin,'synced',side_effect=synced),\
                 redirect_stderr(io.StringIO()):
                with self.assertRaises(admin.CredentialNotDurable) as stop:admin.provision('test-owner','1h',None,None)
        self.assertEqual(stop.exception.args,('test','OSError'))
        self.assertEqual(target.read_bytes(),b'test ciphertext')

    def test_main_after_the_replacement_says_stored_and_not_to_provision_again(self):
        admin = module('k9-admin')
        mask=os.umask(0o022);os.umask(mask);self.addCleanup(os.umask,mask)
        stdin=io.TextIOWrapper(io.BytesIO(b'{"token":"synthetic-only"}'))
        out=io.StringIO()
        with patch.object(admin.os,'geteuid',return_value=0),\
             patch.object(admin,'provision',side_effect=admin.CredentialNotDurable('test','OSError')),\
             patch.object(admin.sys,'stdin',stdin),patch.object(admin.resource,'setrlimit'),redirect_stdout(out):
            with self.assertRaises(SystemExit) as end:
                admin.main(['provision','--expect-cluster-id','3f2b8c1e-9a4d-4e6b-8c2f-1a2b3c4d5e6f'])
        message=str(end.exception.code)
        self.assertEqual(json.loads(out.getvalue()),{'stored':True,'durable':False,'cluster_id':'test'})
        self.assertIn('Do not provision again',message);self.assertIn('--expect-cluster-id test',message)
        self.assertNotIn('was not stored',message)
        self.assertNotIn('synthetic-only',message+out.getvalue())

    def test_other_destination_refused_before_vault(self):
        admin=module('k9-admin')
        with patch.object(admin.k9_vault,'provision') as issue:
            with self.assertRaises(ValueError):admin.provision('test-owner','1h','/nonproduct',None)
            issue.assert_not_called()


if __name__=='__main__':unittest.main()
