// SPDX-License-Identifier: AGPL-3.0-only
// Test with Ubuntu cockpit-system 314-1 unpacked systemd asset directory.
const assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),zlib=require('node:zlib');
const {chromium}=require('playwright');
const {execFileSync}=require('node:child_process');
const pkg=process.env.NEXUS_COCKPIT_SYSTEM_DIR;
if(!pkg)throw Error('Set NEXUS_COCKPIT_SYSTEM_DIR to unpacked Ubuntu cockpit-system 314-1 systemd directory.');
const root=path.resolve(__dirname,'../foundation');
const baseline=process.argv.includes('--baseline');
const source=name=>baseline ? execFileSync('git',['show','3ac761ec8bbd9830cea882ef805fd4bd595a95bb:foundation/'+name],{cwd:root}) : fs.readFileSync(path.join(root,name));
const script=source('terminal-appearance.js').toString('utf8');
const owner='http://localhost:33701',term='http://127.0.0.1:33702';
const link='https://claude.com/cai/oauth/authorize?'+new URLSearchParams({
  code:'true',client_id:'9d1c250a-e61b-44d9-88ed-5944d1962f5e',response_type:'code',
  redirect_uri:'https://platform.claude.com/oauth/code/callback',scope:'user:inference',
  code_challenge:'P'.repeat(43),code_challenge_method:'S256',state:'S'.repeat(43)
});
const meta='<meta name="nexus-parent-origin" content="'+owner+'">';
const account='/cockpit+nx0123456789abcdef/@localhost/system/terminal.html';
const wire='window.cockpit={gettext:(a,b)=>b||a,translate(){},user:async()=>({name:"demo",home:"/tmp",shell:"/bin/sh"}),dbus:()=>({call:async()=>[{v:"test"}],close(){}}),channel(){return {valid:true,addEventListener(k,f){if(k==="message")window.printTest=s=>f({},s)},removeEventListener(){},control(o){if(o.window)window.geometry=o.window},close(){},send(s){if(s==="\\x03")window.sigint=true}}}}';
// Exercise the actual passive page generator. The isolated Windows checkout has
// no POSIX root owner, so substitute only the verified fixed source file read.
function popupResponse() {
 const fixture = `import io,json,sys
from email.message import Message
from pathlib import Path
from unittest.mock import patch, Mock
sys.path.insert(0,sys.argv[1])
import terminal_access as t
h=Mock();h.command="GET";h.path="/terminal/claude-link";h.headers=Message()
h.headers["Sec-Fetch-Dest"]="document";h.headers["Sec-Fetch-Mode"]="navigate";h.wfile=io.BytesIO()
with patch.object(t,"secure_file",return_value=(Path(sys.argv[1])/"terminal-appearance.js").read_bytes()):
 t.Terminal(lambda _:False).serve(h,sys.argv[2],sys.argv[3])
h.send_response.assert_called_once_with(200);h.respond.assert_not_called()
headers=dict(i.args for i in h.send_header.call_args_list)
assert "Set-Cookie" not in headers and headers["Cache-Control"]=="no-store"
h.headers.replace_header("Sec-Fetch-Dest","iframe")
t.Terminal(lambda _:False).serve(h,sys.argv[2],sys.argv[3])
h.respond.assert_called_once_with(403,b"{}")
print(json.dumps({"body":h.wfile.getvalue().decode(),"headers":headers}))`;
 return JSON.parse(execFileSync(process.env.PYTHON || 'python',['-c',fixture,root,owner,term],{encoding:'utf8'}));
}
async function run(){
 const b=await chromium.launch({channel:'chrome',headless:true});
 try {
 const c=await b.newContext(),p=await c.newPage();c.setDefaultTimeout(8000);
 let navigations=0;
 const popupDocument=baseline?null:popupResponse();
 await c.route('**/*',async r=>{
  const u=new URL(r.request().url()),send=(body,contentType='text/html',headers={})=>r.fulfill({body,contentType,headers});
  if(u.origin===owner)return send('<iframe style="width:100%;height:700px" sandbox="allow-scripts allow-same-origin allow-forms" src="'+term+account+'"></iframe><script>let popup,port;window.count=0;onmessage=e=>{if(e.origin!=='+JSON.stringify(term)+')return;if(e.source===document.querySelector("iframe").contentWindow&&e.data.type==="nexus-terminal-open-claude"){if(Object.keys(e.data).length!==1)throw Error("unexpected payload");count++;port=e.ports[0];if(window.blocked){port.postMessage({type:"nexus-terminal-popup-unavailable"});return}popup=open('+JSON.stringify(term+'/terminal/claude-link')+')}else if(e.source===popup&&e.data.type==="nexus-terminal-claude-link-ready"){popup.postMessage({type:"nexus-terminal-claude-link-port"},e.origin,[port])}}</script>');
  if(u.origin===term){
   if(u.pathname===account)return send(fs.readFileSync(path.join(pkg,'terminal.html'),'utf8').replace('</head>',meta+'<meta name="nexus-purpose" content="claude_manager"><link rel="stylesheet" href="/appearance.css"><script defer src="/appearance.js"></script></head>'));
   if(u.pathname==='/terminal/claude-link')return r.fulfill(popupDocument);
   if(u.pathname.endsWith('/terminal.css')||u.pathname.endsWith('/terminal.js'))return send(zlib.gunzipSync(fs.readFileSync(path.join(pkg,path.basename(u.pathname)+'.gz'))),u.pathname.endsWith('.css')?'text/css':'text/javascript');
   if(u.pathname.endsWith('/cockpit.js'))return send(wire,'text/javascript');
   if(u.pathname.endsWith('/po.js'))return send('','text/javascript');
   if(u.pathname==='/appearance.js')return send(script,'text/javascript');
   if(u.pathname==='/appearance.css')return send(source('terminal-appearance.css'),'text/css');
  }
  if(u.href===link){assert.equal(r.request().headers().referer,undefined);navigations++;return send('<title>Synthetic destination</title>')}
  return r.abort();
 });
 for(const width of [780,340]){
  await p.setViewportSize({width,height:800});await p.goto(owner);
  const f=p.frames().find(x=>x.url().startsWith(term));assert.ok(f);
  await f.waitForFunction(()=>window.printTest&&window.geometry);
  await f.evaluate(s=>window.printTest('copy-test\r\n'+s+'\r\n'),link);
  await f.waitForFunction(()=>document.querySelector('.xterm-accessibility-tree')?.textContent.includes('authorize'));
  await p.waitForTimeout(500); const box=await f.locator('.xterm-text-layer').boundingBox();
  const g=await f.evaluate(()=>({cols:geometry.cols,rows:geometry.rows,lines:[...document.querySelectorAll('.xterm-accessibility-tree > div')].map(e=>e.textContent),char:document.querySelector('.xterm-char-measure-element')?.getBoundingClientRect().width}));
  const w=box.width/g.cols,h=box.height/g.rows;
  if(baseline){
   for(const [row,expected] of [[0,'copy-test'],[1,link]]){
    const rowEnd=row+Math.floor((expected.length-1)/g.cols),colEnd=(expected.length-1)%g.cols+1;
    await p.mouse.move(box.x+.4*w,box.y+(row+.55)*h);await p.mouse.down();
    await p.mouse.move(box.x+colEnd*w,box.y+(rowEnd+.55)*h,{steps:10});await p.mouse.up();
    const got=await f.evaluate(want=>{const d=new DataTransfer();document.querySelector('.xterm').dispatchEvent(new ClipboardEvent('copy',{clipboardData:d,cancelable:true}));return d.getData('text/plain')===want},expected);
    assert.ok(got,'actual native selection must include precisely the chosen characters');
    await f.evaluate(want=>document.addEventListener('copy',e=>{window.nativeCopy=e.isTrusted&&e.clipboardData.getData('text/plain')===want},{once:true}),expected);
    await p.keyboard.press('Control+Insert');
    const native=await f.evaluate(()=>window.nativeCopy===true);
    console.log('original Ctrl+Insert',width,row===0?'ordinary':'wrapped',native);
    assert.ok(native,'Ctrl+Insert must produce a trusted native copy');
    if(native){
     await p.evaluate(()=>{const el=document.createElement('textarea');document.body.append(el);el.focus()});
     await p.keyboard.press('Control+v');
     assert.ok(await p.evaluate(w=>document.activeElement.value===w,expected));
    }
   }
   continue;
  }
  const click=()=>p.mouse.click(box.x+6*w,box.y+2.5*h);
  await f.locator('.xterm-helper-textarea').focus();await p.keyboard.press('Control+c');assert.equal(await f.evaluate(()=>window.sigint),true);
  await p.mouse.move(box.x+1.5*w,box.y+.5*h);await p.mouse.down();await p.mouse.move(box.x+9*w,box.y+.5*h,{steps:10});await p.mouse.up();
  await f.getByRole('button',{name:'Kopírovať výber'}).click();assert.equal(await f.locator('.nx-terminal-actions [role=status]').textContent(),'Skopírované.');
  await f.locator('.xterm-helper-textarea').focus();
  await p.keyboard.press('Control+Shift+c');
  await p.evaluate(()=>{const el=document.createElement('textarea');document.body.append(el);el.focus()});
  await p.keyboard.press('Control+v');
  assert.ok(await p.evaluate(()=>/^o?py-test$/.test(document.activeElement.value)));
  await p.mouse.click(box.x+2*w,box.y+.5*h);
  await p.evaluate(()=>window.blocked=true);await click();
  await f.waitForFunction(()=>document.querySelector('.nx-terminal-actions [role=status]').textContent.includes('neotvorilo'),null,{timeout:3500}).catch(e=>{throw Error('click geometry '+JSON.stringify([g.cols,g.rows,g.char,box.width,g.lines.map(v=>v.length).slice(0,20)])+' '+e)});
  await p.evaluate(()=>window.blocked=false);const opened=p.waitForEvent('popup');await click();const popup=await opened;
  await popup.waitForURL(link);assert.equal(await popup.evaluate(()=>window.opener),null);await popup.close();
  assert.equal(await p.evaluate(()=>window.count),2);
  // A real click must leave other URLs, account types and malformed callbacks inert.
  for(const invalid of [link.replace('claude.com/','claude.com.invalid/'), link.replace('response_type=code','response_type=token'), link.replace(/redirect_uri=[^&]+/,'redirect_uri=http%3A%2F%2Flocalhost%3A99999%2Fcallback')]){
   await f.evaluate(s=>window.printTest('\x1b[2J\x1b[Hcopy-test\r\n'+s+'\r\n'),invalid);
   await f.waitForFunction(s=>document.querySelector('.xterm-accessibility-tree').textContent.includes(s),invalid.includes('99999')?'99999':invalid.includes('token')?'type=token':'claude.com.invalid');
   await click();
   assert.equal(await p.evaluate(()=>window.count),2);
  }
 }
 if(baseline)return;
 assert.equal(navigations,2);console.log('PASS Chrome '+b.version()+': two widths, original Cockpit canvas selection and SIGINT, wrapped link click, denied popup fallback, distinct parent/terminal ports, no referrer/opener or outgoing network.');
 } finally {await b.close()}
}
run().catch(e=>{console.error(e.message);process.exitCode=1});
