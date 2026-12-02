# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Windows smoke tests using only synthetic status, no SSH server and no personal keys."""
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

src=Path(__file__).resolve().parents[1]/'foundation'


@unittest.skipUnless(os.name=='nt','Windows desktop required')
class Windows(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec=importlib.util.spec_from_file_location('fixture_win',src/'vault-windows.py')
        cls.app=importlib.util.module_from_spec(spec);spec.loader.exec_module(cls.app)

    def test_double_click(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)
            shutil.copyfile(src/'Open-NexusVault.vbs',p/'Open-NexusVault.vbs')
            (p/'vault-owner.py').write_text('# test fixture')
            (p/'vault-windows.py').write_text("import pathlib,tkinter;t=tkinter.Tk();t.withdraw();t.update();t.destroy();pathlib.Path(__file__).with_name('ok').touch()")
            subprocess.run(['cscript.exe','//nologo',str(p/'Open-NexusVault.vbs')],check=True,timeout=15)
            self.assertTrue((p/'ok').is_file())

    def test_private_before_generation(self):
        own=self.app.owner
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)/'new private folder'
            observations=[]
            def fake(home,*args,**kwargs):
                acl=subprocess.check_output(['icacls.exe',str(home)])
                self.assertNotIn(b'(I)',acl)
                self.assertIn(b'(F)',acl)
                observations.append(True)
                return b''
            with patch.object(own,'gpg',side_effect=fake),patch.object(own,'fingerprint',return_value='A'*40):
                own.create(folder)
                with self.assertRaises(FileExistsError):own.create(folder)
            self.assertEqual(len(observations),2)
            self.assertEqual(self.app.local_folder(folder),folder)

    def test_personal_dialog(self):
        ui=self.app
        tk=ui.tk.Tk()
        tk.withdraw()
        seen=[]
        def visit(widget):
            yield widget
            for child in widget.winfo_children():
                yield from visit(child)
        def drive():
            widgets=list(visit(tk))
            field=next(w for w in widgets if isinstance(w,ui.ttk.Entry))
            button=next(w for w in widgets if isinstance(w,ui.ttk.Button))
            field.insert(0,'fixture');button.invoke()
        def checked(target,action,payload):
            seen.append((target,action))
            return {'state':'awaiting_owner'}
        def cancel_folder(**kwargs):
            seen.append('cancelled');tk.after_idle(tk.destroy);return ''
        with patch.object(ui.tk,'Tk',return_value=tk),patch.object(ui,'require_tools'),patch.object(ui.owner,'remote',side_effect=checked),patch.object(ui.filedialog,'askdirectory',side_effect=cancel_folder),patch.object(ui.owner,'create') as generate:
            tk.after(10,drive)
            tk.after(2500,tk.destroy)
            ui.run()
            generate.assert_not_called()
        self.assertEqual(seen,[('fixture','status'),'cancelled'])

    def test_known_host_errors(self):
        own=self.app.owner
        for reason,code in [(b'Host key verification failed','host_key'),(b'Permission denied (publickey)','identity'),(b'Connection refused','network')]:
            call=subprocess.CompletedProcess([],255,b'',reason)
            with patch.object(own,'ssh_program',return_value='ssh.exe'),patch.object(subprocess,'run',return_value=call) as invoke:
                with self.assertRaises(own.OwnerSSHError) as err:own.remote('fixture','status',{})
                self.assertEqual(err.exception.reason,code)
                args=invoke.call_args.args[0]
                self.assertIn('StrictHostKeyChecking=yes',args)
                self.assertIn('ForwardAgent=no',args)
                self.assertIn('BatchMode=yes',args)
        with patch.object(own,'gpg_program',return_value=None):
            with self.assertRaisesRegex(ValueError,'Gpg4win'):self.app.require_tools()


if __name__=='__main__':unittest.main()
