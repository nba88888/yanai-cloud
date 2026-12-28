import { spawn } from "node:child_process";
import { writeFileSync } from "node:fs";
const CH="/usr/local/bin/chromium";
const p=spawn(CH,["--headless=new","--no-sandbox","--disable-gpu","--hide-scrollbars","--remote-debugging-port=9556","--user-data-dir=/tmp/chp2","about:blank"],{stdio:"ignore"});
const sleep=(ms)=>new Promise(r=>setTimeout(r,ms));
let url; for(let i=0;i<40;i++){try{const l=await(await fetch("http://127.0.0.1:9556/json/list")).json();const t=l.find(x=>x.type==="page");if(t){url=t.webSocketDebuggerUrl;break;}}catch{}await sleep(250);}
const ws=new WebSocket(url); await new Promise(r=>ws.onopen=r);
let id=0;const pend=new Map();ws.onmessage=e=>{const m=JSON.parse(e.data);if(m.id&&pend.has(m.id)){pend.get(m.id)(m.result);pend.delete(m.id);}};
const cmd=(m,pr={})=>{const i=++id;ws.send(JSON.stringify({id:i,method:m,params:pr}));return new Promise(r=>pend.set(i,r));};
await cmd("Page.enable");
async function shot(name,w,h,dsf,mobile){
  await cmd("Emulation.setDeviceMetricsOverride",{width:w,height:h,deviceScaleFactor:dsf,mobile});
  await cmd("Page.navigate",{url:"http://127.0.0.1:3000/"});
  await sleep(3500);
  const {data}=await cmd("Page.captureScreenshot",{format:"png",captureBeyondViewport:false});
  writeFileSync(`shots/${name}`,Buffer.from(data,"base64"));
  console.log("saved",name);
}
await shot("desktop.png",1440,900,1,false);
await shot("mobile.png",390,844,2,true);
await shot("tablet.png",768,1024,1,false);
ws.close();p.kill();
