# -*- coding: utf-8 -*-
"""实验雨 v3：两个编码
   高度 = 该局步数（对数刻度，越高跑得越久）
   线色 = 橙＝该局目标全部达成 / 灰＝未达成
   顶端圆点 = 该局完成的里程碑数（越大越深）
"""
import json, os, math
from collections import OrderedDict

ROOT = r"E:\Competition\AI edgeless cup\B\run"
OUT = r"E:\Competition\AI edgeless cup\B\submit\fig-5-实验雨.html"

rows = json.load(open(os.path.join(ROOT, "_timeline.json"), encoding="utf-8"))["rows"]
g = OrderedDict()
for r in sorted(rows, key=lambda r: (r["d"], r["ok"], r["ms"])):
    g.setdefault(r["d"], []).append(r)

payload = [{"d": k, "runs": [{"w": v["w"], "ok": v["ok"], "s": v["steps"], "m": v["ms"]} for v in v]} for k, v in g.items()]
total, succ = len(rows), sum(1 for r in rows if r["ok"])
mx = max((r["steps"] or 0) for r in rows) or 1
mmax = max((r["mst"] or 1) for r in rows) or 1

html = """<!DOCTYPE html>
<html lang="zh-CN">
<head><meta charset="utf-8">
<style>*{margin:0;padding:0;box-sizing:border-box}body{background:#fff;font-family:"Microsoft YaHei","Segoe UI",sans-serif}.sheet{width:1100px}</style>
</head>
<body>
<div class="sheet"><svg id="fig" width="1100" height="520" viewBox="0 0 1100 520"></svg></div>
<script>
const DATA = __DATA__;
const TOTAL = __TOTAL__, SUCC = __SUCC__, MX = __MX__, MMAX = __MMAX__;
const NS="http://www.w3.org/2000/svg";
const svg=document.getElementById("fig");
const mk=(n,a)=>{const e=document.createElementNS(NS,n);for(const k in a)e.setAttribute(k,a[k]);return e;};
const el=(n,a)=>svg.appendChild(mk(n,a));
const txt=(x,y,s,size,fill,anchor,weight)=>{const t=el("text",{x,y,"font-size":size,fill,"text-anchor":anchor||"start","font-weight":weight||400});t.textContent=s;return t;};
const GREY="#cfd9e3", ACC="#c2410c", INK="#33475b", SUB="#8fa3b5", LINE="#9fb0be", BAND="#f8fbfd", DOT="#2f6fa5";

const X0=96, X1=1050, BASE=380, HH=240;
const step=(X1-X0)/DATA.length, slot=step-10;
/* 步数→高度：对数刻度，避免 400 与 24000 把图压平 */
const hOf = s => {
  const v = Math.log10(Math.max(s, 100)) - 2;      // 100→0, 10000→2
  return Math.max(0.12, Math.min(1, v / (Math.log10(MX) - 2)));
};

/* 交替底色 */
DATA.forEach((d,i)=>{ if(i%2===0) el("rect",{x:X0+i*step,y:BASE-HH-8,width:step,height:HH+8,fill:BAND}); });

/* 轴与网格（左轴：步数，对数） */
el("line",{x1:X0,y1:BASE,x2:X1+4,y2:BASE,stroke:LINE,"stroke-width":1.6});
el("line",{x1:X0,y1:BASE-HH-16,x2:X0,y2:BASE,stroke:LINE,"stroke-width":1.6});
el("line",{x1:X1+4,y1:BASE-HH-16,x2:X1+4,y2:BASE,stroke:"#2f6fa5","stroke-width":1.2});
[100,1000,10000].forEach(v=>{
  const y=BASE-HH*hOf(v);
  el("line",{x1:X0,y1:y,x2:X1,y2:y,stroke:"#eef3f8","stroke-width":1});
  el("line",{x1:X0-5,y1:y,x2:X0,y2:y,stroke:LINE,"stroke-width":1.1});
  txt(X0-9,y+4,String(v),9.5,SUB,"end");
});
el("text",{x:X0-46,y:BASE-HH/2,fill:SUB,"font-size":10,"text-anchor":"middle",transform:`rotate(-90 ${X0-46} ${BASE-HH/2})`}).textContent="该局步数（对数）";
/* 右轴：里程碑 */
for(let m=0;m<=MMAX;m++){
  const y=BASE-1-HH*(m/MMAX);
  el("line",{x1:X1+4,y1:y,x2:X1+9,y2:y,stroke:"#2f6fa5","stroke-width":1});
  txt(X1+13,y+3.5,String(m),9,"#2f6fa5","start");
}
el("text",{x:X1+34,y:BASE-HH/2,fill:"#2f6fa5","font-size":10,"text-anchor":"middle",transform:`rotate(-90 ${X1+34} ${BASE-HH/2})`}).textContent="里程碑数";

DATA.forEach((day,i)=>{
  const n=day.runs.length, x0=X0+i*step+5;
  const w=Math.max(1.3, Math.min(3.2, slot/Math.max(n,1)*0.78));
  day.runs.forEach((r,k)=>{
    const x=x0+k*w;
    /* 实线：该局步数 */
    const h=HH*hOf(r.s);
    el("line",{x1:x,y1:BASE-1,x2:x,y2:BASE-1-h,stroke:r.ok?ACC:GREY,"stroke-width":w*0.9,"stroke-linecap":"round"});
    /* 蓝色竖虚线：该局完成的里程碑数 */
    const hm=HH*(r.m/MMAX);
    if(r.m>0){
      el("line",{x1:x+w*0.45,y1:BASE-1,x2:x+w*0.45,y2:BASE-1-hm,stroke:"#2f6fa5","stroke-width":Math.max(0.9,w*0.5),
        "stroke-dasharray":"2 2","stroke-opacity":0.75});
    }
  });
  const cxm=X0+i*step+step/2;
  el("line",{x1:cxm,y1:BASE,x2:cxm,y2:BASE+5,stroke:LINE,"stroke-width":1.1});
  txt(cxm, BASE+20, day.d.slice(5), 10, INK, "middle", 700);
  const s=day.runs.filter(r=>r.ok).length;
  txt(cxm, BASE+38, n+" 局", 9, SUB, "middle");
  txt(cxm, BASE+53, s?("成 "+s):"—", 9, s?ACC:SUB, "middle", s?700:400);
});

/* 标题与图例 */
txt(X0-8, 48, "每一根线是一局实验", 14, "#123b5c", "start", 700);
txt(X0-8, 68, "实线高度＝该局走了多少步（左轴，对数）　橙色＝该局目标全部达成　蓝色竖虚线＝完成的里程碑数（右轴）", 10.5, SUB);
txt(X0-8, 86, "共 "+TOTAL+" 局，其中 "+SUCC+" 局达成", 10.5, SUB);

el("rect",{x:X1-150,y:40,width:14,height:4,rx:2,fill:GREY});
txt(X1-130,44,"未达成",9.5,SUB);
el("rect",{x:X1-84,y:40,width:14,height:4,rx:2,fill:ACC});
txt(X1-64,44,"达成",9.5,ACC);
el("line",{x1:X1-24,y1:36,x2:X1-24,y2:48,stroke:"#2f6fa5","stroke-width":1.6,"stroke-dasharray":"2 2"});
txt(X1-16,44,"里程碑",9,SUB);

txt(X0-8, 496, "数据：run/ 下全部 "+TOTAL+" 个 result.json；日期取结果文件写入日；里程碑数取该局 objectives 中已完成项。", 9.5, SUB);
</script>
</body></html>
"""
html = html.replace("__DATA__", json.dumps(payload, ensure_ascii=False))
html = html.replace("__TOTAL__", str(total)).replace("__SUCC__", str(succ))
html = html.replace("__MX__", str(mx)).replace("__MMAX__", str(mmax))
open(OUT, "w", encoding="utf-8").write(html)
print("ok", len(payload), total, succ, "max steps", mx, "mmax", mmax)
