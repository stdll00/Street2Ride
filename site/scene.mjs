// Draws a street2ride scene at any distance: two photos, one flow field, no video.
// The steps match layers() and stabilize() in the Python renderer.
const VERTEX=`#version 300 es
layout(location=0) in vec2 corner;out vec2 at;void main(){at=vec2(corner.x*.5+.5,.5-corner.y*.5);gl_Position=vec4(corner,0,1);}`;
const FRAGMENT=`#version 300 es
precision highp float;
in vec2 at;out vec4 colour;
uniform sampler2D first,last,flowMap,joinA,joinB,gainMap;
uniform vec2 size,centreA,centreB,counts;
uniform float t,gap,zoom,horizon,bottom,flowScale,joinScale,gainScale;
uniform mat3 steady;uniform vec3 look;
const vec2 GRID=vec2(320.,180.);const float FOCUS=300.,REF=.55;
float smooth01(float v){v=clamp(v,0.,1.);return v*v*(3.-2.*v);}
vec2 ray,grid;float depth;
vec2 seen(vec2 centre,float travel,vec2 field,vec2 join){
  vec2 p=(centre+ray*(FOCUS/zoom)/(1.+travel*depth))*(size.x/576.)-field*travel;
  float near=abs(travel);
  if(near<.5)p+=join*travel*(1.-smooth01(2.*near));
  return p;
}
vec3 pick(sampler2D photo,vec2 p,float lod){return textureLod(photo,(p+.5)/size,lod).rgb;}
void main(){
  // Undo camera shake, then find the ray through this pixel.
  // The matrix counts video pixels from their centres, at half the video size.
  grid=clamp((steady*vec3(at*GRID-.25,1.)).xy+.25,vec2(0.),GRID);
  ray=(grid-vec2(GRID.x*.5,GRID.y*horizon))*(576./GRID.x/FOCUS);
  depth=min(max(max(abs(ray.x)/25.,ray.y/2.25),1./135.)*gap,.75);
  vec2 ref=(ray*(FOCUS*GRID.x/576.)/(1.+(t-REF)*depth)+vec2(GRID.x*.5,GRID.y*horizon))/GRID;
  vec2 field=texture(flowMap,ref).rg*flowScale;
  vec2 cell=grid/GRID;
  vec2 a=seen(centreA,t,field,-texture(joinA,cell).rg*joinScale*counts.x);
  vec2 b=seen(centreB,t-1.,field,texture(joinB,cell).rg*joinScale*counts.y);
  vec2 edge=min(b,size-1.-b);
  float margin=min(min(edge.x,edge.y),size.y*(bottom/324.)-1.-b.y);
  float mixed=t*smooth01(margin/(size.y*.09*max(.01,min(1.,(1.-t)*3.))));
  if(t>=1.)mixed=1.;
  vec3 sharp=mix(pick(first,a,0.),pick(last,b,0.),mixed);
  vec3 soft=mix(pick(first,a,1.6),pick(last,b,1.6),mixed);
  // A dissolve weakens fine texture. Give back what the renderer measured halfway.
  float bell=mixed*(1.-mixed);
  float gain=min(texture(gainMap,cell).r*gainScale*4.*bell,2.*bell);
  const vec3 LUMA=vec3(.299,.587,.114);
  sharp+=clamp(gain*dot(sharp-soft,LUMA),-18./255.,18./255.);
  vec3 blurred=mix(pick(first,a,1.),pick(last,b,1.),mixed);
  colour=vec4(clamp((look.x+look.z)*sharp-look.z*blurred+look.y/255.,0.,1.),1.);
}`;

export async function loadScene(canvas,base){
  const gl=canvas.getContext('webgl2',{antialias:false,alpha:false,preserveDrawingBuffer:true});
  if(!gl)throw Error('WebGL 2 is not available');
  const get=async name=>{const r=await fetch(base+name);if(!r.ok)throw Error(name+' '+r.status);return r};
  const [scene,raw]=await Promise.all([get('scene.json').then(r=>r.json()),
    get('scene.bin.gz').then(r=>new Response(r.body.pipeThrough(new DecompressionStream('gzip'))).arrayBuffer())]);
  const [W,H]=scene.size, [w,h]=scene.field, count=scene.track.length;
  canvas.width=W;canvas.height=H;
  const program=gl.createProgram(), shaders=[];
  for(const [type,source] of [[gl.VERTEX_SHADER,VERTEX],[gl.FRAGMENT_SHADER,FRAGMENT]]){
    const shader=gl.createShader(type);gl.shaderSource(shader,source);gl.compileShader(shader);gl.attachShader(program,shader);shaders.push(shader);
  }
  gl.linkProgram(program);
  if(gl.isContextLost())throw Error('Graphics context lost');
  if(!gl.getProgramParameter(program,gl.LINK_STATUS))throw Error(['Shader error',gl.getProgramInfoLog(program),...shaders.map(s=>gl.getShaderInfoLog(s)),gl.isContextLost()?'context lost':''].filter(Boolean).join(': '));
  gl.useProgram(program);
  gl.bindBuffer(gl.ARRAY_BUFFER,gl.createBuffer());
  gl.bufferData(gl.ARRAY_BUFFER,new Float32Array([-1,-1,3,-1,-1,3]),gl.STATIC_DRAW);
  gl.enableVertexAttribArray(0);
  gl.vertexAttribPointer(0,2,gl.FLOAT,false,0,0);
  const u=name=>gl.getUniformLocation(program,name);
  gl.pixelStorei(gl.UNPACK_ALIGNMENT,1);
  function texture(filter,upload){
    const t=gl.createTexture();gl.bindTexture(gl.TEXTURE_2D,t);upload();
    for(const [key,value] of [['WRAP_S','CLAMP_TO_EDGE'],['WRAP_T','CLAMP_TO_EDGE'],['MAG_FILTER','LINEAR'],['MIN_FILTER',filter]])
      gl.texParameteri(gl.TEXTURE_2D,gl['TEXTURE_'+key],gl[value]);
    return t;
  }
  const poses=new Float32Array(raw,0,scene.frames*9);
  let at=scene.frames*36;
  const fields=(n,internal,format,type,View,channels)=>Array.from({length:n},()=>{
    const bytes=new View(raw,at,w*h*channels);at+=w*h*channels;
    return texture('LINEAR',()=>gl.texImage2D(gl.TEXTURE_2D,0,gl[internal],w,h,0,gl[format],gl[type],bytes));
  });
  const flow=fields(count-1,'RG8_SNORM','RG','BYTE',Int8Array,2);
  const join=fields(count,'RG8_SNORM','RG','BYTE',Int8Array,2);
  const gain=fields(count-1,'R8','RED','UNSIGNED_BYTE',Uint8Array,1);
  const photos=await Promise.all(scene.track.map(async p=>{
    const image=await createImageBitmap(await (await get(p[2]+'.webp')).blob(),{colorSpaceConversion:'none'});
    return texture('LINEAR_MIPMAP_LINEAR',()=>{gl.texImage2D(gl.TEXTURE_2D,0,gl.RGBA,gl.RGBA,gl.UNSIGNED_BYTE,image);gl.generateMipmap(gl.TEXTURE_2D)});
  }));
  ['first','last','flowMap','joinA','joinB','gainMap'].forEach((name,i)=>gl.uniform1i(u(name),i));
  for(const [name,value] of Object.entries({zoom:scene.zoom,horizon:scene.horizon,bottom:scene.bottom,
    flowScale:scene.flow,joinScale:scene.join,gainScale:scene.texture}))gl.uniform1f(u(name),value);
  gl.uniform2f(u('size'),W,H);
  const place=Object.fromEntries(['t','gap','centreA','centreB','counts','steady','look'].map(n=>[n,u(n)]));
  const {ticks}=scene;
  return {scene,
    // Frames are thirtieths of a second at four metres per second. Any fraction works.
    draw(frame){
      frame=Math.max(0,Math.min(ticks[count-1],frame));
      const i=Math.min(count-2,Math.max(0,ticks.findIndex(k=>k>frame)-1+(frame>=ticks[count-1]?count:0)));
      const n=ticks[i+1]-ticks[i], k=Math.min(scene.frames-2,Math.floor(frame)), f=frame-k;
      const pose=Array.from({length:9},(_,j)=>poses[k*9+j]*(1-f)+poses[k*9+9+j]*f);
      [photos[i],photos[i+1],flow[i],join[i],join[i+1],gain[i]].forEach((t,j)=>{gl.activeTexture(gl.TEXTURE0+j);gl.bindTexture(gl.TEXTURE_2D,t)});
      gl.uniform1f(place.t,(frame-ticks[i])/n);
      gl.uniform1f(place.gap,scene.metres[i+1]-scene.metres[i]);
      gl.uniform2fv(place.centreA,scene.centres[i]);gl.uniform2fv(place.centreB,scene.centres[i+1]);
      gl.uniform2f(place.counts,n,n);
      gl.uniformMatrix3fv(place.steady,false,[pose[0],pose[3],0,pose[1],pose[4],0,pose[2],pose[5],1]);
      gl.uniform3f(place.look,pose[6],pose[7],pose[8]);
      gl.viewport(0,0,W,H);gl.drawArrays(gl.TRIANGLES,0,3);
    }};
}
