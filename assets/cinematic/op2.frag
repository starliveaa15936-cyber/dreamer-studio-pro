uniform sampler2D alt1,alt2,cues;
uniform vec3 left0,right0;  // Subject and how much of the picture to show. 0 keeps the first layout.
uniform float card;

const vec3 ink=vec3(.023,.021,.037);
const vec3 page=vec3(.982,.957,.882);
#define hot (tint*vec3(.999,.035,.092))
uniform vec3 key=vec3(.8164966,-.4082483,-.4082483);  // The colour that is printed in place of black.
uniform float relief=0.;  // Keeps the light and dark of a colour that fills much of the pictures.
float keyed(vec3 a){float k=dot(a,key);return 1.2247449*k-.7071068*length(a-dot(a,vec3(1./3.))-key*k);}
vec3 press(vec3 a,vec2 q,float red,float fine){
 float l=lum(a);
 float dots=length(fract(rot(.7)*q*vec2(142.,142.))-.5);
 float val=smoothstep(.09,.96,l);
 float tone=smoothstep(.37,.46,dots+val*.61-.24);
 float r=max(smoothstep(.06,.27,keyed(a)),red*smoothstep(.2,.34,l)*(1.-smoothstep(.59,.69,l)));
 float white=mix(val,tone,fine);
 float shoulder=smoothstep(.55,.92,l);
 white=mix(white,.62*white+.30*l,shoulder);
 vec3 b=mix(ink,page,white);
 return mix(b,hot*(1.-relief*(1.-val)),r*.96);
}
float glyph(vec2 p){
 vec2 v=p*vec2(.5,1.5)+.5;
 return smoothstep(.475,.526,texture(logo,v).r);
}
void main(){
 vec2 p=(uv-.5)*vec2(1.77778,1.);
 float g=rnd(gl_FragCoord.xy+floor(t*18.))-.5;
 vec2 q=p+hit*.016*vec2(cos(t*166.),sin(t*215.));
 vec2 v=cam.xy+rot(cam.w)*q*vec2(.5625,1.)*cam.z;
 float dep=texture(depthmap,v).r;
 v.x+=pr*(1.-dep);
 vec3 a=getpic(v);
 if(blur>.005){
 for(int i=1;i<=4;i++)a+=getpic(v+float(i)*.31*(v-cam.xy)*blur);
 a*=.2;
 }
 vec3 color=press(a,p,.15,.38);
 float sl=q.x+q.y*.38;
 if(mode==0)color=mix(movie(a,.35),color,.22);
 if(mode==1)color=press(a,p,.98,.57);
 if(mode==2)color=mix(ink,hot,smoothstep(.39,.41,lum(a)+g*.09));
 if(mode==3||mode==4){
  float l=-.315+.085*sin(t*2.)+(1.-smoothstep(0.,.28,u))*.84;
  float r=.33+.047*cos(t*2.)+(1.-smoothstep(.23,.49,u))*1.1;
  float s=mode==3?sl:-sl;
  vec2 qa=left0.xy+vec2((s+.56)*.35,-.05+.4*uv.y-.2*u);
  vec2 qb=right0.xy+vec2((s-.57)*.4,.31*q.y+.045*u);
  if(mode==4){qa=left0.xy+vec2((s+.56)*.4,q.y*.33+.04*u);qb=right0.xy+vec2((s-.55)*.57,q.y*.41);}
  if(left0.z>0.){
   float m=mode==3?.6:-.6;
   qa=left0.xy+vec2((q.x+m)*.5625,q.y+.05-.1*u)*left0.z;
   qb=right0.xy+vec2((q.x-m)*.5625,q.y-.05+.1*u)*right0.z;
  }
  vec3 left=texture(alt1,mirrorUV(qa)).rgb;
  vec3 right=texture(alt2,mirrorUV(qb)).rgb;
  if(s<l)color=press(left,p,.97,.64);
  else if(s>r)color=mix(ink,hot,smoothstep(.24,.34,lum(right)));
  else color=movie(a,.38);
  float d=min(abs(s-l),abs(s-r));
  if(d<.018)color=ink;
  if(d<.004)color=page;
 }
 if(mode==5){
  float h=abs(q.y+q.x*.18+.044);
  if(h>.145)color= h>.156?mix(ink,hot,.09+lum(a)*.43):page;
  else color=movie(a,.42);
 }
 if(mode==6){
  float l=lum(a);
  color=press(a,p,.97,.59);
 }
 if(tt>0.){
  vec2 point=p-vec2(.11,-.05);
  float f=atan(point.y,point.x)*170.;
  float k=length(point);
  float tape=ns(vec2(f,5.*k-t*21.));
  color=mix(color,page*.94,tt*smoothstep(.705,.94,tape)*smoothstep(.25,.8,k));
 }
 if(t<.39)color=mix(ink,color,smoothstep(0.,.26,t-abs(p.y+.18*p.x)*.73));
 if(t>=10.49&&t<13.425){
  float sel=t<11.115?-1.:t<11.95?0.:1.;
  vec2 r=rot(.18)*(p-vec2(card,0.));
  r.x+=sel*.565-.035;
  r.y+=.046;
  vec2 bq=r/.99;
  float m=smoothstep(.45,.55,texture(cues,bq*vec2(.5,1.5)+.5).r)*(1.-smoothstep(.268,.282,abs(r.x-.565*sel)));
  color=mix(color, mix(page,hot,.15),m*.98);
 }
 if(t>17.6&&t<18.45){
   float qx=sl+.9;
   float bars=fract(qx*8.-t*3.);
   if(bars<.021)color=page;
   if(qx<(t-17.6)*2.5-.3)color=mix(ink,hot,smoothstep(.42,.49,lum(a)));
 }
 if(t>=18.45){
  float e=smoothstep(18.45,20.125,t);
  float f=1.-smoothstep(20.125,21.8,t);
  float scale=.844+.065*f+2.13*(1.-e);
  vec2 z=rot(.16*f+.44*(1.-e))*(p-vec2(0.,drop))/(scale*(drop==0.?1.:.8));
  z.x+=.55*(1.-e);
  float rip=z.y+z.x*.205-.023;
  z.x+=sign(rip)*(.009+.12*(1.-e));
  float inked=glyph(z);
  vec3 back=mix(hot,ink,.14+.72*smoothstep(.4,.7,lum(a)));
  vec3 fg=page;
  if(t<20.125){back=press(a,p,.56,.64)*.51;fg=hot;}
  else if(t<21.8){back=press(a,p,.83,.67);fg=page;}
  else{
   back=mix(ink,hot,smoothstep(.25,.65,lum(a))*.56);
   float slash=p.y-drop+.22*p.x;
   back=mix(back,hot,.71*(1.-smoothstep(.115,.119,abs(slash))));
   back*=.92+.08*ns(p*vec2(120.,800.));
  }
  float shadow=glyph(z-vec2(.015,.023));
  float outline=max(max(glyph(z+vec2(.006,0)),glyph(z-vec2(.006,0))),max(glyph(z+vec2(0,.006)),glyph(z-vec2(0,.006))));
  color=mix(back,ink,max(shadow,outline));
  color=mix(color,fg,inked);
  if(abs(rip)<.0035)color=ink;
 }
 if(sw>0.){
   float d=abs(sl-2.85*(sw-.5));
   if(d<.067)color=hot;
   if(d<.009)color=page;
 }
 color+=g*.069;
 color*=amp;
 if(t>24.25){
  float e=smoothstep(24.25,26.84,t);
  float h=p.x+.39*p.y+1.12-2.28*e;
  vec2 z=home+(uv-home)*(.6+.4*smoothstep(24.25,27.14,t));
  vec3 last=texture(second,z).rgb;
  if(h<0.)color=mix(press(last,p,.18,.48),last,smoothstep(24.95,26.84,t));
  else if(h<.026)color=ink;
  else if(h<.048)color=page;
 }
 float bar=(.052+.018*hit)*(1.-smoothstep(24.6,27.1,t));
 color*=1.-smoothstep(.5-bar,.502-bar,abs(p.y));

frag=vec4(color,1.);
}
