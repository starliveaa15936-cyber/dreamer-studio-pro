float filament(vec2 q,float speed,float phase,float width){
 float k=q.x*3.3+t*speed+phase;
 float curve=.28*sin(k)+.1*cos(2.8*q.x-t*2.1+phase);
 float d=abs(q.y-curve);
 return .86*exp(-d/width)+.19*exp(-d/(8.*width));
}
vec3 flecks(vec2 p,float z,float speed,float snow){
 vec2 s=rot(-.34)*(p*vec2(1.,1.4))*z;
 s+=vec2(-.48*speed,speed)*t;
 vec2 id=floor(s);
 float a=rnd(id);
 vec2 g=fract(s)-.5+.38*sin(vec2(31.,57.)*a+vec2(t*.86,.2*t));
 g.x+=.18*g.y;
 float m=length(g*vec2(1.,mix(.34,.87,snow)));
 float b=.005+.033*pow(a,6.);
 return smoothstep(.35,.96,a)*(.55+.45*cos(3.1*t+78.*a))*(exp(-m/b)*2.1+.14*exp(-m/(b*4.)))*mix(tint*vec3(1.9,.49,.113),vec3(.71,.84,1.),snow);
}
vec3 mark(vec2 p,vec3 bg){
 float flight=1.-smoothstep(18.45,21.8,t);
 float sc=.84+flight*3.0+.035*max(0.,23.5-t);
 float roll=flight*(-.33);
 vec2 r=rot(roll)*p;
 r.x+=flight*.72;
 r.y+=flight*.08;
 r/=sc*(1.+r.x*.24*flight);
 // Split along the sword stroke, then resolve to the centered title.
 float cut=r.y+.204*r.x+.046;
 r.x+=sign(cut)*(.10*flight+.007);
 vec2 v=r*vec2(.5,1.5)+.5;
 vec2 off=vec2(.003+.028*flight,.026+.12*flight);
 vec3 st=texture(logo,v).rgb;
 float d=st.r-.5;
 vec2 grad=(st.gb-.5)*2.;
 float aa=.010/sc;
 float a=smoothstep(-aa,aa,d);
 float side=0.;
 for(int i=1;i<=7;i++){
  float f=float(i)/7.;
  float z=texture(logo,v-off*f).r;
  side=max(side,smoothstep(.49,.51,z)*(1.-.58*f));
 }
 float grain=ns(v*vec2(1800.,720.));
 float scratch=ns(rot(.44)*v*vec2(131.,2180.));
 float wave=.54+.24*cos(17.*r.y+3.3*r.x+t*1.6)+.13*sin(43.*r.y+8.*r.x+1.5*t);
 float rim=(1.-smoothstep(0.,.116,d));
 float edge=dot(grad,normalize(vec2(.41,-.9)));
 float shine=exp(-pow(abs(r.x+.4*r.y-(t-22.12)*1.36)/.19,2.));
 vec3 metal=mix(vec3(.35,.42,.52),vec3(1.,.965,.89),wave+.24);
 metal+=vec3(.18,.16,.14)*scratch+.14*(grain-.5)+.38*shine;
 metal*=1.+rim*(edge*1.28-.41);
 metal+=rim*max(0.,-edge)*blood*.61;
 if(t<20.125){metal=mix(metal,blood,.84);metal*=.64+rim*1.36;}
 vec3 q=mix(bg,tint*(vec3(.29,.016,.028)+.4*vec3(.6,.11,.09)*scratch),side);
 q=mix(q,metal,a);
 float sword=exp(-abs(cut)*175.)+.23*exp(-abs(cut)*29.);
 q+=tint*vec3(1.,.23,.13)*sword*(.1+1.45*shine)*smoothstep(20.9,21.8,t);
 return q;
}
void main(){
 vec2 p=(uv-.5)*vec2(1.777778,1.);
 float grain=rnd(gl_FragCoord.xy+floor(t*24.))-.5;
 vec2 b=p;
 b+=hit*.008*vec2(sin(t*145.),cos(t*89.));
 float zz=cam.z;
 vec2 v=(rot(cam.w)*b*vec2(.5625,1.)*zz)+cam.xy;
 float dep=texture(depthmap,v).r;
 float flow=sin(v.x*22.-t*6.+v.y*3.)+.32*sin(v.x*48.-t*9.);
 vec2 delta=vec2(pr*(.75+.2*sin(t)),pr*.32);
 v+=delta*(1.-dep);
 if(idx==4||idx==7||idx==11||idx==8||idx==5||idx==12){
  float fl=dep*smoothstep(.13,.4,abs(v.x-aim.x))*smoothstep(.06,.22,v.y);
  v.y+=.011*fl*flow;
 }
 vec3 src=getpic(v);
 if(blur>.002){
  vec3 a=vec3(0.);
  for(int i=0;i<7;i++)a+=getpic(v+(v-cam.xy)*blur*(float(i)/6.-.5));
  src=a/7.;
 }
 float ab=.00055+.003*hit;
 src.r=mix(src.r,getpic(v+p*ab).r,.63);
 src.b=mix(src.b,getpic(v-p*ab).b,.63);
 vec3 color=movie(src,shade);
 float l=lum(src);
 float edge=length(p*vec2(.8,1.));
 float light=smoothstep(.4,1.,v.x+.45*v.y+.16*sin(t*1.4));
 color*=.96+.13*dep;
 if(mode==1||mode==2){
  float h=smoothstep(.22,.29,l+.034*grain);
  float g=smoothstep(.68,.72,l+.038*grain);
  color=mix(blue*.36,mix(blood,vec3(.98,.91,.79),g),h);
  if(mode==2)color=mix(vec3(.94,.9,.79),blue,h)+blood*g*.91;
 }
 if(mode==3)color=mix(vec3(.012,.007,.026),tint*vec3(.84,.009,.017),smoothstep(.1,.82,l));
 if(mode==4)color=vec3(.006,.004,.013)+blood*smoothstep(.18,.59,l)*.32;
 if(mode==5)color=movie(src,.84)*.7;
 if(idx==10){
  color+=vec3(.52,.74,1.)*pow(1.-fract(t*3.2),14.)*.39;
  vec2 rain=rot(-.44)*p;
  float streak=ns(rain*vec2(980.,6.)-vec2(0,t*19.));
  color+=vec3(.24,.29,.36)*smoothstep(.84,1.,streak);
 }
 if(idx==23||idx==2||idx==17||idx==1||idx==16){
  float shaft=ns(vec2((v.x+v.y*.52)*24.+t*.87,3.7));
  color+=tint*vec3(1.,.65,.31)*light*(shaft*.17+.11);
 }
 if(t<1.27){
  float dist=length((v-aim)*vec2(1.78,1.));
  color+=tint*vec3(1.,.017,.005)*exp(-dist*52.)*(1.2+hit);
  float slit=abs(p.y+p.x*.14);
  color*=1.-smoothstep(.005,.055,slit-.68*smoothstep(.13,.91,t));
 }
 float vign=smoothstep(.22,.97,edge);
 color*=1.-.58*vign;
 if(sw>0.){
  float stroke=p.y+.53*p.x-.3+sw*.53;
  color+=vec3(.72,.88,1.)*(exp(-abs(stroke)*170.)+.25*exp(-abs(stroke)*23.))*sin(sw*3.14159);
 }
 if(t>11.25&&t<15.2){
  vec2 mm=p-vec2(.08,-.10);
  float k=length(mm);
  float rad=atan(mm.y,mm.x);
  float h=ns(vec2(rad*160.,k*4.-t*13.));
  color+=vec3(.66,.58,.54)*smoothstep(.56,.98,h)*smoothstep(.28,.89,k)*(.85+hit);
 }
 if(t>13.42&&t<14.25){
   float age=t-13.42;
   vec2 point=(aim-cam.xy)*vec2(1.77778,1.)/cam.z;
   vec2 d=p-rot(-cam.w)*point;
   float radius=length(d);
   float phase=atan(d.y,d.x);
   float seed=rnd(vec2(floor(phase*15.),.78));
   float aim=(fract(phase*15.)-.5)*radius;
   float burst=exp(-abs(aim)*124.)*exp(-abs(radius-1.65*age*(.33+seed))*(14.+seed*25.));
   color+=tint*vec3(1.,.46,.125)*burst*3.1*exp(-3.*age);
   color+=tint*vec3(1.,.78,.44)*(2.*exp(-radius*9.)+.4*exp(-abs(d.y)*110.))*exp(-5.*age);
 }
 color+=hit*.102*vec3(1.,.79,.61);
 if(title>0.){
  vec2 q=rot(.16)*p;
  float cloud=ns(q*vec2(4.,8.)+vec2(-1.,.5)*t);
  vec2 near=(v-aim)*vec2(1.78,1.)/cam.z;
  vec3 bg=.015*vec3(.51,.61,1.)+color*(.24+(drop==0.?0.:.5*exp(-dot(near,near)*9.)));
  bg+=tint*vec3(.31,.009,.027)*(.16+.74*cloud)*exp(-abs(q.y+.13)*6.);
  for(int i=0;i<6;i++)bg+=blood*filament(q,1.6,float(i)*.06,.0012)*.31;
  color=mix(color,mark((p-vec2(0.,drop))/(drop==0.?1.:.8),bg),title);
 }
 if(tt>0.){
  vec2 q=rot(.29)*p;
  float shift=.78*(1.-tt);
  for(int i=0;i<7;i++){
   float l=float(i);
   color+=tint*vec3(.99,.022,.032)*filament(q+vec2(0,shift+l*.01),2.3,l*.11,.0016)*tt*.69;
  }
 }
 if(fog>0.){
  float snow=idx==12?1.:0.;
  color+=fog*(flecks(p,5.,.91,snow)+flecks(p,11.,.67,snow)+flecks(p,2.3,.66,snow));
 }
 color*=amp;
 color+=.044*grain;
 color=clamp(color,0.,1.);
 if(t>24.6){
  float e=smoothstep(24.6,26.55,t);
  vec2 q=home+(uv-home)*(.68+.32*smoothstep(24.6,27.14,t));
  vec3 last=texture(second,q).rgb;
  float across=e*1.86-.45-uv.x+.38*(uv.y-.5);float wipe=smoothstep(-.18,.21,across);color+=tint*vec3(.94,.38,.16)*(.36*exp(-abs(across)*7.)+.51*exp(-abs(across)*150.))*sin(e*3.14159);
  color=mix(color,last,wipe);
 }
 float bar=mix(.1,0.,smoothstep(24.6,27.1,t));
 color*=1.-smoothstep(.5-bar,.503-bar,abs(p.y));
 frag=vec4(color,1.);
}
