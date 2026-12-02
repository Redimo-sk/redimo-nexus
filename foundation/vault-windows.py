# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Personal Windows UI for enrollment over the already pinned SSH owner route."""
import ctypes
import importlib.util
import os
from pathlib import Path
import queue
import re
import stat
import subprocess
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import uuid

spec=importlib.util.spec_from_file_location('owner',Path(__file__).with_name('vault-owner.py'))
owner=importlib.util.module_from_spec(spec)
spec.loader.exec_module(owner)

SSH_HINT={
    'host_key':'Over odtlačok servera priamo so správcom alebo v konzole servera. Potom dokonči štandardné spárovanie Nexusu a skús znova.',
    'identity':'Odomkni schválený SSH kľúč vlastníka. Zadaj rovnaký SSH účet a server ako pri otvorení Nexusu.',
    'network':'Skontroluj SSH alias, adresu servera a pripojenie do schválenej siete. Potom skús znova.',
    'server':'Over oprávnenie vlastníka a inštaláciu fázy trezoru na serveri. Pri obnove použi priečinok príslušnej inštalácie.'
}


def local_folder(path):
    path=Path(path).absolute()
    if os.name=='nt':
        if path.drive.startswith('\\\\') or ctypes.windll.kernel32.GetDriveTypeW(str(path.anchor))!=3:
            raise ValueError('Vyber súkromný priečinok na pevnom lokálnom disku.')
        if any(p.exists() and p.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT for p in (path,*path.parents)):
            raise ValueError('Vyber priamy lokálny priečinok mimo sieťových prepojení.')
    return path


def require_tools():
    if not owner.gpg_program():
        raise ValueError('Nainštaluj Gpg4win z gpg4win.org s GnuPG a osobným dialógom Pinentry. Potom otvor sprievodcu znova.')
    if not owner.ssh_program():
        raise ValueError('Zapni vo Windows voliteľnú súčasť Klient OpenSSH a dokonči štandardné spárovanie Nexusu.')


def personalize(target,folder,fresh):
    if fresh:
        owner.create(folder)
    owner.enroll(folder,target)
    owner.unlock(folder,target)
    status=owner.remote(target,'status',{})
    if status['state']=='configure':
        owner.unlock(folder,target,configure=True)
    if owner.remote(target,'status',{})['state']!='ready':
        raise ValueError('Nexus zatiaľ nepotvrdil pripravený trezor.')
    return folder


def run():
    root=tk.Tk()
    root.title('Redimo Nexus · Osobný trezor')
    root.minsize(480,240)
    pane=ttk.Frame(root,padding=18)
    pane.pack(fill='both',expand=True)
    ttk.Label(pane,text='Trezor poverení').pack(anchor='w')
    ttk.Label(pane,text='SSH účet a server alebo schválený SSH alias').pack(anchor='w',pady=(14,3))
    host=ttk.Entry(pane)
    host.pack(fill='x')
    host.focus_set()
    status=tk.StringVar(value='Použi rovnaké SSH spojenie ako pri otvorení Nexusu.')
    ttk.Label(pane,textvariable=status,wraplength=435).pack(anchor='w',fill='x',pady=10)
    submit=ttk.Button(pane,text='Overiť pripojenie')
    submit.pack(anchor='e')
    inbox=queue.SimpleQueue()
    busy=False

    def async_op(job,done,note):
        nonlocal busy
        busy=True
        submit.state(['disabled'])
        host.state(['disabled'])
        status.set(note)
        def work():
            try:
                result=job()
                inbox.put((done,result,None))
            except Exception as exc:
                inbox.put((None,None,exc))
        threading.Thread(target=work,daemon=True).start()

    def poll():
        nonlocal busy
        if not inbox.empty():
            done,result,err=inbox.get()
            busy=False
            submit.state(['!disabled'])
            host.state(['!disabled'])
            if err:
                if isinstance(err,owner.OwnerSSHError):
                    text=SSH_HINT[err.reason]
                elif isinstance(err,subprocess.TimeoutExpired):
                    text=SSH_HINT['network']
                elif isinstance(err,ValueError) and str(err) in ('Vyber súkromný priečinok na pevnom lokálnom disku.','Vyber priamy lokálny priečinok mimo sieťových prepojení.','Nexus zatiaľ nepotvrdil pripravený trezor.'):
                    text=str(err)
                else:
                    text='Over kľúčenku, odomkni jej kľúč v osobnom dialógu a skús znova. Existujúci priečinok obnovy si ponechaj.'
                status.set(text)
                messagebox.showwarning('Redimo Nexus',text,parent=root)
            else:
                done(result)
        root.after(100,poll)

    def complete(folder):
        status.set('Trezor je pripravený. Vráť sa do prvého rozhovoru.')
        messagebox.showinfo('Redimo Nexus','Trezor je pripravený. Na šifrované offline médium zálohuj chránený súkromný kľúč a súbor nexus-envelope.json.\n\n'+str(folder),parent=root)

    def choose(state):
        target=host.get().strip()
        if not isinstance(state,dict) or 'state' not in state:
            status.set('Na serveri chýba stavová služba tejto verzie. Skontroluj vydanie Nexusu.')
            return
        if state['state']=='ready':
            status.set('Trezor je pripravený. Môžeš sa vrátiť do Nexusu.')
            return
        if state['state'] not in ('awaiting_owner','sealed','configure'):
            status.set('Služba trezoru je nedostupná. Over ju na serveri a skús znova.')
            return
        fresh=state['state']=='awaiting_owner'
        title='Vyber súkromné umiestnenie nového priečinka obnovy' if fresh else 'Vyber svoj existujúci priečinok obnovy'
        chosen=filedialog.askdirectory(title=title,mustexist=True,initialdir=os.environ.get('LOCALAPPDATA') or str(Path.home()),parent=root)
        if not chosen:
            status.set('Výber bol zrušený. Keď budeš pripravený, znova over pripojenie.')
            return
        try:
            folder=local_folder(chosen)
            if fresh:
                folder=folder/('Nexus-obnova-'+uuid.uuid4().hex[:12])
            elif not (folder/'private-keys-v1.d').is_dir():
                raise ValueError('Vyber priečinok s osobným obnovovacím kľúčom pre túto inštaláciu.')
        except ValueError as exc:
            messagebox.showwarning('Redimo Nexus',str(exc),parent=root)
            return
        text=('Vytvoriť osobný obnovovací kľúč a inicializovať trezor na ' if fresh else 'Použiť osobný obnovovací kľúč pre ')+target+'?\n\n'+str(folder)
        if messagebox.askokcancel('Potvrdenie vlastníka',text,parent=root):
            async_op(lambda:personalize(target,folder,fresh),complete,'Pokračuj v osobnom dialógu GnuPG. Heslo sa zadáva na tomto počítači.')

    def begin():
        if busy:return
        target=host.get().strip()
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.@:-]{0,160}',target):
            status.set('Zadaj platný SSH alias alebo účet a adresu servera.')
            host.focus_set()
            return
        try:
            require_tools()
        except ValueError as exc:
            messagebox.showwarning('Redimo Nexus',str(exc),parent=root)
            return
        async_op(lambda:owner.remote(target,'status',{}),choose,'Overujem vlastnícke SSH spojenie a stav trezoru…')

    submit.configure(command=begin)
    root.bind('<Return>',lambda _:begin())
    root.protocol('WM_DELETE_WINDOW',lambda:messagebox.showinfo('Redimo Nexus','Dokonči alebo zruš prebiehajúci osobný dialóg.',parent=root) if busy else root.destroy())
    root.after(100,poll)
    root.mainloop()


if __name__=='__main__':
    run()
