"""Нода страницы телефона: HTML/JS клиента 2-й камеры и HTTP-редиректа."""
PHONE_HTML = r"""<!doctype html><html lang="ru"><head><meta charset="utf-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no"/>
<title>JJS VR Cam 2</title><style>
*{box-sizing:border-box;font-family:-apple-system,Segoe UI,Roboto,sans-serif}
body{margin:0;min-height:100vh;background:#0a0f1c;color:#f1f5f9;display:flex;flex-direction:column;align-items:center;padding:12px;gap:10px}
.c{width:100%;max-width:440px;background:rgba(255,255,255,.06);border:1px solid rgba(255,255,255,.14);border-radius:15px;padding:12px}
h1{margin:0 0 6px;font-size:16px;color:#7dd3fc}
.p{display:inline-block;padding:4px 10px;border-radius:99px;font-size:12px;font-weight:700;background:#334155}
.ok{background:rgba(16,185,129,.25);color:#6ee7b7;border:1px solid rgba(16,185,129,.45)}
.w{background:rgba(245,158,11,.25);color:#fcd34d;border:1px solid rgba(245,158,11,.45)}
video{width:100%;border-radius:12px;background:#000;max-height:50vh;object-fit:contain;transform:scaleX(var(--m,1))}
.r{display:flex;gap:8px;margin-top:8px}
button{flex:1;padding:11px 8px;border-radius:11px;border:1px solid rgba(255,255,255,.2);background:rgba(255,255,255,.1);color:#fff;font-weight:600;font-size:13px}
button.pri{background:rgba(56,189,248,.35);border-color:rgba(56,189,248,.75)}
.h{font-size:12px;color:#94a3b8;line-height:1.35;margin-top:6px}
</style></head><body>
<div class="c"><h1>📱 JJS VR • Камера №2</h1><span id="st" class="p w">Нажмите «Запустить камеру»</span>
<div id="info" class="h">Поставьте телефон сбоку (30°–75°) так, чтобы обе руки были в кадре.</div></div>
<div class="c" style="padding:10px"><video id="v" autoplay playsinline muted></video><canvas id="cv" style="display:none"></canvas>
<div class="r"><button id="bStart" class="pri">▶ Запустить камеру</button><button id="bFlip">🔄 Фронт.</button></div>
<div class="r"><button id="bMir">🪞 Зеркало: Вкл</button><button id="bStop">⏹ Пауза</button></div></div>
<script>
const v=document.getElementById('v'),cv=document.getElementById('cv'),ctx=cv.getContext('2d',{alpha:false});
const st=document.getElementById('st'),info=document.getElementById('info');
let stream=null,ws=null,facing='user',mir=true,run=false,offMs=0,rtt=40,lp=0,ls=0,cnt=0,ft=performance.now();
function setS(t,c){st.textContent=t;st.className='p '+c}
function upM(){v.style.setProperty('--m',mir?'-1':'1');document.getElementById('bMir').textContent='🪞 Зеркало: '+(mir?'Вкл':'Выкл')}upM();
function conn(){if(ws&&ws.readyState<=1)return;const pr=location.protocol==='https:'?'wss://':'ws://';
ws=new WebSocket(pr+location.host+'/ws');ws.binaryType='arraybuffer';
ws.onopen=()=>{setS('🟢 Подключено к ПК','ok');if(ws.readyState===1)ws.send(JSON.stringify({type:'ping',t:performance.now()}))};
ws.onerror=()=>{info.textContent='⚠ Ошибка WebSocket! Проверьте HTTPS-сертификат.'};
ws.onmessage=(e)=>{try{const m=JSON.parse(e.data);if(m.type==='pong'){const n=performance.now();rtt=n-m.t;offMs=m.pc-(m.t+rtt*.5)}
else if(m.type==='stat'){info.textContent=`ПК видит: ${m.hands} рук(и) | 3D: ${m.stereo?'2 КАМ OK':'ожидание калибр.'} | RTT ${rtt.toFixed(0)}мс`}}catch(ex){}};
ws.onclose=()=>{if(run){setS('🟡 Переподключение...','w');setTimeout(conn,900)}}}
async function startCam(){if(stream)stream.getTracks().forEach(t=>t.stop());
if(!navigator.mediaDevices||!navigator.mediaDevices.getUserMedia){setS('❌ Нужен HTTPS или 127.0.0.1','w');return}
try{stream=await navigator.mediaDevices.getUserMedia({video:{facingMode:facing,width:{ideal:640},height:{ideal:480},frameRate:{ideal:30}},audio:false});
v.srcObject=stream;await v.play();run=true;try{if('wakeLock'in navigator)await navigator.wakeLock.request('screen')}catch(e){}
conn();requestAnimationFrame(pump)}catch(er){setS('❌ Камера: '+er.message,'w')}}
function pump(now){if(!run)return;requestAnimationFrame(pump);
if(now-lp>2000){lp=now;if(ws&&ws.readyState===1)ws.send(JSON.stringify({type:'ping',t:now}))}
if(now-ls<31||!ws||ws.readyState!==1||ws.bufferedAmount>48000)return;
const vw=v.videoWidth,vh=v.videoHeight;if(!vw||!vh)return;
const sc=320/Math.max(vw,vh),tw=Math.round(vw*sc),th=Math.round(vh*sc);
if(cv.width!==tw||cv.height!==th){cv.width=tw;cv.height=th}ctx.drawImage(v,0,0,tw,th);
const ts=now+offMs-6;ls=now;
cv.toBlob(async(b)=>{if(!b||!ws||ws.readyState!==1)return;const buf=new ArrayBuffer(8+b.size);
new DataView(buf).setFloat64(0,ts,true);new Uint8Array(buf,8).set(new Uint8Array(await b.arrayBuffer()));ws.send(buf);
cnt++;if(now-ft>=1000){setS(`🟢 Стрим ${cnt} FPS (${tw}x${th})`,'ok');cnt=0;ft=now}},'image/jpeg',0.68)}
document.getElementById('bStart').onclick=startCam;
document.getElementById('bFlip').onclick=()=>{facing=facing==='user'?'environment':'user';document.getElementById('bFlip').textContent=facing==='user'?'🔄 Фронт.':'🔄 Основн.';if(run)startCam()};
document.getElementById('bMir').onclick=()=>{mir=!mir;upM()};
document.getElementById('bStop').onclick=()=>{run=false;if(stream)stream.getTracks().forEach(t=>t.stop());stream=null;setS('⏸ Пауза','w')};
</script></body></html>"""

HTTP_REDIRECT_HTML = """<!doctype html><html lang="ru"><head><meta charset="utf-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1"/></head>
<body style="background:#0a0f1c;color:#f1f5f9;font-family:sans-serif;padding:24px;text-align:center">
<h2 style="color:#34d399">✅ Связь с ПК работает!</h2>
<p>Браузеры разрешают камеру только через <b>HTTPS</b> (или <code>127.0.0.1</code> через USB ADB).</p>
<a id="lnk" style="display:inline-block;margin-top:14px;padding:14px 22px;background:#0284c7;color:#fff;border-radius:12px;text-decoration:none;font-weight:700">
▶ Перейти на HTTPS (порт __TLS__)</a>
<script>document.getElementById('lnk').href='https://'+location.hostname+':__TLS__';</script></body></html>"""

