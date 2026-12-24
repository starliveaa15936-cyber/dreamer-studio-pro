#version 330
uniform sampler2D gilt;
uniform sampler2DArray shots;
uniform mat3 rot;
uniform vec3 cam;
uniform vec2 res;
uniform float t;
uniform mat3 tint=mat3(1.);
in vec3 loc;
in vec3 rel;
in vec2 side;
out vec4 outcol;
float sat(float v){return clamp(v,0.,1.);}
float bell(float x){return exp(-x*x);}
void main(){
 vec2 uv=loc.xy/vec2(2400,1100);
 vec4 mat=texture(gilt,uv);
 vec2 p=gl_FragCoord.xy/res;
 vec3 V=normalize(vec3(0.,0.,cam.z*1.14)-rel);
 float k=smoothstep(9.83,11.25,t);
 float sweep=mix(-.27,1.36,smoothstep(10.96,13.46,t));
 float x=uv.x+uv.y*.154-.077;
 float light=bell((x-sweep)*6.);
 vec3 result;
 if(dot(side,side)>.01){
    vec3 N=rot*vec3(normalize(side),0.);
    float lum=.18+.25*N.y+.16*N.x+.13*sin(21.*N.x+18.*N.y-2.*t);
    float z=-loc.z;
    lum+=.35*bell((z-.1)*34.)+.56*bell((z-.89)*43.)+.2*bell((z-.96)*60.);
    lum*=.6+.44*cos(z*12.-1.)+.08*sin(z*167.);
    lum+=light*.32;
    result=mix(vec3(.095,.028,.008),vec3(.91,.47,.14),sat(lum))*(.8+.36*mat.w);
 }else{
    vec3 N=normalize(rot*normalize(vec3(-(mat.rg-.502)*2.94,1.)));
    vec3 R=reflect(-V,N);
    float val=R.y+.26*R.x+.19*(uv.x-.5)+.34*(uv.y-.5)+.03*sin(t*1.8);
    float a=1.-smoothstep(.016,.58,mat.b);
    float br=.33+.51*bell((val+.26)*3.45)+.48*bell((val-.51)*4.)+.23*bell((val+.76)*7.);
    br+=.33*bell((val+.32)*19.)+.24*bell((val-.59)*17.);
    br*=.76+.23*sin(uv.x*12.+uv.y*4.-t*.94)+.15*cos(uv.y*14.+uv.x*8.+t);
    float bevel=1.-smoothstep(.36,.74,mat.b);
    float edge=.2+.95*max(0.,dot(N,normalize(vec3(-.42,-.85,.22))))+.66*max(0.,dot(N,normalize(vec3(.95,.37,.1))));
    br=mix(br,edge,bevel);
    br+=.28*bell((mat.b-.64)*18.)+.42*a;
    br+=.39*light+.18*bell((x-sweep)*54.)+.12*bell((uv.y-.15)*4.);
    br*=clamp(.54+.88*mat.w,.25,1.5);
    br+=.048;
    vec3 gold=mix(vec3(.18,.048,.008),vec3(.96,.65,.254),sat((br-.13)*1.12));
    gold=mix(gold,vec3(1.06,.945,.655),smoothstep(.9,1.36,br));
    gold+=.5*pow(max(dot(R,normalize(vec3(-.55,-.46,.75))),0.),23.);
    // reflected final panel on the gilded surface
    vec2 coords=mix(p,(p-.5)*1.205+vec2(.50,.45)+.06*R.xy+vec2(.16,.01)*sin(2.8*(t-8.36)),smoothstep(8.4,10.3,t));
    vec3 img=textureLod(shots,vec3(1.-abs(1.-abs(coords)),19.),.22).rgb;
    img=mix(img*1.16,tint*vec3(.28,.06,.024),.22);
    float blend=smoothstep(8.87,10.42,t);
    vec3 bronze=dot(img,vec3(.29,.62,.09))*vec3(1.34,.89,.48);
    vec3 refl=mix(img,bronze,blend);
    result=mix(refl*(1.+.45*blend),gold,max(k,blend*bevel))+.12*gold*blend*(1.-k);
 }
 outcol=vec4(result,1.);
}
