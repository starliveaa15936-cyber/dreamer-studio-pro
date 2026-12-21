#version 330
in vec3 pos;
in vec2 norm;
uniform mat3 rot;
uniform vec3 cam;
out vec3 loc;
out vec2 side;
out vec3 rel;
void main(){
 loc=pos;
 side=norm;
 rel=rot*vec3(pos.xy-cam.xy,pos.z*53.);
 float d=cam.z*1.14-rel.z;
 gl_Position=vec4(rel.xy*vec2(2.28,4.0533333),d*.999-2.,d);
}
