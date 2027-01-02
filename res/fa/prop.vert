VARYING vec3 worldNormal;
VARYING vec2 texCoord;

void MAIN()
{
    vec4 world = INSTANCE_MODEL_MATRIX * vec4(VERTEX, 1.0);
    world.y += INSTANCE_MODEL_MATRIX[3].y * (heightScale - 1.0);
    worldNormal = transpose(inverse(mat3(INSTANCE_MODEL_MATRIX))) * NORMAL;
    texCoord = UV0;
    POSITION = VIEWPROJECTION_MATRIX * world;
}
