#version 330
in vec2 uv;
uniform sampler2D source;
uniform sampler2D glow;
uniform sampler2D wide;
uniform float t;
uniform vec2 star;
uniform float energy;
uniform bool onBeat;
uniform mat3 tint=mat3(1.);
out vec4 outcol;
float bell(float x){return exp(-x*x);}
float noise(vec2 p){return fract(52.982*fract(dot(p,vec2(.06711056,.00583715))));}
void main(){
 vec2 p=(uv-.5)*vec2(1.77778,1.);
 vec3 col=texture(source,uv).rgb;
 vec3 soft=texture(glow,uv).rgb;
 vec3 big=texture(wide,uv).rgb;
 float k=smoothstep(8.32,10.,t);
 col+=soft*.21+big*(.59-.04*k);
 vec2 d=(uv-star)*vec2(1.77778,1.);
 float f=bell(d.y*484.)*bell(d.x*7.)+.46*bell(d.y*209.)*bell(d.x*3.);
 f+=.75*bell(length(d)*24.)+.35*bell(length(d)*6.);
 col+=vec3(1.,.68,.315)*energy*f;
 float impact=bell((t-11.05)*3.7);
 // On the beat the light arrives at once and dies away.
 if(onBeat)impact=t<11.05?0.:1.5*exp(-(t-11.05)*3.2);
 col+=tint*vec3(.19,.094,.036)*impact*(1.-smoothstep(.1,.95,length(p)));
 col*=1.-(.34+.12*k)*dot(p,p);
 col=(col-.10)*1.047+.092;
 col=max(vec3(.0),col);
 col=min(vec3(.84),col)+.16*(1.-exp(-max(vec3(.0),col-.84)*6.25));
 col+=(noise(gl_FragCoord.xy+mod(floor(t*30.),61.)*7.11)-.5)*.019;
 col*=smoothstep(0.,.232,t)*(1.-smoothstep(14.24,14.958,t));
 outcol=vec4(col,1.);
}
