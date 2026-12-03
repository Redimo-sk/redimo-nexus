// SPDX-License-Identifier: AGPL-3.0-only
using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Windows.Forms;

// The output from the owner's authenticated OpenSSH PTY remains inside this viewer.
public static class NexusPrivatePairCode {
    private const int CodeLength = 26;
    private static readonly byte[] Prefix = Encoding.UTF8.GetBytes(
        "Nexus · Do poľa Jednorazový párovací kód v prehliadači zadajte (platí 5 minút): ");

    [DllImport("user32.dll")] private static extern bool SetWindowDisplayAffinity(IntPtr hwnd, uint affinity);
    [DllImport("gdi32.dll", CharSet = CharSet.Unicode)]
    private static extern bool TextOutW(IntPtr dc, int x, int y, IntPtr value, int length);
    [DllImport("gdi32.dll")] private static extern IntPtr SelectObject(IntPtr dc, IntPtr value);
    [DllImport("gdi32.dll")] private static extern bool DeleteObject(IntPtr value);

    [DllImport("gdi32.dll")] private static extern int SetBkMode(IntPtr dc,int mode);
    [DllImport("gdi32.dll")] private static extern int SetTextColor(IntPtr dc,int color);

    private sealed class CodeView : Control {
        internal char[] Value;
        private Font glyphFont;
        internal CodeView() {
            Name="NexusPrivateCode";
            AccessibleName="Jednorazový párovací kód";
            AutoSize=true;
            SetStyle(ControlStyles.Selectable,true);
            TabStop=true;
            Anchor=AnchorStyles.Left;
            UpdateGlyphFont();
        }
        private void UpdateGlyphFont() {
            Font updated=new Font(FontFamily.GenericMonospace,Font.SizeInPoints*1.35f,FontStyle.Bold);
            if(glyphFont!=null) glyphFont.Dispose();
            glyphFont=updated;
        }
        protected override void OnFontChanged(EventArgs e) {
            UpdateGlyphFont();
            base.OnFontChanged(e);
            if(Parent!=null) Parent.PerformLayout();
            Invalidate();
        }
        private Size Cell {
            get {
                return TextRenderer.MeasureText("W",glyphFont,Size.Empty,
                    TextFormatFlags.NoPadding | TextFormatFlags.NoPrefix | TextFormatFlags.SingleLine);
            }
        }
        public override Size GetPreferredSize(Size proposed) {
            Size cell=Cell;
            int width=MaximumSize.Width>0?MaximumSize.Width:CodeLength*cell.Width;
            if(proposed.Width>0) width=Math.Min(width,proposed.Width);
            int perLine=Math.Max(1,Math.Min(CodeLength,width/cell.Width));
            return new Size(perLine*cell.Width,((CodeLength+perLine-1)/perLine)*cell.Height);
        }
        protected override bool IsInputKey(Keys key) {
            switch(key & Keys.KeyCode) {
                case Keys.Up: case Keys.Down: case Keys.PageUp: case Keys.PageDown:
                case Keys.Home: case Keys.End: return true;
                default: return base.IsInputKey(key);
            }
        }
        protected override void OnKeyDown(KeyEventArgs e) {
            ScrollableControl viewport=null;
            for(Control p=Parent;p!=null;p=p.Parent)
                if(p.Name=="RedimoStudioViewport") {viewport=p as ScrollableControl;break;}
            if(viewport==null) {base.OnKeyDown(e);return;}
            int y=-viewport.AutoScrollPosition.Y;
            switch(e.KeyCode) {
                case Keys.Up: y-=Cell.Height;break;
                case Keys.Down: y+=Cell.Height;break;
                case Keys.PageUp: y-=viewport.ClientSize.Height;break;
                case Keys.PageDown: y+=viewport.ClientSize.Height;break;
                case Keys.Home: y=0;break;
                case Keys.End:
                    y+=viewport.PointToClient(PointToScreen(new Point(0,ClientSize.Height))).Y-viewport.ClientSize.Height;
                    break;
                default: base.OnKeyDown(e);return;
            }
            viewport.AutoScrollPosition=new Point(0,Math.Max(0,y));
            e.Handled=true;
        }
        protected override void OnPaint(PaintEventArgs e) {
            base.OnPaint(e);
            if(Value==null) return;
            Size cell=Cell;
            int perLine=Math.Max(1,ClientSize.Width/cell.Width);
            var handle=GCHandle.Alloc(Value,GCHandleType.Pinned);
            IntPtr dc=e.Graphics.GetHdc(),font=glyphFont.ToHfont(),previous=SelectObject(dc,font);
            try {
                SetBkMode(dc,1);
                SetTextColor(dc,ColorTranslator.ToWin32(ForeColor));
                for(int offset=0;offset<Value.Length;offset+=perLine)
                    TextOutW(dc,0,(offset/perLine)*cell.Height,IntPtr.Add(handle.AddrOfPinnedObject(),offset*2),
                        Math.Min(perLine,Value.Length-offset));
            } finally {SelectObject(dc,previous);DeleteObject(font);e.Graphics.ReleaseHdc(dc);handle.Free();}
        }
        protected override void Dispose(bool disposing) {
            if(disposing && glyphFont!=null) glyphFont.Dispose();
            Value=null;
            base.Dispose(disposing);
        }
    }

    private sealed class CodeForm : Form {
        private readonly Timer expiry=new Timer();
        internal CodeForm(char[] value,int remaining,Action<Form,TableLayoutPanel> shell) {
            Text="Nexus · Osobné párovanie";
            FormBorderStyle=FormBorderStyle.Sizable;
            MinimizeBox=false;
            ShowInTaskbar=false;
            var content=new TableLayoutPanel {AutoSize=true,ColumnCount=1,Padding=new Padding(16,12,16,12)};
            var note=new Label {Text="Zadajte tento kód do otvorenej karty Nexus. Píšte bez medzier.",
                AutoSize=true,MaximumSize=new Size(370,0),Margin=new Padding(0,0,0,8)};
            var view=new CodeView {Margin=new Padding(0,0,0,12)};
            var close=new Button {Text="Zavrieť",AutoSize=true,DialogResult=DialogResult.OK,Anchor=AnchorStyles.Left};
            content.Controls.Add(note,0,0);
            content.Controls.Add(view,0,1);
            content.Controls.Add(close,0,2);
            shell(this,content);
            // Scroll the shared header and body together. A wrapped large title
            // can otherwise occupy the entire working area on short displays.
            var viewport=(Panel)content.Parent;
            var header=(FlowLayoutPanel)Controls.Find("RedimoStudioTitle",true)[0].Parent;
            var stack=new TableLayoutPanel {AutoSize=true, AutoSizeMode=AutoSizeMode.GrowAndShrink,
                ColumnCount=1, Margin=Padding.Empty, Padding=Padding.Empty};
            viewport.SuspendLayout();
            header.Dock=DockStyle.None;
            header.AutoSize=false;
            header.Anchor=AnchorStyles.Left;
            stack.Controls.Add(header,0,0);
            stack.Controls.Add(content,0,1);
            viewport.Controls.Add(stack);
            EventHandler reflow=delegate {
                int width=Math.Max(1,viewport.ClientSize.Width);
                header.Width=width;
                header.Height=header.GetPreferredSize(new Size(width,0)).Height;
            };
            viewport.ClientSizeChanged+=reflow;
            FontChanged+=reflow;
            viewport.ResumeLayout(true);
            reflow(this,EventArgs.Empty);
            view.Value=value;
            AcceptButton=close;
            CancelButton=close;
            ActiveControl=view;
            expiry.Interval=remaining;
            expiry.Tick+=delegate {Close();};
        }
        protected override void OnHandleCreated(EventArgs e) {
            base.OnHandleCreated(e);
            if (!SetWindowDisplayAffinity(Handle,0x11) && !SetWindowDisplayAffinity(Handle,1))
                throw new InvalidOperationException("Private display unavailable");
        }
        protected override void OnShown(EventArgs e) {base.OnShown(e);expiry.Start();}
        protected override void Dispose(bool disposing) {
            if(disposing) expiry.Dispose();
            base.Dispose(disposing);
        }
    }

    public static bool Display(Process child,Action<Form,TableLayoutPanel> shell) {
        byte[] raw=new byte[512];
        char[] code=new char[CodeLength];
        try {
            if (!Environment.UserInteractive || Process.GetCurrentProcess().SessionId==0) return false;
            Stream output=child.StandardOutput.BaseStream;
            Stopwatch elapsed=Stopwatch.StartNew();
            int size=0;
            while (size<raw.Length) {
                var pending=output.ReadAsync(raw,size,raw.Length-size);
                int timeout=240000-(int)elapsed.ElapsedMilliseconds;
                if (timeout<=0 || !pending.Wait(timeout)) {
                    // Drain/cancel the outstanding read before scrubbing its destination.
                    try {if (!child.HasExited) child.Kill();} finally {output.Dispose();}
                    try {pending.GetAwaiter().GetResult();} catch (IOException) {}
                    return false;
                }
                int count=pending.Result;
                if (count==0) break;
                size+=count;
            }
            if (size==raw.Length || !child.WaitForExit(3000) || child.ExitCode!=0) return false;
            if (size==0 || raw[--size]!=10) return false;
            if (size>0 && raw[size-1]==13) --size;
            if (size!=Prefix.Length+CodeLength) return false;
            for (int i=0;i<Prefix.Length;++i) if(raw[i]!=Prefix[i]) return false;
            for (int j=0;j<CodeLength;++j) {
                byte c=raw[Prefix.Length+j];
                if (!((c>=65 && c<=90)||(c>=50 && c<=55))) return false;
                code[j]=(char)c;
            }
            Array.Clear(raw,0,raw.Length);
            int remaining=300000-(int)elapsed.ElapsedMilliseconds;
            if(remaining<=0) return false;
            using (var form=new CodeForm(code,remaining,shell)) form.ShowDialog();
            return true;
        } catch {return false;}
        finally {Array.Clear(raw,0,raw.Length);Array.Clear(code,0,code.Length);}
    }
}
