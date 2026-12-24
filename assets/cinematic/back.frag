#version 330
uniform float t;
uniform sampler2D fog;
uniform mat3 tint=mat3(1.);
in vec2 uv;
out vec4 outcol;
float bell(float x){return exp(-x*x);}
void main(){
 vec2 p=(uv-.5)*vec2(1.77778,1.);
 float e=smoothstep(8.4,11.55,t);
 float dt=t-11.;
 vec2 v=p*(.65+.31*e+.008*dt)+vec2(-.065,.035)*(1.-e);
 vec4 a=texture(fog,.50+v*.47+vec2(-.013,.009)*dt);
 vec4 b=texture(fog,.48+v*vec2(-.422,.77)+vec2(.027,.022)*dt);
 vec4 c=texture(fog,.5+(v+vec2(.012,-.015))*.981);
 float r=length(v);
 float angle=atan(v.y,v.x);
 float bloom=bell(r*1.95);
 float smoke=(.66*a.x+.67*b.y+.28*b.x-.29);
 float w=.20+.80*bloom+.28*bell((v.y+.28+v.x*.30)*4.);
 float raw=smoke*w+.06*a.z;
 vec3 col=vec3(.017,.009,.013)+vec3(.26,.025,.012)*max(0.,raw)+vec3(.44,.069,.022)*smoothstep(.42,1.35,raw);
 col+=vec3(.084,.008,.002)*bloom;
 col+=vec3(.15,.036,.013)*bell((r-.424)*12.)*a.x;
 col*=.6+.32*e;
 float ring=(1.-smoothstep(.45,.49,r))*c.a*(.32+.56*bell((r-.41)*12.))*smoothstep(8.65,11.6,t);
 ring*=.58+.42*cos(angle*4.+dt*.45);
 col+=vec3(.80,.46,.166)*ring;
 col+=vec3(.8,.42,.13)*bell((r-.4273)*1310.)*smoothstep(.22,.61,b.x)*.52*e;
 col+=vec3(.055,.031,.018)*(b.y-.48);
 outcol=vec4(tint*col,1.);
}
