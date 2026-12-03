// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Net;
using System.Net.Security;
using System.Net.Sockets;
using System.Security.Authentication;
using System.Security.Cryptography;
using System.Security.Cryptography.X509Certificates;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;

public sealed class NexusLanRelay : IDisposable {
    readonly HttpListener server = new HttpListener();
    readonly SemaphoreSlim capacity = new SemaphoreSlim(20);
    readonly object gate = new object();
    readonly Dictionary<string, Seat> seats = new Dictionary<string, Seat>();
    Thread worker;
    readonly string root, host, cookie;
    readonly Seat nativeProfile;
    public string Origin { get; private set; }

    sealed class Seat {
        public readonly IPAddress Ip;
        public readonly string Pin;
        public DateTime Used;
        public readonly HashSet<string> Issued = new HashSet<string>();
        public Seat(IPAddress ip, string pin) { Ip=ip; Pin=pin; Used=DateTime.UtcNow; }
    }

    public NexusLanRelay(string directory, int port) : this(directory,port,null) {}
    public NexusLanRelay(string directory, int port, string trustedProfile) {
        if(!string.IsNullOrEmpty(trustedProfile)) {
            nativeProfile=ParseProfile(trustedProfile);
            if(nativeProfile==null)throw new ArgumentException("Invalid native profile");
        }
        root=Path.GetFullPath(directory);
        if (port==0) {
            var probe=new TcpListener(IPAddress.Loopback,0);
            probe.Start();
            try { port=((IPEndPoint)probe.LocalEndpoint).Port; } finally { probe.Stop(); }
        }
        if(port<1024 || port>65535) throw new ArgumentOutOfRangeException("port");
        host="127.0.0.1:"+port; Origin="http://"+host; cookie="NexusLan"+port;
        server.Prefixes.Add(Origin+"/");
        server.Start();
    }

    public void Start() {
        worker=new Thread(delegate() {
            try { Run(); }
            catch(HttpListenerException) { }
            catch(ObjectDisposedException) { }
        });
        worker.IsBackground=true;
        worker.Start();
    }

    public bool Running { get { return worker!=null && worker.IsAlive; } }

    public void Run() {
        while(server.IsListening) {
            var context=server.GetContext();
            if(!capacity.Wait(0)) { Error(context,503,"Spúšťač je zaneprázdnený."); continue; }
            ThreadPool.QueueUserWorkItem(delegate {
                try { Handle(context); }
                catch(Exception) { try { Error(context,502,"Spojenie so serverom sa nepodarilo dokončiť. Skontroluj adresu a odtlačok na konzole servera."); } catch(Exception) {} }
                finally { try { context.Response.Close(); } catch(Exception) {} capacity.Release(); }
            });
        }
    }

    static void Error(HttpListenerContext c,int code,string message) {
        byte[] bytes=Encoding.UTF8.GetBytes(message);
        c.Response.StatusCode=code; c.Response.ContentType="text/plain; charset=utf-8";
        c.Response.Headers["Cache-Control"]="no-store";
        c.Response.ContentLength64=bytes.Length;
        c.Response.OutputStream.Write(bytes,0,bytes.Length);
        c.Response.Close();
    }

    static readonly HashSet<string> Assets=new HashSet<string>((
        "LAN.html START.html START-PC.html START-VM.html KLUCE.html VAULT.html VECTOR.html guide-source.html "
        +"guide-studio.css start-guide.css guide-controls.js guide-scene.js guide-scene-offline.js link-navigation.js theme-init.js "
        +"opticka-scena.js site-tilt.js site-motion.js site-light.js site-music.js ziva-hudba.js sklo-svetlo.js "
        +"opticke-vlakna-lesk.webp opticke-vlakna-svetle-lesk.webp opticke-vlakna-svetle-v3.webp opticke-vlakna-v3.webp "
        +"redimo-znak.webp redimo-nazov-svetly.svg redimo-nazov-tmavy.svg opticky-znak-kontrast.svg opticke-pasmo.svg "
        +"kurzor-sklo-akcia.svg kurzor-sklo.svg instrument-sans-latin.woff2 instrument-sans-latin-italic.woff2 "
        +"sosovka-den-tien.webp sosovka-den.webp sosovka-mala-den-tien.webp sosovka-mala-den.webp "
        +"sosovka-mala-noc-tien.webp sosovka-mala-noc.webp sosovka-noc-tien.webp sosovka-noc.webp "
        +"svetlo-mapy-svetly.webp svetlo-mapy-tmavy.webp svetlo-pozadie-svetly.webp svetlo-pozadie-tmavy.webp "
        +"svetlo-tien-svetly.webp svetlo-tien-tmavy.webp vlakna-pokracovanie-svetle.webp vlakna-pokracovanie-tmave.webp "
        +"harfa-banka-v1.json harfa-banka-v1.mp3 klavir-banka-v1.json klavir-banka-v1.mp3 ticho-v1.wav").Split(' '));
    static string Mime(string name) {
        switch(Path.GetExtension(name)) {
            case ".html":return "text/html; charset=utf-8"; case ".js":return "text/javascript; charset=utf-8";
            case ".css":return "text/css; charset=utf-8"; case ".json":return "application/json";
            case ".svg":return "image/svg+xml"; case ".webp":return "image/webp"; case ".woff2":return "font/woff2";
            case ".mp3":return "audio/mpeg"; case ".wav":return "audio/wav"; default:return "application/octet-stream";
        }
    }

    void Handle(HttpListenerContext c) {
        var r=c.Request; string path=r.RawUrl, method=r.HttpMethod;
        if(!IPAddress.IsLoopback(r.RemoteEndPoint.Address) || r.Headers["Host"]!=host ||
           (r.Headers["Origin"]!=null && r.Headers["Origin"]!=Origin) ||
           (method=="POST" && r.Headers["Origin"]!=Origin)) { Error(c,403,"Neoverený pôvod požiadavky."); return; }
        if(method!="GET" && method!="POST") { Error(c,405,"Nepodporovaná metóda."); return; }
        if(!SafePath(path)) { Error(c,400,"Neplatná cesta."); return; }
        c.Response.Headers["Cache-Control"]="no-store"; c.Response.Headers["X-Content-Type-Options"]="nosniff";
        c.Response.Headers["Referrer-Policy"]="no-referrer";
        Seat seat=null;
        var binding=r.Cookies[cookie];
        lock(gate) {
            var expired=new List<string>();
            foreach(var pair in seats) if(pair.Value.Used.AddHours(8)<DateTime.UtcNow) expired.Add(pair.Key);
            foreach(string k in expired) seats.Remove(k);
            if(binding!=null && seats.TryGetValue(binding.Value,out seat)) seat.Used=DateTime.UtcNow;
        }
        if(method=="GET" && path=="/_nexus/installed.js") {
            string js="(()=>{if(location.hash || top!==self)return;const f=document.createElement('form');"+
                      "f.action='/_nexus/use-installed';f.method='post';document.body.appendChild(f);f.requestSubmit();})();";
            byte[] data=Encoding.UTF8.GetBytes(js);
            c.Response.ContentType="text/javascript; charset=utf-8"; c.Response.ContentLength64=data.Length;
            c.Response.OutputStream.Write(data,0,data.Length); return;
        }
        if(method=="GET" && path=="/_nexus/installed") {
            bool direct=r.Headers["Sec-Fetch-Site"]=="none" && r.Headers["Sec-Fetch-Mode"]=="navigate"
                && r.Headers["Sec-Fetch-Dest"]=="document" && r.UrlReferrer==null;
            string html=File.ReadAllText(Path.Combine(root,"LAN.html")).Replace("<head>","<head><base href='/_nexus/local/'>");
            if(nativeProfile!=null && direct)
                html=html.Replace("</body>","<script src='/_nexus/installed.js'></script></body>");
            byte[] data=Encoding.UTF8.GetBytes(html);
            c.Response.Headers["Referrer-Policy"]="same-origin";
            c.Response.Headers["Content-Security-Policy"]="default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; media-src 'self'; connect-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'self'";
            c.Response.ContentType="text/html; charset=utf-8"; c.Response.ContentLength64=data.Length;
            c.Response.OutputStream.Write(data,0,data.Length); return;
        }
        if(method=="GET" && path=="/_nexus/reconnect") {
            if(seat==null) { RedirectHome(c); return; }
            Recovery(c,200); return;
        }
        if(method=="POST" && path=="/_nexus/disconnect") {
            if(seat==null || r.ContentLength64!=0) { Error(c,403,"Profil už nie je aktívny."); return; }
            lock(gate) seats.Remove(binding.Value);
            lock(seat.Issued) seat.Issued.Clear();
            c.Response.AddHeader("Set-Cookie",cookie+"=; Path=/; Max-Age=0; HttpOnly; SameSite=Strict");
            c.Response.Headers["Clear-Site-Data"]="\"storage\", \"cache\"";
            RedirectHome(c); return;
        }
        const string localAssets="/_nexus/local/";
        bool local=path.StartsWith(localAssets,StringComparison.Ordinal);
        if((path=="/connect" || path=="/_nexus/use-installed") && method=="POST") {
            if(seat!=null && path=="/connect") { Error(c,409,"Tento prehliadač už má vybraný server."); return; }
            Connect(c,seat); return;
        }
        if(seat==null || local) {
            string name=path.Split('?')[0].Substring(local ? localAssets.Length : 1);
            if(name=="") name="LAN.html";
            if(method!="GET" || !Assets.Contains(name) || !File.Exists(Path.Combine(root,name))) { Error(c,404,"Vyber pripojenie na úvodnej stránke."); return; }
            // Chrome masks a form POST Origin under no-referrer. same-origin
            // retains the browser proof locally and sends nothing off-origin.
            c.Response.Headers["Referrer-Policy"]="same-origin";
            c.Response.ContentType=Mime(name);
            c.Response.Headers["Content-Security-Policy"]="default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; media-src 'self'; connect-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'";
            using(var f=File.OpenRead(Path.Combine(root,name))) { c.Response.ContentLength64=f.Length; f.CopyTo(c.Response.OutputStream); }
            return;
        }
        try { Relay(c,seat); }
        catch(WebException) {
            c.Response.Headers["X-Nexus-Reconnect"]="1";
            if(method=="GET" && (path=="/" || r.Headers["Sec-Fetch-Dest"]=="document")) Recovery(c,502);
            else Error(c,502,"Spojenie už nie je overené. Otvor nastavenie pripojenia v tomto prehliadači.");
        }
    }

    static void RedirectHome(HttpListenerContext c) {
        c.Response.StatusCode=303; c.Response.RedirectLocation="/"; c.Response.ContentLength64=0;
    }

    void Recovery(HttpListenerContext c,int status) {
        // Keep the release's actual shell; local assets remain available while TLS is unavailable.
        string template=File.ReadAllText(Path.Combine(root,"LAN.html"));
        string content="<h1><span class='rd-kristal'>Obnoviť spojenie s Nexusom</span></h1>"
            +"<p>Ak sa zmenil certifikát alebo server, over aktuálny spojovací údaj na dôveryhodnej konzole servera. Ak ide o výpadok siete, môžeš znova skúsiť pôvodné spojenie.</p>"
            +"<p><a href='/'>Skúsiť pôvodné spojenie</a></p>"
            +"<form method='post' action='/_nexus/disconnect'><button type='submit' class='rd-btn'>Odpojiť tento prehliadač a zadať nový údaj</button></form>";
        int article=template.IndexOf("<article ",StringComparison.Ordinal);
        int start=article<0 ? -1 : template.IndexOf('>',article);
        int end=template.IndexOf("</article>",StringComparison.Ordinal);
        if(start<0 || end<=start)throw new InvalidDataException();
        LocalPage(c,status,template.Substring(0,start+1)+content+template.Substring(end));
    }

    static void LocalPage(HttpListenerContext c,int status,string template) {
        string html=template.Replace("<head>","<head><base href='/_nexus/local/'>");
        byte[] bytes=Encoding.UTF8.GetBytes(html);
        c.Response.StatusCode=status; c.Response.ContentType="text/html; charset=utf-8";
        c.Response.Headers["Referrer-Policy"]="same-origin";
        c.Response.Headers["Content-Security-Policy"]="default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; media-src 'self'; connect-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'self'";
        c.Response.ContentLength64=bytes.Length;
        c.Response.OutputStream.Write(bytes,0,bytes.Length);
    }

    static bool SafePath(string path) {
        if(path==null || path.Length>4096 || !Regex.IsMatch(path,@"^/[a-zA-Z0-9._/-]*(?:\?[a-zA-Z0-9%&=+_.,:/-]*)?\z")) return false;
        string stem=path.Split('?')[0];
        return !stem.Contains("//") && !Regex.IsMatch(stem,@"(?:^|/)\.{1,2}(?:/|$)");
    }

    static byte[] ReadBody(HttpListenerRequest r,int max) {
        long n=r.ContentLength64;
        if(n<0 || n>max) return null;
        byte[] body=new byte[(int)n]; int i=0;
        while(i<body.Length) { int got=r.InputStream.Read(body,i,body.Length-i); if(got==0) throw new EndOfStreamException(); i+=got; }
        return body;
    }

    static Seat ParseProfile(string profile) {
        if(profile==null || profile.Length>128)return null;
        var match=Regex.Match(profile,@"^https://([0-9.]+):8443/#sha256=([a-fA-F0-9]{64})\z");
        IPAddress ip;
        if(!match.Success || !IPAddress.TryParse(match.Groups[1].Value,out ip) ||
           ip.ToString()!=match.Groups[1].Value || ip.AddressFamily!=AddressFamily.InterNetwork)return null;
        var b=ip.GetAddressBytes();
        if(!(b[0]==10 || (b[0]==172 && b[1]>=16 && b[1]<=31) || (b[0]==192 && b[1]==168)))return null;
        return new Seat(ip,match.Groups[2].Value.ToLowerInvariant());
    }

    public static bool ValidPublicProfile(string value) { return ParseProfile(value)!=null; }

    void Connect(HttpListenerContext c, Seat existing) {
        var r=c.Request;
        if((r.ContentType??"").Split(';')[0]!="application/x-www-form-urlencoded") { Error(c,415,"Neplatný formát profilu."); return; }
        Seat seat;
        if(r.RawUrl=="/_nexus/use-installed") {
            if(nativeProfile==null || r.ContentLength64!=0) { Error(c,403,"Spúšťač nepriradil tomuto vstupu overený profil."); return; }
            // Only the native constructor can supply a destination for automatic entry.
            // Each browser still gets independent session bindings.
            seat=new Seat(nativeProfile.Ip,nativeProfile.Pin);
        } else {
            byte[] input=ReadBody(r,512);
            if(input==null) { Error(c,413,"Príliš dlhý profil."); return; }
            string body=Encoding.ASCII.GetString(input);
            if(!body.StartsWith("profile=",StringComparison.Ordinal) || body.Contains("&")) { Error(c,400,"Neplatný profil."); return; }
            seat=ParseProfile(WebUtility.UrlDecode(body.Substring(8)));
            if(seat==null) { Error(c,400,"Zadaj súkromnú adresu a odtlačok z konzoly servera."); return; }
        }
        if(existing!=null) {
            if(existing.Ip.Equals(seat.Ip) && existing.Pin==seat.Pin) { RedirectHome(c); return; }
            Error(c,409,"Tento prehliadač už má na tomto porte vybraný iný profil. Pôvodný profil zostal aktívny. Pre druhý server spusti Nexus na inom lokálnom porte."); return;
        }
        try {
            var check=Upstream(seat,"/browser/status","GET");
            using(var response=(HttpWebResponse)check.GetResponse()) {
                if(response.StatusCode!=HttpStatusCode.OK || !(response.ContentType??"").StartsWith("application/json",StringComparison.OrdinalIgnoreCase)) throw new InvalidDataException();
            }
        } catch(Exception) {
            string template=File.ReadAllText(Path.Combine(root,"LAN.html"));
            string notice="<p role='alert'>Spojenie sa nepodarilo overiť. Skontroluj adresu a aktuálny odtlačok certifikátu na dôveryhodnej konzole Ubuntu. Potom vlož celý spojovací údaj znova.</p>";
            LocalPage(c,502,template.Replace("<details id=\"lan-entry\">",notice+"<details id=\"lan-entry\" open>"));
            return;
        }
        byte[] random=new byte[32]; using(var rng=RandomNumberGenerator.Create())rng.GetBytes(random);
        string id=BitConverter.ToString(random).Replace("-","");
        lock(gate) { if(seats.Count>=64) { Error(c,503,"Spúšťač je zaneprázdnený."); return; } seats.Add(id,seat); }
        c.Response.AddHeader("Set-Cookie",cookie+"="+id+"; Path=/; HttpOnly; SameSite=Strict");
        c.Response.Headers["Clear-Site-Data"]="\"storage\", \"cache\"";
        c.Response.StatusCode=303; c.Response.RedirectLocation="/"; c.Response.ContentLength64=0;
    }

    static bool ExactIpSan(X509Certificate2 certificate,IPAddress ip) {
        foreach(X509Extension e in certificate.Extensions) if(e.Oid.Value=="2.5.29.17") {
            byte[] d=e.RawData; int i=0;
            if(d.Length<2 || d[i++]!=48) return false;
            int len=Length(d,ref i);
            if(len<0 || len!=d.Length-i) return false;
            while(i<d.Length) {
                int tag=d[i++]; int n=Length(d,ref i);
                if(n<0 || n>d.Length-i) return false;
                if(tag==135 && n==4 && new IPAddress(new byte[]{d[i],d[i+1],d[i+2],d[i+3]}).Equals(ip)) return true;
                i+=n;
            }
        }
        return false;
    }

    static int Length(byte[] data,ref int i) {
        if(i>=data.Length)return -1;
        int n=data[i++]; if(n<128)return n;
        int count=n&127; if(count<1 || count>3 || count>data.Length-i)return -1;
        n=0; while(count-->0)n=n*256+data[i++]; return n;
    }

    static HttpWebRequest Upstream(Seat seat,string path,string method) {
        var req=(HttpWebRequest)WebRequest.Create("https://"+seat.Ip+":8443"+path);
        req.Method=method; req.Proxy=null; req.AllowAutoRedirect=false; req.UseDefaultCredentials=false;
        req.KeepAlive=false; req.ConnectionGroupName=seat.Pin; req.AllowWriteStreamBuffering=false;
        req.Timeout=100000; req.ReadWriteTimeout=95000;
        req.ServerCertificateValidationCallback=delegate(object _,X509Certificate cert,X509Chain chain,SslPolicyErrors errors) {
            if(cert==null)return false;
            using(var parsed=new X509Certificate2(cert)) using(var hash=SHA256.Create()) {
                DateTime now=DateTime.UtcNow;
                string digest=BitConverter.ToString(hash.ComputeHash(parsed.RawData)).Replace("-","").ToLowerInvariant();
                if(digest!=seat.Pin || now<parsed.NotBefore.ToUniversalTime() || now>parsed.NotAfter.ToUniversalTime() || !ExactIpSan(parsed,seat.Ip))return false;
                foreach(var extension in parsed.Extensions) {
                    var usage=extension as X509EnhancedKeyUsageExtension;
                    if(usage!=null) {
                        bool allowed=false;
                        foreach(var oid in usage.EnhancedKeyUsages) if(oid.Value=="1.3.6.1.5.5.7.3.1" || oid.Value=="2.5.29.37.0") allowed=true;
                        if(!allowed)return false;
                    }
                }
                return true;
            }
        };
        return req;
    }

    static string SessionHash(string token) {
        using(var sha=SHA256.Create())return Convert.ToBase64String(sha.ComputeHash(Encoding.ASCII.GetBytes(token)));
    }

    void Relay(HttpListenerContext c,Seat seat) {
        var r=c.Request; var req=Upstream(seat,r.RawUrl,r.HttpMethod);
        try {
            string key=r.Headers["X-Nexus-Key"];
            if(!string.IsNullOrEmpty(key)) {
                if(key.Length>256 || !Regex.IsMatch(key,@"^[A-Za-z0-9_-]+\z")) { Error(c,400,"Neplatná relácia."); return; }
                lock(seat.Issued) {
                    if(!seat.Issued.Contains(SessionHash(key))) { Error(c,403,"Táto relácia nepatrí k vybranému serveru. Otvor nové párovanie."); return; }
                }
                req.Headers["X-Nexus-Key"]=key;
            }
            if(r.HttpMethod=="POST") {
                bool login=r.RawUrl=="/browser/login";
                byte[] body=ReadBody(r,login ? 8192 : 1600000);
                if(body==null) { Error(c,413,"Neplatná veľkosť požiadavky."); return; }
                req.Headers["Origin"]="https://"+seat.Ip+":8443";
                req.ContentType=r.ContentType; req.ContentLength=body.Length;
                try {
                    if(body.Length>0)using(var output=req.GetRequestStream())output.Write(body,0,body.Length);
                } finally { if(login) Array.Clear(body,0,body.Length); }
            }
            HttpWebResponse response;
            try { response=(HttpWebResponse)req.GetResponse(); }
            catch(WebException e) { response=e.Response as HttpWebResponse; if(response==null)throw; }
            using(response) {
                int status=(int)response.StatusCode;
                if(status>=300 && status<400) { Error(c,502,"Server vrátil nepovolené presmerovanie."); return; }
                c.Response.StatusCode=status; c.Response.ContentType=response.ContentType;
                foreach(string h in new[]{"Content-Security-Policy","Content-Disposition","Content-Language"})
                    if(response.Headers[h]!=null)c.Response.Headers[h]=response.Headers[h];
                long len=response.ContentLength;
                if(len>67108864)throw new InvalidDataException();
                if(r.HttpMethod=="POST" && (r.RawUrl=="/browser/pair" || r.RawUrl=="/browser/login" || r.RawUrl=="/browser/device/claim") && status==200) {
                    if(len<=0 || len>4096)throw new InvalidDataException();
                    byte[] data=new byte[(int)len]; int count=0;
                    using(var body=response.GetResponseStream()) {
                        while(count<data.Length) { int got=body.Read(data,count,data.Length-count); if(got==0)throw new EndOfStreamException(); count+=got; }
                    }
                    if(r.RawUrl=="/browser/device/claim" && Regex.IsMatch(Encoding.UTF8.GetString(data),
                          @"^\s*\{\s*""state""\s*:\s*""approved""\s*\}\s*\z")) {
                        c.Response.ContentLength64=len;
                        c.Response.OutputStream.Write(data,0,data.Length);
                        return;
                    }
                    var result=Regex.Match(Encoding.UTF8.GetString(data),@"^\s*\{\s*""session""\s*:\s*""([A-Za-z0-9_-]{43})""\s*\}\s*\z");
                    if(!result.Success)throw new InvalidDataException();
                    lock(seat.Issued) {
                        if(seat.Issued.Count>=64)throw new InvalidDataException();
                        seat.Issued.Add(SessionHash(result.Groups[1].Value));
                    }
                    c.Response.ContentLength64=len;
                    c.Response.OutputStream.Write(data,0,data.Length);
                    return;
                }
                if(len>=0)c.Response.ContentLength64=len; else c.Response.SendChunked=true;
                using(var stream=response.GetResponseStream()) {
                    byte[] buf=new byte[32768]; int read; long total=0;
                    while((read=stream.Read(buf,0,buf.Length))>0) {
                        total+=read; if(total>67108864)throw new InvalidDataException();
                        c.Response.OutputStream.Write(buf,0,read);
                    }
                }
            }
        } finally { req.Abort(); }
    }

    public void Dispose() { server.Close(); }
}
