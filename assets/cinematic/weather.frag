#version 330
// 1 rain, 2 snow, 3 sparks. uv.y runs down the picture.
in vec2 uv;
out vec4 frag;
uniform int kind;
uniform float time,amount,bar,pixel;
uniform vec3 ember;
float rnd(vec2 p){vec3 v=fract(vec3(p.xyx)*vec3(.1031,.103,.0973));v+=dot(v,v.yzx+33.33);return fract((v.x+v.y)*v.z);}
// A thin shape never gets narrower than a pixel. It gets fainter instead.
float thin(float d,float w){float k=max(w,.75*pixel);return w/k*(1.-smoothstep(.5*k,1.3*k,d));}
vec4 rain(vec2 p){
 float a=0.;
 for(int i=0;i<5;i++){
  float z=float(i)/4.; // 0 far, 1 near
  float across=mix(74.,17.,z),down=mix(4.6,1.5,z);
  float x=(p.x+p.y*mix(.13,.19,z))*across+float(i)*13.7;
  float lane=floor(x),r=rnd(vec2(lane,float(i)*7.+3.));
  float y=p.y*down-time*mix(5.4,4.6,z)*(.82+.36*r)+r*61.;
  float drop=floor(y),k=rnd(vec2(lane*1.7+float(i)*31.,drop));
  float f=fract(y),size=mix(.34,.62,rnd(vec2(drop,lane+9.)));
  float streak=smoothstep(1.-size,.95,f)*(1.-smoothstep(.96,1.,f));
  float d=abs(fract(x)-.5-.6*(rnd(vec2(drop+4.,lane))-.5))/across;
  a+=step(mix(.46,.62,z),k)*streak*thin(d,mix(.0009,.0021,z))*mix(.24,.40,z);
 }
 a=min(a,.6);
 return vec4(vec3(.80,.87,.95)*a,a);
}
vec4 snow(vec2 p){
 float a=0.;
 for(int i=0;i<6;i++){
  float z=float(i)/5.;
  float s=mix(19.,3.2,z);
  vec2 q=p;
  q.x+=.035*sin(time*.55+float(i)*1.9)+time*mix(.010,.05,z);
  q.y-=time*mix(.055,.24,z);
  q=q*s+float(i)*vec2(17.3,5.1);
  vec2 id=floor(q);
  float r=rnd(id+float(i)*11.),k=rnd(id.yx+float(i)*5.+2.);
  vec2 at=.5+.27*vec2(cos(6.283*k+time*(.5+r)),2.*rnd(id+77.)-1.);
  float size=mix(.0016,.019,z*z)*(.45+.95*k);
  float d=length(fract(q)-at)/s;
  float soft=mix(.7,1.,z);
  float flake=(1.-smoothstep(size*(1.-soft),max(size,1.5*pixel),d))*min(1.,size/pixel);
  a+=step(.42,r)*flake*mix(.55,.46,z)*(.45+.55*rnd(id+31.));
 }
 a=min(a,.85);
 return vec4(vec3(.95,.97,1.)*a,a);
}
vec4 sparks(vec2 p){
 vec3 c=vec3(0.);
 for(int i=0;i<5;i++){
  float z=float(i)/4.;
  float s=mix(11.,3.4,z);
  vec2 q=p;
  q.x+=.05*sin(time*.9+p.y*3.+float(i)*2.3)-time*mix(.03,.09,z);
  q.y+=time*mix(.13,.42,z);
  q=q*s+float(i)*vec2(9.7,23.9);
  vec2 id=floor(q);
  float r=rnd(id+float(i)*19.),k=rnd(id.yx+float(i)*3.+6.);
  vec2 at=.5+.25*vec2(sin(6.283*k+time*(1.+2.*r)),2.*rnd(id+41.)-1.);
  vec2 d=(fract(q)-at)/s;
  d=vec2(d.x+.25*d.y,d.y*.42); // Drawn out along its way.
  float m=length(d),size=mix(.0011,.0030,z)*(.6+.8*k);
  float glow=thin(m,size)+.20*exp(-m/(size*2.6))*step(m,.2/s);
  float flicker=.55+.45*sin(time*(5.+9.*k)+40.*r);
  vec3 heat=mix(ember,ember+(1.-ember)*.62,thin(m,size*.55));
  c+=step(.58,r)*glow*flicker*heat*mix(1.2,1.7,z);
 }
 return vec4(c*(.35+.65*smoothstep(-.5,.35,p.y)),0.);
}
void main(){
 vec2 p=(uv-.5)*vec2(1.777778,1.);
 vec4 c=kind==1?rain(p):kind==2?snow(p):sparks(p);
 frag=c*amount*(1.-smoothstep(.497-bar,.5-bar,abs(p.y))*step(.001,bar));
}
