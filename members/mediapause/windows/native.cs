// Native plumbing for mediapause on Windows: TCP in/out. PowerShell drives the
// state machine and the media calls; this part only exists because the listener
// needs a real thread.
using System;
using System.Collections.Concurrent;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Threading;

public class MP {
    // Events drain here; PowerShell polls. Keeps all decision logic in one place.
    public static BlockingCollection<string> Events = new BlockingCollection<string>();

    public static string Token = "";
    public static int Port = 8765;

    public static void StartServer() {
        Thread t = new Thread(delegate() {
            TcpListener l;
            try { l = new TcpListener(IPAddress.Any, Port); l.Start(); }
            catch (Exception e) { Events.Add("ERROR listen " + e.Message); return; }
            Events.Add("READY listen");
            while (true) {
                try {
                    using (TcpClient c = l.AcceptTcpClient()) {
                        c.ReceiveTimeout = 1000;
                        byte[] buf = new byte[256];
                        int n = c.GetStream().Read(buf, 0, buf.Length);
                        if (n <= 0) continue;
                        string[] parts = Encoding.UTF8.GetString(buf, 0, n).Trim().Split(' ');
                        // Listener is reachable on the LAN, not only Tailscale.
                        if (parts.Length != 2 || parts[0] != Token) { Events.Add("REJECTED"); continue; }
                        Events.Add("CMD " + parts[1]);
                    }
                } catch { }
            }
        });
        t.IsBackground = true; t.Start();
    }

    /// Fire-and-forget. A sleeping peer must never delay the local pause.
    public static void Send(string host, string cmd) {
        Thread t = new Thread(delegate() {
            try {
                using (TcpClient c = new TcpClient()) {
                    IAsyncResult ar = c.BeginConnect(host, Port, null, null);
                    if (!ar.AsyncWaitHandle.WaitOne(300)) return;
                    c.EndConnect(ar);
                    byte[] b = Encoding.UTF8.GetBytes(Token + " " + cmd + "\n");
                    c.GetStream().Write(b, 0, b.Length);
                    c.GetStream().Flush();
                    Thread.Sleep(50);
                }
            } catch { }
        });
        t.IsBackground = true; t.Start();
    }
}
