# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
function Invoke-NexusPersonalReturn {
    if ([Console]::IsInputRedirected -or [Console]::IsOutputRedirected) {throw 'SSH_PERSONAL_CONSOLE'}
    $env:SSH_ASKPASS_REQUIRE='never'
    Remove-Item Env:SSH_ASKPASS -ErrorAction SilentlyContinue
    if ($IssueCode) {
        # The display and input of this process belong exclusively to OpenSSH.
        Invoke-NexusNativeTerminal $ssh (@($options)+@('-tt',$destination,'exec /usr/local/bin/nexus-pripojit issue'))
        if ($script:NexusPersonalExit -ne 0) {throw 'SSH_REOPEN_CODE'}
        return 'personal-code-on-terminal'
    }
    # The server's existing status tool requires root. It compares the TLS peer
    # to the OS-protected receipt and probes /browser/status through that TLS.
    $name='.nexus-return-'+[Guid]::NewGuid().ToString('N')+'.public'
    $statusSource=@'
import os, pwd, re, stat, subprocess, sys
from pathlib import Path
uid=int(os.environ["SUDO_UID"])
if uid<=0 or pwd.getpwuid(uid).pw_name!=Path("/var/lib/redimo-nexus-setup/owner").read_text().strip(): raise SystemExit(41)
release=Path("/opt/redimo-nexus/current").resolve(strict=True)
if release.parent!=Path("/opt/redimo-nexus/releases") or not re.fullmatch("[0-9a-f]{64}",release.name): raise SystemExit(42)
status=release/"lan_tls_setup.py"
for path in (*release.parents,release,status):
    m=path.stat()
    if m.st_uid!=0 or m.st_mode&0o022: raise SystemExit(42)
name=sys.argv[1]
if not re.fullmatch(r"\.nexus-return-[0-9a-f]{32}\.public",name): raise SystemExit(42)
if Path("/tmp").stat().st_uid!=0 or not Path("/tmp").stat().st_mode & stat.S_ISVTX: raise SystemExit(43)
output=subprocess.check_output([sys.executable,"-E","-s","-B",str(status),"status"],stdin=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL,timeout=12,cwd="/",env={"PATH":"/usr/bin:/bin","LANG":"C.UTF-8"})
profiles=[line for line in output.splitlines() if line.startswith(b"https://")]
if len(profiles)!=1 or not re.fullmatch(rb"https://[a-z0-9][a-z0-9.-]{0,252}:8443/(?:#sha256=[0-9a-f]{64})?",profiles[0]): raise SystemExit(42)
holder="/tmp/"+name
os.mkdir(holder,0o700)
directory=os.open(holder,os.O_DIRECTORY|os.O_NOFOLLOW)
try:
    fd=os.open("profile",os.O_WRONLY|os.O_NOFOLLOW|os.O_CREAT|os.O_EXCL,0o444,dir_fd=directory)
    with os.fdopen(fd,"wb") as target:
        os.fchmod(fd,0o444)
        target.write(profiles[0]+b"\n")
    os.fchown(directory,uid,pwd.getpwuid(uid).pw_gid)
except BaseException:
    try: os.unlink("profile",dir_fd=directory)
    except FileNotFoundError: pass
    os.rmdir(holder)
    raise
finally: os.close(directory)
'@
    $readSource=@'
import os,re,stat,sys,time
uid=os.getuid()
name=sys.argv[1]
if uid<=0 or not re.fullmatch(r"\.nexus-return-[0-9a-f]{32}\.public",name): raise SystemExit(1)
holder="/tmp/"+name
directory=os.open(holder,os.O_DIRECTORY|os.O_NOFOLLOW)
try:
    d=os.fstat(directory)
    if d.st_uid!=uid or stat.S_IMODE(d.st_mode)!=0o700: raise SystemExit(1)
    fd=os.open("profile",os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=directory)
    with os.fdopen(fd,"rb") as f:
        m=os.fstat(fd)
        if (not stat.S_ISREG(m.st_mode) or m.st_uid!=0 or stat.S_IMODE(m.st_mode)!=0o444 or m.st_nlink!=1
                or not 1<=m.st_size<=512 or not 0<=time.time()-m.st_mtime<=300): raise SystemExit(1)
        data=f.read(513)
        if not re.fullmatch(rb"https://[a-z0-9][a-z0-9.-]{0,252}:8443/(?:#sha256=[0-9a-f]{64})?\n",data): raise SystemExit(1)
        os.unlink("profile",dir_fd=directory)
        if os.path.samestat(d,os.stat(holder,follow_symlinks=False)): os.rmdir(holder)
        sys.stdout.buffer.write(data)
finally: os.close(directory)
'@
    Write-Host 'OpenSSH overí účet vlastníka. Sudo na serveri overí aktuálny verejný TLS profil Nexusu.'
    $command='/usr/bin/sudo -- '+(ConvertTo-NexusPythonCommand $statusSource)+' '+$name
    Invoke-NexusNativeTerminal $ssh (@($options)+@('-tt',$destination,$command))
    if ($script:NexusPersonalExit -eq 41) {throw 'SSH_REOPEN_OWNER'}
    if ($script:NexusPersonalExit -ne 0) {throw 'SSH_REOPEN_STATUS'}
    Write-Host 'Druhé prihlásenie SSH prevezme overený verejný profil.'
    $read=(ConvertTo-NexusPythonCommand $readSource)+' '+$name
    $public=@(& $ssh @options -T $destination $read)
    if ($LASTEXITCODE -ne 0 -or $public.Count -ne 1) {throw 'SSH_REOPEN_STATUS'}
    return $public[0]
}
