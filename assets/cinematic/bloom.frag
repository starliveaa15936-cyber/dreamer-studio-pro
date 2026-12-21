#version 330
in vec2 uv;
out vec4 outcol;
uniform sampler2D source;
uniform vec2 stepSize;
uniform float threshold;
void main(){
 vec3 col=vec3(0.);
 for(int y=-2;y<=2;y++)for(int x=-2;x<=2;x++){
  vec2 j=vec2(x,y);
  vec3 s=texture(source,uv+stepSize*j).rgb;
  col+=s*max(0.,(dot(s,vec3(.42,.46,.12))-threshold)/(1.-threshold))*exp(-dot(j,j)*.42);
 }
 outcol=vec4(col/7.18,1.);
}
