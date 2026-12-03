# SPDX-License-Identifier: AGPL-3.0-only
"""Actual Windows native SSH + CredUI + Ubuntu sudo, on a private desktop only."""
import argparse
import ctypes
from ctypes import wintypes
import subprocess
import sys
import time
import uuid

import psutil
import win32api
import win32con
import win32event
import win32gui
import win32process

from test_personal_ssh_install import win


def exercise(command, password, addr, card):
    command=command.copy()
    command.insert(1, "-STA")
    command.append("-Graphical")

    def scenario(args, expected, ssh, sudo, cancel=False):
        proc=subprocess.Popen(args,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                              creationflags=subprocess.CREATE_NO_WINDOW)
        observed=[]
        handled=set()
        try:
            deadline=time.monotonic()+70
            while proc.poll() is None and time.monotonic()<deadline:
                pids={proc.pid,*(p.pid for p in psutil.Process(proc.pid).children(recursive=True))}
                windows=[]
                win32gui.EnumWindows(lambda h,_: windows.append(h) or True,None)
                for h in windows:
                    if not win32gui.IsWindowVisible(h) or win32process.GetWindowThreadProcessId(h)[1] not in pids:
                        continue
                    children=[]
                    win32gui.EnumChildWindows(h,lambda child,_:children.append(child) or True,None)
                    fields=[c for c in children if win32gui.GetClassName(c).lower()=='edit' and
                            win32gui.GetWindowLong(c,win32con.GWL_STYLE)&win32con.ES_PASSWORD]
                    if len(fields)!=1 or (h,fields[0]) in handled:continue
                    owner=psutil.Process(win32process.GetWindowThreadProcessId(h)[1]).name().lower()
                    assert owner in ('nexussshaskpass.exe','powershell.exe'),owner
                    kind='ssh' if owner=='nexussshaskpass.exe' else 'sudo'
                    handled.add((h,fields[0]))
                    observed.append(kind)
                    if cancel==kind:
                        win32gui.PostMessage(h,win32con.WM_COMMAND,win32con.IDCANCEL,0)
                    else:
                        win32gui.SendMessage(fields[0],win32con.WM_SETTEXT,0,password)
                        win32gui.PostMessage(h,win32con.WM_COMMAND,win32con.IDOK,0)
                time.sleep(.025)
            if proc.poll() is None:raise AssertionError(('timeout',observed))
            data=proc.stdout.read()
            assert password.encode() not in data
            evidence=[s for s in ('SSH_PIN_MISMATCH','SSH_PERSONAL_SUDO','SSH_PERSONAL_CANCEL','SSH_PERSONAL_AUTH',
                                   'SSH_PERSONAL_ACTION','exact-card-approved','SSH_PERSONAL_STAGE','SSH_PERSONAL_RECEIPT') if s.encode() in data]
            assert expected.encode() in data,(expected,observed,evidence,proc.returncode)
            assert observed==['ssh']*ssh+['sudo']*sudo,observed
            assert (proc.returncode==0)==(expected.startswith('https:') or expected=='exact-card-approved')
            print('PASS',expected.split(':')[0],len(observed),'dialogs',flush=True)
        finally:
            if proc.poll() is None:
                for p in psutil.Process(proc.pid).children(recursive=True):
                    try:p.kill()
                    except psutil.NoSuchProcess:pass
                proc.kill()
            proc.wait(5)
    bad=command.copy()
    bad[bad.index('-HostFingerprint')+1]='SHA256:'+'A'*43
    scenario(bad,'SSH_PIN_MISMATCH',0,0)
    scenario(command,'SSH_PERSONAL_CANCELLED',1,0,'ssh')
    scenario(command,'SSH_PERSONAL_CANCELLED',2,1,'sudo')
    scenario(command,'https://'+addr+':8443/#sha256='+'0'*64,2,1)
    assert card
    rid,fp=card
    wrong=('0' if fp[0]!='0' else '1')+fp[1:]
    scenario(command+['-ApproveCard',f'NEXUS-CARD/1 {rid} {wrong}'],'SSH_PERSONAL_ACTION',1,1)
    scenario(command+['-ApproveCard',f'NEXUS-CARD/1 {rid} {fp}'],'exact-card-approved',1,1)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--sshd',required=True)
    parser.add_argument('--db-prefix',required=True)
    parser.add_argument('--private',action='store_true')
    a=parser.parse_args()
    if a.private:
        import win32service
        desk=win32service.GetThreadDesktop(win32api.GetCurrentThreadId())
        assert win32service.GetUserObjectInformation(desk,win32con.UOI_NAME).startswith('nexus-personal-qa-')
        win(a.sshd,a.db_prefix,exercise)
        return
    user=ctypes.WinDLL('user32',use_last_error=True)
    user.CreateDesktopW.restype=wintypes.HANDLE
    user.CloseDesktop.argtypes=[wintypes.HANDLE]
    name='nexus-personal-qa-'+uuid.uuid4().hex
    desktop=user.CreateDesktopW(name,None,None,0,0x01ff,None)
    if not desktop:raise ctypes.WinError(ctypes.get_last_error())
    try:
        startup=win32process.STARTUPINFO()
        startup.lpDesktop=name
        cmd=subprocess.list2cmdline([sys.executable,*sys.argv,'--private'])
        child,thread,_,_=win32process.CreateProcess(None,cmd,None,None,False,0,None,None,startup)
        thread.Close()
        try:
            if win32event.WaitForSingleObject(child,300000)!=win32event.WAIT_OBJECT_0:
                win32process.TerminateProcess(child,1)
                raise TimeoutError('private SSH fixture')
            if win32process.GetExitCodeProcess(child):raise SystemExit('Private desktop test failed')
        finally:child.Close()
    finally:user.CloseDesktop(desktop)


if __name__=='__main__':main()
