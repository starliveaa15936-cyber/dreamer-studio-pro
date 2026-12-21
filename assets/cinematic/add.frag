#version 330
in vec2 uv;
out vec4 outcol;
uniform float weight;
uniform sampler2D source;
void main(){outcol=texture(source,uv)*weight;}
