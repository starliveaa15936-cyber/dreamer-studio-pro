#version 330
in vec3 tint;
in vec2 lens;
out vec4 outcol;
void main(){outcol=vec4(tint*exp(-dot(lens,lens)*3.7),0.);}
