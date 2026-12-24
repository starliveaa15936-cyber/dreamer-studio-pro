#version 330
in vec2 uv;
out vec4 frag;
uniform sampler2D art,depthmap,logo,noiseTex,second;
uniform vec4 cam, fx, anim, more;
uniform int mode, idx;
#define t fx.x
#define u fx.y
#define hit fx.z
#define amp fx.w
#define pr anim.x
#define fog anim.y
#define shade anim.z
#define blur anim.w
#define tt more.x
#define sw more.y
#define title more.w
uniform vec2 aim,home;
uniform float drop;
uniform mat3 tint=mat3(1.);
#define blood (tint*vec3(.95,.022,.041))
const vec3 blue=vec3(.018,.028,.054);
mat2 rot(float a){return mat2(cos(a),sin(a),-sin(a),cos(a));}
float rnd(vec2 p){vec3 v=fract(vec3(p.xyx)*vec3(.1031,.103,.0973));v+=dot(v,v.yzx+33.33);return fract((v.x+v.y)*v.z);}
float ns(vec2 p){return texture(noiseTex,p/512.).r;}
float lum(vec3 a){return dot(a,vec3(.272,.634,.094));}
vec3 movie(vec3 a,float k){
 float l=lum(a);
 vec3 q=mix(vec3(l),a,.72);
 q=(q-.4)*1.22+.37;
 q+=vec3(-.038,.018,.066)*(1.-smoothstep(.15,.62,l))+vec3(.064,.014,-.026)*smoothstep(.56,1.,l);
 float r=smoothstep(.06,.33,a.r-a.g)*smoothstep(.06,.25,a.r-a.b);
 q=mix(q,vec3(a.r*1.35,a.g*.68,a.b*.85),r*.77);
 q=mix(q,vec3(.012,.019,.037)+vec3(.67,.86,1.14)*pow(l,1.32),k*(1.-r));
 return max(vec3(.005),q);
}
vec2 mirrorUV(vec2 p){return 1.-abs(mod(p,2.)-1.);}
vec3 getpic(vec2 p){return texture(art,mirrorUV(p)).rgb;}
