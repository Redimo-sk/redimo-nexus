# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
function ConvertTo-NexusPythonCommand([string]$Source) {
    $data=[Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($Source))
    return "/usr/bin/python3 -I -c 'import base64,sys;exec(base64.b64decode(sys.argv.pop(1)))' $data"
}
function Invoke-NexusPersonalInstall {
    if ([Console]::IsInputRedirected -or [Console]::IsOutputRedirected) {throw 'SSH_PERSONAL_CONSOLE'}
    $env:SSH_ASKPASS_REQUIRE='never'
    Remove-Item Env:SSH_ASKPASS -ErrorAction SilentlyContinue
    Write-Host 'Pri každom spojení si OpenSSH vyžiada heslo vášho účtu Ubuntu. Sudo si ho počas inštalácie vyžiada na serveri. Pri písaní sa znaky nezobrazujú.'
    $stageCommand='umask 077 && /usr/bin/mktemp -d /tmp/redimo-nexus-ssh.XXXXXXXXXX'
    if ($CheckOnly) {$stageCommand='/usr/bin/true'}
    if ($cpuCheck) {
        $cpuCommand=ConvertTo-NexusPythonCommand $cpuCheck
        $stageCommand="$cpuCommand >/dev/null && $stageCommand"
    }
    # This non-PTY command returns only the generated directory. OpenSSH itself
    # reads authentication from the Windows console, independently of stdout.
    Write-Host '1. Overenie servera a procesora'
    $stage=@(& $ssh @options -T $destination $stageCommand)
    if ($LASTEXITCODE -eq 42) {throw 'SSH_CPU_UNSUPPORTED'}
    if ($LASTEXITCODE -eq 255) {throw 'SSH_PERSONAL_AUTH'}
    if ($LASTEXITCODE -ne 0) {throw 'SSH_CPU_UNKNOWN'}
    if ($CheckOnly) {
        Invoke-NexusNativeTerminal $ssh (@($options)+@('-tt',$destination,'/usr/bin/sudo -- /usr/bin/true'))
        if ($script:NexusPersonalExit -ne 0) {throw 'SSH_PERSONAL_SUDO'}
        return
    }
    if ($stage.Count -ne 1 -or $stage[0] -cnotmatch '^/tmp/redimo-nexus-ssh\.[A-Za-z0-9]{10}$') {throw 'SSH_PERSONAL_STAGE'}
    $remote=$stage[0]
    $wrap=@'
import os, stat, sys
ns = {"__name__": "nexus_verified_stage"}
exec(compile(SOURCE, "<verified-installer>", "exec"), ns)
upload, expected, owner = sys.argv[1:]
profile = ns["install"](upload, expected, owner)
directory = os.open(upload, os.O_DIRECTORY | os.O_NOFOLLOW)
try:
    meta = os.fstat(directory)
    if meta.st_uid != int(os.environ["SUDO_UID"]) or stat.S_IMODE(meta.st_mode) != 0o700:
        raise SystemExit(1)
    fd = os.open("public-profile", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o444, dir_fd=directory)
    with os.fdopen(fd, "w", encoding="ascii") as output:
        os.fchmod(fd, 0o444)
        output.write(profile + "\n")
finally:
    os.close(directory)
'@
    $encoded=[Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($bootstrap))
    $wrap=$wrap.Replace('SOURCE',("base64.b64decode('"+$encoded+"')"))
    $command=ConvertTo-NexusPythonCommand ("import base64`n"+$wrap)
    if ($command.Length -gt 28500) {throw 'SSH_PERSONAL_SIZE'}
    $cleanup=@'
import os, stat, sys
p=sys.argv[1]
fd=os.open(p,os.O_DIRECTORY|os.O_NOFOLLOW)
meta=os.fstat(fd)
if meta.st_uid!=os.getuid() or stat.S_IMODE(meta.st_mode)!=0o700: raise SystemExit(1)
try:
    if sys.argv[2]=="read":
        f=os.open("public-profile",os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd)
        with os.fdopen(f,"rb") as profile:
            st=os.fstat(f)
            if not stat.S_ISREG(st.st_mode) or st.st_uid!=0 or st.st_nlink!=1 or st.st_size>1024: raise SystemExit(1)
            print(profile.read(1025).decode("ascii").strip())
finally:
    for name in ("public-profile","bundle.zip"):
        try: os.unlink(name,dir_fd=fd)
        except FileNotFoundError: pass
    if os.path.samestat(meta,os.stat(p,follow_symlinks=False)): os.rmdir(p)
    os.close(fd)
'@
    $cleanupCommand=ConvertTo-NexusPythonCommand $cleanup
    $readStarted=$false
    try {
        Write-Host '2. Prenos overeného balíka'
        & $scp @options $file ("${destination}:$remote/bundle.zip") | Out-Host
        if ($LASTEXITCODE -ne 0) {throw 'SSH_PERSONAL_UPLOAD'}
        # The complete PTY belongs to ssh.exe. Never read or log its stream in Nexus.
        # All elevated Python source came directly from the locally verified release.
        Write-Host '3. Inštalácia cez SSH a sudo'
        $sudoCommand="/usr/bin/sudo -- $command $remote $Sha256 $Owner"
        Invoke-NexusNativeTerminal $ssh (@($options)+@('-tt',$destination,$sudoCommand))
        if ($script:NexusPersonalExit -ne 0) {throw 'SSH_PERSONAL_INSTALL'}
        $readStarted=$true
        Write-Host '4. Prevzatie adresy prehliadača a odstránenie dočasného balíka'
        $result=@(& $ssh @options -T $destination "$cleanupCommand $remote read")
        if ($LASTEXITCODE -ne 0 -or $result.Count -ne 1) {throw 'SSH_PERSONAL_RECEIPT'}
        return $result[0]
    } finally {
        if (!$readStarted) {
            Write-Host 'OpenSSH sa pripája na odstránenie dočasného balíka.'
            & $ssh @options -T $destination "$cleanupCommand $remote clean" | Out-Host
        }
    }
}

# Pass arguments using the documented Windows C runtime quoting rules. The
# child inherits the console handles directly. No stdin/stdout/stderr pipes.
function Invoke-NexusNativeTerminal([string]$Executable,[string[]]$Arguments) {
    $quoted=foreach ($arg in $Arguments) {
        '"'+[regex]::Replace(([regex]::Replace($arg,'(\\*)"','$1$1\"')),'(\\+)$','$1$1')+'"'
    }
    $start=[Diagnostics.ProcessStartInfo]::new()
    $start.FileName=$Executable
    $start.UseShellExecute=$false
    $start.Arguments=$quoted -join ' '
    $proc=[Diagnostics.Process]::Start($start)
    try {$proc.WaitForExit();$script:NexusPersonalExit=$proc.ExitCode} finally {$proc.Dispose()}
}
