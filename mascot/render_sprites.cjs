/* Reproducible 2D offline sprite renderer. Requires sharp only at build time.
   The game is never read, and no assets are fetched or bundled from the game. */
'use strict';
const fs=require('node:fs/promises'), path=require('node:path'), sharp=require('sharp');
const {sin,cos,PI}=Math;
const dim={width:360,height:310,columns:8,frameMs:100};
const framesByState={idle:48,thinking:24,happy:12,alert:12};
const at=(values,t)=>{for(let i=1;i<values.length;i++) if(t<=values[i][0]){
  let x=(t-values[i-1][0])/(values[i][0]-values[i-1][0]);x=x*x*(3-2*x);
  return values[i-1][1]*(1-x)+values[i][1]*x;
}return values.at(-1)[1]};
function around(x,y,transform){return `translate(${x} ${y}) ${transform} translate(${-x} ${-y})`;}
const fmt=x=>Number(x.toFixed(5));
function frame(svg,state,i,count){
 const t=i/count, w=2*PI*t;
 let ty=0,sx=1,sy=1,rotation=0,tail=-4+9*(1-cos(w))/2;
 let pawTransform='',earTransform='',eyeScale=1,markOpacity=1;
 switch(state){
 case 'idle':
  sx=1+.018*(1-cos(w))/2;sy=1-.015*(1-cos(w))/2;ty=-2*(1-cos(w))/2;
  eyeScale=at([[0,1],[.40,1],[.44,.07],[.48,1],[1,1]],t);break;
 case 'thinking':
  rotation=at([[0,0],[.4,-3],[.7,-3],[1,0]],t);ty=-2*(1-cos(w))/2;
  pawTransform=around(258,235,`translate(-${fmt(5*(1-cos(w))/2)} -${fmt(20*(1-cos(w))/2)}) rotate(${fmt(13*(1-cos(w))/2)})`);
  eyeScale=at([[0,1],[.75,1],[.80,.1],[.86,1],[1,1]],t);break;
 case 'happy':
  ty=at([[0,0],[.4,-21],[.68,-9],[1,0]],t);sx=at([[0,1.025],[.4,.99],[.68,1.005],[1,1.025]],t);sy=at([[0,.965],[.4,1.015],[.68,.98],[1,.965]],t);
  tail=6*sin(2*w);
  pawTransform=around(258,235,`translate(-${fmt(4*(1-cos(w))/2)} -${fmt(12*(1-cos(w))/2)}) rotate(${fmt(-17*(1-cos(w))/2)})`);
  markOpacity=.5+.5*(1-cos(w))/2;break;
 case 'alert':
  ty=-5*(1-cos(w))/2;sx=1-.015*(1-cos(w))/2;sy=1+.025*(1-cos(w))/2;eyeScale=1.09;markOpacity=.5+.5*(1-cos(w))/2;
  earTransform=fmt(7*(1-cos(w))/2);break;
 }
 let output=svg.replace('<defs>',`<defs><style>.thinking,.happy,.alert{display:none}.${state}{display:inline;opacity:1}.sparkle,.alert-mark{opacity:${fmt(markOpacity)}}${state==='happy'?'.eye,#mouth-neutral{display:none}':''}${state==='alert'?'#mouth-neutral{display:none}':''}</style>`)
 .replace('<g id="character">',`<g id="character" transform="${around(180,267,`translate(0 ${fmt(ty)}) rotate(${fmt(rotation)}) scale(${fmt(sx)} ${fmt(sy)})`)}">`)
 .replace('<g id="tail">',`<g id="tail" transform="${around(275,219,`rotate(${fmt(tail)})`)}">`);
 if(pawTransform)output=output.replace('<g id="right-paw">',`<g id="right-paw" transform="${pawTransform}">`);
 if(state==='thinking')output=output.replaceAll('<g class="pupil">','<g class="pupil" transform="translate(6 -4)">');
 if(earTransform){
  let j=0;output=output.replaceAll('<g class="ear">',()=>{let x=[90,274][j++];return `<g class="ear" transform="${around(x,86,`rotate(${earTransform})`)}">`});
 }
 let j=0;output=output.replaceAll('<g class="eye" aria-hidden="true">',()=>{let x=[114,242][j++];return `<g class="eye" aria-hidden="true" transform="${around(x,160,`scale(1 ${fmt(eyeScale)})`)}">`});
 return output;
}
(async()=>{
  const html=await fs.readFile(path.join(__dirname,'mascot.html'),'utf8');
  const svg=html.match(/<svg id="onibi"[\s\S]*?<\/svg>/)[0];
  const out=path.join(__dirname,'sprites');await fs.mkdir(out,{recursive:true});
  const manifest={...dim,states:{}};
  for(let [state,count] of Object.entries(framesByState)){
    let composites=[];
    const rows=Math.ceil(count/dim.columns);
    for(let i=0;i<count;i++){
      const png=await sharp(Buffer.from(frame(svg,state,i,count))).resize(dim.width,dim.height).png().toBuffer();
      const left=(i%dim.columns)*dim.width,top=Math.floor(i/dim.columns)*dim.height;
      composites.push({input:png,left,top});
      if(i===Math.floor(count*.4))await fs.writeFile(path.join(__dirname,'preview-'+state+'.png'),png);
    }
    const filename=state+'.png';
    await sharp({create:{width:dim.width*dim.columns,height:dim.height*rows,channels:4,background:{r:0,g:0,b:0,alpha:0}}})
      .composite(composites).png().toFile(path.join(out,filename));
    manifest.states[state]={file:filename,frames:count,rows};
  }
  await fs.writeFile(path.join(out,'manifest.json'),JSON.stringify(manifest,null,2)+'\n');
  console.log('Rendered transparent sprite sheets:',manifest);
})().catch(err=>{console.error(err);process.exit(1)});
