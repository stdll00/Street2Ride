// Run with node --test tests/
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';

const page=readFileSync(new URL('../street2ride/player.html',import.meta.url),'utf8');
const scripts=page.split('<script>').slice(1).map(s=>s.split('</script>')[0]);
const {playbackRate,videoMetres,around}=new Function(scripts[0]+';return {playbackRate,videoMetres,around}')();

test('the video keeps the pace of the rider within the same reading',()=>{
  for(const kmh of [3,7,14,21,43])for(const drift of [-9,-.3,0,.3,9])
    assert.ok(Math.abs(playbackRate(kmh,4,drift)*14.4/kmh-1)<.0501);
  assert.ok(playbackRate(18,4,.5)>playbackRate(18,4,0));
});
test('a place on the route maps to a place in the video',()=>{
  const track=[[100,0,'1'],[110,12,'2'],[120,20,'3']];
  assert.equal(videoMetres(track,105),6);
  assert.equal(videoMetres(track,90),0);
  assert.equal(videoMetres(track,120),20);
});
test('clips join at their shared photo and gaps name the next clip',()=>{
  const clips=[[0,50],[50,90],[200,300]].map(([a,b])=>({track:[[a,0,'1'],[b,b-a,'2']]}));
  assert.deepEqual(around(clips,49),{here:clips[0],next:clips[1]});
  assert.deepEqual(around(clips,50),{here:clips[1],next:clips[2]});
  assert.deepEqual(around(clips,120),{here:undefined,next:clips[2]});
  assert.deepEqual(around(clips,300),{here:undefined,next:undefined});
});
test('the page parses and names both languages',()=>{
  new Function(scripts[1]);
  assert.match(scripts[1],/再生.*停止/);
  assert.match(scripts[1],/Play.*Pause/);
});
test('the browser renderer loads as a module',async()=>{
  const {loadScene}=await import('../site/scene.mjs');
  await assert.rejects(loadScene({getContext:()=>null},''),/WebGL 2/);
});
