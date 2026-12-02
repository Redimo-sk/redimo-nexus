# Windows SSH password dialog

The installer can attach one Windows credential dialog to an existing, direct password-authenticated SSH operation. The caller chooses a fixed operation, verifies the server's fingerprint, and constructs the SSH arguments. The helper is included with its C++ source in the offline package.

```powershell
. (Join-Path $PSScriptRoot 'NexusSshPasswordPrompt.ps1')
$lease = Set-NexusSshPasswordPrompt -Start $start -Account $account -Address $address -Port $port
try {
    # Start the configured process here. Keep the lease until it exits.
    # Drain redirected streams concurrently. On abort, terminate and wait for this child.
} finally { $lease.Dispose() }
```

Use a new `Diagnostics.ProcessStartInfo` for the installed 64-bit system OpenSSH client on each attempt. Supply the Ubuntu account, canonical private IPv4 address (or loopback), and TCP port of that connection. Pass the same numeric destination to OpenSSH. The dialog derives its displayed endpoint from these values and checks the actual peer. The caller owns strict host-key verification, a single password prompt, and the reviewed operation. Use absolute paths for its public files. The function leaves arguments and stream redirection with the caller. A separate login test adds an unnecessary password prompt.

The function pins both executables by SHA-256, locks them for reading, sets a hidden, shell-free start and replaces the child's environment. SystemRoot, WINDIR and ProgramData come from Windows. Five further entries identify the prompt executable, interactive mode and destination. Each invocation has its own environment. The accepted OpenSSH executable is the reviewed Windows 9.5p2 x64 build. Another Windows client build needs a reviewed pin and compatibility test. Unpack to a local directory with ordinary paths.

The native dialog uses Windows CredUI with persistence disabled. It sends UTF-8 input to the verified SSH pipe. Cancelling or rejecting a mismatched prompt terminates that SSH attempt with code 1223. Host-key rejection happens in OpenSSH. Passwords for sudo belong to a separate interaction.

## Rebuild and review

Use an x64 Visual Studio 2022 developer prompt with MSVC 14.44.35207 (compiler 19.44.35217), linker 14.44.35217 and the Windows SDK 10.0.26100.0. Run `python tools/build_windows_askpass.py`. It compiles into a fresh temporary directory and compares the bytes with the packaged EXE and the reviewed inventory. The release builder verifies its SHA-256, the associated source and the pinned launcher. From Windows PowerShell 5.1 run `tools/test_windows_ssh_prompt.ps1` to check process configuration, the file lock and rejection of an unrelated output pipe.
