// SPDX-License-Identifier: AGPL-3.0-only
// Windows Credential UI for the owner's separately requested Ubuntu sudo approval.
using System;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;

public static class NexusSudoDialog {
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    private struct CredUI {
        internal int size;
        internal IntPtr parent;
        [MarshalAs(UnmanagedType.LPWStr)] internal string message;
        [MarshalAs(UnmanagedType.LPWStr)] internal string caption;
        internal IntPtr banner;
    }

    [DllImport("credui.dll", CharSet = CharSet.Unicode, ExactSpelling = true)]
    private static extern int CredUIPromptForCredentialsW(ref CredUI info, string target,
        IntPtr reserved, int previousError, StringBuilder user, int userSize,
        IntPtr password, int passwordSize, IntPtr save, int flags);

    // This method returns a decision only. The password stays in memory for the
    // duration of one write to this already authenticated ssh child's sudo stdin.
    public static bool Confirm(Process connection, string account, string address, int port, string operation) {
        string action;
        switch (operation) {
            case "approve": action = "Schváliť vybranú kartu prehliadača"; break;
            case "profile": action = "Overiť adresu a certifikát nainštalovaného Nexusu"; break;
            case "install": action = "Nainštalovať overený balík Redimo Nexus"; break;
            default: throw new ArgumentException("Unknown approval");
        }
        IPAddress peer;
        if (!Regex.IsMatch(account, @"\A[a-z_][a-z0-9_-]{0,30}\z") || account == "root" ||
            !IPAddress.TryParse(address, out peer) || peer.AddressFamily != System.Net.Sockets.AddressFamily.InterNetwork ||
            peer.ToString() != address || port < 1 || port > 65535)
            throw new ArgumentException("Invalid Ubuntu destination");
        var expected = Path.Combine(Environment.SystemDirectory, @"OpenSSH\ssh.exe");
        if (connection.HasExited || !connection.StartInfo.RedirectStandardInput ||
            !String.Equals(connection.MainModule.FileName, expected, StringComparison.OrdinalIgnoreCase))
            throw new InvalidOperationException("The selected OpenSSH connection is unavailable");

        string endpoint = account + "@" + address + ":" + port;
        var info = new CredUI();
        info.size = Marshal.SizeOf(typeof(CredUI));
        info.caption = "Redimo Nexus · Potvrdenie správcu Ubuntu";
        info.message = action + "\n" + endpoint + "\nUbuntu žiada heslo tohto účtu pre sudo.";
        var user = new StringBuilder(account, 514);
        const int chars = 257;
        var password = Marshal.AllocHGlobal(chars * 2);
        var data = new char[chars];
        var encoded = new byte[chars * 4 + 1];
        try {
            for (int j = 0; j < chars; j++) Marshal.WriteInt16(password, j*2, 0);
            const int generic = 0x40000, keepUser = 0x100000, show = 0x80, noPersistence = 2;
            int result = CredUIPromptForCredentialsW(ref info, "Redimo Nexus Ubuntu sudo/" + endpoint,
                IntPtr.Zero, 0, user, user.Capacity, password, chars, IntPtr.Zero,
                generic | keepUser | show | noPersistence);
            if (result == 1223) return false;
            if (result != 0 || !String.Equals(user.ToString(), account, StringComparison.Ordinal))
                throw new InvalidOperationException("Ubuntu approval unavailable");
            int count = 0;
            while (count < chars && Marshal.ReadInt16(password, count*2) != 0) count++;
            if (count == 0 || count == chars) return false;
            Marshal.Copy(password, data, 0, count);
            for (int i = 0; i < count; i++) if (data[i] == '\r' || data[i] == '\n') return false;
            int bytes = new UTF8Encoding(false, true).GetBytes(data, 0, count, encoded, 0);
            encoded[bytes++] = 10;
            var input = connection.StandardInput.BaseStream;
            input.Write(encoded, 0, bytes);
            input.Flush();
            return true;
        } finally {
            Array.Clear(data, 0, data.Length);
            Array.Clear(encoded, 0, encoded.Length);
            for (int j = 0; j < chars; j++) Marshal.WriteInt16(password, j*2, 0);
            Marshal.FreeHGlobal(password);
            connection.StandardInput.Close();
        }
    }
}
