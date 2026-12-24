#version 330
in vec4 seed;
uniform float t;
uniform mat3 hue=mat3(1.);
out vec2 lens;
out vec3 tint;
float sat(float x){return clamp(x,0.,1.);}
void main(){
 vec2 pt=vec2((gl_VertexID<<1)&2,gl_VertexID&2)*2.-1.;
 vec2 p=seed.xy;
 float d=seed.z, r=seed.w, a=6.283185*p.x;
 vec2 speed=vec2(.001,.001);
 vec2 size=vec2(.001);
 if(t>8.32){
   float drop=t-8.32;
   float time=drop+.66*r;
   float flow=exp(-1.3*drop);
   p=fract(p+vec2(.036*d*time+.018*sin(a+2.*time),-(.027+.053*d)*time+.016*sin(3.*time+5.*r)));
   p=.5+(p-.5)*(1.+5.*flow*d);
   speed=vec2(.22+.18*sin(time+a),-.39+.26*cos(time+a))-(p-.5)*flow*9.;
   size=vec2(.0018+.0024*d,.00064+.0018*d);
   size.x+=length(speed)*.009;
   float intensity=(.30+.39*cos(4.*time+a)+.24*sin(11.*time+r*41.))*(1.+.7*flow);
   if(r>.93){size*=4.6;intensity*=.143;}
   tint=hue*vec3(1.,.49+.28*r,.22)*max(0.,intensity)*smoothstep(8.42,9.42,t);
 }else if(t>4.855&&t<5.4){
   float age=max(0.,t-4.87-r*.115);
   speed=vec2(cos(a),-abs(sin(a))+.06)*(.18+pow(d,2.)*2.84);
   p=vec2(.553,.666)+vec2(.5625,1.)*speed*age+vec2(.0,1.45)*age*age;
   speed.y+=2.9*age;
   size=vec2(.009+.016*d,.001+.0016*r);
   tint=vec3(1.,.35+.44*r,.12)*sat(age*90.)*(1.-smoothstep(.04,.35,age))*sat(15.*(5.33-t));
 }else{
   speed=vec2(.23,1.);
   p=fract(p+speed*vec2(.5625,1.)*t*(1.25+d));
   size=vec2(.025+.045*r,.00048+.0007*d);
   tint=vec3(.49,.68,.87)*(.05+.112*d);
 }
 vec2 dir=normalize(speed);
 vec2 delta=mat2(dir,vec2(-dir.y,dir.x))*(size*pt);
 gl_Position=vec4((p-.5)*2.+delta*vec2(1.125,2.),0.,1.);
 lens=pt;
}
