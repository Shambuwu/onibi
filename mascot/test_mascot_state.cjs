const fs = require('fs'), vm=require('vm'), assert=require('node:assert/strict');
const html=fs.readFileSync(__dirname+'/mascot.html','utf8');
const script=html.match(/<script>([\s\S]*?)<\/script>/)[1];
function run(query='') {
  const timers=new Map();let sequence=0;
  let ctx={window:{},document:{documentElement:{dataset:{state:'idle'}}},location:{search:query},URLSearchParams,setTimeout(f,d){let id=++sequence;timers.set(id,{f,d});return id},clearTimeout(id){timers.delete(id)}};
  vm.runInNewContext(script,ctx);
  return {api:ctx.window.OnibiMascot,root:ctx.document.documentElement,timers};
}
const {api,root,timers}=run();
assert.equal(api.getState(),'idle');
for(const state of ['thinking','happy','alert','idle']){
  assert.equal(api.setState(state),true);
  assert.equal(root.dataset.state,state);
}
assert.equal(api.setState('fake'),false);
assert.equal(api.getState(),'idle');
assert.equal(api.setState('thinking',400),true);
assert.equal(timers.size,1);
let timer=[...timers.values()][0];
assert.equal(timer.d,400);
timer.f(); assert.equal(api.getState(),'idle');
api.setState('happy',900);assert.equal(timers.size,1);
api.setState('alert');assert.equal(timers.size,0); assert.equal(api.getState(),'alert');
api.setState('happy',1e9);assert.equal([...timers.values()][0].d,60000);
assert.equal(run('?state=thinking').api.getState(),'thinking');
assert.equal(run('?state=nope').api.getState(),'idle');
assert.equal(Object.isFrozen(api),true);
assert.match(html,/prefers-reduced-motion: reduce/);
assert.match(html,/animation:blink/);
for (let s of ['breathe','tail-wave','think-wobble','happy-hop','alert-bob']) assert.match(html,new RegExp('@keyframes '+s));
assert.doesNotMatch(html,/<(?:script|img|link)[^>]+(?:src|href)=["']https?:/);
console.log('PASS: actual mascot state controller, query selection, timer cancellation and cap, animation declarations, no external assets.');
