#version 330
uniform sampler2DArray shots;
uniform sampler2D fog;
uniform vec4 poses[20];
uniform vec4 moves[20];
uniform vec2 cuts[20];
uniform float t;
uniform int idx,nextId;
uniform bool original;
uniform float turn;
uniform vec2 axis;
uniform mat3 tint=mat3(1.);
in vec2 uv;
out vec4 outcol;
const float A=1.7777777778;
float sat(float x){return clamp(x,0.,1.);}
float sq(float x){return x*x;}
float bell(float x){return exp(-x*x);}
mat2 rot(float a){return mat2(cos(a),sin(a),-sin(a),cos(a));}
vec3 panel(vec2 q,int i,float bend){
 vec4 pose=poses[i];
 vec4 mv=moves[i];
 float life=clamp((t*30.-cuts[i].x)/(cuts[i].y-cuts[i].x),-.48,1.15);
 float drift=life-.5;
 float u=1.-pow(max(0.,1.-life),3.);
 vec2 screen=q;
 float stop=i==19?smoothstep(7.68,8.36,t):0.;
 float angle=(pose.w+mv.w*drift)*(1.-stop);
 q=rot(angle)*q;
 float zoom=mix(pose.z*(1.+drift*mv.z),1.,stop);
 vec2 ctr=mix(pose.xy+mv.xy*drift,vec2(.5),stop);
 if(original && i==0){
   float k=smoothstep(0.,.92,t);
   ctr=mix(vec2(.315,.189),vec2(.48,.472),k);
   zoom=mix(2.6,1.18,k);q=rot(-.092*(1.-k))*q;
 }
 if(original && i==10){
   zoom=1.49+.77*exp(-max(0.,life)*5.);
   ctr=vec2(.63,.66)-vec2(.05,.038)*life;
 }
 if(original && i==14){
   zoom=1.27+.68*exp(-max(0.,life)*3.);
   ctr=vec2(.52,.46)+vec2(0.,.08)*life;
 }
 float local=q.x+q.y*(i%2==0?.32:-.38);
 float split=5.;
 int mode=i%4;
 if(i==0)split=min(.498-abs(q.y),.98-abs(q.x))+.22*(1.-smoothstep(.43,1.06,t));
 else if(i==18)split=min(.423-abs(q.y+.07*q.x),.837-abs(q.x));  else if(i==19)split=2.;
 else if(i==9||i==12||i==8||i==4)split=.39-abs(q.y-.06*q.x)+.022*drift;
 else if(i==10)split=.45-abs(q.y+.11*q.x);
 else if(mode==1)split=min(local+.49+drift*.24,.79-local);
 else if(mode==2)split=min(.52-local+drift*.18,.84+local);
 else if(mode==3)split=min(.41-q.y+q.x*.06,.74+local+drift*.14);
 else split=min(.40+q.y-q.x*.12,.66-local+.22*drift);
 vec2 coord=q/vec2(A,1.)/zoom+ctr;
 float tone=1.;
 if(split<0.){
   bool left=local<0.;
   vec2 at=pose.xy;
   vec2 dv=vec2(sign(q.x)*.70,0.);
   if(i==9||i==12||i==8||i==4||i==0||i==10||abs(q.y)>.39){
    dv=vec2(0.,sign(q.y)*.45);
    at.y+=q.y<0.?-.19:.18;
   }
   if(i==1)at=left?vec2(.29,.66):vec2(.72,.31);
   if(i==2)at=left?vec2(.21,.59):vec2(.59,.34);
   if(i==5)at=left?vec2(.58,.22):vec2(.46,.63);
   if(i==6)at=left?vec2(.26,.3):vec2(.46,.19);
   if(i==7)at=left?vec2(.52,.43):vec2(.71,.53);
   if(i==11)at=left?vec2(.51,.49):vec2(.82,.3);
   if(i==13)at=left?vec2(.46,.44):vec2(.539,.665);
   if(i==14)at=left?vec2(.35,.26):vec2(.5,.696);
   if(i==15)at=left?vec2(.52,.672):vec2(.29,.36);
   if(i==16)at=left?vec2(.34,.61):vec2(.657,.39);
   if(i==17)at=left?vec2(.29,.47):vec2(.71,.37);
   if(i==18)at=left?vec2(.26,.43):vec2(.65,.39);
   if(!original)at=vec2(.5,.5);
   coord=at+rot(-angle*1.6)*(q-dv)/vec2(A,1.)/2.94-mv.xy*drift;
   tone=.81;
 }
 vec2 tx=1.-abs(1.-abs(coord));
 vec3 clr=textureLod(shots,vec3(tx,float(i)),max(0.,bend)).rgb;
 float grain=textureLod(fog,q*.54,0.).z-.5;
 float lum=dot(clr,vec3(.28,.60,.12));
 float dots=sin(q.x*831.+q.y*495.)*sin(q.y*831.-q.x*495.);
 float halftone=smoothstep(.24,.85,dots);
 float paper=(1.-stop);
 clr=mix(vec3(lum)*vec3(1.08,.99,.91),clr,split<0.?.44:1.09);
 clr=(clr*1.16+(clr-.18)*.25*paper)*tone;
 clr+=grain*.075*paper-clamp(halftone*.165*paper*lum,0.,.14);
 split+=grain*.0026;
 float s=abs(split);
 clr=mix(vec3(.016,.011,.009),clr,smoothstep(.010,.012,s));
 clr=mix(clr,vec3(.94,.83,.64)+grain*.21,1.-smoothstep(.004,.0058,s));
 clr*=1.-.35*bell((s-.011)*29.);
 float flash=0.;
 if(i==0)flash=.96*bell((t-.263)*30.)+.45*bell((t-.365)*53.);
 if(i==8)flash=.53*bell(life*3.);
 if(i==10)flash=1.01*bell((life-.071)*7.);
 if(i==14)flash=.46*bell(life*5.);
 if(original)clr+=flash*(clr+.14)*vec3(.78,.94,1.);
 return clr;
}
void main(){
 vec2 q=(uv-.5)*vec2(A,1.);
 vec3 color;
 if(turn<=0.)color=panel(q,idx,0.);
 else{
  vec2 n=axis;
  float limit=dot(abs(n),vec2(.889,.5));
  float u=turn;
  float radius=.098*sin(u*3.14159)+.005;
  float end=mix(limit+.08,-limit-.15,u);
  float d=dot(q,n)-end;
  // cylinder from flat paper into the reverse of the moving sheet
  float arc=acos(clamp(1.+d/radius,0.,1.));
  float returned=max(0.,(limit-end)-2.14*radius);
  float backLen=returned*(.24+.57*pow(1.-u,2.))+.026;
  float glint=bell(d*117.);
  if(d>0.){
   color=panel(q,nextId,0.)*(1.-.88*exp(-d*9.));
   float edges=sin(d*252.+u*13.)*.5+.5;
   color+=vec3(.83,.65,.45)*pow(edges,4.)*exp(-d*29.)*.9;
  }else if(-d<backLen){
   vec2 r=q+n*(max(0.,-d-radius)+radius*(1.57+arc)-d);
   float sep=bell((d+backLen)*178.);
   vec3 back=panel(r,idx,1.);
   vec3 paper=mix(vec3(.79,.71,.57),vec3(.20,.135,.087)+back*.53,.84);
   paper*=.57+.73*bell((d+radius)*10.)+.13*arc;
   color=paper+sep*.47+glint*.82;
  }else{
   color=panel(q,idx,0.)*(1.-.75*exp((d+backLen)*16.));
  }
 }
 // One glaze across the entire comic, wine-red by design.
 color=mix(color,tint*vec3(.28,.06,.024),.22);
 outcol=vec4(color,1.);
}
