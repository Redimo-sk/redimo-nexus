# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
"""Windows maintainer test. Pass a known official ISO. Requires pywin32 only on the QA host."""
import ctypes
from ctypes import wintypes
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import uuid

import win32event
import win32process
import win32con
import win32gui

ROOT = Path(__file__).resolve().parents[1] / "foundation"


def windows(parent=None):
    results=[]
    def visit(handle,_):
        results.append(handle)
        return True
    if parent:
        win32gui.EnumChildWindows(parent,visit,None)
    else:
        win32gui.EnumWindows(visit,None)
    return results


def label(handle):
    buf=ctypes.create_unicode_buffer(512)
    result=ctypes.c_size_t()
    ctypes.windll.user32.SendMessageTimeoutW(wintypes.HWND(handle),win32con.WM_GETTEXT,len(buf),
        ctypes.byref(buf),2,1000,ctypes.byref(result))
    return buf.value


def wait(get,timeout=18):
    until=time.monotonic()+timeout
    while time.monotonic()<until:
        value=get()
        if value:
            return value
        time.sleep(.1)
    raise AssertionError("Windows dialog or expected result missing")


def exercise(image):
    subprocess.run(["wscript.exe",str(ROOT/"Verify-UbuntuIso.vbs")],check=True)
    title="Overenie obrazu Ubuntu Server"
    form=wait(lambda:next((h for h in windows() if win32gui.GetWindowText(h)==title),None))
    try:
        choose=wait(lambda:next((h for h in windows(form) if 'Vybrať súbor ISO' in label(h)),None))
        assert any(label(h)==title for h in windows(form))
        def verify(path,expected):
            win32gui.PostMessage(choose,win32con.BM_CLICK,0,0)
            picker=wait(lambda:next((h for h in windows() if win32gui.GetWindowText(h)=="Vyber obraz Ubuntu Server"
                                   and win32gui.GetWindow(h,win32con.GW_OWNER)==form),None))
            edit=wait(lambda:next((h for h in windows(picker) if win32gui.GetClassName(h)=="Edit" and
                                  win32gui.GetClassName(win32gui.GetParent(h))=="ComboBox" and
                                  win32gui.IsWindowVisible(h)),None))
            win32gui.SendMessage(edit,win32con.WM_SETTEXT,0,str(path))
            win32gui.PostMessage(win32gui.GetDlgItem(picker,win32con.IDOK),win32con.BM_CLICK,0,0)
            if expected=="Obraz je overený":
                wait(lambda:any(label(h).startswith("Overujem obsah") for h in windows(form)))
                assert not win32gui.IsWindowEnabled(choose)
            wait(lambda:any(label(h).startswith(expected) for h in windows(form)),timeout=180)
            assert win32gui.IsWindowEnabled(choose)
        with tempfile.TemporaryDirectory() as d:
            bad = Path(d)/image.name
            bad.write_bytes(b"synthetic damaged ISO")
            verify(bad,"Obsah súboru nesúhlasí")
            future = Path(d)/"ubuntu-24.04.999-live-server-amd64.iso"
            future.write_bytes(b"synthetic unknown")
            verify(future,"Súbor sa pod týmto názvom")
            verify(image,"Obraz je overený")
    finally:
        for h in windows():
            if win32gui.GetWindow(h,win32con.GW_OWNER)==form and win32gui.GetWindowText(h)=="Vyber obraz Ubuntu Server":
                win32gui.PostMessage(h,win32con.WM_CLOSE,0,0)
                wait(lambda:not win32gui.IsWindow(h),timeout=4)
        win32gui.PostMessage(form,win32con.WM_CLOSE,0,0)
        wait(lambda:not win32gui.IsWindow(form))
    print("PASS real Windows launcher, branded window, system file picker, bad hash, unknown image and verified official ISO.")


if __name__=="__main__":
    if len(sys.argv)==3 and sys.argv[1]=="--private":
        exercise(Path(sys.argv[2]))
    else:
        if len(sys.argv)!=2:raise SystemExit("Pass the downloaded official Ubuntu server ISO")
        image=Path(sys.argv[1]).resolve(strict=True)
        user32=ctypes.WinDLL("user32",use_last_error=True)
        user32.CreateDesktopW.restype=wintypes.HANDLE
        user32.CloseDesktop.argtypes=[wintypes.HANDLE]
        name="nexus-iso-qa-"+uuid.uuid4().hex
        desktop=user32.CreateDesktopW(name,None,None,0,0x01ff,None)
        if not desktop:raise ctypes.WinError(ctypes.get_last_error())
        try:
            si=win32process.STARTUPINFO()
            si.lpDesktop=name
            command=subprocess.list2cmdline([sys.executable,__file__,"--private",str(image)])
            child,thread,_,_=win32process.CreateProcess(None,command,None,None,False,0,None,None,si)
            thread.Close()
            try:
                if win32event.WaitForSingleObject(child,240000)!=win32event.WAIT_OBJECT_0:
                    win32process.TerminateProcess(child,1)
                    raise TimeoutError("ISO checker UI")
                if win32process.GetExitCodeProcess(child):raise SystemExit("Private desktop test failed")
            finally:child.Close()
        finally:user32.CloseDesktop(desktop)
