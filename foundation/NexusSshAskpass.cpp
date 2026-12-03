// SPDX-License-Identifier: AGPL-3.0-only
// Interactive password input for the system SSH client. This is a Windows GUI executable.
#define WIN32_LEAN_AND_MEAN
#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>
#include <iphlpapi.h>
#include <shellapi.h>
#include <wincred.h>
#include <cwchar>
#include <string>
#include <vector>

#pragma comment(lib, "credui.lib")
#pragma comment(lib, "shell32.lib")
#pragma comment(lib, "iphlpapi.lib")
#pragma comment(lib, "ws2_32.lib")

// Windows OpenSSH creates both ends of this local pipe before it starts askpass.
// A terminal, file, arbitrary parent pipe, or another program must never receive input.
static HANDLE SystemSshForPipe(HANDLE output)
{
    ULONG server = 0, client = 0;
    if (GetFileType(output) != FILE_TYPE_PIPE ||
        !GetNamedPipeServerProcessId(output, &server) ||
        !GetNamedPipeClientProcessId(output, &client) || !server || server != client)
        return nullptr;
    HANDLE ssh = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_TERMINATE | SYNCHRONIZE,
                             FALSE, server);
    if (!ssh) return nullptr;
    wchar_t image[MAX_PATH] = {}, system[MAX_PATH] = {};
    DWORD length = MAX_PATH;
    UINT size = GetSystemDirectoryW(system, MAX_PATH);
    if (size && size < MAX_PATH && QueryFullProcessImageNameW(ssh, 0, image, &length) &&
        !_wcsicmp(image, (std::wstring(system) + L"\\OpenSSH\\ssh.exe").c_str()) &&
        WaitForSingleObject(ssh, 0) == WAIT_TIMEOUT)
        return ssh;
    CloseHandle(ssh);
    return nullptr;
}

static std::wstring Setting(const wchar_t* name)
{
    wchar_t value[256] = {};
    DWORD n = GetEnvironmentVariableW(name, value, ARRAYSIZE(value));
    return n && n < ARRAYSIZE(value) ? std::wstring(value, n) : L"";
}

static bool ValidTarget(const std::wstring& user, const std::wstring& host, const std::wstring& port)
{
    if (user.empty() || user.size() > 31 || user.find_first_not_of(L"abcdefghijklmnopqrstuvwxyz0123456789_-") != std::wstring::npos ||
        !(user[0] == L'_' || (user[0] >= L'a' && user[0] <= L'z'))) return false;
    unsigned a, b, c, d;
    wchar_t rest;
    if (swscanf_s(host.c_str(), L"%u.%u.%u.%u%lc", &a, &b, &c, &d, &rest, 1U) != 4 ||
        a > 255 || b > 255 || c > 255 || d > 255) return false;
    if (host != std::to_wstring(a) + L"." + std::to_wstring(b) + L"." + std::to_wstring(c) + L"." + std::to_wstring(d))
        return false;
    bool local = a == 10 || (a == 172 && b >= 16 && b <= 31) || (a == 192 && b == 168) || host == L"127.0.0.1";
    return local && !port.empty() && port.size() <= 5 && port[0] != L'0' &&
           port.find_first_not_of(L"0123456789") == std::wstring::npos && std::wcstoul(port.c_str(), nullptr, 10) <= 65535;
}

// The installer uses a direct IPv4 connection. Check the displayed port against
// the SSH process's connected peer before opening any credential dialog.
static bool MatchesPeer(HANDLE ssh, const std::wstring& host, const std::wstring& port)
{
    IN_ADDR address = {};
    if (InetPtonW(AF_INET, host.c_str(), &address) != 1) return false;
    const DWORD pid = GetProcessId(ssh);
    const unsigned long number = std::wcstoul(port.c_str(), nullptr, 10);
    DWORD size = 0;
    std::vector<BYTE> buffer;
    for (int attempt = 0; attempt < 3; ++attempt) {
        DWORD rc = GetExtendedTcpTable(buffer.empty() ? nullptr : buffer.data(), &size, FALSE, AF_INET,
                                       TCP_TABLE_OWNER_PID_CONNECTIONS, 0);
        if (rc == ERROR_INSUFFICIENT_BUFFER) {
            buffer.resize(size);
            continue;
        }
        if (rc != NO_ERROR || buffer.empty()) return false;
        auto table = reinterpret_cast<const MIB_TCPTABLE_OWNER_PID*>(buffer.data());
        unsigned matched = 0;
        for (DWORD i = 0; i < table->dwNumEntries; ++i) {
            const auto& row = table->table[i];
            if (row.dwOwningPid != pid || row.dwState != MIB_TCP_STATE_ESTAB) continue;
            if (row.dwRemoteAddr != address.S_un.S_addr || ntohs(static_cast<u_short>(row.dwRemotePort)) != number)
                return false;
            ++matched;
        }
        return matched == 1;
    }
    return false;
}

static bool Prompt(HANDLE output, const std::wstring& account, const std::wstring& port)
{
    const std::wstring endpoint = account + L":" + port;
    const std::wstring caption = L"Redimo Nexus – SSH – " + endpoint;
    const std::wstring target = L"Redimo Nexus SSH/" + account + L":" + port;
    const std::wstring instruction = L"Pripojenie k Ubuntu cez SSH.\n" + endpoint +
        L"\nZadajte heslo uvedeného účtu na serveri. Zrušením ukončíte toto pripojenie.";
    CREDUI_INFOW ui = {};
    ui.cbSize = sizeof(ui);
    ui.pszCaptionText = caption.c_str();
    ui.pszMessageText = instruction.c_str();
    wchar_t name[CREDUI_MAX_USERNAME_LENGTH + 1] = {};
    wcscpy_s(name, account.c_str());
    wchar_t password[CREDUI_MAX_PASSWORD_LENGTH + 1] = {};
    char utf8[1024] = {}; // readpass.c uses a 1024-byte buffer including the terminator.
    DWORD rc = CredUIPromptForCredentialsW(&ui, target.c_str(), nullptr, 0, name, ARRAYSIZE(name),
        password, ARRAYSIZE(password), nullptr, CREDUI_FLAGS_GENERIC_CREDENTIALS | CREDUI_FLAGS_KEEP_USERNAME |
        CREDUI_FLAGS_ALWAYS_SHOW_UI | CREDUI_FLAGS_DO_NOT_PERSIST);
    bool ok = false;
    if (rc == NO_ERROR && password[0] && !wcspbrk(password, L"\r\n")) {
        int n = WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, password, static_cast<int>(wcslen(password)),
                                    utf8, sizeof(utf8) - 2, nullptr, nullptr);
        if (n > 0) {
            utf8[n] = '\n';
            DWORD count = 0, size = static_cast<DWORD>(n + 1);
            ok = WriteFile(output, utf8, size, &count, nullptr) && count == size;
        }
    }
    SecureZeroMemory(password, sizeof(password));
    SecureZeroMemory(utf8, sizeof(utf8));
    return ok;
}

int WINAPI wWinMain(HINSTANCE, HINSTANCE, PWSTR, int)
{
    HANDLE output = GetStdHandle(STD_OUTPUT_HANDLE);
    HANDLE ssh = SystemSshForPipe(output);
    if (!ssh) return 1;
    const auto user = Setting(L"NEXUS_SSH_USER"), host = Setting(L"NEXUS_SSH_ADDRESS"), port = Setting(L"NEXUS_SSH_PORT");
    const auto account = user + L"@" + host;
    int argc = 0;
    auto argv = CommandLineToArgvW(GetCommandLineW(), &argc);
    std::wstring prompt = argv && argc == 2 ? argv[1] : L"";
    if (argv) LocalFree(argv);
    while (!prompt.empty() && prompt.back() == L' ') prompt.pop_back();
    // OpenSSH displays the pinned HostKeyAlias in its password prompt. The
    // displayed numeric destination still comes from the verified TCP peer.
    const bool passwordPrompt = prompt == account + L"'s password:" ||
                                prompt == user + L"@nexus-install-target's password:";
    bool valid = ValidTarget(user, host, port) && Setting(L"SSH_ASKPASS_REQUIRE") == L"force" &&
                 Setting(L"SSH_ASKPASS_PROMPT").empty() && passwordPrompt &&
                 MatchesPeer(ssh, host, port);
    bool ok = valid && Prompt(output, account, port);
    // OpenSSH can otherwise turn a cancelled or rejected prompt into an empty password attempt.
    if (!ok && TerminateProcess(ssh, ERROR_CANCELLED)) WaitForSingleObject(ssh, 2000);
    CloseHandle(ssh);
    return ok ? 0 : 1;
}
