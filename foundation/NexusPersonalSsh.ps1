# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
function ConvertTo-NexusPythonCommand([string]$Source) {
    $data=[Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($Source))
    return "/usr/bin/python3 -I -c 'import base64,sys;exec(base64.b64decode(sys.argv.pop(1)))' $data"
}
function Invoke-NexusPersonalInstall {
    if (!$Graphical) {
        if ([Console]::IsInputRedirected -or [Console]::IsOutputRedirected) {throw 'SSH_PERSONAL_CONSOLE'}
        $env:SSH_ASKPASS_REQUIRE='never'
        Remove-Item Env:SSH_ASKPASS -ErrorAction SilentlyContinue
        Write-Host 'Pri každom spojení si OpenSSH vyžiada heslo vášho účtu Ubuntu. Sudo si ho počas inštalácie vyžiada na serveri. Pri písaní sa znaky nezobrazujú.'
    }
    $cpuPrelude=''
    if ($cpuCheck) {
        $cpuPrelude=(ConvertTo-NexusPythonCommand $cpuCheck)+' >/dev/null || { code=$?; [ $code -eq 42 ] && exit 42; exit 43; }; '
    }
    if ($CheckOnly) {
        $test=$cpuPrelude+'/usr/bin/sudo -- /usr/bin/true'
        Invoke-NexusNativeTerminal $ssh (@($options)+@('-tt',$destination,$test))
        if ($script:NexusPersonalExit -eq 42) {throw 'SSH_CPU_UNSUPPORTED'}
        if ($script:NexusPersonalExit -eq 43) {throw 'SSH_CPU_UNKNOWN'}
        if ($script:NexusPersonalExit -eq 255) {throw 'SSH_PERSONAL_AUTH'}
        if ($script:NexusPersonalExit -ne 0) {throw 'SSH_PERSONAL_SUDO'}
        return
    }
    # This subprocess receives ZIP bytes and a receipt request. It has no
    # remote PTY. OpenSSH itself prompts for SSH authentication on CONIN$.
    $transferSource=@'
import hashlib, os, stat, subprocess, sys
def transfer(expected, count):
    if os.geteuid() == 0 or not 1 <= count <= 64 * 1024 * 1024:
        raise ValueError()
    os.umask(0o077)
    path = subprocess.check_output(["/usr/bin/mktemp","-d","/tmp/redimo-nexus-ssh.XXXXXXXXXX"], text=True).strip()
    directory = os.open(path, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        meta = os.fstat(directory)
        if meta.st_uid != os.getuid() or stat.S_IMODE(meta.st_mode) != 0o700:
            raise ValueError()
        try:
            print("READY " + path, flush=True)
            out = os.open("bundle.zip", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)
            digest = hashlib.sha256()
            with os.fdopen(out, "wb") as target:
                while count:
                    block = sys.stdin.buffer.read(min(count, 1024*1024))
                    if not block: raise EOFError()
                    target.write(block)
                    digest.update(block)
                    count -= len(block)
            if digest.hexdigest() != expected: raise ValueError()
            print("STORED", flush=True)
            # EOF cancels the transfer. Only the successful, independent sudo
            # terminal permits the caller to request the root-owned profile.
            if sys.stdin.buffer.readline(9) != b"RECEIPT\n": return
            fd = os.open("public-profile", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            with os.fdopen(fd, "rb") as profile:
                info = os.fstat(fd)
                if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1
                        or stat.S_IMODE(info.st_mode) != 0o444 or not 1 <= info.st_size <= 1024):
                    raise ValueError()
                value = profile.read(1025)
            if len(value) != info.st_size or value.count(b"\n") != 1 or not value.endswith(b"\n"):
                raise ValueError()
            print(value[:-1].decode("ascii"), flush=True)
        finally:
            for name in ("public-profile","bundle.zip"):
                try: os.unlink(name, dir_fd=directory)
                except FileNotFoundError: pass
            if os.path.samestat(meta,os.stat(path,follow_symlinks=False)): os.rmdir(path)
    finally:
        os.close(directory)
try: transfer(sys.argv[1], int(sys.argv[2]))
except (OSError, EOFError, ValueError): raise SystemExit(1) from None
'@
    $wrap=@'
import os, stat, sys
ns = {"__name__": "nexus_verified_stage"}
exec(compile(SOURCE, "<verified-installer>", "exec"), ns)
upload, expected, owner, *options = sys.argv[1:]
profile = ns["install"](upload, expected, owner, *options)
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
    $source=[IO.File]::Open($file,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::Read)
    try {
        if ($source.Length -lt 1 -or $source.Length -gt 64MB) {throw 'SSH_PERSONAL_SIZE'}
        $sendCommand=$cpuPrelude+(ConvertTo-NexusPythonCommand $transferSource)+' '+$Sha256+' '+$source.Length
        Write-Host '1. Overenie procesora a prenos balíka cez SSH'
        $guiChannel=$null
        if ($Graphical) {
            $guiChannel=Start-NexusGraphicalSsh -RemoteArguments @('-T',$destination,$sendCommand)
            $channel=$guiChannel.Process
        } else {
            $start=New-NexusNativeProcessInfo $ssh (@($options)+@('-T',$destination,$sendCommand))
            $start.RedirectStandardInput=$true
            $start.RedirectStandardOutput=$true
            $channel=[Diagnostics.Process]::Start($start)
        }
        try {
            $inputStream=$channel.StandardInput.BaseStream
            $outputStream=$channel.StandardOutput.BaseStream
            $first=Read-NexusTransferLine $outputStream
            if (!$first -or $first -cnotmatch '^READY (/tmp/redimo-nexus-ssh\.[A-Za-z0-9]{10})$') {
                $inputStream.Close()
                if ($channel.WaitForExit(3000)) {
                    if ($Graphical -and $channel.ExitCode -eq 1223) {throw 'SSH_PERSONAL_CANCELLED'}
                    if ($channel.ExitCode -eq 42) {throw 'SSH_CPU_UNSUPPORTED'}
                    if ($channel.ExitCode -eq 43) {throw 'SSH_CPU_UNKNOWN'}
                    if ($channel.ExitCode -eq 255) {
                        if ($Graphical) {throw (Get-NexusConnectionFailure $channel)}
                        throw 'SSH_PERSONAL_AUTH'
                    }
                }
                throw 'SSH_PERSONAL_STAGE'
            }
            $remote=$Matches[1]
            $source.CopyTo($inputStream)
            $inputStream.Flush()
            if ((Read-NexusTransferLine $outputStream) -cne 'STORED') {throw 'SSH_PERSONAL_UPLOAD'}
            Write-Host '2. Osobné prihlásenie SSH a potvrdenie sudo na Ubuntu'
            if ($Graphical) {
                $installArgs=@($remote,$Sha256,$Owner,$encoded)
                if ($WithoutClaude) {$installArgs+='--without-claude'}
                Invoke-NexusGraphicalSudo 'install' $installArgs
            } else {
                Invoke-NexusNativeTerminal $ssh (@($options)+@('-tt',$destination,"/usr/bin/sudo -- $command $remote $Sha256 $Owner$componentArg"))
                if ($script:NexusPersonalExit -ne 0) {throw 'SSH_PERSONAL_INSTALL'}
            }
            try {
                $get=[Text.Encoding]::ASCII.GetBytes("RECEIPT`n")
                $inputStream.Write($get,0,$get.Length)
                $inputStream.Close()
                $profile=Read-NexusTransferLine $outputStream
                if (!$profile -or !$channel.WaitForExit(10000) -or $channel.ExitCode -ne 0) {throw 'SSH_PERSONAL_RECEIPT'}
                return $profile
            } catch {throw 'SSH_PERSONAL_RECEIPT'}
        } finally {
            if ($guiChannel) {Close-NexusGraphicalSsh $guiChannel}
            else {
                $channel.StandardInput.BaseStream.Close()
                try {if (!$channel.WaitForExit(3000)) {$channel.Kill();$channel.WaitForExit()}} finally {$channel.Dispose()}
            }
        }
    } finally {$source.Dispose()}
}

function Read-NexusTransferLine([IO.Stream]$Stream) {
    $line=[Text.StringBuilder]::new()
    while ($line.Length -le 1024) {
        $byte=$Stream.ReadByte()
        if ($byte -eq -1) {return}
        if ($byte -eq 10) {return $line.ToString()}
        if ($byte -lt 32 -or $byte -gt 126) {throw 'SSH_PERSONAL_STAGE'}
        [void]$line.Append([char]$byte)
    }
    throw 'SSH_PERSONAL_STAGE'
}

# Pass arguments using the documented Windows C runtime quoting rules. The
# child inherits the console handles directly. No stdin/stdout/stderr pipes.
function New-NexusNativeProcessInfo([string]$Executable,[string[]]$Arguments) {
    $quoted=foreach ($arg in $Arguments) {
        '"'+[regex]::Replace(([regex]::Replace($arg,'(\\*)"','$1$1\"')),'(\\+)$','$1$1')+'"'
    }
    $start=[Diagnostics.ProcessStartInfo]::new()
    $start.FileName=$Executable
    $start.UseShellExecute=$false
    $start.Arguments=$quoted -join ' '
    return $start
}
function Invoke-NexusNativeTerminal([string]$Executable,[string[]]$Arguments) {
    $start=New-NexusNativeProcessInfo $Executable $Arguments
    $proc=[Diagnostics.Process]::Start($start)
    try {$proc.WaitForExit();$script:NexusPersonalExit=$proc.ExitCode} finally {$proc.Dispose()}
}
