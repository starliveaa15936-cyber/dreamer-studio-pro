#version 330
// Two stills in a slow dissolve, and the song's name appearing letter by letter.
in vec2 uv;
out vec4 frag;
uniform sampler2D from,to,ink,order;
uniform vec3 camA,camB;  // Centre and visible part of each still.
uniform float blend,lit,clock,span,leave;
uniform vec3 letter=vec3(.985,.965,.93);
vec3 still(sampler2D pic,vec3 cam){
 vec3 a=texture(pic,clamp(cam.xy+(uv-.5)*cam.z,0.,1.)).rgb;
 return mix(vec3(dot(a,vec3(.2126,.7152,.0722))),a,.93);
}
void main(){
 vec3 color=mix(still(from,camA),still(to,camB),blend);
 color*=1.-.26*smoothstep(.35,.95,length((uv-.5)*vec2(1.15,1.)));
 // Each part of the name starts at its own time, soft at first and then sharp.
 vec2 k=smoothstep(0.,1.,(clock-texture(order,uv).rg*span)/.9)*leave;
 vec4 soft=texture(ink,uv);
 float shape=mix(textureLod(ink,uv,2.5).r,soft.r,k.x);
 color*=1.-k.y*(.34*soft.b+.34*soft.g);
 color=mix(color,letter,shape*k.x);
 frag=vec4(clamp(color*lit,0.,1.),1.);
}
